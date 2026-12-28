"""One transcript record's id, time, title and words, which every reader of a session shares."""

from __future__ import annotations

import hashlib
import json
import os
import re
from typing import TYPE_CHECKING, Any

from . import message_records, prompt_words, records
from .redaction import rows as redaction_rows

if TYPE_CHECKING:
    from collections.abc import Mapping

    from .config import RuntimeConfig


MAX_SEMANTIC_LINE = 112
# A reading's bound on one reader message: about nine titles, so a correction's later sentences
# arrive (owner ruling, 2026-10-01). How many go whole is the prompt's to decide, not this cap's:
# `reading_records.WORDS_SHARE_DIVISOR` gives them half the 16 KiB: seven full-length ASCII
# messages, or two CJK ones at three bytes a character, measured beside a failed check and a write.
READER_WORDS_CAP_CHARS = 1_000
# The fact field holding them, named so `for_page` can strip it at any depth without colliding.
READER_WORDS_FIELD = "reader_words"
AGENT_WORDS_FIELD = "agent_words"
AGENT_WORDS_TOTAL_FIELD = "agent_words_total"
# The title a message's fact id was hashed from, on an event whose published title is not it. Only a
# paste whose tag shares a line with typed words has one, and it still carries the tag.
ID_TITLE_FIELD = "id_title"
_AGENT_SAY = "agent_say"

_DIRECTIVE_PREFIX_RE = re.compile(
    r"^(?:please\s+|captain(?:\s+(?:says|asks|adds|clarifies|refines|clarification|refinement|correction))?\s*[:—-]\s*)+",
    re.IGNORECASE,
)


def _semantic_id(prefix: str, *parts: object) -> str:
    payload = "\x1f".join(str(part) for part in parts).encode("utf-8", "replace")
    return f"{prefix}:{hashlib.sha256(payload).hexdigest()[:16]}"


def _unstripped_title(
    config: RuntimeConfig, record: dict[str, Any], harness: str, title: str
) -> str:
    """The title the message had before its paste tags came off, when that is not `title`, else "".

    A fact id hashes the title (`_semantic_fact_from_event`), so a title the strip changed would
    move the id a stored reading cites. A message with no paste tag costs one failed substring
    test per text and never reaches the second parse. The tag is looked for in a string content
    (the shape recorded in docs/captures/claude/paste-wrapper-shape-2.1.305-macos.jsonl) and in
    the text blocks of a list content, which the strip reads the same way.
    """
    if not _carries_paste_tag(record):
        return ""
    held = message_records.parse_reader_record(record, paste_tags=True)
    if held is None:
        return ""
    before = _message_title(config, held["text"].strip(), harness)
    return before if before and before != title else ""


def _carries_paste_tag(record: dict[str, Any]) -> bool:
    """Whether a message's content, or one of its text blocks, names a paste tag."""
    content = records.message_dict(record).get("content")
    if content is None:
        content = records.as_dict(record.get("payload")).get("content")
    if isinstance(content, str):
        return "pasted_content" in content
    if not isinstance(content, list):
        return False
    return any(
        isinstance(block, dict)
        and isinstance(block.get("text"), str)
        and "pasted_content" in block["text"]
        for block in content
    )


def _reader_stamp(record: dict[str, Any]) -> Any:
    """When the reader typed a message the agent took in mid-turn, from the attachment itself.

    The queue records the message when it is absorbed, which can be minutes after it was sent
    (measured: 2 m 44 s on one session). The reader's direction dates from the typing, and the
    attachment carries that time under its own `timestamp`.
    """
    attachment = record.get("attachment")
    if isinstance(attachment, dict) and attachment.get("type") == "queued_command":
        return attachment.get("timestamp")
    return None


def _message_title(
    config: RuntimeConfig, text: str, harness: str, *, limit: int | None = None
) -> str:
    """A user message's one-line title, or "" when it names nothing."""
    if limit is None:
        limit = min(MAX_SEMANTIC_LINE, config.observer_goal_cap_chars)
    # A slash command is the reader's direction in the harness's markup, every
    # line of which opens with `<` and so reads as empty to `_semantic_line`
    # (DRC-4764). `records`' note on the command tags is the other half.
    command = prompt_words._base_direction(config, text) if harness == "claude" else None  # noqa: SLF001
    if command is None:
        return _semantic_line(text, limit)
    shown = redaction_rows._base_text(command, limit)  # noqa: SLF001
    return redaction_rows.HEADERS.cover(shown, prompt_words.unframed(text))


def _message_words(config: RuntimeConfig, text: str, harness: str) -> str:
    """A user message whole, as a reading reads it: one line, redacted, bounded.

    Never the page's: `for_page` drops it from a published context, and the history store's
    field allowlist does not name it. Why it exists, in its own amendment:
    docs/design-reading-a-session.md#amended-2026-10-01-a-reading-sees-the-readers-whole-message
    """
    command = prompt_words._base_direction(config, text) if harness == "claude" else None  # noqa: SLF001
    line = " ".join((command or text).split())
    shown = redaction_rows._base_text(line, READER_WORDS_CAP_CHARS)  # noqa: SLF001
    return redaction_rows.HEADERS.cover(shown, prompt_words.unframed(text))


def _semantic_line(text: str, limit: int) -> str:
    """A short directive/task label from real text, without its envelope prose."""
    candidates: list[str] = []
    for raw in text.splitlines():
        line = raw.strip().lstrip("#*- ").strip()
        if not line or line.startswith(("<", "```", "Message Type:", "Task name:", "Sender:")):
            continue
        line = _DIRECTIVE_PREFIX_RE.sub("", line)
        if not line:
            continue
        candidates.append(line)
    if not candidates:
        return ""
    chosen = candidates[0]
    sentence = re.split(r"(?<=[.!?])\s+", chosen, maxsplit=1)[0]
    sentence = re.sub(r"\s+", " ", sentence).strip()
    return redaction_rows.safe_text(sentence, limit)


def _record_timestamp(record: dict[str, Any]) -> float | None:
    message = record.get("message")
    message_ts = message.get("timestamp") if isinstance(message, dict) else None
    return records.parse_ts(record.get("timestamp") or message_ts or _reader_stamp(record) or "")


def _oldest_at(records_: list[dict[str, Any]]) -> float | None:
    """The first stamped record's time: where a bounded read begins."""
    return next((at for r in records_ if (at := _record_timestamp(r)) is not None), None)


def _mtime(path: str) -> float | None:
    try:
        return os.stat(path).st_mtime
    except OSError:
        return None


def _json_dict(raw: bytes) -> dict[str, Any] | None:
    try:
        record = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    return record if isinstance(record, dict) else None


def _message_key(event: Mapping[str, Any]) -> tuple[object, ...]:
    return (event.get("kind"), event.get("at"), event.get("title"), event.get("record_id"))
