"""Stateless backward pages of a session's already publishable message titles."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import stat
import time
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from . import io as runtime_io
from . import project_context

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator
    from typing import BinaryIO

    from .config import RuntimeConfig

KINDS = ("user_message", "agent_message")
HARNESSES = frozenset({"claude", "codex"})
CURSOR_MAX_CHARS = 1024
# The page loads this many entries on opening a session (`RECORD_PAGE_SIZE` in
# frontend/src/transport/record.ts); the drift view merges the same first page, so the two are one.
PAGE_SIZE = 50
_CODEX_VERIFICATION_TIME_FRACTION = 0.1
_CODEX_PROGRESS_BYTES = 1024 * 1024
_CURSOR = re.compile(r"[A-Za-z0-9_-]+")


def page_limit(raw: str) -> int:
    """Clamp a query integer without decoding an unbounded integer magnitude."""
    value = raw.strip()
    negative = value.startswith("-")
    digits = value[1:] if value[:1] in {"+", "-"} else value
    if not digits or not digits.isascii() or not digits.isdecimal():
        raise ValueError("limit must be an integer")
    magnitude = digits.lstrip("0") or "0"
    count = PAGE_SIZE if len(magnitude) > 2 else int(magnitude)
    return max(1, min(-count if negative else count, PAGE_SIZE))


def empty(harness: str, sid: str, state: str) -> dict[str, Any]:
    """An unread source cannot establish that the record's start was reached."""
    return {
        "session": {"harness": harness, "sid": sid},
        "entries": [],
        "next": None,
        "reached_start": False,
        "bound": None,
        "scanned_bytes": 0,
        "kinds": list(KINDS),
        "state": state,
    }


def _encode(value: list[Any], key: bytes) -> str:
    raw = json.dumps(value, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw + hmac.digest(key, raw, "sha256")).decode().rstrip("=")


def _decode(cursor: str, key: bytes) -> list[Any] | None:
    if not cursor or len(cursor) > CURSOR_MAX_CHARS or not _CURSOR.fullmatch(cursor):
        return None
    try:
        packed = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        raw, signature = packed[:-32], packed[-32:]
        if not hmac.compare_digest(signature, hmac.digest(key, raw, "sha256")):
            return None
        value = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    # Refuse alternate encodings as well as unmeasured or negative offsets.
    if not isinstance(value, list) or len(value) != 8 or _encode(value, key) != cursor:
        return None
    if not all(type(n) is int and 0 <= n <= (1 << 64) - 1 for n in value[1:7]):
        return None
    return value if isinstance(value[0], str) and type(value[7]) is bool else None


def _identity(path: str, harness: str, sid: str) -> str:
    return hashlib.sha256(f"{os.path.abspath(path)}\0{harness}\0{sid}".encode()).hexdigest()


def _same_file(info: os.stat_result, device: int, inode: int, size: int, mtime: int) -> bool:
    return (
        (info.st_dev, info.st_ino) == (device, inode)
        and info.st_size >= size
        and (info.st_size > size or info.st_mtime_ns == mtime)
    )


def _fact(
    config: RuntimeConfig, raw: bytes, harness: str, sid: str, *, title_only: bool = False
) -> dict[str, Any] | None:
    """The message fact one line holds, or None.

    `title_only` stops short of masking the whole message text, which only the press reads. The
    fact id hashes the title and never that text, so the id is the same either way, and the
    fixed-number index, which runs on every collection, must not pay for a 256 KiB single-word
    message the way a page may.
    """
    try:
        record = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    event = project_context._instruction_event(config, record, harness, sid)  # noqa: SLF001
    kind, fact_type = "steer", "user_message"
    if event is None:
        event = project_context._agent_message_event(  # noqa: SLF001
            config,
            record,
            harness,
            sid,
            **({} if title_only else {"text_cap": len(raw)}),
        )
        kind, fact_type = "agent_say", "agent_message"
    if event is None:
        return None
    return project_context._semantic_fact_from_event(event, kind, fact_type, "")  # noqa: SLF001


@dataclass(frozen=True)
class _PageCheckpoint:
    scanned: int
    chunks: int
    resume: int
    discard: bool
    entries: dict[str, dict[str, Any]]


@dataclass
class _Scan:
    position: int
    resume: int
    discard: bool
    scanned: int = 0
    bound: str | None = None
    entries: dict[str, dict[str, Any]] = field(default_factory=dict)
    skipped: bool = False
    # Asked after each visited line, with whether a region has been skipped so far. A press that
    # knows when it has read enough ends the scan; one that cannot trust a gap learns of it here.
    stop: Callable[[bool], bool] | None = None
    visit_skipped: Callable[[int, int], None] | None = None
    oversized_end: int | None = None
    append_proof: list[tuple[int, int, bytes]] | None = None
    check_end: bool = False
    source_stamp: tuple[int, ...] | None = None
    discard_from_cursor: bool = False
    checkpoints: list[_PageCheckpoint] = field(default_factory=list)

    def discarded(self, start: int) -> None:
        self.discard = False
        if self.oversized_end is not None and self.visit_skipped is not None:
            self.visit_skipped(start, self.oversized_end)
        self.oversized_end = None


def _remember_codex_progress(scan: _Scan, initial_end: int, chunks: int) -> None:
    if scan.resume >= initial_end:
        return
    checkpoints = scan.checkpoints
    if checkpoints:
        last = checkpoints[-1]
        if last.entries or scan.resume >= last.resume:
            return
        # A busy writer may leave time for only part of the first MiB. Double
        # the empty prefix sizes to cover those windows with few rereads.
        if not scan.entries and not 2 * last.scanned <= scan.scanned <= _CODEX_PROGRESS_BYTES:
            return
    checkpoints.append(
        _PageCheckpoint(scan.scanned, chunks, scan.resume, scan.discard, scan.entries.copy())
    )


def _skipped_chunks(
    source: BinaryIO, start: int, end: int, chunk_bytes: int, deadline: float
) -> Iterator[bytes]:
    # The reverse walk has already bounded this span. Read it in order without retaining its
    # attachment or assuming the envelope fields precede that attachment.
    source.seek(start)
    while start < end:
        if time.monotonic() >= deadline:
            raise TimeoutError("skipped record exceeded the scan clock")
        chunk = source.read(min(end - start, chunk_bytes))
        if not chunk:
            raise OSError("source changed during skipped record scan")
        start += len(chunk)
        yield chunk


def _take_lines(
    config: RuntimeConfig,
    scan: _Scan,
    pending: bytes,
    harness: str,
    sid: str,
    limit: int,
    deadline: float,
    visit: Callable[[bytes], None] | None = None,
) -> tuple[bytes, bool]:
    while pending:
        boundary = pending.rfind(b"\n")
        if boundary < 0 and scan.position:
            break
        if time.monotonic() >= deadline:
            scan.bound = "time"
            return pending, True
        start = scan.position + boundary + 1
        raw, pending = pending[boundary + 1 :], pending[: max(boundary, 0)]
        scan.resume = start
        if scan.discard:
            scan.discarded(start)
        elif visit is not None:
            if raw:
                visit(raw)
                if scan.stop is not None and scan.stop(scan.skipped):
                    return pending, True
        else:
            fact = _fact(config, raw, harness, sid) if raw else None
            if fact is not None:
                scan.entries.setdefault(str(fact["fact_id"]), fact)
        if limit and len(scan.entries) == limit:
            return pending, True
    return pending, False


@dataclass
class _Held:
    """Chunks read before the pending line with no line boundary in them, newest read last.

    Joining each one as it was read re-copied a growing partial line every time, so a single 20 MiB
    line cost 1.8 s and a 65 MiB line spent a 5-second clock at 33 MiB. They are joined once, when a
    boundary or the start arrives. The pending line holds no newline whenever a chunk is read.
    """

    chunks: list[bytes] = field(default_factory=list)
    size: int = 0

    def add(self, chunk: bytes) -> None:
        self.chunks.append(chunk)
        self.size += len(chunk)

    def join(self, chunk: bytes, pending: bytes) -> bytes:
        joined = chunk + b"".join(reversed(self.chunks)) + pending
        self.clear()
        return joined

    def clear(self) -> None:
        self.chunks, self.size = [], 0


def _skip_oversized(
    scan: _Scan, visit: Callable[[bytes], None] | None, held: _Held, pending: bytes
) -> bytes:
    """A press gets a larger total allowance than a page, not an unbounded single JSON line.

    Its remainder is skipped through the next delimiter, and what was held for it is dropped.
    """
    if visit is None or held.size + len(pending) < 16 * 1024 * 1024:
        return pending
    if not scan.discard:
        scan.oversized_end = scan.resume
    scan.discard = True
    scan.skipped = True
    held.clear()
    return b""


def _read_chunk(source: BinaryIO, scan: _Scan, count: int, held: _Held, pending: bytes) -> bytes:
    """Read the chunk before the scan position; hold it unless it brings a boundary or the start."""
    scan.position -= count
    source.seek(scan.position)
    chunk = source.read(count)
    scan.scanned += len(chunk)
    if len(chunk) != count:
        raise OSError("source changed during record scan")
    if scan.check_end:
        # The first chunk includes the captured end byte within the scan allowance.
        scan.discard = not chunk.endswith(b"\n")
        scan.check_end = False
    if scan.append_proof is not None:
        scan.append_proof.append((scan.position, count, hashlib.sha256(chunk).digest()))
    if scan.position and b"\n" not in chunk:
        if scan.discard_from_cursor and scan.discard:
            # The signed cursor already skips this line. Its interior can
            # advance the cursor while the next delimiter is still unread.
            scan.resume = scan.position
        else:
            held.add(chunk)
        return pending
    return held.join(chunk, pending)


def _finish_byte_window(
    config: RuntimeConfig, source: BinaryIO, scan: _Scan, initial_end: int, allowance: int
) -> int:
    if (
        allowance < config.record_page_max_bytes
        and scan.resume == initial_end
        and not scan.discard
        and scan.source_stamp == _stat_stamp(os.fstat(source.fileno()))
    ):
        # A quiet file can use the rest of the allowance for one long line
        # without paying for a second read of those bytes.
        return config.record_page_max_bytes
    scan.bound = "bytes"
    # Retry a boundary-straddling record with a fresh allowance. A line
    # larger than a whole allowance must instead be discarded through
    # its next delimiter, or an image would trap Show more forever.
    if scan.resume == initial_end:
        scan.resume = scan.position
        scan.discard = True
    return allowance


def _scan(
    config: RuntimeConfig,
    source: BinaryIO,
    scan: _Scan,
    harness: str,
    sid: str,
    limit: int,
    visit: Callable[[bytes], None] | None = None,
    deadline: float | None = None,
) -> None:
    deadline = (
        deadline if deadline is not None else time.monotonic() + config.record_page_max_seconds
    )
    pending = b""
    held = _Held()
    initial_end = scan.position
    max_bytes = config.record_page_max_bytes
    allowance = max_bytes if scan.append_proof is None else max_bytes // 2
    while scan.position or pending:
        if time.monotonic() >= deadline:
            scan.bound = "time"
            return
        available = allowance - scan.scanned
        if not available and scan.position:
            allowance = _finish_byte_window(config, source, scan, initial_end, allowance)
            available = allowance - scan.scanned
            if not available:
                return
        count = min(scan.position, config.record_page_chunk_bytes, available)
        if count:
            pending = _read_chunk(source, scan, count, held, pending)
        if not held.size:
            pending, stopped = _take_lines(
                config, scan, pending, harness, sid, limit, deadline, visit
            )
            if scan.append_proof is not None:
                _remember_codex_progress(scan, initial_end, len(scan.append_proof))
            if stopped:
                return
        pending = _skip_oversized(scan, visit, held, pending)
        if not scan.position:
            scan.resume = 0
            return


@dataclass(frozen=True)
class SourceScan:
    """Measured coverage of a press-only read, with no retained source words."""

    state: str
    scanned_bytes: int = 0
    reached_start: bool = False
    bound: str | None = None
    stamp: tuple[int, int, int, int] | None = None
    skipped: bool = False
    start: int = 0


def _path_stamp(path: str) -> tuple[int, ...]:
    return _stat_stamp(os.lstat(path))


def _stat_stamp(info: os.stat_result) -> tuple[int, ...]:
    # Reading the file (or resolving its link) may update atime. That is not a
    # source change; retain the identity, content and admission metadata instead.
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_nlink,
        info.st_uid,
        info.st_gid,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def scan_source(  # noqa: PLR0913 - optional bounds and visitors for distinct press readers
    config: RuntimeConfig,
    path: str,
    visit: Callable[[bytes], None],
    *,
    max_bytes: int,
    deadline: float,
    end: int | None = None,
    expected_stamp: tuple[int, int, int, int] | None = None,
    stop: Callable[[bool], bool] | None = None,
    visit_skipped: Callable[[Iterable[bytes]], None] | None = None,
    complete_lines: bool = False,
) -> SourceScan:
    """Share page boundaries and chunk reads, but require an unchanged file.

    `stop` is asked after each visited line, with whether a region has been skipped so far, and
    ends the scan early; the caller owns why, since the scan reports only its own bounds.
    `visit_skipped` can consume an oversized line in forward chunks during the callback.
    `complete_lines` checks the captured end byte before admitting the newest line.

    Directions inspect the whole allowance after a match, so another copy of
    the identity in that coverage can still refuse it. No cursor or cache.
    """
    scan: _Scan | None = None
    try:
        name_before = _path_stamp(path)
        with os.fdopen(runtime_io.open_harness(path), "rb") as source:
            info = os.fstat(source.fileno())
            device, inode, size, mtime, _, _ = _cursor_position(info, None, "")
            stamp = (device, inode, size, mtime)
            if expected_stamp is not None and expected_stamp != stamp:
                return SourceScan("stale")
            position = min(size, end) if end is not None else size
            discard = False
            boundary_bytes = 0
            if position and position < size:
                source.seek(position - 1)
                discard = source.read(1) != b"\n"
                boundary_bytes = 1
            scan = _Scan(
                position,
                position,
                discard,
                scanned=boundary_bytes,
                stop=stop,
                visit_skipped=(
                    lambda start, end: visit_skipped(
                        _skipped_chunks(
                            source, start, end, config.record_page_chunk_bytes, deadline
                        )
                    )
                )
                if visit_skipped is not None
                else None,
                check_end=complete_lines and position == size,
            )
            bounded = replace(config, record_page_max_bytes=max_bytes)
            _scan(bounded, source, scan, "", "", 0, visit, deadline)
            if _path_stamp(path) != name_before:
                raise OSError("record source path changed")  # noqa: TRY301 - stale paths must use the existing refusal handler
            after = os.fstat(source.fileno())
            if (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) != stamp:
                return SourceScan("stale", scan.scanned)
    except (OSError, ValueError):
        return SourceScan(
            "stale" if scan is not None else "unavailable", scan.scanned if scan else 0
        )
    return SourceScan(
        "ok", scan.scanned, scan.resume == 0, scan.bound, stamp, scan.skipped, scan.resume
    )


def _cursor_position(
    info: os.stat_result, cursor: list[Any] | None, identity: str
) -> tuple[int, int, int, int, int, bool]:
    if not stat.S_ISREG(info.st_mode):
        raise OSError("record source is not a regular file")
    device, inode, size, mtime = info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns
    end, discard = size, False
    if cursor is not None:
        owner, device, inode, size, mtime, end, version, discard = cursor
        if (
            owner != identity
            or version != 1
            or end > size
            or not _same_file(info, device, inode, size, mtime)
        ):
            raise ValueError("stale record cursor")
    return device, inode, info.st_size, info.st_mtime_ns, end, discard


def _unchanged_or_grown(before: tuple[int, ...], after: tuple[int, ...]) -> bool:
    return before == after or (
        stat.S_ISREG(before[2]) and before[:6] == after[:6] and before[6] < after[6]
    )


def _page_source_info(
    path: str, name_before: tuple[int, ...], earlier: os.stat_result
) -> os.stat_result:
    named = _path_stamp(path)
    if not _unchanged_or_grown(name_before, named):
        raise OSError("record source path changed")
    # A stable link can point to a replacement or a file that no longer passes admission.
    with os.fdopen(runtime_io.open_harness(path), "rb") as current:
        after = os.fstat(current.fileno())
    stamp = _stat_stamp(after)
    if not _unchanged_or_grown(_stat_stamp(earlier), stamp) or (
        stat.S_ISREG(named[2]) and not _unchanged_or_grown(named, stamp)
    ):
        raise OSError("record source changed during page read")
    return after


class _VerificationDeadlineError(OSError):
    pass


def _verify_append(
    source: BinaryIO, scan: _Scan, proof: list[tuple[int, int, bytes]], deadline: float
) -> None:
    for offset, count, digest in proof:
        if time.monotonic() > deadline:
            raise _VerificationDeadlineError("record source verification exceeded the page clock")
        source.seek(offset)
        chunk = source.read(count)
        scan.scanned += len(chunk)
        if hashlib.sha256(chunk).digest() != digest:
            raise OSError("record source changed in the scanned range")


def _codex_proof_segments(
    proof: list[tuple[int, int, bytes]], shared: _PageCheckpoint | None, available: int
) -> tuple[list[tuple[int, int, bytes]], ...]:
    if shared is None:
        return (proof,)
    first = shared.chunks
    # Check the stamp before spending bytes that could still retry the empty
    # prefix. If the writer is quiet, the final segment can use those bytes.
    available -= 2 * shared.scanned
    split = first
    for _, count, _ in proof[first:]:
        if count > available:
            break
        available -= count
        split += 1
    if first < split < len(proof):
        return proof[:first], proof[first:split], proof[split:]
    return proof[:first], proof[first:]


def _verify_codex_proof(
    source: BinaryIO,
    scan: _Scan,
    proof: list[tuple[int, int, bytes]],
    deadline: float,
    shared: _PageCheckpoint | None,
    available: int,
    before: os.stat_result,
    refresh: Callable[[os.stat_result], os.stat_result],
) -> tuple[os.stat_result, int]:
    verified = 0
    after = before
    try:
        for segment in _codex_proof_segments(proof, shared, available):
            _verify_append(source, scan, segment, deadline)
            after = refresh(before)
            # Growth after a digest match invalidates every chunk read in this attempt.
            if _stat_stamp(before) != _stat_stamp(after):
                return after, 0
            verified += len(segment)
    except _VerificationDeadlineError:
        if shared is None or not verified:
            raise
        after = refresh(before)
        return after, shared.chunks if _stat_stamp(before) == _stat_stamp(after) else 0
    return after, verified


def _codex_page_source_info(
    config: RuntimeConfig,
    path: str,
    name_before: tuple[int, ...],
    info: os.stat_result,
    source: BinaryIO,
    scan: _Scan,
    proof: list[tuple[int, int, bytes]],
    deadline: float,
) -> os.stat_result:
    def refresh(earlier: os.stat_result) -> os.stat_result:
        return _page_source_info(path, name_before, earlier)

    before = refresh(info)
    if not proof or before.st_size == info.st_size:
        return before
    full_bytes = scan.scanned
    shorter = [point for point in scan.checkpoints if point.chunks < len(proof)]
    longest = shorter[-1] if shorter else None
    # Once scanning runs out of time, a checkpoint almost as expensive as the
    # full proof may need the whole remaining clock to recover its titles.
    checkpoint_first = (
        scan.bound == "time"
        and longest is not None
        and bool(longest.entries)
        and 2 * longest.scanned >= full_bytes
    )
    candidates = tuple(reversed(shorter))
    for checkpoint in candidates if checkpoint_first else (None, *candidates):
        prefix = proof if checkpoint is None else proof[: checkpoint.chunks]
        proof_bytes = full_bytes if checkpoint is None else checkpoint.scanned
        # If a separate fallback would hide the only proof with titles, check
        # an empty prefix and extend it under the same stamp, charging it once.
        fallback = shorter[0] if shorter and checkpoint is not shorter[0] else None
        reserve = fallback.scanned if fallback is not None else 0
        carries_first_title = (
            bool(checkpoint.entries)
            if checkpoint is not None
            else bool(scan.entries) and longest is not None and not longest.entries
        )
        share_prefix = (
            fallback is not None
            and not fallback.entries
            and carries_first_title
            and (
                scan.scanned + proof_bytes + reserve > config.record_page_max_bytes
                or (checkpoint_first and checkpoint is longest)
            )
        )
        shared = fallback if share_prefix else None
        reserve = 0 if shared is not None else reserve
        # A longer attempt can fail on its last chunk. Leave time and bytes
        # to reread a checkpoint from a fresh source stamp if it does.
        attempt_deadline = (time.monotonic() + deadline) / 2 if reserve else deadline
        attempts = (
            2
            if (
                (checkpoint is None and scan.bound != "time")
                or (checkpoint is not None and checkpoint.entries)
            )
            else 1
        )
        while scan.scanned + proof_bytes + reserve <= config.record_page_max_bytes:
            try:
                after, verified = _verify_codex_proof(
                    source,
                    scan,
                    prefix,
                    attempt_deadline,
                    shared,
                    config.record_page_max_bytes - scan.scanned,
                    before,
                    refresh,
                )
            except _VerificationDeadlineError:
                if not reserve:
                    raise
                before = refresh(before)
                break
            if verified:
                proved = checkpoint if verified == len(prefix) else fallback
                if proved is not None:
                    scan.resume, scan.discard = proved.resume, proved.discard
                    scan.entries = proved.entries
                    scan.bound = "time" if scan.bound == "time" and scan.entries else "bytes"
                return after
            before = after
            attempts -= 1
            if reserve and not attempts:
                break
    raise OSError("record source verification exceeded the page byte allowance")


def read(
    config: RuntimeConfig,
    path: str,
    harness: str,
    sid: str,
    *,
    cursor_key: bytes,
    limit: int = 50,
    before: str | None = None,
) -> dict[str, Any]:
    """Read only this page; retain no transcript or page across requests.

    The byte cursor binds a snapshot end, so appends never shift older pages.
    Same-size edits, truncation and replacement require the reader to restart.
    """
    result = empty(harness, sid, "ok")
    if harness not in HARNESSES:
        return {**result, "state": "unsupported"}
    identity = _identity(path, harness, sid)
    cursor = _decode(before, cursor_key) if before is not None else None
    if before is not None and cursor is None:
        return {**result, "state": "stale"}
    scan: _Scan | None = None
    proof: list[tuple[int, int, bytes]] | None = [] if harness == "codex" else None
    try:
        name_before = _path_stamp(path)
        # A buffered seek could satisfy the verification read with bytes from the original scan.
        with os.fdopen(
            runtime_io.open_harness(path), "rb", buffering=0 if proof is not None else -1
        ) as source:
            info = os.fstat(source.fileno())
            device, inode, size, mtime, end, discard = _cursor_position(info, cursor, identity)
            scan = _Scan(
                end,
                end,
                discard,
                append_proof=proof,
                # An earlier time stop may have issued a cursor before checking
                # this boundary. Keep any discard decision already in the cursor.
                check_end=proof is not None and not discard,
                source_stamp=_stat_stamp(info) if proof is not None else None,
                discard_from_cursor=proof is not None and discard,
            )
            deadline = time.monotonic() + config.record_page_max_seconds
            scan_deadline = deadline
            if proof is not None:
                scan_deadline -= config.record_page_max_seconds * _CODEX_VERIFICATION_TIME_FRACTION
            _scan(
                config,
                source,
                scan,
                harness,
                sid,
                max(1, min(limit, 50)),
                deadline=scan_deadline,
            )
            if proof is None:
                if _path_stamp(path) != name_before:
                    raise OSError("record source path changed")  # noqa: TRY301 - use the existing stale response
                after = os.fstat(source.fileno())
                if not _same_file(after, device, inode, size, mtime):
                    return {**result, "state": "stale", "scanned_bytes": scan.scanned}
            else:
                after = _codex_page_source_info(
                    config, path, name_before, info, source, scan, proof, deadline
                )
    except ValueError:
        return {**result, "state": "stale"}
    except OSError:
        return {
            **result,
            "state": "stale" if scan is not None or before is not None else "unavailable",
            "scanned_bytes": scan.scanned if scan is not None else 0,
        }
    reached_start = scan.resume == 0
    entries = sorted(scan.entries.values(), key=lambda fact: (-float(fact["at"]), fact["fact_id"]))
    return dict(
        project_context.for_page(
            {
                **result,
                "entries": entries,
                "reached_start": reached_start,
                "next": None
                if reached_start
                else _encode(
                    [
                        identity,
                        device,
                        inode,
                        after.st_size,
                        after.st_mtime_ns,
                        scan.resume,
                        1,
                        scan.discard,
                    ],
                    cursor_key,
                ),
                "bound": scan.bound if not reached_start and len(entries) < limit else None,
                "scanned_bytes": scan.scanned,
            }
        )
    )
