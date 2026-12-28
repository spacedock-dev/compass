"""The reader's and the agent's messages as project events, and the ones a press reads."""

from __future__ import annotations

import contextlib
import contextvars
import json
import os
import re
import time
from collections import deque
from typing import TYPE_CHECKING, Any, NamedTuple

from . import (
    claude_data,
    command_reads,
    message_records,
    prompt_words,
    record_text,
    records,
    transcript_lookup,
    transcripts,
)
from . import io as runtime_io
from .redaction import prose
from .redaction import rows as redaction_rows

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping

    from .config import RuntimeConfig


MAX_PROJECT_EVENTS = 100
# The agent's own messages, read whole by a reading as evidence of what it said, claimed and
# reported (owner ruling, 2026-10-03). The reader's bound, in a field of its own so the ledger
# keeps the two apart and `for_page` strips both:
# docs/design-reading-a-session.md#amended-2026-10-03-owner-the-agents-own-words-are-evidence
AGENT_WORDS_CAP_CHARS = 1_000
# Every server-side-only words field, which no page route may publish.
_SERVER_ONLY_FIELDS = frozenset(
    {
        record_text.READER_WORDS_FIELD,
        record_text.ID_TITLE_FIELD,
        record_text.AGENT_WORDS_FIELD,
        record_text.AGENT_WORDS_TOTAL_FIELD,
        records.GOAL_SOURCE_CUT_FIELD,
        "request_source_digest",
        "request_source_stamp",
        "request_words_digest",
    }
)
# The harnesses whose top-level assistant text this module reads as the agent's messages.
# Claude Code only for now; Codex's final answers are a follow-up.
AGENT_MESSAGE_HARNESSES = ("claude",)
_ASSISTANT_TYPE_RE = re.compile(rb'"type"\s*:\s*"assistant"')
_DIRECTIVE_TAGS = (
    ("corrected", ("correction", "correct this", "fix the")),
    ("reframed", ("reframe", "refinement", "clarification", "change direction")),
    ("answered", ("answer to", "answered")),
    ("generated", ("new acceptance", "add a new", "create a new")),
)


def _transcript_signature(transcript_path: str) -> dict[str, int] | None:
    try:
        info = os.stat(transcript_path)
    except OSError:
        return None
    return {"size": info.st_size, "mtime_ns": info.st_mtime_ns}


_MESSAGE_CHECKPOINT: contextvars.ContextVar[Callable[[], None] | None] = contextvars.ContextVar(
    "compass_message_checkpoint", default=None
)


@contextlib.contextmanager
def message_checkpoints(checkpoint: Callable[[], None]) -> Iterator[None]:
    """Give a background focused read a chance to pause between messages."""
    token = _MESSAGE_CHECKPOINT.set(checkpoint)
    try:
        yield
    finally:
        _MESSAGE_CHECKPOINT.reset(token)


def _before_message() -> None:
    checkpoint = _MESSAGE_CHECKPOINT.get()
    if checkpoint is not None:
        checkpoint()


def _set_instruction_identity(
    event: dict[str, Any], record: Mapping[str, Any], harness: str
) -> None:
    record_id = record.get("id")
    if isinstance(record_id, str) and record_id:
        event["record_id"] = record_id
        event["turn_id"] = record_id
        event["branch_id"] = record_id
    elif harness == "claude":
        uuid = record.get("uuid")
        if isinstance(uuid, str) and uuid:
            event["record_id"] = uuid
    parent_id = record.get("parentId")
    if isinstance(parent_id, str) and parent_id:
        event["parent_id"] = parent_id


def _instruction_event(
    config: RuntimeConfig,
    record: Any,
    harness: str,
    sid: str,
) -> dict[str, Any] | None:
    """One timestamped user-role message, excluding known tool/meta records."""
    _before_message()
    if not isinstance(record, dict):
        return None
    if harness in transcript_lookup.DIRECTION_HARNESSES:
        return _direction_event(config, record, harness, sid)
    message = (
        message_records.parse_reader_record(record, cap=len(json.dumps(record)))
        if message_records.reader_record_candidate(record)
        else None
    )
    if message is None or message.get("role") != "user":
        return None
    at = records.parse_ts(record_text._reader_stamp(record) or record.get("timestamp") or "")  # noqa: SLF001
    # Parse against the original record before applying the extraction bound. A sentinel
    # character is insufficient: the parser strips trailing whitespace, including that sentinel.
    text_clipped = len(message["text"]) > records.EXTRACT_TEXT_CAP_CHARS
    text = message["text"][: records.EXTRACT_TEXT_CAP_CHARS].strip()
    if at is None or not text:
        return None
    title = record_text._message_title(config, text, harness)  # noqa: SLF001
    if not title:
        return None
    hashed = record_text._unstripped_title(config, record, harness, title)  # noqa: SLF001
    event: dict[str, Any] = {
        "at": at,
        "kind": "steer",
        "phase": "user-role instruction",
        "title": title,
        "title_truncated": text_clipped
        or len(record_text._message_title(config, text, harness, limit=len(title) + 1))  # noqa: SLF001
        > len(title),
        **({record_text.ID_TITLE_FIELD: hashed} if hashed else {}),
        record_text.READER_WORDS_FIELD: record_text._message_words(config, text, harness),  # noqa: SLF001
        "source": message.get("source") or "timestamped non-meta user-role record",
        "harness": harness,
        "sid": sid,
        # An answer is the reader's choice among the agent's options and names no work alone.
        "intent_promotable": message.get("source") != message_records.ANSWER_SOURCE
        and _intent_promotable(text, title),
    }
    _set_instruction_identity(event, record, harness)
    lower = text.casefold()
    for tag, markers in _DIRECTIVE_TAGS:
        if any(marker in lower for marker in markers):
            event["steering_tag"] = tag
            event["tag_source"] = "explicit user-role wording"
            break
    return event


def whole_message_words(
    config: RuntimeConfig, record: dict[str, Any], harness: str, cap: int
) -> str:
    """Source words use the same parser and slash-command normalization, without a prompt cap."""
    shown, text = unfinished_words(config, record, harness, cap)
    return redaction_rows.HEADERS.cover(shown, prompt_words.unframed(text))


def unfinished_words(
    config: RuntimeConfig, record: dict[str, Any], harness: str, cap: int
) -> tuple[str, str]:
    """`whole_message_words` before its header masks, and the text it read.

    For a caller that masks the words again and then covers its own answer
    ([why](docs/design-redaction.md#header-masks-go-on-last))."""
    message = message_records.parse_reader_record(record, cap=cap)
    text = str(message["text"]) if message else ""
    # Rendering a slash command folds line breaks. Preserve them until the raw-prose
    # masker has removed split credentials; both summary and requested reading use this text.
    masked = _masked_window_words(config, text, harness)
    return redaction_rows._base_text(" ".join(masked.split()), cap), text  # noqa: SLF001


def _agent_message_event(
    config: RuntimeConfig,
    record: Any,
    harness: str,
    sid: str,
    *,
    text_cap: int = records.EXTRACT_TEXT_CAP_CHARS,
) -> dict[str, Any] | None:
    """One timestamped top-level assistant text message, as what the agent said.

    `message_records.parse_message_record` already refuses sidechain and meta records and yields
    no text for a thinking or a tool_use block. A record Claude Code wrote itself rather
    than the model (`claude_data.SYNTHETIC_MODEL`: a cancellation notice, an error banner)
    is not the agent speaking, so it stays out, by value as `model_reported` tests it.
    """
    _before_message()
    if (
        harness not in AGENT_MESSAGE_HARNESSES
        or not isinstance(record, dict)
        or record.get("type") != "assistant"
        or records.message_dict(record).get("model") == claude_data.SYNTHETIC_MODEL
    ):
        return None
    message = message_records.parse_message_record(record)
    if message is None or message.get("role") != "assistant":
        return None
    at = records.parse_ts(record.get("timestamp") or "")
    text = message["text"].strip()
    if at is None or not text:
        return None
    title = record_text._semantic_line(  # noqa: SLF001
        text, min(record_text.MAX_SEMANTIC_LINE, config.observer_goal_cap_chars)
    )
    if not title:
        return None
    full = message_records.parse_message_record(record, cap=text_cap)
    said = full["text"] if full else text
    masked = " ".join(prose._base_prose(said).split())  # noqa: SLF001
    words = redaction_rows.HEADERS.cover(
        redaction_rows._base_text(masked, text_cap),  # noqa: SLF001
        said,
    )
    event: dict[str, Any] = {
        "at": at,
        "kind": record_text._AGENT_SAY,  # noqa: SLF001
        "phase": "assistant message",
        "title": title,
        record_text.AGENT_WORDS_FIELD: words[:AGENT_WORDS_CAP_CHARS],
        "source": "timestamped top-level assistant text record",
        "harness": harness,
        "sid": sid,
    }
    if full is not None and len(full["text"]) < text_cap:
        event[record_text.AGENT_WORDS_TOTAL_FIELD] = len(words)
    # Claude spells a record's identity `uuid`. A new fact type has no stored citation to
    # keep, so it joins the id here: two text blocks in one second opening with the same
    # sentence stay two entries.
    record_id = record.get("uuid")
    if isinstance(record_id, str) and record_id:
        event["record_id"] = record_id
    return event


def _agent_message_lines(
    config: RuntimeConfig, lines: Iterable[str], harness: str, sid: str
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    seen: set[tuple[float, str, str]] = set()
    for raw in lines:
        if not raw or not raw.lstrip().startswith("{"):
            continue
        try:
            record = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        event = _agent_message_event(config, record, harness, sid, text_cap=len(raw))
        if event is None:
            continue
        key = (event["at"], event["title"], str(event.get("record_id") or ""))
        if key in seen:
            continue
        seen.add(key)
        events.append(event)
    return events


def agent_message_events(
    config: RuntimeConfig, transcript_path: str, harness: str, sid: str
) -> list[dict[str, Any]]:
    """The agent's top-level text messages from the bounded transcript tail.

    Live only: `collect` appends them, and `_semantic_history_source_events` never calls
    this, so the history store never sees one (its `_FACT_EVENT_TYPES` naming no
    `agent_message` is the second wall).
    """
    if harness not in AGENT_MESSAGE_HARNESSES:
        return []
    return _agent_message_lines(config, runtime_io.read_tail(config, transcript_path), harness, sid)


# A press stops reading back once this many timestamped records in a row are older than the
# window. One older record is not enough: a resumed transcript can rewrite earlier records after
# newer ones (see the note in `observer`), and stopping there would drop what sits before them.
PRESS_OLDER_RUN = 16
# A press does not read a message whose text is longer than this. Redaction is not linear in the
# worst case (a megabyte of token-like text took seconds), the clock is only asked between records,
# and a message worth reading is a few kilobytes. It counts as an unread region, as a skipped
# oversized line does. The text is measured, not the record: a pasted screenshot makes a user record
# several megabytes of image data around a short question, and parsing that costs milliseconds.
PRESS_TEXT_MAX_CHARS = 256 * 1024
# How many turns' closing agent messages a press keeps beyond the newest messages and the project
# cap. A long session's first turns are what an early Goal rests on, and what the agent said it had
# done is the last message of a turn, not its first. Twelve is about what the prompt's anchor share
# (an eighth of the budget) carries at 130 to 190 bytes a row.
PRESS_ANCHORS = 12


class MessageReach(NamedTuple):
    """How far a press read back, measured from the records it visited and nothing else.

    `reached` is whether the window's start was read: a record older than it, or the file's start,
    with no unread region inside the window. `earliest` is where the contiguous read began: the
    oldest timestamp seen when it reached, else the oldest in-window time before the first thing it
    could not read (None when it read none). `stopped_by` says why the read ended. `lost` is the
    newest message the read saw and did not keep, which is where a whole record would begin after.
    """

    reached: bool
    earliest: float | None
    stopped_by: str
    lost: float | None = None


class PressMessages(NamedTuple):
    events: list[dict[str, Any]]
    reach: MessageReach
    # The message keys of the turn-closing agent messages the read kept past its newest messages, so
    # the project cap can reserve them without a marker on the event, which a page would carry.
    anchors: frozenset[tuple[object, ...]] = frozenset()


class PressWindow(NamedTuple):
    """A press's request to read messages back: the window's start and the file it stamped.

    `cap` is how many of the session's messages and checks the press keeps: the reader's
    `settings.analyze_record_events`. The project page keeps `MAX_PROJECT_EVENTS`.
    """

    start: float
    stamp: tuple[int, int, int, int] | None
    cap: int = MAX_PROJECT_EVENTS
    # How many of the focused session's checks and writes the press lists: the reader's
    # `settings.analyze_listed_checks`. None keeps the page's `TOOL_REPORT_MAX_ENTRIES`.
    listed: int | None = None
    # How many bytes of the session and its subagents' transcripts the press scans for checks: the
    # reader's `settings.analyze_scan_megabytes`. None keeps `turn_scan_max_bytes`.
    scan_bytes: int | None = None


def _message_text_chars(record: Mapping[str, Any]) -> int:
    """The characters of text a transcript record carries, which is what a reading would redact."""
    answered = message_records.answer_text_chars(record)
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if content is None:
        # A mid-turn message holds its words in the attachment, beside any pasted image's bytes.
        attachment = record.get("attachment")
        content = attachment.get("prompt") if isinstance(attachment, dict) else None
    if isinstance(content, str):
        return answered + len(content)
    if not isinstance(content, list):
        return answered
    return answered + sum(
        len(block["text"])
        for block in content
        if isinstance(block, dict) and isinstance(block.get("text"), str)
    )


def _ordinary_message_over_limit(record: dict[str, Any]) -> bool:
    """Raw ordinary-message admission, before any canonical text redaction.

    A resource candidate is a parent-file shape the canonical reader may redact.
    Source identity refusal still belongs to the later exact word join; skipping
    a foreign ID here would leave its canonical redaction unbounded.
    """
    reader = message_records.reader_record_candidate(record)
    agent = (
        record.get("type") == "assistant"
        and records.message_dict(record).get("model") != claude_data.SYNTHETIC_MODEL
        and message_records.message_record_role(record) == "assistant"
    )
    return (reader or agent) and _message_text_chars(record) > PRESS_TEXT_MAX_CHARS


class _MessageRead:
    """The visitor for one press read. Its fields are the read's whole state.

    `begun` is where the contiguous read of the window began: the oldest in-window time seen before
    any region the read could not take. A record older than the window never lowers it, so one
    replayed record cannot make a partial read look complete, and an unread region freezes it.
    """

    def __init__(
        self,
        config: RuntimeConfig,
        harness: str,
        sid: str,
        window_start: float,
        cap: int = MAX_PROJECT_EVENTS,
    ) -> None:
        self.config, self.harness, self.sid = config, harness, sid
        self.window_start = window_start
        self.cap = cap
        self.found: list[dict[str, Any]] = []
        # Turn-closing agent messages found after `found` was full, each with the reader's message
        # that followed it, newest first and bounded: the oldest `PRESS_ANCHORS` stay, which are
        # the earliest turns' evidence. The reader's message rides with it because the prompt
        # finds a turn's close by the reader's message after it, and the history store may not
        # hold that one.
        self.anchors: deque[tuple[dict[str, Any], dict[str, Any] | None]] = deque(
            maxlen=PRESS_ANCHORS
        )
        self.anchored: set[tuple[object, ...]] = set()
        self.keys: set[tuple[object, ...]] = set()
        # The latest reader's message seen after `found` was full, not yet kept with an anchor.
        self.pending: dict[str, Any] | None = None
        # Going back, a reader's message ends one turn's messages and the next agent message found
        # closes the turn before it; the scan's first agent message closes the newest turn.
        self.closing = True
        self.lost: float | None = None
        self.older = 0
        self.seen_older = False
        self.earliest: float | None = None
        self.begun: float | None = None
        self.gap = False
        self._before: float | None = None

    @property
    def at_window(self) -> bool:
        return self.older >= PRESS_OLDER_RUN

    @property
    def full(self) -> bool:
        # One past the cap, as before: a window of exactly the cap's size is whole.
        return len(self.found) > self.cap

    def stop(self, skipped: bool = False) -> bool:
        if skipped:
            self.unread(self._before)
        return self.at_window

    def unread(self, begun: float | None) -> None:
        """A region the read could not take. Only one inside the window matters: once a record older
        than the window has been seen, what lies further back is outside it."""
        if not (self.gap or self.seen_older):
            self.gap, self.begun = True, begun

    def visit(self, raw: bytes) -> None:
        self._before = self.begun
        if not (_ASSISTANT_TYPE_RE.search(raw) or _could_be_instruction(raw, self.harness)):
            return
        text = raw.decode("utf-8", "replace")
        try:
            record = json.loads(text)
        except (ValueError, RecursionError):
            return
        at = record_text._record_timestamp(record) if isinstance(record, dict) else None  # noqa: SLF001
        if at is None:
            return
        if _message_text_chars(record) > PRESS_TEXT_MAX_CHARS:
            self._seen(at)
            if at >= self.window_start:
                self.lost = max(at, self.lost or at)
            self.unread(self.begun)
            return
        self._seen(at)
        if at < self.window_start:
            self.older += 1
            self.seen_older = True
            return
        self.older = 0
        if not self.gap and (self.begun is None or at < self.begun):
            self.begun = at
        self._take("instruction", _instruction_event(self.config, record, self.harness, self.sid))
        if self.full and self.lost is not None and not self.closing:
            # Neither kept nor the newest loss, so building and redacting its event would only cost.
            return
        said = _agent_message_event(self.config, record, self.harness, self.sid, text_cap=len(text))
        self._take("agent", said)

    def _seen(self, at: float) -> None:
        if self.earliest is None or at < self.earliest:
            self.earliest = at

    def _take(self, kind: str, event: dict[str, Any] | None) -> None:
        if event is None:
            return
        key = (kind, event["at"], event["title"], str(event.get("record_id") or ""))
        if key in self.keys:
            return
        if kind == "instruction":
            self.closing = True
            if not self.full:
                self.keys.add(key)
                self.found.append(event)
                return
            self._lose_pending()
            self.pending = event
            return
        anchor, self.closing = self.closing, False
        if not self.full:
            self.keys.add(key)
            self.found.append(event)
        elif not anchor:
            self._lose(event)
        else:
            self._keep_anchor(key, event)

    def _keep_anchor(self, key: tuple[object, ...], event: dict[str, Any]) -> None:
        """Keep a turn's closing message with the reader's message after it."""
        boundary, self.pending = self.pending, None
        if len(self.anchors) == PRESS_ANCHORS:
            # A newer anchor goes to make room; whatever the read does not keep is lost.
            gone, gone_boundary = self.anchors[0]
            self.anchored.discard(record_text._message_key(gone))  # noqa: SLF001
            for lost in (gone, gone_boundary):
                if lost is not None:
                    self._lose(lost)
                    self.keys.discard(_scan_key(lost))
        self.keys.add(key)
        if boundary is not None:
            self.keys.add(_scan_key(boundary))
        self.anchors.append((event, boundary))
        self.anchored.add(record_text._message_key(event))  # noqa: SLF001

    def _lose_pending(self) -> None:
        if self.pending is not None:
            self._lose(self.pending)
            self.pending = None

    def finish(self) -> None:
        self._lose_pending()

    def _lose(self, event: Mapping[str, Any]) -> None:
        at = float(event["at"])
        if self.lost is None or at > self.lost:
            self.lost = at


def _scan_key(event: Mapping[str, Any]) -> tuple[object, ...]:
    """The read's own dedupe key, whose kind is the scan's word for it, not the event's."""
    kind = "instruction" if event.get("kind") == "steer" else "agent"
    return (kind, event["at"], event["title"], str(event.get("record_id") or ""))


def press_message_events(
    config: RuntimeConfig,
    transcript_path: str,
    harness: str,
    sid: str,
    window: PressWindow,
) -> PressMessages | None:
    """The session's person and agent messages, read back from the end to the window's start.

    A reader's Analyze press only. The tail reads above cover 400,000 bytes, which a long session
    outgrows before its first turn: measured on a 1.82 MB transcript the tail began four minutes
    after the Goal, so what the agent said it had done was outside it. This reads backward under
    the press bounds (`direction_scan_max_*`) and stops at `PRESS_OLDER_RUN` records older than the
    window. It keeps the newest `window.cap` messages (the reader's `analyze_record_events`, which
    the press's timeline keeps too), and goes on reading for the closing agent message of each
    earlier turn, the oldest `PRESS_ANCHORS` of them: stopping at the cap read only the newest
    messages and never reached the first turns an early Goal rests on. What it saw and did not
    keep is `MessageReach.lost`. Enlarging `tail_bytes` instead is a recorded rejection:
    docs/design-session-record-pages.md, "Rejected alternatives".

    Both kinds are emitted although the history store also supplies person messages: coverage
    claims the whole message record was read, and that claim cannot rest on a backfill this read
    did not measure. Nothing is retained after it returns. None means the file moved or could not
    be read, so the caller keeps its tail reads and its tail coverage.
    """
    if harness not in AGENT_MESSAGE_HARNESSES:
        return None
    from . import record_pages  # noqa: PLC0415 - shared reader imports the fact builders

    read = _MessageRead(config, harness, sid, window.start, window.cap)
    scan = record_pages.scan_source(
        config,
        transcript_path,
        read.visit,
        max_bytes=config.direction_scan_max_bytes,
        deadline=time.monotonic() + config.direction_scan_max_seconds,
        expected_stamp=window.stamp,
        stop=read.stop,
    )
    if scan.state != "ok":
        return None
    # A region skipped after the last visited line never reached `stop`.
    read.stop(scan.skipped)
    read.finish()
    if read.gap:
        stopped_by = "skipped"
    elif read.at_window:
        stopped_by = "window"
    else:
        stopped_by = scan.bound or "start"
    reached = stopped_by in {"window", "start"}
    kept = [event for pair in read.anchors for event in pair if event is not None]
    # Oldest first, and file order among equal times, as the tail reads give them.
    events = sorted([*reversed(kept), *reversed(read.found)], key=lambda event: float(event["at"]))
    return PressMessages(
        events,
        MessageReach(reached, read.earliest if reached else read.begun, stopped_by, read.lost),
        frozenset(read.anchored & {record_text._message_key(event) for event in events}),  # noqa: SLF001
    )


def for_page(value: Any) -> Any:
    """A project context with every message's whole words removed, for a page route.

    The reader's `reader_words` and the agent's `agent_words` alike. Walks the whole context
    rather than naming `events` and `semantic.facts`, so a projection that later copies a fact
    cannot publish them by being missed.
    """
    if isinstance(value, dict):
        page = {
            key: for_page(item) for key, item in value.items() if key not in _SERVER_ONLY_FIELDS
        }
        # Keep a loaded citation resolvable without describing a read as a forced exit.
        if value.get("type") == "tool_report":
            read_only = command_reads.read_only_report(value)
            if read_only or value.get("subject") in ("check", "command"):
                page["read_only"] = read_only
        return page
    if isinstance(value, list):
        return [for_page(item) for item in value]
    return value


def _direction_event(
    config: RuntimeConfig, record: dict[str, Any], harness: str, sid: str
) -> dict[str, Any] | None:
    """One Antigravity direction as a steer event, under the same bounds as a
    user-role message; `transcripts.antigravity_direction` is the only read."""
    direction = transcripts.antigravity_direction(record)
    if direction is None:
        return None
    text = direction.text.strip()
    title = record_text._semantic_line(  # noqa: SLF001
        text, min(record_text.MAX_SEMANTIC_LINE, config.observer_goal_cap_chars)
    )
    if not title:
        return None
    event: dict[str, Any] = {
        "at": direction.at,
        "kind": "steer",
        "phase": "user-role instruction",
        "title": title,
        "title_truncated": len(record_text._semantic_line(text, len(title) + 1)) > len(title),  # noqa: SLF001
        record_text.READER_WORDS_FIELD: record_text._message_words(config, text, harness),  # noqa: SLF001
        "source": "timestamped explicit user input record",
        "harness": harness,
        "sid": sid,
        "intent_promotable": _intent_promotable(text, title),
    }
    if direction.record_id:
        event["record_id"] = direction.record_id
        event["turn_id"] = direction.record_id
        event["branch_id"] = direction.record_id
    lower = text.casefold()
    for tag, markers in _DIRECTIVE_TAGS:
        if any(marker in lower for marker in markers):
            event["steering_tag"] = tag
            event["tag_source"] = "explicit user-role wording"
            break
    return event


def _intent_promotable(text: str, title: str) -> bool:
    """Reject rows that cannot stand alone as a useful semantic directive."""
    normalized = re.sub(r"[^a-z0-9]+", " ", title.casefold()).strip()
    if normalized in {
        "continue",
        "do it",
        "go ahead",
        "no",
        "ok",
        "okay",
        "why do we need that",
        "why do we need this",
        "yes",
    }:
        return False
    lowered = text.lstrip().casefold()
    stripped_title = title.strip()
    looks_like_non_intent = (
        re.match(r"^[,.;:)}\]]", stripped_title) is not None
        or re.match(
            r"^(?:raise\s+[a-z_][a-z0-9_]*\s*\(|(?:find|ls|cat|sed|rg)\s+(?:~?/|\.\.?/))",
            stripped_title,
            re.IGNORECASE,
        )
        is not None
        or re.match(r"^(?:saved|wrote|written|created)\b.*\s(?:to|at)\s+/", lowered) is not None
    )
    if looks_like_non_intent:
        return False
    if lowered.startswith(
        (
            "command failed",
            "error:",
            "exception:",
            "fatal:",
            "traceback (most recent call last)",
        )
    ):
        return False
    if re.match(
        r"^(?:\.?\.?/|\.venv/|python(?:3)?\s|uv\s+run\s|npm\s|pytest(?:\s|$))",
        lowered,
    ):
        return False
    words = re.findall(r"[a-z0-9]+", normalized)
    return len(words) >= 3 and len(normalized) >= 12


def _masked_window_words(config: RuntimeConfig, text: str, harness: str) -> str:
    """Mask raw person words without letting a cue consume native closing tags.

    Each caller filters this once more, and covers the header values of `text` in its answer.
    """
    command = prompt_words._base_direction(config, text) if harness == "claude" else None  # noqa: SLF001
    if command is None:
        return prose._base_prose(text)  # noqa: SLF001
    # Keep raw line breaks for split credentials: rendering first would fold
    # them before masking. Whitespace separates the original field delimiters
    # from their values; it adds no closing tag to a genuinely cut record.
    framed = prose._base_prose(text.replace("</command-", " </command-"))  # noqa: SLF001
    return prompt_words._base_direction(config, framed) or ""  # noqa: SLF001


def instruction_events(
    config: RuntimeConfig,
    transcript_path: str,
    harness: str,
    sid: str,
    *,
    max_bytes: int | None = None,
    since: float | None = None,
) -> list[dict[str, Any]]:
    """Timestamped non-meta user-role messages from the bounded transcript tail."""
    events: list[dict[str, Any]] = []
    seen: set[tuple[object, ...]] = set()
    # Antigravity admits a native brain layout before this read. A later leaf
    # substitution must not redirect it, while generic parent links remain usable.
    follow = harness != "antigravity"
    source = (
        [
            line.decode("utf-8", "replace")
            for line in reversed(
                list(
                    runtime_io.reverse_lines(
                        config, transcript_path, max_bytes=max_bytes, follow_links=follow
                    )
                )
            )
        ]
        if max_bytes is not None
        else runtime_io.read_tail(config, transcript_path, follow_links=follow)
    )
    for raw in source:
        if not raw or not raw.lstrip().startswith("{"):
            continue
        try:
            record = json.loads(raw)
        except (ValueError, json.JSONDecodeError, RecursionError):
            continue
        event = _instruction_event(config, record, harness, sid)
        if event is None:
            continue
        if since is not None and float(event.get("at") or 0) < since:
            continue
        key = record_text._message_key(event)  # noqa: SLF001
        if key in seen:
            continue
        seen.add(key)
        events.append(event)
    return events


def _could_be_instruction(raw: bytes, harness: str) -> bool:
    if b"\\u" in raw:
        return True
    if harness == "claude":
        return (
            bool(re.search(rb'"type"\s*:\s*"user"', raw))
            and (b'"tool_result"' not in raw or b'"text"' in raw or b'"answers"' in raw)
        ) or (b'"queued_command"' in raw and b'"human"' in raw)
    if harness == "codex":
        return bool(re.search(rb'"role"\s*:\s*"user"', raw))
    return True
