"""The outline's bounded pass over one session file, and the checkpoint that continues it."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import time
from bisect import bisect_right
from dataclasses import asdict, dataclass, field, replace
from typing import TYPE_CHECKING, Any

from . import check_results, record_pages, records, session_source, tool_entries
from . import io as runtime_io
from .session_source import (
    _CODEX_NOTES,
    _Budget,
    _LineHash,
    _OutlineRestartError,
    _SourceChangedError,
    _StreamRead,
)

if TYPE_CHECKING:
    from collections.abc import Iterable
    from typing import BinaryIO

    from .config import RuntimeConfig


@dataclass(frozen=True)
class _OutlineLine:
    start: int
    end: int
    digest: str


@dataclass(frozen=True)
class _OutlineCall:
    call_id: str
    line: _OutlineLine
    rewrite: _OutlineLine | None
    position: tuple[int, int]
    fact_ids: tuple[str, ...]
    result: _OutlineLine | None = None
    revision: int = 0
    needs_replay: bool = False
    evidence: tuple[str, str, str] | None = None


@dataclass(frozen=True)
class _OutlineFrontier:
    offset: int
    end_offset: int
    boundary_start: int
    boundary_digest: str
    line_start: int
    line_hash: _LineHash = field(default_factory=_LineHash)
    discarding: bool = False
    # SHA-256 state of every byte consumed from the stream's forward range up to `offset`.
    prefix: _LineHash = field(default_factory=_LineHash, repr=False)


@dataclass(frozen=True)
class _OutlineRange:
    """A consumed interval and the SHA-256 state of exactly the bytes the reader parsed in it."""

    start: int
    end: int
    hash: _LineHash = field(default_factory=_LineHash, repr=False)


@dataclass(frozen=True)
class _OutlineVerify:
    """Confirmation progress, good only for the stamp it was made under."""

    stamp: session_source.Stamp
    index: int
    offset: int
    hash: _LineHash = field(default_factory=_LineHash, repr=False)


@dataclass(frozen=True)
class OutlineCheckpoint:
    """Bounded stream locators and child inventory, without classifier inputs or generic cursors.

    A caller must keep its transient source page separate from retained outline state.
    """

    identity: str
    stamp: session_source.Stamp
    calls: tuple[_OutlineCall, ...]
    frontier: _OutlineFrontier | None = None
    gaps: tuple[session_source.UnreadRegion, ...] = ()
    head: tuple[str, float | None] = ("", None)
    listing_writes: tuple[str, ...] = ()
    stopped: bool = False
    head_unknown: bool = False
    accepted: tuple[tuple[int, int], ...] = ()
    stream: str = "parent"
    children: tuple[tuple[str, OutlineCheckpoint], ...] = ()
    inventory: tuple[tuple[str, session_source.Stamp | None], ...] = ()
    next_stream: int = 0
    withdrawals: tuple[str, ...] = ()
    dependencies: tuple[_OutlineCall, ...] = ()
    resolved: tuple[_OutlineCall, ...] = ()
    replay: tuple[tuple[str, str], ...] = ()
    classification_revision: int = 0
    dependency_limited: bool = False
    # Consumed intervals with a digest each; at most `_OUTLINE_RANGE_LIMIT`.
    ranges: tuple[_OutlineRange, ...] = ()
    # The stamp under which every consumed byte was last parsed or hashed with that stamp holding.
    confirmed: session_source.Stamp | None = None
    verify: _OutlineVerify | None = None
    # Read from zero after a row named an earlier resolved call: every stamp change restarts it
    # until it completes once. Held by the main record's checkpoint.
    fresh_only: bool = False
    # Fixed-size filters of the call ids consumed before and since the latest resume point, held
    # as integers so no raw bytes enter the retained graph; `getsizeof` charges their 32 KiB. The
    # main record's checkpoint alone holds them: a copy on every helper was charged per helper.
    calls_before: int = field(default=0, repr=False, compare=False)
    calls_since: int = field(default=0, repr=False, compare=False)

    @property
    def read_through(self) -> bool:
        """Every byte under the current stamp was parsed, whether or not it is confirmed yet."""
        return (
            self.frontier is not None
            and self.frontier.end_offset == self.stamp[2]
            and not self.gaps
        )

    @property
    def parent_complete(self) -> bool:
        return self.read_through and self.confirmed == self.stamp

    @property
    def complete(self) -> bool:
        return (
            not self.replay
            and not self.dependency_limited
            and self.parent_complete
            and all(child.parent_complete for _, child in self.children)
        )

    @property
    def confirming(self) -> bool:
        """Some stream's consumed bytes still await their hash under its current stamp."""
        return not self.dependency_limited and any(
            current.frontier is not None
            and current.confirmed != current.stamp
            and not current.stopped
            for current in (self, *(child for _, child in self.children))
        )

    @property
    def done(self) -> bool:
        return self.dependency_limited or (
            not self.replay
            and all(
                current.stopped
                or (current.frontier is not None and current.frontier.offset == current.stamp[2])
                for current in (self, *(child for _, child in self.children))
            )
        )


_OUTLINE_PENDING_LIMIT = 256
_OUTLINE_RESOLVED_LIMIT = 256
_OUTLINE_CHECKPOINT_BYTES = 8 * 1024 * 1024
_OUTLINE_STREAM_LIMIT = 512
_OUTLINE_DEPENDENCY_LIMIT = 4096
_OUTLINE_RANGE_LIMIT = 4
_CALL_FILTER_BYTES = 32 * 1024
_CALL_FILTER_HASHES = 5


def _outline_call_offset(call: _OutlineCall) -> int:
    return max(line.start for line in (call.line, call.rewrite, call.result) if line is not None)


def _outline_locator(read: _StreamRead, row: int) -> _OutlineLine:
    start = read.row_cursors[row].line_start
    index = bisect_right(read.boundaries, start, key=lambda boundary: boundary[0])
    end, digest = read.boundaries[index]
    return _OutlineLine(start, end, digest)


def _outline_latest(
    read: _StreamRead, row: int | None, old: _OutlineLine | None
) -> _OutlineLine | None:
    # The forward scan can still be behind a row seen in the newest window.
    if row is None or (old is not None and old.start >= read.row_cursors[row].line_start):
        return old
    return _outline_locator(read, row)


def _outline_call_history(
    read: _StreamRead,
    after: OutlineCheckpoint | None,
    pending: tuple[session_source.PendingCall, ...],
    *,
    newest: bool,
) -> tuple[tuple[_OutlineCall, ...], tuple[_OutlineCall, ...], tuple[_OutlineCall, ...]]:
    positions, results, rewrites = session_source._rows_of(  # noqa: SLF001
        read.rows, read.cursor.stream != "parent", latest=True
    )
    unfinished = newest or read.cursor.end_offset < read.cursor.stamp[2]
    calls = {call.call_id: call for call in after.calls} if after else {}
    resolved = {call.call_id: call for call in after.resolved} if after else {}
    dependencies = {call.call_id: call for call in after.dependencies} if after else {}
    classified = {call.call_id: call for call in pending}
    classified.update(read.classified)
    for key in dict.fromkeys((*classified, *results, *rewrites)):
        if key in read.repeats:
            continue
        old = dependencies.pop(key, None) or resolved.pop(key, None) or calls.pop(key, None)
        call = classified.get(key)
        history = [item for item in (old, call) if item is not None]
        if not history:
            continue
        row = positions.get(key)
        line = _outline_latest(read, row, old.line if old else None)
        if line is None:
            raise _SourceChangedError
        rewrite = _outline_latest(read, rewrites.get(key), old.rewrite if old else None)
        result = _outline_latest(read, results.get(key), old.result if old else None)
        position = min(history, key=lambda item: item.position[0]).position
        # A forward page can end at the very call the preview already resolved.
        # Its earlier observation cannot displace the result, but a different
        # provisional title still needs replay to retire it.
        previewed = (
            old is not None
            and old.result is not None
            and old.result.start >= read.cursor.end_offset
            and call is not None
            and call.fact_ids == old.fact_ids
        )
        replay = old is not None and (
            (row is not None and read.row_cursors[row].line_start != old.line.start)
            or position != old.position
            or (old.result is not None and key not in results and not previewed)
            or (old.result is not None and rewrite != old.rewrite)
            or (old.revision > 0 and (rewrite != old.rewrite or result != old.result))
        )
        fact_ids = tuple(dict.fromkeys(fact for item in history for fact in item.fact_ids))
        held = _OutlineCall(
            key,
            line,
            rewrite,
            position,
            fact_ids,
            result,
            old.revision if old else 0,
            replay,
            read.evidence.get(key),
        )
        if replay or key in read.dependency_calls or key in read.dependency_ids:
            dependencies[key] = held
        elif result is None:
            calls[key] = held
        elif (
            call is not None
            and (call.name == "Bash" or call.name in tool_entries._CLAUDE_EDGES.write_tools)  # noqa: SLF001
        ):
            # Keep all locators through forward EOF for preview reconciliation.
            # Only recent calls need to survive for the next append.
            resolved[key] = held
    if len(calls) + sum(c.result is None for c in dependencies.values()) > _OUTLINE_PENDING_LIMIT:
        raise ValueError("outline_state_limit")
    if len(dependencies) > _OUTLINE_DEPENDENCY_LIMIT:
        raise ValueError("outline_dependency_limit")
    return (
        tuple(calls.values()),
        tuple(dependencies.values()),
        tuple(resolved.values())
        if unfinished
        else tuple(resolved.values())[-_OUTLINE_RESOLVED_LIMIT:],
    )


def _outline_checkpoint(
    path: str,
    harness: str,
    sid: str,
    read: _StreamRead,
    pending: tuple[session_source.PendingCall, ...],
    after: OutlineCheckpoint | None = None,
    *,
    newest: bool = False,
) -> OutlineCheckpoint:
    """Discard raw pending inputs while the canonical parser's line boundaries are available."""
    identity = record_pages._identity(path, harness, sid)  # noqa: SLF001
    if (
        after
        and (
            after.identity != identity
            or after.stamp != read.cursor.stamp
            or after.stream != read.cursor.stream
        )
    ) or (
        harness == "codex"
        and (
            pending or (after and (after.calls or after.head != ("", None) or after.listing_writes))
        )
    ):
        raise _SourceChangedError
    if len(pending) > _OUTLINE_PENDING_LIMIT:
        raise ValueError("outline_state_limit")
    if harness == "codex":
        return OutlineCheckpoint(identity, read.cursor.stamp, ())
    if any(call.stream != read.cursor.stream for call in pending):
        raise _SourceChangedError
    calls, dependencies, resolved = _outline_call_history(read, after, pending, newest=newest)
    checkpoint = OutlineCheckpoint(
        identity,
        read.cursor.stamp,
        calls,
        stream=read.cursor.stream,
        dependencies=dependencies,
        resolved=resolved,
        withdrawals=tuple(sorted(read.withdrawals)),
    )
    _outline_bound(checkpoint)
    return checkpoint


def _outline_metadata(checkpoint: OutlineCheckpoint) -> dict[str, Any]:
    # Hash state is fixed-size and opaque. Never deepcopy/serialize a hashlib object or raw input.
    frontier = checkpoint.frontier
    metadata = asdict(
        replace(
            checkpoint,
            frontier=None,
            children=(),
            ranges=(),
            verify=None,
            calls_before=0,
            calls_since=0,
        )
    )
    if frontier is not None:
        metadata["frontier"] = {
            "offset": frontier.offset,
            "end_offset": frontier.end_offset,
            "boundary_start": frontier.boundary_start,
            "boundary_digest": frontier.boundary_digest,
            "line_start": frontier.line_start,
            "line_hash": frontier.line_hash.digest(),
            "discarding": frontier.discarding,
            "prefix": frontier.prefix.digest(),
        }
    metadata["ranges"] = [(r.start, r.end, r.hash.digest()) for r in checkpoint.ranges]
    if checkpoint.verify is not None:
        verify = checkpoint.verify
        metadata["verify"] = (verify.stamp, verify.index, verify.offset, verify.hash.digest())
    # The filters are opaque; the checkpoint bound sees only their byte length. Their 32 KiB is
    # charged once, by the fact graph's `getsizeof`, on the main record's checkpoint.
    metadata["calls_before"] = (checkpoint.calls_before.bit_length() + 7) // 8
    metadata["calls_since"] = (checkpoint.calls_since.bit_length() + 7) // 8
    return metadata


def _outline_bound(checkpoint: OutlineCheckpoint) -> None:
    if len(checkpoint.children) + 1 > _OUTLINE_STREAM_LIMIT:
        raise ValueError("outline_stream_limit")
    size = len(json.dumps(_outline_metadata(checkpoint)).encode("utf-8"))
    for path, child in checkpoint.children:
        if child.children or child.inventory:
            raise ValueError("outline_state_limit")
        size += len(json.dumps((path, _outline_metadata(child))).encode("utf-8")) + 2
        if size > _OUTLINE_CHECKPOINT_BYTES:
            raise ValueError("outline_state_limit")
    if size > _OUTLINE_CHECKPOINT_BYTES:
        raise ValueError("outline_state_limit")


@dataclass
class _CallGuard:
    """The outline's two call-id filters; `before` is read only, `since` collects this refresh."""

    before: int
    since: int


def _call_guard(root: OutlineCheckpoint) -> _CallGuard:
    return _CallGuard(root.calls_before, root.calls_since)


def _filter_bits(stream: str, call_id: str) -> tuple[int, ...]:
    digest = hashlib.sha256(f"{stream}\0{call_id}".encode()).digest()
    size = _CALL_FILTER_BYTES * 8
    return tuple(
        int.from_bytes(digest[4 * n : 4 * n + 4], "big") % size for n in range(_CALL_FILTER_HASHES)
    )


def _filter_mask(ids: Iterable[tuple[str, str]]) -> int:
    bits = bytearray(_CALL_FILTER_BYTES)
    for stream, call_id in ids:
        for bit in _filter_bits(stream, call_id):
            bits[bit // 8] |= 1 << (bit % 8)
    return int.from_bytes(bits, "little")


def _filter_has(mask: int, stream: str, call_id: str) -> bool:
    return bool(mask) and all((mask >> bit) & 1 for bit in _filter_bits(stream, call_id))


def _outline_call_ids(rows: list[dict[str, Any]], sidechain: bool) -> set[str]:
    """Every call id these rows name: a call row (also a repeated one), a result or a rewrite."""
    ids: set[str] = set()
    for row in rows:
        ids.update(
            call_id
            for _at, _cwd, call_id, _name, _input, _worker in check_results._claude_tool_uses(  # noqa: SLF001
                [row], sidechain=sidechain
            )
        )
        ids.update(check_results._tool_result_blocks([row], sidechain=sidechain))  # noqa: SLF001
        ids.update(check_results._hook_rewritten_commands([row]))  # noqa: SLF001
    return ids


def _outline_guard(guard: _CallGuard, checkpoint: OutlineCheckpoint, read: _StreamRead) -> None:
    """Only a matching resolved call can disprove a filter hit. Compare results in _tools."""
    if not guard.before:
        return
    stream = read.cursor.stream
    ids = _outline_call_ids(read.rows, stream != "parent")
    held = {call.call_id for call in (*checkpoint.calls, *checkpoint.dependencies)}
    resolved = {call.call_id: call for call in checkpoint.resolved}
    calls = {call.call_id: call for call in session_source._pending_calls(read.rows, stream)}  # noqa: SLF001
    rewrites = check_results._hook_rewritten_commands(read.rows)  # noqa: SLF001
    for key in ids - held:
        if not _filter_has(guard.before, stream, key):
            continue
        old = resolved.get(key)
        if old is None or old.evidence is None:
            raise _OutlineRestartError("outline_call_filter", fresh_only=True)
        identity, command, outcome = old.evidence
        if key in rewrites and session_source._digest(rewrites[key]) != command:  # noqa: SLF001
            raise _OutlineRestartError("outline_call_filter", fresh_only=True)
        if key in calls:
            current, typed = session_source._outline_input(calls[key])  # noqa: SLF001
            if current != identity or (old.rewrite is None and typed != command):
                raise _OutlineRestartError("outline_call_filter", fresh_only=True)
        read.repeats[key] = outcome


def _outline_guard_record(guard: _CallGuard, read: _StreamRead) -> None:
    """Remember the call ids of the rows this refresh keeps.

    Run after `_finish`, which can give rows back (`_cut`) when classification reaches the
    deadline. A given-back row is read again next time, so recording it before the cut made the
    resumed read meet its own earlier ids and restart on every later write.
    """
    stream = read.cursor.stream
    ids = _outline_call_ids(read.rows, stream != "parent")
    guard.since |= _filter_mask((stream, call_id) for call_id in ids)


def _outline_forward_range(checkpoint: OutlineCheckpoint) -> _OutlineRange | None:
    frontier = checkpoint.frontier
    if frontier is None:
        return None
    return next((r for r in checkpoint.ranges if r.end == frontier.end_offset), None)


def _outline_merge_ranges(
    prior: tuple[_OutlineRange, ...], incoming: _OutlineRange | None
) -> tuple[_OutlineRange, ...]:
    merged = {r.start: r for r in prior}
    if incoming is not None and incoming.end > incoming.start:
        merged[incoming.start] = incoming
    ranges = sorted(merged.values(), key=lambda r: (r.start, r.end))
    # A range another one covers adds nothing to hash.
    ranges = [
        r
        for r in ranges
        if not any(o is not r and o.start <= r.start and r.end <= o.end for o in ranges)
    ]
    if len(ranges) > _OUTLINE_RANGE_LIMIT:
        raise _OutlineRestartError("outline_range_limit")
    return tuple(ranges)


def _outline_pending(
    path: str,
    harness: str,
    sid: str,
    checkpoint: OutlineCheckpoint,
    read: _StreamRead,
    budget: _Budget,
) -> tuple[session_source.PendingCall, ...] | None:
    """Rehydrate only calls touched by these rows; None means the shared budget cannot fit them.

    Budget exhaustion is retryable, not a permanent input gap. The future row-admission caller
    must reserve room or defer the triggering row, and must not classify it with missing input.
    """
    if (
        checkpoint.identity != record_pages._identity(path, harness, sid)  # noqa: SLF001
        or checkpoint.stamp != read.cursor.stamp
        or read.cursor.stream != checkpoint.stream
    ):
        raise _SourceChangedError
    calls, results, rewrites = session_source._rows_of(read.rows, checkpoint.stream != "parent")  # noqa: SLF001
    touched = (results.keys() | rewrites.keys()) - calls.keys()
    # A duplicate may repeat the typed command while the old hook still governs its result.
    touched.update(c.call_id for c in checkpoint.resolved if c.rewrite and c.call_id in results)
    available = {
        call.call_id: call
        for call in (*checkpoint.resolved, *checkpoint.calls, *checkpoint.dependencies)
    }
    # Resolved calls need their previous result too. Replay them together after
    # this page commits instead of treating a late rewrite as a new pending call.
    selected = [
        call
        for call in available.values()
        if call.call_id in touched and (call.result is None or call.call_id in results)
    ]
    if not selected:
        return ()
    lines = dict.fromkeys(
        line for call in selected for line in (call.line, call.rewrite) if line is not None
    )
    if sum(line.end - line.start for line in lines) > budget.available or budget.reason:
        return None
    rows = _outline_rows(
        path, harness, checkpoint.stamp, tuple(lines), budget, _stream=checkpoint.stream
    )
    if rows is None:
        return None
    pending = []
    for held in selected:
        source_rows = [rows[held.line]]
        if held.rewrite is not None:
            source_rows.append(rows[held.rewrite])
        parsed = {
            call.call_id: call
            for call in session_source._pending_calls(source_rows, checkpoint.stream)  # noqa: SLF001
        }
        if held.call_id not in parsed:
            raise _SourceChangedError
        pending.append(
            replace(
                parsed[held.call_id],
                position=held.position,
                fact_ids=held.fact_ids,
                input_offset=held.rewrite.start if held.rewrite else held.line.start,
            )
        )
    return tuple(pending)


def _outline_rows(
    path: str,
    _harness: str,
    stamp: session_source.Stamp,
    lines: tuple[_OutlineLine, ...],
    budget: _Budget,
    *,
    _stream: str = "parent",
) -> dict[_OutlineLine, dict[str, Any]] | None:
    """Read and verify selected input lines using the caller's remaining allowance."""
    rows: dict[_OutlineLine, dict[str, Any]] = {}
    with runtime_io._open_binary(path, follow_links=_stream == "parent") as source:  # noqa: SLF001
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or session_source._stamp(info) != stamp:  # noqa: SLF001
            raise _SourceChangedError
        for line in lines:
            source.seek(line.start)
            raw = bytearray()
            while len(raw) < line.end - line.start and budget.reason is None:
                chunk = budget.line(source, min(64 * 1024, line.end - line.start - len(raw)))
                if not chunk:
                    raise _SourceChangedError
                raw.extend(chunk)
            if len(raw) != line.end - line.start:
                return None
            if hashlib.sha256(raw).hexdigest() != line.digest:
                raise _SourceChangedError
            try:
                row = json.loads(raw)
            except (ValueError, RecursionError) as error:
                raise _SourceChangedError from error
            if not isinstance(row, dict):
                raise _SourceChangedError
            rows[line] = row
        if session_source._stamp(os.stat(path)) != stamp:  # noqa: SLF001
            raise _SourceChangedError
    return rows


def _outline_defer(read: _StreamRead, before: session_source.StreamCursor, row: int) -> None:
    if len(read.rows) > row:
        session_source._cut(read, row)  # noqa: SLF001
    read.cursor = before
    read.boundaries = [(end, digest) for end, digest in read.boundaries if end <= before.end_offset]
    read.unread = [region for region in read.unread if region.end_offset <= before.end_offset]


def _outline_scan(
    config: RuntimeConfig,
    source: BinaryIO,
    read: _StreamRead,
    checkpoint: OutlineCheckpoint,
    budget: _Budget,
    sid: str,
    harness: str,
) -> tuple[session_source.PendingCall, ...]:
    held: dict[str, session_source.PendingCall] = {}
    allowance = budget.used + budget.remaining
    while read.cursor.offset < read.cursor.stamp[2]:
        if budget.available <= 0 or time.monotonic() >= budget.scan_deadline:
            break
        before, row = read.cursor, len(read.rows)
        read.unread = [region for region in read.unread if region.reason not in {"bytes", "time"}]
        session_source._consume(config, source, read, budget, harness, sid, one_line=True)  # noqa: SLF001
        if read.cursor.fragment:
            if read.cursor.offset == read.cursor.stamp[2]:
                read.cursor = replace(read.cursor, fragment=b"")
            elif (
                before.end_offset == read.start
                and budget.reason == "bytes"
                and read.cursor.offset
                - read.cursor.line_start
                + (before.end_offset - before.boundary_start if before.boundary_digest else 0)
                >= allowance
            ):
                read.cursor = replace(read.cursor, fragment=b"", skipping=True)
            else:
                _outline_defer(read, before, row)
            break
        read.unread = [
            replace(region, reason="outline_line_limit")
            if region.reason == "oversized_line"
            else region
            for region in read.unread
        ]
        if harness == "codex":
            continue
        remaining = replace(
            checkpoint,
            calls=tuple(c for c in checkpoint.calls if c.call_id not in held),
            dependencies=tuple(c for c in checkpoint.dependencies if c.call_id not in held),
            resolved=tuple(c for c in checkpoint.resolved if c.call_id not in held),
        )
        pending = _outline_pending(read.path, harness, sid, remaining, read, budget)
        if pending is None:
            # A fresh poll needs the preceding boundary, this row and its touched source inputs.
            _calls, results, rewrites = session_source._rows_of(  # noqa: SLF001
                read.rows[row:], read.cursor.stream != "parent"
            )
            lines = {
                line
                for call in (*checkpoint.calls, *checkpoint.resolved, *checkpoint.dependencies)
                if call.call_id in results or (call.result is None and call.call_id in rewrites)
                for line in (call.line, call.rewrite)
                if line is not None
            }
            prior_boundary = (
                before.end_offset - before.boundary_start if before.boundary_digest else 0
            )
            minimum = (
                read.cursor.end_offset
                - before.end_offset
                + prior_boundary
                + sum(line.end - line.start for line in lines)
            )
            if budget.reason == "time" or minimum <= allowance:
                _outline_defer(read, before, row)
                break
            end = read.cursor
            _outline_defer(read, before, row)
            read.cursor = end
            read.unread.append(
                session_source.UnreadRegion(
                    before.end_offset, end.end_offset, "outline_input_limit", read.cursor.stream
                )
            )
        else:
            held.update((call.call_id, call) for call in pending)
    return tuple(held.values())


def _outline_parent_page(  # noqa: C901, PLR0913, PLR0915 - one page read carries the guard and the resumed ranges
    config: RuntimeConfig,
    path: str,
    sid: str,
    checkpoint: OutlineCheckpoint,
    budget: _Budget,
    *,
    newest: bool = False,
    harness: str = "claude",
    parent: tuple[str, OutlineCheckpoint] | None = None,
    guard: _CallGuard | None = None,
) -> tuple[session_source.SourcePage, OutlineCheckpoint]:
    """Read one native stream; a child supplies its real parent's classification context."""
    frontier = checkpoint.frontier
    forward = _outline_forward_range(checkpoint)
    if frontier is not None and forward is None and frontier.end_offset:
        raise _OutlineRestartError("outline_range_missing")
    old = (
        session_source.StreamCursor(
            checkpoint.stream,
            checkpoint.stamp,
            prefix_hash=_LineHash(),
            prefix_end=_LineHash(),
        )
        if frontier is None
        else session_source.StreamCursor(
            checkpoint.stream,
            checkpoint.stamp,
            offset=frontier.offset,
            end_offset=frontier.end_offset,
            boundary_start=frontier.boundary_start,
            boundary_digest=frontier.boundary_digest,
            line_start=frontier.line_start,
            line_hash=frontier.line_hash,
            skipping=frontier.discarding,
            prefix_hash=frontier.prefix,
            prefix_end=forward.hash if forward else _LineHash(),
            prefix_start=forward.start if forward else 0,
        )
    )
    with runtime_io._open_binary(path, follow_links=checkpoint.stream == "parent") as source:  # noqa: SLF001
        if session_source._stamp(os.fstat(source.fileno())) != checkpoint.stamp:  # noqa: SLF001
            raise _SourceChangedError
        verified: str | None
        if newest:
            read = _StreamRead(
                session_source.StreamCursor(
                    checkpoint.stream,
                    checkpoint.stamp,
                    prefix_hash=_LineHash(),
                    prefix_end=_LineHash(),
                ),
                0,
                path,
            )
            session_source._window_start(source, read, budget)  # noqa: SLF001
            old = read.cursor
            read.initial = old
            stopped, verified = False, ""
        else:
            boundary_bytes = old.end_offset - old.boundary_start
            allowance = budget.used + budget.remaining
            # Exhausting this poll's remainder is retryable. Refuse only when a whole poll cannot
            # verify the boundary and, while source remains, admit even one new byte.
            stopped = (
                checkpoint.stopped
                or boundary_bytes > allowance
                or (boundary_bytes == allowance and old.offset < old.stamp[2])
            )
            verified = None if stopped else session_source._verify(source, old, budget)  # noqa: SLF001
            if verified is not None and verified != old.boundary_digest:
                raise _SourceChangedError
            read = _StreamRead(old, old.end_offset, path, initial=old)
        pending = (
            _outline_scan(config, source, read, checkpoint, budget, sid, harness)
            if verified is not None
            else ()
        )
    if guard is not None and harness == "claude" and not newest:
        _outline_guard(guard, checkpoint, read)
    if stopped and not checkpoint.stopped:
        read.unread.append(
            session_source.UnreadRegion(
                old.end_offset, old.stamp[2], "outline_boundary_limit", checkpoint.stream
            )
        )
    head_unknown = (
        checkpoint.head_unknown
        or read.cursor.skipping
        or any(region.reason not in {"bytes", "time"} for region in read.unread)
    )
    first_gap = min(
        (region.start_offset for region in read.unread if region.reason not in {"bytes", "time"}),
        default=read.cursor.line_start if read.cursor.skipping else read.cursor.offset,
    )
    head_rows = [
        row
        for row, cursor in zip(read.rows, read.row_cursors, strict=True)
        if harness == "claude" and not checkpoint.head_unknown and cursor.line_start < first_gap
    ]
    head = (
        checkpoint.head[0]
        or next(
            (row["cwd"] for row in head_rows if isinstance(row.get("cwd"), str) and row["cwd"]), ""
        ),
        checkpoint.head[1]
        if checkpoint.head[1] is not None
        else next(
            (
                stamp
                for row in head_rows
                if (stamp := records.parse_ts(row.get("timestamp"))) is not None
            ),
            None,
        ),
    )
    transient = session_source.SourceCursor(
        checkpoint.identity,
        (old,),
        pending,
        head[0],
        listing_writes=frozenset(checkpoint.listing_writes) | frozenset(checkpoint.withdrawals),
    )
    read.known_head = head
    read.dependency_ids = frozenset(call.call_id for call in checkpoint.dependencies)
    if parent is None:
        page = session_source._finish(  # noqa: SLF001
            config, path, harness, sid, [read], [], transient, budget, outline=True
        )
    else:
        parent_path, parent_checkpoint = parent
        parent_read = _StreamRead(
            session_source.StreamCursor("parent", parent_checkpoint.stamp), 0, parent_path
        )
        parent_read.known_head = parent_checkpoint.head
        transient = replace(
            transient,
            session_dir=parent_checkpoint.head[0],
            listing_writes=frozenset(parent_checkpoint.listing_writes)
            | frozenset(checkpoint.listing_writes)
            | frozenset(parent_checkpoint.withdrawals),
        )
        page = session_source._finish(  # noqa: SLF001
            config,
            parent_path,
            harness,
            sid,
            [parent_read, read],
            [],
            transient,
            budget,
            outline=True,
        )
    snapshot = page.snapshot
    if snapshot is None:
        raise _SourceChangedError
    if guard is not None and harness == "claude" and not newest:
        _outline_guard_record(guard, read)
    next_checkpoint = replace(
        _outline_checkpoint(
            path, harness, sid, read, snapshot.cursor.pending, checkpoint, newest=newest
        ),
        frontier=_OutlineFrontier(
            read.cursor.offset,
            read.cursor.end_offset,
            read.cursor.boundary_start,
            read.cursor.boundary_digest,
            read.cursor.line_start,
            read.cursor.line_hash,
            read.cursor.skipping,
            read.cursor.prefix_hash or _LineHash(),
        ),
        ranges=_outline_merge_ranges(
            checkpoint.ranges,
            _OutlineRange(read.cursor.prefix_start, read.cursor.end_offset, read.cursor.prefix_end)
            if read.cursor.prefix_end is not None
            else None,
        ),
        confirmed=checkpoint.confirmed,
        verify=checkpoint.verify,
        fresh_only=checkpoint.fresh_only,
        calls_before=checkpoint.calls_before,
        calls_since=(guard.since if guard is not None else checkpoint.calls_since)
        if checkpoint.stream == "parent"
        else 0,
        gaps=(
            *checkpoint.gaps,
            *(region for region in read.unread if region.reason not in {"bytes", "time"}),
        ),
        head=head,
        listing_writes=tuple(sorted(snapshot.cursor.listing_writes)),
        stopped=stopped,
        head_unknown=head_unknown if harness == "claude" else False,
    )
    _outline_bound(next_checkpoint)
    unread = list(next_checkpoint.gaps)
    if read.cursor.end_offset < checkpoint.stamp[2] and not stopped:
        reason = (
            "outline_line_limit"
            if read.cursor.skipping
            else "partial_line"
            if read.cursor.offset == checkpoint.stamp[2]
            else budget.reason or "bytes"
        )
        unread.append(
            session_source.UnreadRegion(
                read.cursor.end_offset, checkpoint.stamp[2], reason, checkpoint.stream
            )
        )
    coverage = session_source.SourceCoverage(
        False,
        page.entries[0].fact_id if page.entries else None,
        old.end_offset,
        read.cursor.end_offset,
        tuple(unread),
        "read" if harness == "claude" else "not_read",
        "read" if harness == "claude" else "not_admitted",
        ("parent_only",) if harness == "claude" else _CODEX_NOTES,
    )
    return replace(
        page,
        state="limited" if stopped else page.state,
        coverage=coverage,
        snapshot=None,
        next=None,
        bytes_read=budget.used,
    ), next_checkpoint


def _read_outline_parent(  # noqa: PLR0913 - the guard rides beside the existing read limits
    config: RuntimeConfig,
    path: str,
    harness: str,
    sid: str,
    *,
    after: OutlineCheckpoint | None = None,
    max_bytes: int | None = None,
    deadline: float | None = None,
    budget: _Budget | None = None,
    guard: _CallGuard | None = None,
) -> tuple[session_source.SourcePage, OutlineCheckpoint | None]:
    """Internal parent-only admission. Full words in the returned page are transient."""
    if harness not in session_source.HARNESSES:
        return session_source.SourcePage("unsupported", harness, sid), None
    now = time.monotonic()
    end = now + config.session_source_page_max_seconds if deadline is None else deadline
    budget = budget or _Budget(
        max(0, config.session_source_page_max_bytes if max_bytes is None else max_bytes),
        end,
        now + max(0.0, end - now) * (1 - config.session_source_classify_share),
    )
    identity = record_pages._identity(path, harness, sid)  # noqa: SLF001
    size = after.stamp[2] if after else 0
    try:
        info = os.stat(path)
        size = info.st_size
        checkpoint = after or OutlineCheckpoint(
            identity,
            session_source._stamp(info),  # noqa: SLF001
            (),
            confirmed=session_source._stamp(info),  # noqa: SLF001
        )
        if (
            not stat.S_ISREG(info.st_mode)
            or checkpoint.identity != identity
            or checkpoint.stamp != session_source._stamp(info)  # noqa: SLF001
        ):
            return session_source.SourcePage(
                "stale" if after else "unavailable", harness, sid
            ), None
        return _outline_parent_page(
            config, path, sid, checkpoint, budget, harness=harness, guard=guard
        )
    except _SourceChangedError:
        return session_source.SourcePage("stale", harness, sid, bytes_read=budget.used), None
    except ValueError as error:
        if str(error) != "outline_state_limit":
            raise
        start = after.frontier.offset if after and after.frontier else 0
        coverage = session_source.SourceCoverage(
            False,
            None,
            start,
            start,
            (session_source.UnreadRegion(start, size, "outline_state_limit"),),
            "read" if harness == "claude" else "not_read",
            "read" if harness == "claude" else "not_admitted",
            ("parent_only",) if harness == "claude" else _CODEX_NOTES,
        )
        return session_source.SourcePage(
            "limited", harness, sid, coverage=coverage, bytes_read=budget.used
        ), None
    except OSError:
        return session_source.SourcePage(
            "stale" if after else "unavailable", harness, sid, bytes_read=budget.used
        ), None


def _outline_intervals(
    prior: tuple[tuple[int, int], ...],
    pages: list[session_source.SourcePage],
    *,
    stream: str = "parent",
) -> tuple[tuple[int, int], ...]:
    intervals = list(prior)
    for page in pages:
        coverage = page.coverage
        if coverage is None:
            continue
        cursor = coverage.start_offset
        for gap in sorted(coverage.unread, key=lambda region: region.start_offset):
            if gap.stream != stream or gap.reason in {"bytes", "time", "before_window"}:
                continue
            start, end = max(cursor, gap.start_offset), min(coverage.end_offset, gap.end_offset)
            if start < end:
                if cursor < start:
                    intervals.append((cursor, start))
                cursor = end
        if cursor < coverage.end_offset:
            intervals.append((cursor, coverage.end_offset))
    merged: list[tuple[int, int]] = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return tuple(merged)


def _outline_missing(
    accepted: tuple[tuple[int, int], ...],
    size: int,
    gaps: tuple[session_source.UnreadRegion, ...],
    reason: str,
    *,
    stream: str = "parent",
) -> list[session_source.UnreadRegion]:
    unread = []
    cursor = 0
    for start, end in (*accepted, (size, size)):
        for gap in sorted(gaps, key=lambda region: region.start_offset):
            lower, upper = max(cursor, gap.start_offset), min(start, gap.end_offset)
            if lower < upper:
                if cursor < lower:
                    unread.append(session_source.UnreadRegion(cursor, lower, reason, stream))
                unread.append(session_source.UnreadRegion(lower, upper, gap.reason, stream))
                cursor = upper
        if cursor < start:
            unread.append(session_source.UnreadRegion(cursor, start, reason, stream))
        cursor = end
    return unread


def _outline_preview(
    pages: list[session_source.SourcePage],
    checkpoint: OutlineCheckpoint,
    budget: _Budget,
    *,
    complete: bool,
    children: bool,
) -> session_source.SourcePage:
    facts: dict[str, session_source.SourceEntry] = {}
    positions: dict[str, tuple[int, int, int]] = {}
    observations: dict[str, int] = {}
    for page in pages:
        for old, _new in page.replacements:
            for fact_id in old:
                facts.pop(fact_id, None)
                positions.pop(fact_id, None)
                observations.pop(fact_id, None)
        facts.update((entry.fact_id, entry) for entry in page.entries)
        positions.update(page.positions)
        observations.update(page.observations)
    entries = tuple(sorted(facts.values(), key=lambda entry: positions[entry.fact_id]))
    gaps = tuple(
        region
        for page in pages
        if page.coverage
        for region in page.coverage.unread
        if region.stream == "parent" and region.reason not in {"bytes", "time", "before_window"}
    )
    unread = _outline_missing(
        checkpoint.accepted, checkpoint.stamp[2], gaps, budget.reason or "bytes"
    )
    coverage = session_source.SourceCoverage(
        complete,
        entries[0].fact_id if entries and not complete else None,
        checkpoint.accepted[0][0] if checkpoint.accepted else 0,
        checkpoint.accepted[-1][1] if checkpoint.accepted else 0,
        tuple(unread),
        "read" if pages[0].harness == "claude" else "not_read",
        "read" if pages[0].harness == "claude" else "not_admitted",
        (("children_not_read",) if children else ())
        if pages[0].harness == "claude"
        else _CODEX_NOTES,
    )
    return replace(
        pages[0],
        entries=entries,
        coverage=coverage,
        bytes_read=budget.used,
        replacements=tuple(change for page in pages for change in page.replacements),
        positions=tuple((entry.fact_id, positions[entry.fact_id]) for entry in entries),
        observations=tuple((entry.fact_id, observations[entry.fact_id]) for entry in entries),
        replacement_observations=tuple(
            value for page in pages for value in page.replacement_observations
        ),
    )


def _outline_bootstrap(
    config: RuntimeConfig,
    path: str,
    sid: str,
    after: OutlineCheckpoint | None,
    budget: _Budget,
    opening_bytes: int,
    harness: str,
    stamps: tuple[tuple[str, session_source.Stamp | None], ...],
) -> tuple[session_source.SourcePage, OutlineCheckpoint | None]:
    stamp = stamps[0][1]
    if stamp is None:
        raise OSError("missing parent")
    cold_long = after is None and stamp[2] > budget.remaining
    if cold_long:
        budget.read_limit = budget.used + min(budget.remaining, max(0, opening_bytes))
    guard = _CallGuard(0, 0)
    try:
        page, checkpoint = _read_outline_parent(
            config, path, harness, sid, after=after, budget=budget, guard=guard
        )
    finally:
        budget.read_limit = None
    if checkpoint is None or page.state != "ok":
        return page, checkpoint
    pages = [page]
    if cold_long and budget.reason is None:
        tail, tail_checkpoint = _outline_parent_page(
            config, path, sid, checkpoint, budget, newest=True, harness=harness
        )
        pages.append(tail)
        checkpoint = replace(
            checkpoint,
            ranges=tail_checkpoint.ranges,
            calls=tail_checkpoint.calls,
            dependencies=tail_checkpoint.dependencies,
            resolved=tail_checkpoint.resolved,
            withdrawals=tuple(
                sorted(set(checkpoint.withdrawals) | set(tail_checkpoint.withdrawals))
            ),
        )
    children = len(stamps) > 1
    checkpoint = replace(
        checkpoint, accepted=_outline_intervals(after.accepted if after else (), pages)
    )
    _outline_bound(checkpoint)
    complete = after is None and len(pages) == 1 and checkpoint.parent_complete and not children
    return _outline_preview(
        pages, checkpoint, budget, complete=complete, children=children
    ), checkpoint
