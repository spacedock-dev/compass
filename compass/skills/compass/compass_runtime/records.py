"""Pure operations over untrusted harness records."""

from __future__ import annotations

import hashlib
import json
import math
import re
import secrets
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final

from . import harness_prompts
from .redaction.patterns import _LEGACY_MAX_KEEP, _TOKEN_CHARS
from .redaction.rows import _cut_marker, safe_text

if TYPE_CHECKING:
    from collections.abc import Mapping

# Private goal-source metadata; never part of the Analyze words or their cache.
GOAL_SOURCE_CUT_FIELD: Final = "goal_source_cut"
# The closed goal-source tokens an adopted goal carries; `reading_records` republishes them and the
# page mirrors them (`vocabulary.json`). `typed`, the fallback, is not one of them.
PROMPT_CHOSEN: Final = "chosen-prompt"
SESSION_GOAL: Final = "session-goal"
# The harnesses whose rows publish `session_goal`: Claude Code, Codex and Antigravity record a
# `/goal` the reader set; no other harness writes one Compass reads. The page holds the same three.
SESSION_GOAL_HARNESSES: Final = ("claude", "codex", "antigravity")
# A first prompt another local Claude Code session sent (`first_prompt_sender`, #1354). It drafts
# and saves under its own token so no reader mistakes the words for the reader's own.
PROMPT_SENT: Final = "sent-prompt"
PROMPT_SOURCES: Final = ("latest-prompt", "first-prompt", PROMPT_CHOSEN, SESSION_GOAL, PROMPT_SENT)


def first_prompt_source(row: Mapping[str, Any]) -> str:
    """The goal source a row's first prompt drafts under: `sent-prompt` when another local session
    sent it (`first_prompt_sender`), else `first-prompt`. The page's `firstPromptSource`."""
    sender = row.get("first_prompt_sender")
    return PROMPT_SENT if isinstance(sender, str) and sender.strip() else "first-prompt"


def sent_by(row: Mapping[str, Any]) -> str:
    """Who sent a `sent-prompt` goal, as the goal's label names them: "session <name>", or
    "another session" once the row no longer says. The page's `sentBy`."""
    sender = row.get("first_prompt_sender")
    name = " ".join(sender.split()) if isinstance(sender, str) else ""
    return f"session {name}" if name else "another session"


# Present, and True, beside a stored reading's other-command counts when the scan that counted them
# began after the start of the session, so both are lower bounds. Spelt here because
# `press_checks` sets it and may not import `reading_records`.
COMMANDS_FLOOR_KEY: Final = "commands_floor"
CUTOFF_CAP_CHARS: Final = 1_800


def fence_nonce() -> str:
    """A number drawn for one prompt, so its fences close only on the tag that carries it."""
    return secrets.token_hex(6)


def fenced(tag: str, text: str, *, nonce: str, **attributes: object) -> str:
    """`text` between `<tag ... id="nonce">` and `</tag id="nonce">`, each on its own line.

    Untrusted words that imitate a closing tag do not carry the nonce, so they cannot end the data
    early and put text where the prompt's instructions are. Attributes are written in the order
    given and are literals the caller writes, never untrusted text.
    """
    attrs = "".join(f' {key}="{value}"' for key, value in attributes.items())
    return f'<{tag}{attrs} id="{nonce}">\n{text}\n</{tag} id="{nonce}">\n'


# Ends text `cut_text` shortened, inside the cap, so a reader sees text is missing.
CUT_MARK: Final = "…"


def cut_text(value: str, cap: int, whole: int) -> tuple[str, bool]:
    """`value` made safe whole, stripped, and past `cap` cut to end in `CUT_MARK`;
    and whether it was cut.

    Made safe at `whole` before the cut, so a credential is redacted on all of
    its characters rather than on whatever half the cap leaves. Unlike
    `redact_clip`, the result never passes `cap`, mark included: a cut that would
    land inside a redaction marker, or inside the kept prefix in front of one,
    moves back to before that prefix rather than finishing the marker past the
    cap. The ask lane promises its caps exactly, and both of its ends run this
    function on the same text so the card and the answer cannot differ.
    """
    text = safe_text(value, whole).strip()
    if len(text) <= cap:
        return text, False
    limit = cap - len(CUT_MARK)
    head = text[:limit]
    # The window `redact_clip` searches, for the same reason.
    start, keep = _cut_marker(text, limit)
    if keep:
        head = text[: min(limit, start - keep)]
    elif start != -1:
        # Back over the kept prefix (`sk-ant-`, `AKIA`) and no further. No shape
        # keeps more than `_SECRET_MAX_KEEP` characters in front of its marker,
        # so a word glued to the key loses at most the difference. Stepping back
        # over every token character instead cut `'y' * 1995 + '_' + key` to
        # `…`, and made two options that differed early read the same.
        floor = max(start - _LEGACY_MAX_KEEP, 0)
        end = min(start, limit)
        # The gcloud prefix keeps a dot, which the token-character walk stops at.
        if text[max(start - 5, 0) : start] == "ya29.":
            end = min(end, start - 5)
        while end > floor and text[end - 1] in _TOKEN_CHARS:
            end -= 1
        head = text[:end]
    return head.rstrip() + CUT_MARK, True


def decode_line(raw: str | bytes) -> Any:
    """The value on one log line, or `JSONDecodeError` for a line that cannot be read.

    `json.loads` raises `RecursionError` on JSON nested too deeply, `UnicodeDecodeError` on bytes
    that are not text and a bare `ValueError` on a number too long to convert. A reader that
    handles only `JSONDecodeError` let each of them through, and one such line took every Claude
    Code session off the board. Raised here as the error a malformed line already raises, so each
    reader does with it what it does with any other bad line.
    """
    try:
        return json.loads(raw)
    except (RecursionError, ValueError):
        raise json.JSONDecodeError("not a readable line", "", 0) from None


def iso_epoch(value: Any) -> float | None:
    """One ISO-8601 string as epoch seconds, or nothing. **The repo-wide rule.**

    Every ISO timestamp Compass reads comes from outside it — a transcript, a
    SQLite column, a vendor's usage endpoint, a hook payload — and the one thing
    they do not agree on is whether the offset is there at all. So the rule is
    stated once, here, and the parsers that need it call this rather than
    `fromisoformat().timestamp()`:

    **An offset-less stamp is UTC.**

    That is a decision about which wrong answer is survivable, and it was made
    against measurement rather than taste (2026-08-06). Every source checked on a
    live machine sends an explicit offset, and every one of them sends `+00:00`:
    Claude and Pi transcript records, Copilot's `assistant_usage_events.created_at`,
    and all four `resets_at` fields on Anthropic's usage endpoint. So a naive stamp
    from any of them would be one of those same UTC values with the suffix dropped,
    and reading it as UTC recovers the right instant.

    `.timestamp()` on a naive datetime does the opposite: it reads the value as
    *server-local*. In UTC+8 that is an eight-hour error in the direction that
    matters most, making a stamp look older than it is — old enough to fall out of
    an activity window and hide a live session, which is the failure this codebase
    treats as the worst kind.

    Display is unaffected and stays local: `sessions.format_reset` and
    `lifecycle` both `.astimezone()` an epoch value for rendering. This function is
    about reading an instant, not about showing one.

    `Z` is normalized because `fromisoformat` rejected it before Python 3.11 and
    the floor is 3.12; keeping the substitution costs nothing and documents the
    spelling vendors actually send.
    """
    if not isinstance(value, str):
        return None
    text = value.replace("Z", "+00:00") if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.timestamp()


def parse_ts(ts: Any) -> float | None:
    """One ISO-8601 record stamp as epoch seconds, or nothing.

    An offset-less stamp is read as **UTC**, which is the repo-wide rule for every
    ISO string arriving from outside (see `iso_epoch`). Without the explicit
    `tzinfo`, `.timestamp()` reads a naive value as *server-local*, so the same
    transcript produced a reading that moved with the reader's timezone — eight
    hours out in UTC+8, which is enough to place a live turn outside the activity
    window and hide the session.
    """
    return iso_epoch(ts)


def parse_utc_sql(value: Any) -> float:
    """One SQL datetime as epoch seconds, or 0.

    SQLite has no timestamp type, so these arrive as text and usually without an
    offset. Same rule as everywhere else: no offset means UTC. The space-for-T
    substitution is what makes `fromisoformat` accept SQLite's own default
    spelling; 0 rather than None because the callers window on this and treat 0 as
    "not in the window".
    """
    return iso_epoch(str(value).replace(" ", "T")) or 0


def norm_epoch(value: Any) -> float:
    """One record's timestamp in seconds, or 0 for "not observed".

    Bools and non-finite floats are refused alongside the obvious rubbish, and
    both were reachable. `isinstance(True, int)` is true and `True <= 0` is
    false, so a JSON `true` in a store file became the epoch 1. A NaN passes
    every comparison it is given, so it walked through both guards a reading
    uses to decide whether a session had settled and published a final verdict
    on a session that had not ended.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    if not math.isfinite(value) or value <= 0:
        return 0
    return value / 1000 if value > 1e12 else value


EXTRACT_TEXT_CAP_CHARS: Final = 2000


def extract_text(value: Any, depth: int = 0, *, cap: int = EXTRACT_TEXT_CAP_CHARS) -> str:
    """One record's text, bounded.

    The bound is on both branches, which it was not: a list of blocks was capped
    and a bare string was returned whole. A prompt is a bare string on most
    harnesses and there is no bound on how long one is, so `safe_text` scanned
    the entire pasted file to publish 140 characters of it, and the Codex
    instruction walk ran `states_work` and `injected_prompt` over the same. The
    default is 2,000 because that is what the list branch already used, and it is
    fourteen times the widest field anything downstream publishes.

    `cap` exists because a caller that reads the text for a SIGNAL rather than
    for publication needs a different bound, and the default silently took one
    away: the observer scans the newest assistant message for a block indicator
    anywhere in it, so a 2,000-character bound made an indicator past that offset
    unreachable and the block field came back empty. A caller passing its own cap
    has to be able to vouch for it, which is why this is keyword-only.
    """
    if depth > 4 or value is None:
        return ""
    if isinstance(value, str):
        return value[:cap]
    if isinstance(value, list):
        parts = (extract_text(item, depth + 1, cap=cap) for item in value)
        return " ".join(part for part in parts if part)[:cap]
    if isinstance(value, dict):
        for key in ("text", "content", "message", "prompt", "value"):
            if key in value:
                text = extract_text(value[key], depth + 1, cap=cap)
                if text:
                    return text
    return ""


def as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def message_dict(record: Any) -> dict[str, Any]:
    return as_dict(as_dict(record).get("message"))


def alnum(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def size_in_kb(byte_count: int) -> str:
    """Round a byte count to whole KB on the board's 1,024-byte scale."""
    if 0 < byte_count < 1024:
        return "<1 KB"
    return f"{(byte_count + 512) // 1024:,} KB"


def record_fingerprint(record: Any) -> bytes:
    raw = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8", "replace"
    )
    return hashlib.blake2b(raw, digest_size=16).digest()


def gemini_records(record: Any) -> tuple[Any, ...]:
    snapshot = record.get("$set")
    messages = snapshot.get("messages") if isinstance(snapshot, dict) else None
    if isinstance(messages, list):
        return tuple(message for message in messages if isinstance(message, dict))
    return (record,)


def incremental_gemini_records(
    record: Any,
    state: dict[str, Any],
) -> tuple[Any, ...]:
    snapshot = record.get("$set")
    messages = snapshot.get("messages") if isinstance(snapshot, dict) else None
    if not isinstance(messages, list):
        return (record,)
    messages = tuple(message for message in messages if isinstance(message, dict))
    previous_count = state["gemini_snapshot_count"]
    start = 0
    if (
        previous_count
        and len(messages) >= previous_count
        and record_fingerprint(messages[previous_count - 1]) == state["gemini_snapshot_tail"]
    ):
        start = previous_count
    state["gemini_snapshot_count"] = len(messages)
    state["gemini_snapshot_tail"] = record_fingerprint(messages[-1]) if messages else None
    return messages[start:]


def model_signal(record: dict[str, Any], harness: str, limit: int) -> str | None:
    """The model one transcript record declares, bounded, or nothing.

    Codex re-declares the model at the head of every turn, in a `turn_context`
    record written one to six lines after each `task_started`. The last such
    record a rollout carries is therefore the model the session is running on
    now, which is the only question this answers: it reports a value, not a
    history, so a caller keeps the newest hit and does not compare it to the
    ones before it.

    Gated on the harness for the reason `_turn_signal` is gated: `scan_turns`
    runs this over five harnesses' transcripts, and an ungated read would let
    any of them publish a model out of a record that merely shares a type name.

    Nothing is inferred. A harness with no such record, a payload with no
    `model`, a non-string value, and a string that bounds away to nothing all
    yield None, which every consumer reads as "not measured" rather than as a
    statement about which model ran.
    """
    if harness != "codex" or record.get("type") != "turn_context":
        return None
    value = as_dict(record.get("payload")).get("model")
    if not isinstance(value, str):
        return None
    # Untrusted vendor text on its way to the DOM: bounded here, escaped again
    # at the render site.
    return safe_text(value, limit).strip() or None


def usage_signal(record: dict[str, Any], harness: str) -> int | None:
    """The measured output tokens one transcript record reports, or nothing.

    Claude assistant records are the only scanner input with a reviewed usage
    shape. The harness gate is part of the contract: ``scan_turns`` feeds records
    from five harnesses through this function, and a coincidentally Claude-shaped
    record from another one must not turn an unmeasured session into a zero-token
    session.

    Zero is a real reading when the record explicitly reports it. Missing,
    negative, boolean, and non-integer values are unmeasured and return None.
    """
    if harness != "claude" or record.get("type") != "assistant":
        return None
    value = as_dict(message_dict(record).get("usage")).get("output_tokens")
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def tool_outcome(
    record: dict[str, Any], harness: str, limit: int
) -> tuple[dict[str, str], list[tuple[str, bool]]]:
    """The tool calls a record issues and the outcomes a record reports, as
    ``({tool_use_id: tool name}, [(tool_use_id, failed)])``.

    Claude only. Every other harness gets two empty containers, which read as
    "not measured" rather than as "nothing failed": Codex's tool-output records
    carry no error field at all (measured over 15 local rollouts), Copilot's
    analyzer sees no tool-end record, and Droid's block shape looks the same as
    Claude's but no failing Droid call has ever been captured — unmeasured
    semantics do not ship here. Gated on the harness for the same reason
    `_turn_signal` and `model_signal` are: `scan_turns` runs this over five
    harnesses' transcripts, and it is also the cheap way to keep the cost of
    walking content blocks off the four that would learn nothing from it.

    The name and the outcome arrive on different records — the name on the
    `tool_use` block, `is_error` on the `tool_result` block that points back at
    its id — so the id is the only join between them and both halves are
    returned rather than one flattened answer.

    A tool NAME, never its input. The input is the user's command text, and
    nothing here needs it: the consumer counts a run and names the tool it ran
    (see docs/design-runtime-architecture.md for who owns that count).
    """
    if harness != "claude" or record.get("type") not in ("assistant", "user"):
        return ({}, [])
    content = message_dict(record).get("content")
    if not isinstance(content, list):
        return ({}, [])
    calls: dict[str, str] = {}
    results: list[tuple[str, bool]] = []
    for block in content:
        if not isinstance(block, dict):
            continue
        block_type = block.get("type")
        if block_type == "tool_use":
            block_id, name = block.get("id"), block.get("name")
            if isinstance(block_id, str) and block_id and isinstance(name, str):
                # Untrusted vendor text on its way to the DOM: bounded here,
                # escaped again at the render site.
                bounded = safe_text(name, limit).strip()
                if bounded:
                    calls[block_id] = bounded
        elif block_type == "tool_result":
            block_id = block.get("tool_use_id")
            if isinstance(block_id, str) and block_id:
                results.append((block_id, bool(block.get("is_error"))))
    return (calls, results)


def _turn_signal(record: dict[str, Any], harness: str) -> tuple[str, Any] | None:
    record_type = record.get("type")
    if harness == "codex":
        if record_type != "event_msg":
            return None
        payload = as_dict(record.get("payload"))
        payload_type = payload.get("type")
        if payload_type == "task_started":
            return ("start", payload.get("started_at"))
        if payload_type in ("task_complete", "turn_aborted"):
            return ("end", None)
        return None
    if harness == "copilot":
        if record_type == "user.message":
            return ("prompt", None)
        if record_type in ("session.task_complete", "session.shutdown", "abort"):
            return ("end", None)
        return None
    if harness == "gemini":
        if record_type != "user":
            return None
        content = record.get("content")
        if isinstance(content, list) and any(
            isinstance(item, dict) and "functionResponse" in item for item in content
        ):
            return None
        return ("prompt", None)
    if harness == "droid":
        if record_type != "message":
            return None
        message = message_dict(record)
        if message.get("role") != "user":
            return None
        content = message.get("content")
        if isinstance(content, list) and any(
            isinstance(item, dict) and item.get("type") == "tool_result" for item in content
        ):
            return None
        return ("prompt", None)
    if record_type != "user" or record.get("isMeta"):
        return None
    content = message_dict(record).get("content")
    if isinstance(content, list) and any(
        isinstance(item, dict) and item.get("type") == "tool_result" for item in content
    ):
        return None
    # Both names are also in `_CLAUDE_USER_TAGS`, and the duplication is
    # deliberate: this is a RECORD rule and that is a TEXT rule. Here the whole
    # record is discarded before any turn is counted; there the leading tag
    # merely disqualifies the text from standing in for a person's intent. The
    # tag set covers seven further names this must NOT refuse, so it cannot be
    # read from there — but a name added here belongs in both.
    if isinstance(content, str) and content.lstrip().startswith(
        ("<local-command-stdout>", "<local-command-caveat>")
    ):
        return None
    return ("prompt", None)


def compass_command_record(record: Any) -> bool:
    """A main-thread Claude Code prompt record that is the reader typing Compass's command.

    Only the captured shape: a prompt record (`_turn_signal`, which refuses `isMeta` records and
    tool results) whose content is one string and which carries no `toolUseResult`
    (docs/captures/claude/skill-action-shapes-2.1.318-macos.jsonl, `"content": "str"`). A tool's
    output that opens with the same tags is something the agent read, not the reader typing.
    """
    if not isinstance(record, dict) or record.get("isSidechain") or "toolUseResult" in record:
        return False
    if _turn_signal(record, "claude") != ("prompt", None):
        return False
    content = message_dict(record).get("content")
    return isinstance(content, str) and harness_prompts.compass_command(content)


def claude_prompt_record(record: Any) -> bool:
    """A main-thread Claude Code record that starts a turn: typed or harness-injected."""
    return (
        isinstance(record, dict)
        and not record.get("isSidechain")
        and _turn_signal(record, "claude") == ("prompt", None)
    )


def person_prompt_record(record: Any) -> bool:
    """A main-thread Claude Code prompt the reader typed to the session: the record after which
    `claude_data.analyze_transcript` reads `last-prompt` again: those records repeat the command
    until the reader types. Harness-injected prompts and the command are not one."""
    if not isinstance(record, dict) or record.get("isSidechain"):
        return False
    signal = _turn_signal(record, "claude")
    if not signal or signal[0] != "prompt":
        return False
    body = extract_text(message_dict(record).get("content")).strip()
    return (
        bool(body)
        and not harness_prompts.injected_prompt(body, "claude")
        and not harness_prompts.compass_command(body)
    )
