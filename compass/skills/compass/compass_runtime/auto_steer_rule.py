"""When Compass may speak into a session: the rule for "about to finish", and the note's words.

Standard library only, because the Stop hook imports it. The rule was replayed over six full
session logs (344 Stops) before anything was built on it: it chose 16, and one reader judged 13
of those a sensible moment. Every condition fails towards silence.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

# Fewer than this since the person last wrote is an answer or a small edit, where a check of the
# whole goal interrupts. Ten kept every long stretch in the replay; twenty lost five good moments.
MIN_CALLS: Final = 10
MAX_NOTES: Final = 3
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


def note(goal: str, lines: Sequence[str]) -> str:
    """The one thing Compass may say: fixed words around the person's own saved lines."""
    asked = [line.strip() for line in lines if line.strip()] or [goal.strip()]
    saved = [f"Goal: {goal.strip()}"] if goal.strip() and any(x.strip() for x in lines) else []
    saved += [f"{n}. {text}" for n, text in enumerate(asked, 1)]
    body = "\n".join(saved)
    head = (
        "This note is from Compass, an automated check, not from the person. The person turned "
        "these notes on for this session. Their own words in this conversation come first.\n\n"
        "Compass has not judged the work. Before finishing, please tell the person, for each "
        "numbered line below, whether it is done and what shows it, such as a command's result, "
        "a file or a link. If a line is not done, or you can't tell, say that plainly. This is a "
        "request for a report, not for more work.\n\n"
        "What the person saved for this session:\n"
    )
    room = NOTE_CAP_CHARS - len(head)
    return head + (body if len(body) <= room else body[: room - 1] + "\u2026")
