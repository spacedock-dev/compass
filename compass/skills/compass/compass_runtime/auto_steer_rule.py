"""When a goal check may go into a session: the settings, their limits, the moment and the words.

Standard library only, because the Stop hook imports it. The moment is a pause after real work and
says nothing about how the work is going: on 16 unseen sessions no rule tried could tell that, so
the check is a routine one the person chose. Every condition fails towards silence.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import re
from datetime import datetime
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence

# Fewer than this since the person last wrote is an answer or a small edit, where a check of the
# whole goal interrupts. Ten kept every long stretch in the replay; twenty lost five good moments.
MIN_CALLS: Final = 10
# The three settings, lowest first. Only the person raises one; the words are what they are shown.
ASK: Final = "ask"
FINISH: Final = "finish"
KEEP: Final = "keep"
SETTINGS: Final = {ASK: "Only when I ask", FINISH: "At the finish", KEEP: "Keep checking"}
ORDER: Final = tuple(SETTINGS)
# Every limit, in one place. Nothing reads them from a setting, a flag or a request.
GOAL_CHECKS: Final = {ASK: 0, FINISH: 1, KEEP: 3}
SESSION_CHECKS: Final = {ASK: 0, FINISH: 6, KEEP: 12}
MORE_CALLS: Final = 20  # New work before a goal is checked again.
GAP_SEC: Final = 600.0
PRESS_GAP_SEC: Final = 60.0
# A press waits for the agent's next pause. A short bound would drop it on the longest runs, where
# a check matters most: 4 of 1,669 measured turns passed 30 minutes. This ends a forgotten one.
PRESS_SEC: Final = 43_200.0
MACHINE_CHECKS: Final = 12
MACHINE_WINDOW_SEC: Final = 3_600.0
# Of 28 helpers given work in 16 session logs, 26 reported back, 95% of them inside this. The other
# two never did, and without an end they would have silenced the session for good.
HELPER_SEC: Final = 10_800.0
# Claude Code turns hook text over 10,000 characters into a saved file and a preview
# (measured on 2.1.358), and a note the agent has to open is a note it may not read.
NOTE_CAP_CHARS: Final = 9_000

_QUESTION = re.compile("[?\uff1f]")
# A "?" in code or a link asks nothing. A link gives back a "?" that ends it, because the sentence
# around it may be the question, and an unclosed code block is left in for the same reason.
_NOT_SAID = re.compile(
    r"^[ \t]*```.*?^[ \t]*```[ \t]*$"
    r"|(`{1,2})[^`\n]+\1"
    r"|\]\([^)\s]*\)"
    r"|\b\w+://[!-~]*[\w/=&%#-]"
    r"|\?(?=[\w.-]+=)",
    re.ASCII | re.DOTALL | re.MULTILINE,
)
_INTERRUPTED: Final = "[Request interrupted by user"
_EDIT_TOOLS: Final = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})
_DELIVERS = re.compile(r"\bgit\b.*\b(?:commit|push|merge)\b|\bgh pr (?:create|merge)")


def pausing(event: Mapping[str, Any]) -> bool:
    """Whether one Stop event is the main agent stopping on its own.

    A turn some hook continued never counts, so no check can follow a check in the same turn.
    """
    return (
        event.get("hook_event_name") == "Stop"
        and not event.get("agent_id")
        and event.get("stop_hook_active") is False
    )


def at_rest(event: Mapping[str, Any]) -> bool:
    """Whether the main agent is handing back with nothing running or asked.

    An absent task list is not an empty one: Claude Code leaves both out when it cannot say what
    is running, and an older release never sends them.
    """
    return pausing(event) and not unrest(event)


def unrest(event: Mapping[str, Any]) -> str:
    """Why this pause is not the agent handing back, or ""."""
    tasks, crons = event.get("background_tasks"), event.get("session_crons")
    if tasks and isinstance(tasks, list):
        return "running"
    said = event.get("last_assistant_message")
    if tasks != [] or crons != [] or not isinstance(said, str) or not said.strip():
        return "unknown"
    return "question" if _QUESTION.search(_NOT_SAID.sub(" ", said)) else ""


_TEAMMATE = re.compile(r'<teammate-message [^>]*teammate_id="([^"]+)"')
_LEFT = ("idle_notification", "teammate_terminated", "shutdown_approved")


def waiting_on_helpers(  # noqa: C901, PLR0912 - one pass, one branch per record
    records: Iterable[Mapping[str, Any]], after: float
) -> bool:
    """Whether the session's own records show it will go on without the person.

    Either a message or a finished job is queued for it, or a teammate it started or wrote to after
    `after` has not said it is idle. The hook's own task list was not seen to name teammates.
    """
    queued: list[float] = []
    sent: dict[str, str] = {}
    team: dict[str, float] = {}  # Each one ever started, and when it last got work; 0 when idle.
    for record in records:
        at = _epoch(record.get("timestamp"))
        if record.get("type") == "queue-operation":
            if record.get("operation") == "enqueue":
                queued.append(at)
            elif record.get("operation") in ("dequeue", "remove"):
                queued = queued[1:]
            else:
                queued = []
        result = record.get("toolUseResult")
        if isinstance(result, dict) and result.get("status") == "teammate_spawned":
            team[str(result.get("name"))] = at
        # Claude Code also logs each request it sends, an undated copy of all of this.
        for block in _blocks(record) if record.get("type") in ("user", "assistant") else ():
            if block.get("type") == "tool_use" and block.get("name") == "SendMessage":
                given = block.get("input")
                # A structured message is a protocol answer, such as a shutdown, and not work.
                if isinstance(given, dict) and isinstance(given.get("message"), str):
                    sent[str(block.get("id"))] = str(given.get("to"))
            elif block.get("type") == "tool_result" and not block.get("is_error"):
                name = sent.pop(str(block.get("tool_use_id")), None)
                if name in team:
                    team[name] = at
            elif block.get("type") == "text" and record.get("type") == "user":
                text = str(block.get("text"))
                if any(word in text for word in _LEFT):
                    for name in _TEAMMATE.findall(text):
                        team[name] = 0.0
    return any(at > after for at in (*queued, *team.values()))


def since(records: Iterable[Mapping[str, Any]], moment: float) -> list[Mapping[str, Any]]:
    """The records written after `moment`; one with no readable time is left out."""
    return [record for record in records if _epoch(record.get("timestamp")) > moment]


def _epoch(stamp: Any) -> float:
    try:
        return datetime.fromisoformat(stamp).timestamp()
    except (TypeError, ValueError):
        return 0.0


def worked(records: Iterable[Mapping[str, Any]], least: int = MIN_CALLS) -> bool:
    """Whether these transcript records hold a stretch of work that changed something."""
    calls, changed = work(records)
    return changed and calls >= least


def work(records: Iterable[Mapping[str, Any]]) -> tuple[int, bool]:
    """How many tool calls these records hold, and whether one is a change Compass recognises."""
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
    return len(calls), changed


# The whole answer to a message the person sent after saving the goal: the note still goes out, and
# this sentence settles which words win. Silence instead would have stopped all 16 good moments in
# the replay, because in each the person had written again.
LATER_WORDS: Final = (
    "If anything they said later changed the plan, their later words win: say so for that line."
)


# The owner's ruling of 2026-12-29: a check may prompt ordinary work on an approved line, and never
# stands in for a yes to these four. It is an instruction the agent reads; nothing here enforces it.
ASK_FIRST: Final = (
    "If a step would delete, publish, send or spend something and the person has not already said "
    'yes to that step, do not take it: write "Still open" for that line and ask them.'
)


def words_digest(goal: str, lines: Sequence[str]) -> str:
    """The exact words a person approved. Any difference at all is a different digest."""
    return hashlib.sha256(json.dumps([goal, list(lines)]).encode()).hexdigest()


def goal_key(goal: str, lines: Sequence[str]) -> str:
    """The same goal through a trivial edit: case, spacing and closing punctuation earn no check.

    Any other sign can change what is asked, as "> 80%" and "< 80%" do.
    """
    plain = [
        "".join(text.casefold().split()).rstrip(".,;:!?\u2026\u3002\uff01\uff1f")
        for text in (goal, *lines)
    ]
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
        f"Goal check {short} is from Compass, an automated check, not from the person. It is "
        "routine: it comes when the agent pauses, and says nothing about how the work is going. "
        "The person turned these checks on for this session and approved the words quoted at the "
        f"end. Their own words in this conversation come first. {LATER_WORDS}\n\n"
        "Before you stop, go through each numbered line at the end. If one is not done and you "
        "can finish it within what the person already asked for and allowed, go on and finish it. "
        "This check gives no new permission: leave alone anything the person refused, held back "
        f"or was not asked about. {ASK_FIRST}\n\n"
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
    r"[\s>*_-]*(?:\[[xX]\][\s*_]*)?(\d{1,2})[.):]?[\s*_]*(?:[\u2705\u2611\u2714]\ufe0f?[\s*_]*)?"
    r"(done(?!\W{1,3}(?:but|except|partly|partially|mostly|almost|not|apart)\b)"
    r"|still open|changed)\b[\s*_]*(?=$|[-:.,;(\u2013\u2014])",
    re.IGNORECASE,
)


def _headings(text: Sequence[str], note_id: str) -> list[int]:
    heading = re.compile(
        rf"[\s#>*_]*goal check {re.escape(short_id(note_id))}[\s*_:]*", re.IGNORECASE
    )
    return [n for n, line in enumerate(text) if heading.fullmatch(line)]


def said(reply: str, note_id: str, count: int) -> list[str]:
    """What the agent said of each outcome: "done", "open", "changed" or "unsaid".

    Only the list the note asked for is read, under the heading that carries this note's own ID.
    Anything else, a number given twice included, is "unsaid": this never guesses at "done".
    """
    found: dict[int, str] = {}
    text = reply.splitlines()
    starts = _headings(text, note_id)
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


def _handed(record: Mapping[str, Any]) -> list[Any]:
    """What a Stop hook gave the agent, from the record Claude Code writes for it."""
    attachment = record.get("attachment")
    if record.get("type") != "attachment" or not isinstance(attachment, dict):
        return []
    content = attachment.get("content")
    handed = (
        attachment.get("type") == "hook_additional_context"
        and attachment.get("hookEvent") == "Stop"
    )
    return content if handed and isinstance(content, list) else []


def _main_thread(lines: Iterable[bytes], marker: bytes) -> Iterator[tuple[bytes, dict[str, Any]]]:
    """Each main-thread record from the first line that holds `marker`, with its own line."""
    for raw in itertools.dropwhile(lambda line: marker not in line, lines):
        try:
            record = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        if isinstance(record, dict) and not record.get("isSidechain"):
            yield raw, record


def answered(
    lines: Iterable[bytes], text: str, note_id: str, wrote: Callable[[bytes], bool]
) -> tuple[bool, str | None]:
    """Whether this transcript holds the note, and the agent's reply once it is settled.

    Received means Claude Code's own record of the whole note, never a mention of its ID. A reply
    is settled at a stop only when it carries this note's heading: an agent that starts a long job
    stops first with a sentence about it, and gives the list when the job is done. Without the
    heading it is settled when the person writes again (`wrote`), and is "" when nothing was said.
    """
    after = _main_thread(lines, short_id(note_id).encode())
    if not any(text in _handed(record) for _, record in after):
        return False, None
    reply, listed, later = "", False, False
    for raw, record in after:
        if listed and record.get("subtype") == "stop_hook_summary":
            return True, reply
        if record.get("type") == "user" and wrote(raw):
            return True, reply
        # What the agent says after a later check answers that one.
        later = later or any(str(given).startswith("Goal check ") for given in _handed(record))
        blocks = _blocks(record) if record.get("type") == "assistant" else []
        words = "\n".join(str(block["text"]) for block in blocks if block.get("type") == "text")
        heads = bool(_headings(words.splitlines(), note_id))
        if heads or (words and not listed and not later):
            reply, listed = words, heads
    return True, None


def finished_after(lines: Iterable[bytes], after: float) -> float | None:
    """When the main agent last finished a turn after `after`, hook or no hook, else None.

    Esc pressed at the agent's last words stops the Stop hooks too, so that is no finish.
    """
    last = before = None
    for raw, record in _main_thread(lines, b'"end_turn"'):
        message = record.get("message")
        if not isinstance(message, dict):
            continue
        if b'"end_turn"' in raw and message.get("stop_reason") == "end_turn":
            at = _epoch(record.get("timestamp"))
            before, last = last, at if at > after else last
        elif record.get("type") == "user":
            words = "".join(str(block.get("text", "")) for block in _blocks(record))
            last = before if words.startswith(_INTERRUPTED) else last
            before = last
    return last


def message(goal: str, lines: Sequence[str]) -> str:
    """The same request for the person to paste themselves, so it speaks as them."""
    asked = "\n".join(f"{n}. {text}" for n, text in enumerate(outcomes(goal, lines), 1))
    return (
        "Please go through these goal lines one by one. Finish what you can within what I have "
        "already allowed. If a step would delete, publish, send or spend something and I have not "
        "already said yes to that step, do not take it: tell me that line is still open and ask "
        "me. Then tell me for each line whether it is done, what shows it, and what is still open "
        f"and why.\n\n{asked}"
    )
