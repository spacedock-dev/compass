"""Caller-held, bounded forward evidence for one session; no store or model.

Fact ids are identities, never display positions. Cursors and snapshots are server-only Python
values, including unfinished line fragments and the minimal inputs of unresolved tool calls.
"""

from __future__ import annotations

import hashlib
import heapq
import json
import os
import stat
import time
from dataclasses import asdict, dataclass, field, replace
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from . import (
    check_results,
    claude_checks,
    compass_turns,
    declared_scripts,
    harness_prompts,
    message_events,
    message_records,
    project_scripts,
    prompt_words,
    record_pages,
    record_text,
    records,
    semantic_facts,
    tool_tally,
)
from . import io as runtime_io
from .redaction import prose
from .redaction import rows as redaction_rows

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import BinaryIO

    from .config import RuntimeConfig


Stamp = tuple[int, int, int, int]
HARNESSES = record_pages.HARNESSES
_CODEX_NOTES = ("codex_agent_words_not_admitted", "codex_checks_and_files_not_admitted")


@dataclass(frozen=True)
class SourceEntry:
    """One masked fact; `words` is complete admitted text for a producer, never for HTTP."""

    fact_id: str
    fingerprint: str
    kind: str
    actor: str
    stream: str
    at: float
    title: str
    result: str | None = None
    path: str | None = None
    folder: str | None = None
    subject: str | None = None
    words: str | None = None


@dataclass(frozen=True)
class UnreadRegion:
    """Byte offsets are local to `stream`; no timestamp is invented for missing bytes."""

    start_offset: int
    end_offset: int
    reason: str
    stream: str = "parent"


@dataclass(frozen=True)
class SourceCoverage:
    complete: bool
    starts_at: str | None
    start_offset: int
    end_offset: int
    unread: tuple[UnreadRegion, ...]
    agent_replies: str
    checks_and_files: str
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class PendingCall:
    """Only classifier inputs, excluding write contents, held to pair a later result."""

    stream: str
    at: float
    cwd: str
    call_id: str
    name: str
    input_json: str
    fact_ids: tuple[str, ...] = ()
    # Physical line offset and call order within that line, even before a fact is emitted.
    position: tuple[int, int] = (-1, 0)
    # The latest physical input/rewrite row, distinct from the original call's ordering position.
    input_offset: int = -1


@dataclass(frozen=True)
class _LineHash:
    # Copy on every extension keeps the caller's cursor unchanged without retaining skipped bytes.
    state: Any = field(default_factory=hashlib.sha256, repr=False, compare=False)

    def add(self, raw: bytes) -> _LineHash:
        state = self.state.copy()
        state.update(raw)
        return _LineHash(state)

    def digest(self) -> str:
        return str(self.state.hexdigest())


@dataclass(frozen=True)
class StreamCursor:
    """A forward frontier and last whole-line boundary in one owned transcript."""

    stream: str
    stamp: Stamp
    offset: int = 0
    end_offset: int = 0
    boundary_start: int = 0
    boundary_digest: str = ""
    fragment: bytes = b""
    skipping: bool = False
    line_start: int = 0
    line_hash: _LineHash = field(default_factory=_LineHash)
    # Generic reads alone opt into a word-free digest of the consumed range.
    prefix_hash: _LineHash | None = field(default=None, repr=False, compare=False)
    prefix_start: int = 0
    # The same digest as `prefix_hash`, but as of the last whole line: `end_offset`.
    prefix_end: _LineHash | None = field(default=None, repr=False, compare=False)
    verify_offset: int = 0
    verify_hash: _LineHash | None = field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class SourceCursor:
    """Bind all stream frontiers to a transcript/harness/session identity. Not a wire cursor."""

    identity: str
    streams: tuple[StreamCursor, ...]
    pending: tuple[PendingCall, ...] = ()
    session_dir: str = ""
    seen: tuple[tuple[str, str, float], ...] = ()
    subjects: tuple[tuple[str, str, str], ...] = ()
    message_ids: tuple[str, ...] = ()
    # The names of the files a listing depends on that an earlier page saw the session write. A
    # page holds only its own rows, and no work tree byte comparison covers a listing.
    listing_writes: frozenset[str] = frozenset()
    # Generic classification replay retains canonical dependency names, never call inputs.
    withdrawals: frozenset[str] = frozenset()
    replaying: bool = False


@dataclass(frozen=True)
class SourceSnapshot:
    """Metadata a caller keeps; `cursor` permits another read even at the current end."""

    stamp: Stamp
    end_offset: int
    boundary_digest: str
    entries: tuple[tuple[str, str, float], ...]
    subjects: Mapping[str, tuple[str, str]]
    pending_calls: tuple[str, ...]
    cursor: SourceCursor
    message_ids: tuple[str, ...] = ()
    boundaries: tuple[tuple[int, str], ...] = ()
    verified_boundary: tuple[int, str] | None = None
    result_calls: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class SourcePage:
    state: str
    harness: str
    sid: str
    entries: tuple[SourceEntry, ...] = ()
    coverage: SourceCoverage | None = None
    next: SourceCursor | None = None
    snapshot: SourceSnapshot | None = None
    notes: tuple[str, ...] = ()
    bytes_read: int = 0
    # An unresolved call can be renamed or retracted by a later result/hook rewrite.
    replacements: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = ()
    # Fact id -> (physical line offset, call order, fact order); server-only, not identity.
    positions: tuple[tuple[str, tuple[int, int, int]], ...] = ()
    # Latest actual input/result row supporting each fact; offsets are local to its stream.
    observations: tuple[tuple[str, int], ...] = ()
    # Aligned with replacements, including a removal that emits no new fact.
    replacement_observations: tuple[int, ...] = ()
    # Ordinary physical observations stay at zero; isolated dependency replay pages advance it.
    classification_revision: int = 0
    # Opt-in summary observation: canonical body fallback when the bounded head has no field.
    head_fallback: tuple[str | None, float | None] = (None, None)
    # Discard every earlier generic page before accepting this page and continuing its cursor.
    reset: bool = False


@dataclass(frozen=True)
class SourceChange:
    kind: str
    changed: tuple[tuple[str, str], ...] = ()
    appended: tuple[str, ...] = ()


class _OutlineRestartError(ValueError):
    """A retained byte range or call no longer matches the record: read it from zero."""

    def __init__(self, reason: str, *, fresh_only: bool = False) -> None:
        super().__init__(reason)
        self.fresh_only = fresh_only


def _outline_input(call: PendingCall) -> tuple[str, str]:
    data = json.loads(call.input_json)
    command = data.pop("command", None)
    return _digest(call.at, call.cwd, call.name, data), _digest(command)


def _outline_outcome(entries: list[SourceEntry]) -> str:
    return _digest([(e.fact_id, e.subject, e.at, e.title, e.result, e.path) for e in entries])


class _SourceChangedError(ValueError):
    def __init__(self, verified: tuple[int, str] | None = None) -> None:
        super().__init__("source changed")
        self.verified = verified


def entry_for_page(entry: SourceEntry) -> dict[str, Any]:
    """Publish an explicit word-free copy, including no caller-held cursor state."""
    return {key: value for key, value in asdict(entry).items() if key != "words"}


def _stamp(info: os.stat_result) -> Stamp:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def source_stamps(path: str, harness: str) -> tuple[tuple[str, Stamp | None], ...]:
    """A child can gain results without a parent append, so its stamp belongs in the cache key."""
    paths = (
        [path, *sorted(claude_checks._admitted_subagent_paths(path, None))]  # noqa: SLF001
        if harness == "claude"
        else [path]
    )
    result: list[tuple[str, Stamp | None]] = [(path, _stamp(os.stat(path)))]
    for child in paths[1:]:
        try:
            result.append((child, _stamp(os.stat(child))))
        except OSError:
            result.append((child, None))
    return tuple(result)


def _digest(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=True).encode()).hexdigest()[:32]


@dataclass
class _Budget:
    remaining: int
    deadline: float
    # Scanning stops here so classifying what was scanned can finish by `deadline`.
    scan_deadline: float
    used: int = 0
    # Optional absolute spent-byte ceiling for one phase; it never replaces the poll allowance.
    read_limit: int | None = None

    @property
    def available(self) -> int:
        return (
            self.remaining
            if self.read_limit is None
            else min(self.remaining, max(0, self.read_limit - self.used))
        )

    @property
    def reason(self) -> str | None:
        if time.monotonic() >= self.scan_deadline:
            return "time"
        return "bytes" if self.available <= 0 else None

    def line(self, source: BinaryIO, count: int) -> bytes:
        raw = source.readline(min(count, max(0, self.available)))
        self.remaining -= len(raw)
        self.used += len(raw)
        return raw


@dataclass
class _StreamRead:
    cursor: StreamCursor
    start: int
    path: str = ""
    initial: StreamCursor | None = None
    rows: list[dict[str, Any]] = field(default_factory=list)
    # The resumable frontier just before each row, so classification can stop between rows.
    row_cursors: list[StreamCursor] = field(default_factory=list)
    messages: list[SourceEntry] = field(default_factory=list)
    message_order: dict[str, int] = field(default_factory=dict)
    tool_order: dict[str, int] = field(default_factory=dict)
    result_calls: tuple[str, ...] = ()
    unread: list[UnreadRegion] = field(default_factory=list)
    boundaries: list[tuple[int, str]] = field(default_factory=list)
    verified: tuple[int, str] | None = None
    replacements: list[tuple[tuple[str, ...], tuple[str, ...]]] = field(default_factory=list)
    fact_positions: dict[str, tuple[int, int, int]] = field(default_factory=dict)
    fact_observations: dict[str, int] = field(default_factory=dict)
    replacement_observations: list[int] = field(default_factory=list)
    known_head: tuple[str, float | None] | None = None
    head_pending: bool = False
    outline: bool = False
    withdrawals: frozenset[str] = frozenset()
    dependency_ids: frozenset[str] = frozenset()
    dependency_calls: set[str] = field(default_factory=set)
    classified: dict[str, PendingCall] = field(default_factory=dict)
    evidence: dict[str, tuple[str, str, str]] = field(default_factory=dict)
    repeats: dict[str, str] = field(default_factory=dict)


def _verify(source: BinaryIO, old: StreamCursor, budget: _Budget) -> str | None:
    if not old.end_offset:
        return ""
    source.seek(old.boundary_start)
    digest = hashlib.sha256()
    left = old.end_offset - old.boundary_start
    while left and budget.reason is None:
        raw = budget.line(source, min(left, 64 * 1024))
        if not raw:
            return ""
        digest.update(raw)
        left -= len(raw)
    return digest.hexdigest() if not left else None


def _whole_words(title: str, cap: int) -> str:
    """A title the producer cut at its character cap, cut back to a word with an ellipsis.

    `_semantic_line` bounds a prompt's title at `cap` wherever that lands, inside a word, and says
    nothing of the cut; the outline's page cannot tell and drew "…after Tu" whole. A title shorter
    than the cap was not cut. The fact id and digest keep the producer's text, so the cut changes
    only what a reader sees.

    A title of exactly `cap` ending in sentence punctuation is a whole sentence the cap happened to
    fit, since the producer keeps one sentence; clipping it dropped its last word and added an
    ellipsis to a title nothing had cut. One that ends without punctuation at exactly `cap` still
    cannot be told from a cut, and is clipped.
    """
    if len(title) < cap or (len(title) == cap and title.endswith((".", "!", "?"))):
        return title
    return prompt_words.clip(title, cap - 1)


def _message(
    config: RuntimeConfig, raw: bytes, record: dict[str, Any], harness: str, sid: str
) -> SourceEntry | None:
    fact = record_pages._fact(config, raw, harness, sid)  # noqa: SLF001
    if fact is None:
        return _relayed(raw, record, harness, sid)
    # The pages' ids remain canonical, but their reading-specific word caps are not a source cap.
    # `session_summary._message_text` masks these again and covers its answer.
    words, _ = message_events.unfinished_words(config, record, harness, len(raw))
    title = str(fact["summary"])
    kind = "person" if fact["type"] == "user_message" else "agent"
    return SourceEntry(
        str(fact["fact_id"]),
        _digest(title, words),
        kind,
        "parent",
        "parent",
        float(fact["at"]),
        _whole_words(title, min(record_text.MAX_SEMANTIC_LINE, config.observer_goal_cap_chars))
        if kind == "person"
        else title,
        words=words,
    )


RELAYED_TITLE = "Text relayed in a person turn"


def _relayed(raw: bytes, record: dict[str, Any], harness: str, sid: str) -> SourceEntry | None:
    """Text the harness put in a person turn: another agent's message, a resumed summary.

    The message parser refuses it so it never stands in for the person's goal. The summary
    admits it under its own kind, so it is labelled `relayed` rather than the person's words,
    and is never a message id (docs/design-session-summary.md#menu-windows-and-prompts).
    """
    if harness != "claude" or record.get("type") != "user":
        return None
    if record.get("isSidechain") or record.get("isMeta"):
        return None
    message = records.message_dict(record)
    content = message.get("content")
    if (message.get("role") or "user") != "user" or message_records._blocks_carry_tool_result(  # noqa: SLF001
        content
    ):
        return None
    text = records.extract_text(
        message_records._redacted_message_content(content),  # noqa: SLF001
        cap=len(raw),
    ).strip()
    at = records.parse_ts(record.get("timestamp") or "")
    if (
        at is None
        or not harness_prompts.strip_prompt_wrappers(text)
        or not harness_prompts.injected_prompt(text, harness)
    ):
        return None
    masked = " ".join(prose._base_prose(text).split())  # noqa: SLF001
    words = redaction_rows._base_text(masked, len(raw))  # noqa: SLF001
    if not words:
        return None
    event: dict[str, Any] = {"at": at, "title": RELAYED_TITLE, "harness": harness, "sid": sid}
    if isinstance(record.get("uuid"), str) and record["uuid"]:
        event["record_id"] = record["uuid"]
    fact = semantic_facts._semantic_fact_from_event(event, "relayed", "relayed_text", "")  # noqa: SLF001
    return SourceEntry(
        str(fact["fact_id"]),
        _digest(RELAYED_TITLE, words),
        "relayed",
        "parent",
        "parent",
        float(at),
        RELAYED_TITLE,
        words=words,
    )


def _take(
    config: RuntimeConfig,
    read: _StreamRead,
    raw: bytes,
    harness: str,
    sid: str,
    before: StreamCursor,
) -> None:
    try:
        record = json.loads(raw)
    except (ValueError, RecursionError):
        read.unread.append(
            UnreadRegion(
                read.cursor.line_start,
                read.cursor.end_offset,
                "unreadable_record",
                read.cursor.stream,
            )
        )
        return
    if not isinstance(record, dict):
        return
    # Codex puts its content in payload rather than message. Count text before calling a masker.
    payload = record.get("payload")
    shape = {"message": payload} if harness == "codex" and isinstance(payload, dict) else record
    if message_events._message_text_chars(shape) > message_events.PRESS_TEXT_MAX_CHARS:  # noqa: SLF001
        read.unread.append(
            UnreadRegion(
                read.cursor.line_start, read.cursor.end_offset, "oversized_line", read.cursor.stream
            )
        )
        return
    read.rows.append(record)
    read.row_cursors.append(before)
    if read.cursor.stream == "parent":
        entry = _message(config, raw, record, harness, sid)
        if entry is not None:
            read.messages.append(entry)
            read.message_order[entry.fact_id] = len(read.rows) - 1
            read.fact_positions[entry.fact_id] = (before.line_start, -1, 0)
            read.fact_observations[entry.fact_id] = before.line_start


def _consume(
    config: RuntimeConfig,
    source: BinaryIO,
    read: _StreamRead,
    budget: _Budget,
    harness: str,
    sid: str,
    *,
    one_line: bool = False,
) -> None:
    cursor = read.cursor
    source.seek(cursor.offset)
    chunks = [cursor.fragment] if cursor.fragment else []
    length = len(cursor.fragment)
    clean = cursor
    while cursor.offset < cursor.stamp[2] and budget.reason is None:
        raw = budget.line(
            source, min(config.record_page_chunk_bytes, cursor.stamp[2] - cursor.offset)
        )
        if not raw:
            raise OSError("source shortened while reading")
        cursor = replace(
            cursor,
            offset=cursor.offset + len(raw),
            line_hash=cursor.line_hash.add(raw),
            prefix_hash=cursor.prefix_hash.add(raw) if cursor.prefix_hash is not None else None,
        )
        length += len(raw)
        skipping = cursor.skipping or length > config.session_source_line_max_bytes
        if skipping:
            chunks.clear()
        else:
            chunks.append(raw)
        cursor = replace(cursor, skipping=skipping)
        if not raw.endswith(b"\n"):
            continue
        whole = b"".join(chunks)
        digest = cursor.line_hash.digest()
        read.boundaries.append((cursor.offset, digest))
        cursor = replace(
            cursor,
            end_offset=cursor.offset,
            boundary_start=cursor.line_start,
            boundary_digest=digest,
            fragment=b"",
            prefix_end=cursor.prefix_hash,
        )
        read.cursor = cursor
        if skipping:
            read.unread.append(
                UnreadRegion(cursor.line_start, cursor.offset, "oversized_line", cursor.stream)
            )
        else:
            _take(config, read, whole, harness, sid, clean)
        cursor = replace(cursor, line_start=cursor.offset, skipping=False, line_hash=_LineHash())
        clean = cursor
        chunks, length = [], 0
        if one_line:
            break
    read.cursor = replace(cursor, fragment=b"".join(chunks))
    if cursor.offset < cursor.stamp[2]:
        read.unread.append(
            UnreadRegion(
                cursor.end_offset, cursor.stamp[2], budget.reason or "bytes", cursor.stream
            )
        )


def _read_stream(  # noqa: PLR0913 - stream identity, budget and read modes
    config: RuntimeConfig,
    path: str,
    stream: str,
    harness: str,
    sid: str,
    budget: _Budget,
    old: StreamCursor | None,
    *,
    newest: bool,
    track_prefix: bool = False,
) -> _StreamRead:
    with runtime_io._open_binary(path, follow_links=stream == "parent") as source:  # noqa: SLF001
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise OSError("source is not a regular file")
        stamp = _stamp(info)
        if old and (stamp[:2] != old.stamp[:2] or stamp[2] < old.stamp[2]):
            raise _SourceChangedError
        verified = _verify(source, old, budget) if old else None
        if old and verified is not None and verified != old.boundary_digest:
            raise _SourceChangedError((old.end_offset, verified))
        cursor = replace(old, stamp=stamp) if old else StreamCursor(stream, stamp)
        if track_prefix and cursor.prefix_hash is None and cursor.offset == 0:
            cursor = replace(cursor, prefix_hash=_LineHash())
        read = _StreamRead(cursor, cursor.end_offset, path)
        read.verified = (old.end_offset, verified) if old and verified is not None else None
        if old and verified is None:
            read.unread.append(
                UnreadRegion(cursor.end_offset, stamp[2], budget.reason or "bytes", stream)
            )
        else:
            if newest and old is None:
                _window_start(source, read, budget)
            read.initial = read.cursor
            _consume(config, source, read, budget, harness, sid)
        if _stamp(os.stat(path)) != stamp:
            raise _SourceChangedError
        return read


def _window_start(source: BinaryIO, read: _StreamRead, budget: _Budget) -> None:
    if budget.reason is not None:
        return
    size = read.cursor.stamp[2]
    # The boundary probe is part of the allowance too; reserve it so the newest newline fits.
    start = max(0, size - max(0, budget.remaining - 1)) if size > budget.remaining else 0
    if start:
        source.seek(start - 1)
        budget.remaining -= 1
        budget.used += 1
        if source.read(1) != b"\n":
            source.seek(start)
            while budget.reason is None:
                raw = budget.line(source, 64 * 1024)
                start += len(raw)
                if not raw or raw.endswith(b"\n"):
                    break
        read.unread.append(UnreadRegion(0, start, "before_window", read.cursor.stream))
    read.start = start
    read.cursor = replace(
        read.cursor, offset=start, end_offset=start, line_start=start, prefix_start=start
    )


def _pending_calls(rows: list[dict[str, Any]], stream: str) -> list[PendingCall]:
    return [
        PendingCall(
            stream,
            at,
            cwd,
            call_id,
            name,
            json.dumps(
                {
                    key: value
                    for key, value in tool_input.items()
                    if key in {"command", "file_path", "notebook_path", "run_in_background"}
                }
            ),
        )
        for at, cwd, call_id, name, tool_input, _worker in check_results._claude_tool_uses(  # noqa: SLF001
            rows, sidechain=stream != "parent"
        )
    ]


def _rows_of(
    rows: list[dict[str, Any]], sidechain: bool, *, latest: bool = False
) -> tuple[dict[str, int], dict[str, int], dict[str, int]]:
    """First rows schedule work. Last rows locate the inputs for replay."""
    calls: dict[str, int] = {}
    results: dict[str, int] = {}
    rewrites: dict[str, int] = {}
    for index, row in enumerate(rows):
        for _at, _cwd, call_id, _name, _input, _worker in check_results._claude_tool_uses(  # noqa: SLF001
            [row], sidechain=sidechain
        ):
            if latest or call_id not in calls:
                calls[call_id] = index
        for call_id in check_results._tool_result_blocks([row], sidechain=sidechain):  # noqa: SLF001
            if latest or call_id not in results:
                results[call_id] = index
        rewrites.update(
            (call_id, index)
            for call_id in check_results._hook_rewritten_commands([row])  # noqa: SLF001
        )
    return calls, results, rewrites


def _cut(read: _StreamRead, row: int) -> None:
    """Move the frontier back to just before `row`; everything from there is read again."""
    frontier = replace(read.row_cursors[row], stamp=read.cursor.stamp)
    kept = {fact_id for fact_id, index in read.message_order.items() if index < row}
    read.messages = [message for message in read.messages if message.fact_id in kept]
    del read.rows[row:], read.row_cursors[row:]
    read.unread = [region for region in read.unread if region.end_offset <= frontier.end_offset]
    read.unread.append(
        UnreadRegion(frontier.end_offset, frontier.stamp[2], "time", frontier.stream)
    )
    read.cursor = frontier


def _classify(
    read: _StreamRead,
    call: PendingCall,
    results: dict[str, Any],
    position: int,
    sid: str,
    session_dir: str,
    declared: project_scripts.Declarations | None = None,
) -> list[SourceEntry]:
    stream = read.cursor.stream
    tally = tool_tally._ToolReportTally(results, session_dir, declared)  # noqa: SLF001
    tally.add(
        call.at,
        call.cwd,
        call.call_id,
        call.name,
        json.loads(call.input_json),
        "" if stream == "parent" else stream,
    )
    actor = "parent" if stream == "parent" else "subagent"
    entries: list[SourceEntry] = []
    # The published report keeps one entry per check, its newest foreground run, under the call's
    # own id. Two checks in one call that share a title in different places
    # (`cd a && pytest; cd b && pytest`) are two published entries with ids apart, but one check
    # run twice in one place (`pytest; pytest`) derives one. The source keeps one run per check
    # in the call on the call id, chosen as the published `_latest` chooses, and gives every other
    # run a segment id, so no two source entries share an id; the run left on a segment id has no
    # published entry.
    foreground = sorted(
        (
            (run["segment"], identity, run)
            for identity, runs in tally.runs.items()
            for run in runs
            if not run["background"]
        ),
        key=lambda item: item[0],
    )
    by_check: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for segment, identity, run in foreground:
        by_check.setdefault(identity, []).append((segment, run))
    kept = {
        history[tally._latest([run for _segment, run in history])][0]  # noqa: SLF001
        for history in by_check.values()
    }
    for segment, identity, run in foreground:
        entry = tally._check_entry([run])  # noqa: SLF001
        if segment not in kept:
            entry["record_id"] = f"{call.call_id}:segment:{segment}"
        fact = semantic_facts._semantic_fact_from_event(  # noqa: SLF001
            {**entry, "harness": "claude", "sid": sid}, "check_run", "tool_report", ""
        )
        fact_id = str(fact["fact_id"])
        read.tool_order[fact_id] = position
        entries.append(
            SourceEntry(
                fact_id,
                _digest(
                    entry["title"],
                    entry["result"],
                    entry.get("result_source"),
                    run["recorded"],
                ),
                "check",
                actor,
                stream,
                call.at,
                str(entry["title"]),
                result=str(entry["result"]),
                subject=record_text._semantic_id("check", identity),  # noqa: SLF001
            )
        )
    # Two paths written in one call whose clipped titles match derive one published fact id; the
    # first keeps the call id and each later one takes a write id, so source ids stay unique.
    titles: set[str] = set()
    for number, (path, write) in enumerate(tally.writes.items()):
        event = tally._write_entry(path, write)  # noqa: SLF001
        display = str(event["title"])
        if display in titles:
            event["record_id"] = f"{call.call_id}:write:{number}"
        titles.add(display)
        fact = semantic_facts._semantic_fact_from_event(  # noqa: SLF001
            {**event, "harness": "claude", "sid": sid}, "path_written", "tool_report", ""
        )
        fact_id = str(fact["fact_id"])
        read.tool_order[fact_id] = position
        entries.append(
            SourceEntry(
                fact_id,
                _digest(display, call.call_id),
                "file",
                actor,
                stream,
                call.at,
                display,
                path=display,
                folder=os.path.dirname(display) or ".",
                subject=record_text._semantic_id("file", path),  # noqa: SLF001
            )
        )
    return entries


def _without_dependencies(
    declared: project_scripts.Declarations | None,
    *,
    steering: bool,
) -> project_scripts.Declarations:
    # A counterfactual using the same classifier, including future script-shell withdrawal.
    steered = frozenset(
        project_scripts.SCRIPT_SHELL_PREFIX + manager
        for managers in project_scripts.SCRIPT_SETTING_FILES.values()
        for manager in managers
    )
    empty = declared or project_scripts.Declarations("", "", {}, {}, {})
    return replace(
        empty.without(frozenset(project_scripts.DECLARING_FILES), withdraw_listing=True),
        listing_writes=empty.listing_writes | (steered if steering else frozenset()),
        memo={},
    )


def _outline_track_call(
    read: _StreamRead,
    call: PendingCall,
    entries: list[SourceEntry],
    results: dict[str, Any],
    position: int,
    sid: str,
    session_dir: str,
    declared: project_scripts.Declarations | None,
) -> None:
    if not read.outline:
        return
    if call.call_id in results:
        read.evidence[call.call_id] = (*_outline_input(call), _outline_outcome(entries))
    read.classified[call.call_id] = replace(
        call, fact_ids=tuple(entry.fact_id for entry in entries)
    )
    if (
        read.head_pending
        or call.call_id in read.dependency_ids
        or any(
            entries
            != _classify(
                _StreamRead(read.cursor, read.start, read.path),
                call,
                results,
                position,
                sid,
                session_dir,
                _without_dependencies(declared, steering=steering),
            )
            for steering in (False, True)
        )
    ):
        read.dependency_calls.add(call.call_id)


def _tool_groups(
    calls: dict[str, PendingCall],
    positions: dict[str, int],
    result_rows: dict[str, int],
    rewrite_rows: dict[str, int],
    pending: list[PendingCall],
) -> dict[int, list[PendingCall]]:
    groups: dict[int, list[PendingCall]] = {}
    for call in calls.values():
        row = positions.get(
            call.call_id, result_rows.get(call.call_id, rewrite_rows.get(call.call_id))
        )
        if row is None:
            pending.append(call)
        else:
            groups.setdefault(row, []).append(call)
    return groups


def _tools(
    read: _StreamRead,
    previous: tuple[PendingCall, ...],
    sid: str,
    session_dir: str,
    budget: _Budget,
    declared: project_scripts.Declarations | None = None,
) -> tuple[list[SourceEntry], list[PendingCall]]:
    stream = read.cursor.stream
    sidechain = stream != "parent"
    results = check_results._tool_result_blocks(read.rows, sidechain=sidechain)  # noqa: SLF001
    calls = {call.call_id: call for call in previous if call.stream == stream}
    carried = dict(calls)
    # A hook's rewrite arrives after the call it rewrites, so on a later page than a carried call.
    rewrites = check_results._hook_rewritten_commands(read.rows)  # noqa: SLF001
    # The carried call's facts were published from the typed command, and a rewrite can change the
    # check's title and so its fact id. The whole-file read has only the rewritten fact, so a call
    # whose command changed here is reported with the resolved calls, which makes `compare` name its
    # earlier facts as changed and send the reader back to a full read.
    rewritten: list[str] = []
    positions, result_rows, rewrite_rows = _rows_of(read.rows, sidechain)
    # Classification uses the last result block, while scheduling deliberately uses its first row.
    result_offsets = {
        call_id: read.row_cursors[index].line_start
        for index, row in enumerate(read.rows)
        for call_id in check_results._tool_result_blocks([row], sidechain=sidechain)  # noqa: SLF001
    }
    for call_id, call in calls.items():
        if call.name == "Bash" and call_id in rewrites:
            input_data = json.loads(call.input_json)
            if input_data.get("command") != rewrites[call_id]:
                rewritten.append(call_id)
            calls[call_id] = replace(
                call,
                input_json=json.dumps({**input_data, "command": rewrites[call_id]}),
                input_offset=read.row_cursors[rewrite_rows[call_id]].line_start,
            )
    calls.update(
        {
            call.call_id: replace(
                call,
                position=(read.row_cursors[positions[call.call_id]].line_start, number),
                input_offset=read.row_cursors[
                    rewrite_rows.get(call.call_id, positions[call.call_id])
                ].line_start,
            )
            for number, call in enumerate(_pending_calls(read.rows, stream))
        }
    )
    pending: list[PendingCall] = []
    entries: list[SourceEntry] = []
    # A repeat already has a position. Schedule its comparison at the first result
    # so a deadline cannot accept that result while giving back a later duplicate.
    positions.update((key, result_rows[key]) for key in read.repeats if key in result_rows)
    groups = _tool_groups(calls, positions, result_rows, rewrite_rows, pending)
    ordered = sorted(groups)
    cut = len(read.rows)
    classified: list[PendingCall] = []
    for number, row in enumerate(ordered):
        # Classification shares the read's clock. The first row always classifies so every page
        # moves forward; at a later row the frontier moves back before it, so its call and any
        # result already read are read again rather than lost. An earlier page's call is carried.
        if number and time.monotonic() >= budget.deadline:
            cut = row
            _cut(read, row)
            pending.extend(
                carried.get(call.call_id, call)
                for later in ordered[number:]
                for call in groups[later]
                if call.call_id not in positions
            )
            break
        for call in groups[row]:
            if call.call_id in read.repeats:
                # The original position and result still stand unless the new result
                # classifies differently under the command that actually ran.
                if (
                    call.call_id in results
                    and _outline_outcome(
                        _classify(
                            read,
                            carried.get(call.call_id, call),
                            results,
                            -1,
                            sid,
                            session_dir,
                            declared,
                        )
                    )
                    != read.repeats[call.call_id]
                ):
                    raise _OutlineRestartError("outline_call_filter", fresh_only=True)
                continue
            first_entry = len(entries)
            entries.extend(
                _classify(
                    read, call, results, positions.get(call.call_id, -1), sid, session_dir, declared
                )
            )
            _outline_track_call(
                read,
                call,
                entries[first_entry:],
                results,
                positions.get(call.call_id, -1),
                sid,
                session_dir,
                declared,
            )
            read.replacements.append(
                (call.fact_ids, tuple(e.fact_id for e in entries[first_entry:]))
            )
            observed = max(
                call.input_offset, call.position[0], result_offsets.get(call.call_id, -1)
            )
            read.replacement_observations.append(observed)
            read.fact_observations.update(
                (entry.fact_id, observed) for entry in entries[first_entry:]
            )
            read.fact_positions.update(
                (entry.fact_id, (*call.position, index))
                for index, entry in enumerate(entries[first_entry:])
            )
            resolved = replace(call, fact_ids=tuple(e.fact_id for e in entries[first_entry:]))
            if call.call_id not in results:
                pending.append(resolved)
            else:
                classified.append(resolved)
    # Parallel calls are written as call, call, result, result, so a cut can land between a call and
    # its result. The result row is given back and read again, and `result_calls` leaves its id
    # out, so the call stays pending rather than resolved: the next read would otherwise meet that
    # result for a call the checkpoint no longer holds and start over on every growth.
    pending.extend(call for call in classified if result_rows.get(call.call_id, 0) >= cut)
    read.result_calls = tuple(
        dict.fromkeys(
            (
                *(call_id for call_id in results if result_rows.get(call_id, 0) < cut),
                *(
                    call_id
                    for call_id in rewritten
                    if call_id not in results and rewrite_rows[call_id] < cut
                ),
            )
        )
    )
    return entries, pending


def _metadata(
    cursor: SourceCursor,
    entries: tuple[SourceEntry, ...],
    parent: _StreamRead,
    result_calls: tuple[tuple[str, str], ...] = (),
) -> SourceSnapshot:
    subjects = {subject: (fact_id, value) for subject, fact_id, value in cursor.subjects}
    subjects.update(
        {e.subject: (e.fact_id, e.result or e.fingerprint) for e in entries if e.subject}
    )
    seen = {fact_id: (fingerprint, at) for fact_id, fingerprint, at in cursor.seen}
    seen.update({e.fact_id: (e.fingerprint, e.at) for e in entries})
    all_entries = tuple((fact_id, *value) for fact_id, value in seen.items())
    messages = tuple(
        dict.fromkeys(
            (*cursor.message_ids, *(e.fact_id for e in entries if e.kind in {"person", "agent"}))
        )
    )
    cursor = replace(
        cursor,
        seen=all_entries,
        subjects=tuple((subject, *value) for subject, value in subjects.items()),
        message_ids=messages,
    )
    return SourceSnapshot(
        parent.cursor.stamp,
        parent.cursor.end_offset,
        parent.cursor.boundary_digest,
        all_entries,
        MappingProxyType(subjects),
        tuple(call.call_id for call in cursor.pending),
        cursor,
        messages,
        tuple(parent.boundaries),
        parent.verified,
        result_calls,
    )


def _stale(path: str, harness: str, sid: str, error: _SourceChangedError) -> SourcePage:
    # A refused cursor still returns enough metadata for compare to distinguish shrink/replacement.
    try:
        stamp = _stamp(os.stat(path))
    except OSError:
        return SourcePage("stale", harness, sid)
    cursor = SourceCursor(
        record_pages._identity(path, harness, sid),  # noqa: SLF001
        (StreamCursor("parent", stamp),),
    )
    parent = _StreamRead(cursor.streams[0], 0)
    parent.verified = error.verified
    return SourcePage("stale", harness, sid, snapshot=_metadata(cursor, (), parent))


def _summary_head(
    config: RuntimeConfig, path: str, budget: _Budget
) -> tuple[tuple[str, float | None], Stamp, bool]:
    """The canonical head fields, using one job-metered pass over the same bounded chunks.

    Unlike the ordinary head helpers, a clipped allowance cannot certify missing metadata.
    No source record escapes this scan; the caller retains only directory, time and version.
    """
    cwd, start = "", None
    with runtime_io._open_binary(path, follow_links=True) as handle:  # noqa: SLF001
        stamp = _stamp(os.fstat(handle.fileno()))
        for _ in range(config.claude_cwd_scan_lines):
            if budget.reason is not None:
                return (cwd, start), stamp, False
            raw = budget.line(handle, config.claude_cwd_line_bytes)
            if not raw:
                break
            if (
                len(raw) < config.claude_cwd_line_bytes
                and not raw.endswith(b"\n")
                and handle.tell() < stamp[2]
            ):
                return (cwd, start), stamp, False
            try:
                row = records.as_dict(json.loads(raw.decode("utf-8", "replace")))
            except ValueError:
                continue
            if not cwd and isinstance(row.get("cwd"), str):
                cwd = row["cwd"]
            if start is None:
                start = records.parse_ts(row.get("timestamp"))
            if cwd and start is not None:
                break
        if _stamp(os.stat(path)) != stamp:
            raise _SourceChangedError
    return (cwd, start), stamp, True


def _validate_prefix_stream(
    path: str, _harness: str, old: StreamCursor, budget: _Budget, *, replaying: bool = False
) -> StreamCursor:
    with runtime_io._open_binary(path, follow_links=old.stream == "parent") as source:  # noqa: SLF001
        stamp = _stamp(os.fstat(source.fileno()))
        if replaying and stamp != old.stamp:
            raise _SourceChangedError
        if stamp[:2] != old.stamp[:2] or stamp[2] < old.stamp[2]:
            raise _SourceChangedError
        if old.verify_hash is not None and stamp != old.stamp:
            raise _SourceChangedError
        if stamp[2] == old.stamp[2] and stamp[3] != old.stamp[3]:
            boundary = _verify(source, old, budget)
            if boundary is not None and boundary != old.boundary_digest:
                raise _SourceChangedError((old.end_offset, boundary))
            raise _SourceChangedError
        if stamp != old.stamp and old.prefix_hash is not None:
            old = replace(old, stamp=stamp, verify_offset=old.prefix_start, verify_hash=_LineHash())
        old = _validate_prefix_bytes(source, old, budget)
        if _stamp(os.stat(path)) != stamp:
            raise _SourceChangedError
        return old


def _validate_prefix_bytes(source: BinaryIO, old: StreamCursor, budget: _Budget) -> StreamCursor:
    if old.verify_hash is None:
        return old
    source.seek(old.verify_offset)
    while old.verify_offset < old.offset and budget.reason is None:
        raw = budget.line(source, min(64 * 1024, old.offset - old.verify_offset))
        if not raw:
            if budget.reason is not None:
                break  # type: ignore[unreachable]  # The budget can expire during the read.
            raise _SourceChangedError
        old = replace(
            old, verify_offset=old.verify_offset + len(raw), verify_hash=old.verify_hash.add(raw)
        )
    if old.verify_offset == old.offset:
        if (
            old.verify_hash is None
            or old.prefix_hash is None
            or old.verify_hash.digest() != old.prefix_hash.digest()
        ):
            raise _SourceChangedError
        old = replace(old, verify_hash=None, verify_offset=0)
    return old


def _validate_prefixes(
    path: str, harness: str, cursor: SourceCursor, budget: _Budget, children: list[str]
) -> tuple[SourceCursor, bool]:
    """Validate changed streams incrementally before releasing any new facts."""
    paths = {"parent": path}
    paths.update((_child_stream(path, child), child) for child in children)
    if cursor.replaying and set(paths) != {stream.stream for stream in cursor.streams}:
        raise _SourceChangedError
    streams = []
    for old in cursor.streams:
        if old.stream not in paths:
            raise _SourceChangedError
        if cursor.replaying:
            streams.append(
                _validate_prefix_stream(paths[old.stream], harness, old, budget, replaying=True)
            )
        else:
            streams.append(_validate_prefix_stream(paths[old.stream], harness, old, budget))
    for stream in streams:
        if _stamp(os.stat(paths[stream.stream])) != stream.stamp:
            raise _SourceChangedError
    return replace(cursor, streams=tuple(streams)), any(s.verify_hash is not None for s in streams)


def _validation_page(cursor: SourceCursor, harness: str, sid: str, budget: _Budget) -> SourcePage:
    parent = _StreamRead(cursor.streams[0], cursor.streams[0].end_offset)
    metadata = _metadata(cursor, (), parent)
    unread = tuple(
        UnreadRegion(stream.end_offset, stream.stamp[2], "verification", stream.stream)
        for stream in cursor.streams
        if stream.verify_hash is not None
    )
    coverage = SourceCoverage(
        False,
        None,
        parent.start,
        parent.cursor.end_offset,
        unread,
        "read" if harness == "claude" else "not_read",
        "read" if harness == "claude" else "not_admitted",
        _CODEX_NOTES if harness == "codex" else (),
    )
    return SourcePage(
        "ok", harness, sid, (), coverage, metadata.cursor, metadata, bytes_read=budget.used
    )


_SOURCE_WITHDRAWAL_LIMIT = 512
_SOURCE_WITHDRAWAL_BYTES = 64 * 1024


def _verify_replay_generation(after: SourceCursor | None, streams: list[_StreamRead]) -> None:
    if (
        after
        and after.replaying
        and tuple((s.cursor.stream, s.cursor.stamp) for s in streams)
        != tuple((s.stream, s.stamp) for s in after.streams)
    ):
        raise _SourceChangedError


def _classification_page(
    page: SourcePage, after: SourceCursor | None, written: set[str]
) -> SourcePage:
    """Invalidate an obsolete generic prefix and replay with bounded, word-free context."""
    if page.snapshot is None or page.coverage is None:
        return page
    if len(written) > _SOURCE_WITHDRAWAL_LIMIT or sum(len(w.encode()) for w in written) > (
        _SOURCE_WITHDRAWAL_BYTES
    ):
        return replace(
            page,
            state="limited",
            entries=(),
            next=None,
            snapshot=None,
            coverage=replace(
                page.coverage,
                complete=False,
                unread=(*page.coverage.unread, UnreadRegion(0, 0, "classification_state_limit")),
            ),
            replacements=(),
            positions=(),
            observations=(),
            replacement_observations=(),
            reset=True,
        )
    cursor = replace(
        page.snapshot.cursor,
        withdrawals=frozenset(written),
        replaying=bool(after and after.replaying and page.next is not None),
    )
    if after and written != set(after.withdrawals) and any(s.offset for s in after.streams):
        cursor = SourceCursor(
            cursor.identity,
            tuple(StreamCursor(s.stream, s.stamp) for s in cursor.streams),
            session_dir=cursor.session_dir,
            listing_writes=cursor.listing_writes,
            withdrawals=frozenset(written),
            replaying=True,
        )
        metadata = _metadata(cursor, (), _StreamRead(cursor.streams[0], 0))
        return SourcePage(
            "ok",
            page.harness,
            page.sid,
            coverage=replace(
                page.coverage,
                complete=False,
                starts_at=None,
                start_offset=0,
                end_offset=0,
                unread=(UnreadRegion(0, 0, "classification_pending"),),
            ),
            next=metadata.cursor,
            snapshot=metadata,
            reset=True,
        )
    return replace(
        page,
        snapshot=replace(page.snapshot, cursor=cursor),
        next=cursor if page.next is not None else None,
    )


def read(  # noqa: PLR0913 - existing reader inputs plus opt-in summary classification context
    config: RuntimeConfig,
    path: str,
    harness: str,
    sid: str,
    *,
    after: SourceCursor | None = None,
    newest: bool = False,
    max_bytes: int | None = None,
    deadline: float | None = None,
    observed_writes: set[str] | None = None,
    known_head: tuple[str, float | None] | None = None,
) -> SourcePage:
    """Read owned streams in one allowance; optionally carry canonical withdrawal names.

    Generic callers must clear accumulated facts when `reset` is true, then continue `next`.
    A later recorded declaration write restarts classification under the union of withdrawals;
    every replay read spends this call's byte/time allowance. `limited` stops without a complete
    result when classification metadata exceeds its cap. The opt-in `observed_writes` sink
    leaves reconciliation to its collecting caller instead, preserving the summary contract.
    """
    if harness not in record_pages.HARNESSES:
        return SourcePage("unsupported", harness, sid, notes=("no paged record for this harness",))
    now = time.monotonic()
    end = now + config.session_source_page_max_seconds if deadline is None else deadline
    budget = _Budget(
        max(0, config.session_source_page_max_bytes if max_bytes is None else max_bytes),
        end,
        now + max(0.0, end - now) * (1 - config.session_source_classify_share),
    )
    identity = record_pages._identity(path, harness, sid)  # noqa: SLF001
    if after and (after.identity != identity or not after.streams):
        return SourcePage("stale", harness, sid)
    try:
        admitted_children = (
            claude_checks._admitted_subagent_paths(path, None)  # noqa: SLF001
            if after and observed_writes is None and harness == "claude"
            else None
        )
        if after and observed_writes is None:
            after, validating = _validate_prefixes(
                path, harness, after, budget, admitted_children or []
            )
            if validating:
                return _validation_page(after, harness, sid, budget)
        old = {stream.stream: stream for stream in after.streams} if after else {}
        parent = _read_stream(
            config,
            path,
            "parent",
            harness,
            sid,
            budget,
            old.get("parent"),
            newest=newest,
            track_prefix=observed_writes is None,
        )
        parent.known_head = known_head
        children, unread = _read_children(
            config,
            path,
            harness,
            sid,
            budget,
            old,
            newest=newest,
            track_prefix=observed_writes is None,
            admitted=admitted_children,
        )
        _verify_replay_generation(after, [parent, *children])
        written = (
            set(after.withdrawals if after else ()) if observed_writes is None else observed_writes
        )
        page = _finish(
            config,
            path,
            harness,
            sid,
            [parent, *children],
            unread,
            after,
            budget,
            observed_writes=written,
        )
        return replace(
            _classification_page(page, after, written) if observed_writes is None else page,
            bytes_read=budget.used,
        )
    except _SourceChangedError as error:
        return replace(_stale(path, harness, sid, error), bytes_read=budget.used)
    except OSError:
        return SourcePage("stale" if after else "unavailable", harness, sid, bytes_read=budget.used)


def _child_stream(path: str, child: str) -> str:
    subagents = os.path.join(path[: -len(".jsonl")], "subagents")
    return os.path.splitext(os.path.relpath(child, subagents))[0].replace(os.sep, "/")


def _read_children(  # noqa: PLR0913 - stream context and shared inventory
    config: RuntimeConfig,
    path: str,
    harness: str,
    sid: str,
    budget: _Budget,
    old: dict[str, StreamCursor],
    *,
    newest: bool,
    track_prefix: bool = False,
    admitted: list[str] | None = None,
) -> tuple[list[_StreamRead], list[UnreadRegion]]:
    streams: list[_StreamRead] = []
    unread: list[UnreadRegion] = []
    children = (
        (
            admitted if admitted is not None else claude_checks._admitted_subagent_paths(path, None)  # noqa: SLF001
        )
        if harness == "claude"
        else []
    )
    for child in sorted(children):
        # Admission accepts `subagents/` and `subagents/workflows/<wf>/`, so one agent id can
        # appear twice; the relative path keeps their fact ids and cursors apart.
        stream = _child_stream(path, child)
        try:
            child_read = _read_stream(
                config,
                child,
                stream,
                harness,
                sid,
                budget,
                old.get(stream),
                newest=newest,
                track_prefix=track_prefix,
            )
            streams.append(child_read)
            if not child_read.rows and child_read.cursor.end_offset < child_read.cursor.stamp[2]:
                unread.append(
                    UnreadRegion(
                        child_read.start,
                        child_read.cursor.stamp[2],
                        "unreadable_subagent",
                        stream,
                    )
                )
        except OSError:
            unread.append(UnreadRegion(0, 0, "unreadable_subagent", stream))
    return streams, unread


def _assert_unchanged(streams: list[_StreamRead]) -> None:
    for stream in streams:
        if _stamp(os.stat(stream.path)) != stream.cursor.stamp:
            raise _SourceChangedError


def _finish(  # noqa: PLR0913 - existing reader inputs plus opt-in outline tracking
    config: RuntimeConfig,
    path: str,
    harness: str,
    sid: str,
    streams: list[_StreamRead],
    unread: list[UnreadRegion],
    after: SourceCursor | None,
    budget: _Budget,
    *,
    outline: bool = False,
    observed_writes: set[str] | None = None,
) -> SourcePage:
    parent = streams[0]
    known_head = parent.known_head
    identity = record_pages._identity(path, harness, sid)  # noqa: SLF001
    # The transcript head's directory, as the published tool report resolves written paths, since
    # a newest window may begin after a `cd`. `claude_checks._session_directory` cites the ruling.
    session_dir = after.session_dir if after else ""
    if known_head is not None:
        session_dir = known_head[0]
    elif not session_dir and harness == "claude":
        session_dir = claude_checks._session_directory(config, path, parent.rows)  # noqa: SLF001
    pending: list[PendingCall] = []
    groups = []
    regions: list[UnreadRegion] = []
    # The project's own check scripts, from the same read a published fact uses. A page holds only
    # its own rows, so a write on an earlier page is seen by the work tree's bytes alone.
    if outline:
        observed_writes = set()
    declared = (
        declared_scripts._declared_scripts(  # noqa: SLF001
            config,
            path,
            session_dir,
            parent.rows,
            [stream.rows for stream in streams[1:]],
            prior_writes=(after.listing_writes if after else frozenset())
            | (after.withdrawals if after else frozenset())
            | frozenset(observed_writes or ()),
            known_start=(known_head[1],) if known_head is not None else None,
            observed_writes=observed_writes,
        )
        if harness == "claude"
        else None
    )
    for stream_read in streams:
        stream_read.outline = outline
        # Parent head fallback can resolve after a child or earlier zero-emission call. Keep
        # only verified call locators until that canonical classification context is known.
        stream_read.head_pending = outline and (
            known_head is None or not known_head[0] or known_head[1] is None
        )
        stream_read.withdrawals = frozenset(observed_writes or ())
        tools, held = (
            _tools(stream_read, after.pending if after else (), sid, session_dir, budget, declared)
            if harness == "claude"
            else ([], [])
        )
        regions.extend(stream_read.unread)
        pending.extend(held)
        # Preserve a stream's physical order, even when its clock goes backwards. Only the
        # inter-stream merge uses call time, with the parent's next entry first at a tie.
        if stream_read.cursor.stream == "parent":
            groups.append(_in_file_order(stream_read, tools))
        else:
            groups.append(tools)
    retained_streams = {stream.cursor.stream for stream in streams}
    if after and any(stream.stream not in retained_streams for stream in after.streams):
        raise _SourceChangedError
    pending.extend(
        call for call in (after.pending if after else ()) if call.stream not in retained_streams
    )
    unread = [*regions, *unread]
    entries = tuple(heapq.merge(*groups, key=lambda entry: entry.at))
    # Nothing inside a turn the reader's typed Compass command opened is a summary's to cite or
    # the outline's to group: what the agent ran and repeated there is Compass's answer.
    turns = compass_turns.spans(path) if harness == "claude" else ()
    if turns:
        entries = tuple(
            entry
            for entry in entries
            if entry.kind == "person" or not compass_turns.within(turns, entry.at)
        )
    cursor = SourceCursor(
        identity,
        tuple(s.cursor for s in streams),
        tuple(pending),
        session_dir,
        after.seen if after else (),
        after.subjects if after else (),
        after.message_ids if after else (),
        (declared.listing_writes if declared else frozenset())
        | (after.listing_writes if after else frozenset()),
    )
    notes = _CODEX_NOTES if harness == "codex" else ()
    coverage = SourceCoverage(
        not unread and all(stream.start == 0 for stream in streams),
        entries[0].fact_id if entries and (unread or parent.start) else None,
        parent.start,
        parent.cursor.end_offset,
        tuple(unread),
        "read" if harness == "claude" else "not_read",
        "read" if harness == "claude" else "not_admitted",
        notes,
    )
    # A held partial line at the end is not more to read now; `snapshot.cursor` resumes it.
    continuation = any(s.cursor.offset < s.cursor.stamp[2] for s in streams)
    _assert_unchanged(streams)
    metadata = _metadata(
        cursor,
        entries,
        parent,
        tuple(
            (stream.cursor.stream, call_id) for stream in streams for call_id in stream.result_calls
        ),
    )
    entry_ids = {entry.fact_id for entry in entries}
    return SourcePage(
        "ok",
        harness,
        sid,
        entries,
        coverage,
        metadata.cursor if continuation else None,
        metadata,
        replacements=tuple(
            replacement
            for stream in streams
            for replacement in stream.replacements
            if replacement[0]
        ),
        positions=tuple(
            (fact_id, position)
            for stream in streams
            for fact_id, position in stream.fact_positions.items()
            if fact_id in entry_ids
        ),
        observations=tuple(
            (fact_id, observed)
            for stream in streams
            for fact_id, observed in stream.fact_observations.items()
            if fact_id in entry_ids
        ),
        replacement_observations=tuple(
            observed
            for stream in streams
            for replacement, observed in zip(
                stream.replacements, stream.replacement_observations, strict=True
            )
            if replacement[0]
        ),
        head_fallback=(
            next((row["cwd"] for row in parent.rows if isinstance(row.get("cwd"), str)), None),
            record_text._oldest_at(parent.rows),  # noqa: SLF001
        )
        if observed_writes is not None and not outline
        else (None, None),
    )


def _in_file_order(read: _StreamRead, tools: list[SourceEntry]) -> list[SourceEntry]:
    # Timestamps can tie or run backwards; the record's physical position orders its facts.
    order = {**read.message_order, **read.tool_order}
    return sorted([*read.messages, *tools], key=lambda entry: order.get(entry.fact_id, -1))


def snapshot(page: SourcePage) -> SourceSnapshot | None:
    return page.snapshot


def _physical_change(previous: SourceSnapshot, current: SourceSnapshot) -> str | None:
    if current.stamp[:2] != previous.stamp[:2]:
        return "replaced"
    if current.stamp[2] < previous.end_offset:
        return "truncated"
    boundary = dict(current.boundaries).get(previous.end_offset)
    if current.verified_boundary and current.verified_boundary[0] == previous.end_offset:
        boundary = current.verified_boundary[1]
    if boundary is not None and boundary != previous.boundary_digest:
        return "replaced"
    return None


def compare(previous: SourceSnapshot, page: SourcePage) -> SourceChange:
    """Compare a full re-read or just its continuation, without treating display ranks as keys."""
    current = page.snapshot
    if current is None:
        raise ValueError("comparison requires a readable source snapshot")
    physical = _physical_change(previous, current)
    if physical is not None:
        return SourceChange(physical)
    if page.state != "ok":
        raise ValueError("restart a stale source before comparing its content")
    return _content_change(previous, page, current)


def _content_change(
    previous: SourceSnapshot, page: SourcePage, current: SourceSnapshot
) -> SourceChange:
    known = {fact_id: (fingerprint, at) for fact_id, fingerprint, at in previous.entries}
    newest_message = max(
        (at for fact_id, _fp, at in previous.entries if fact_id in previous.message_ids),
        default=float("-inf"),
    )
    resolved = set(current.result_calls)
    pending_ids = {fact_id for call in previous.cursor.pending for fact_id in call.fact_ids}
    changed: list[tuple[str, str]] = [
        (fact_id, "check_result")
        for call in previous.cursor.pending
        if (call.stream, call.call_id) in resolved
        for fact_id in call.fact_ids
    ]
    if page.coverage is not None and page.coverage.complete:
        # A whole read lists every check the call yields now. A carried call's fact that is not
        # among them was read from a command a hook has since rewritten to another title.
        listed = {entry.fact_id for entry in page.entries}
        changed.extend(
            (fact_id, "check_result")
            for call in previous.cursor.pending
            for fact_id in call.fact_ids
            if fact_id not in listed
        )
    appended = []
    for entry in page.entries:
        old = known.get(entry.fact_id)
        if old is not None and old[0] != entry.fingerprint:
            changed.append(
                (entry.fact_id, "check_result" if entry.fact_id in pending_ids else "content")
            )
        if old is not None:
            continue
        appended.append(entry.fact_id)
        subject = previous.subjects.get(entry.subject or "")
        if subject and subject[0] != entry.fact_id:
            if entry.kind == "file":
                changed.append((subject[0], "file_rewritten"))
            elif entry.result != subject[1]:
                changed.append((subject[0], "check_result"))
        if entry.kind in {"person", "agent"} and entry.at < newest_message:
            changed.append((entry.fact_id, "reordered"))
    return SourceChange(
        "changed_earlier" if changed else "appended" if appended else "unchanged",
        tuple(dict.fromkeys(changed)),
        tuple(appended),
    )
