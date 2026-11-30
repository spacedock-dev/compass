"""Time windows opened by Copy message on Codex sessions."""

from __future__ import annotations

import contextlib
import ctypes
import hashlib
import json
import os
import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, TypedDict

from . import io as runtime_io
from . import records
from . import state as runtime_state

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping

    from .config import RuntimeConfig
    from .record_pages import SourceStamp
    from .state import RuntimeState

WINDOWS_PER_SESSION: Final = 32
HELD_FLAG: Final = "codex_held"
PROMPT_FIELDS: Final = "codex_held_prompt_fields"
NATIVE_FIELDS: Final = "codex_prompt_sources"
WINDOW_FIELD: Final = "codex_hold_windows"
SOURCE_FIELDS: Final = {"first-prompt": "first_prompt", "latest-prompt": "title"}

# Refuse further writes at this limit. Evicting a session would release its held messages.
_READ_CAP_BYTES = 2 << 20
_LOCK_WAIT_SECONDS = 10.0
# Reserve room for the observed endpoint or a closing time for every pending window.
_CLOSURE_RESERVE_BYTES = 32
_WRITE_LOCK = threading.Lock()
_Window = tuple[float, float | None]
_Windows = tuple[_Window, ...]
Completion = tuple[str, float]


@dataclass
class _Store:
    sessions: dict[str, _Windows]
    opened_after: dict[str, tuple[str, float | None]]


@dataclass(frozen=True)
class HoldScanCheckpoint:
    opening: tuple[float, str]
    source_stamp: SourceStamp
    end: int
    greatest: float


def store_path(config: RuntimeConfig) -> str:
    return os.path.join(config.state_home, "compass-codex-holds.json")


def _time(raw: Any) -> float:
    try:
        return records.norm_epoch(raw)
    except OverflowError:
        return 0.0


def _windows(raw: Any) -> _Windows:
    if not isinstance(raw, list) or not 0 < len(raw) <= WINDOWS_PER_SESSION:
        raise ValueError("invalid hold windows")
    windows: list[_Window] = []
    end: float | None = 0.0
    for pair in raw:
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError("invalid hold window")
        start, closed = _time(pair[0]), None if pair[1] is None else _time(pair[1])
        if not start or end is None or (closed is not None and (start <= end or closed < start)):
            raise ValueError("invalid hold time")
        windows.append((start, closed))
        end = closed
    return tuple(windows)


def _read(config: RuntimeConfig) -> _Store | None:
    try:
        with os.fdopen(
            runtime_io.open_regular(store_path(config), root=str(config.state_home)), "rb"
        ) as handle:
            raw = handle.read(_READ_CAP_BYTES + 1)
        if len(raw) > _READ_CAP_BYTES:
            return None
        data = json.loads(raw)
        if (
            not isinstance(data, dict)
            or data.keys() not in ({"v", "sessions"}, {"v", "sessions", "opened_after"})
            or type(data["v"]) is not int
            or data["v"] != 1
        ):
            return None
        sessions = data["sessions"]
        if not isinstance(sessions, dict):
            return None
        windows = {sid: _windows(pairs) for sid, pairs in sessions.items()}
        return _with_pending(windows, data.get("opened_after", {}))
    except FileNotFoundError:
        return _Store({}, {})
    except (OSError, ValueError, RecursionError):
        return None


def _with_pending(windows: dict[str, _Windows], pending: Any) -> _Store | None:
    if not isinstance(pending, dict):
        return None
    openings: dict[str, tuple[str, float | None]] = {}
    for sid, raw in pending.items():
        if sid not in windows or windows[sid][-1][1] is not None:
            return None
        observed = None
        generation = raw
        if isinstance(raw, list) and len(raw) == 2:
            generation, at = raw
            observed = _time(at)
            if observed < windows[sid][-1][0]:
                return None
        if not isinstance(generation, str) or (
            generation
            and (len(generation) != 32 or any(c not in "0123456789abcdef" for c in generation))
        ):
            return None
        openings[sid] = (generation, observed)
    return _Store(windows, openings)


@contextlib.contextmanager
def _lock(config: RuntimeConfig, wait: float) -> Iterator[bool]:
    if not _WRITE_LOCK.acquire(timeout=wait):
        yield False
        return
    try:
        with runtime_io.held_file_lock(store_path(config) + ".lock", wait=wait) as held:
            yield held == runtime_io.LOCK_HELD
    finally:
        _WRITE_LOCK.release()


def _replace_durable(source: str, target: str, **dirs: Any) -> None:
    if os.name == "nt":
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        replace = kernel.MoveFileExW
        replace.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32)
        # MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH
        if not replace(source, target, 0x1 | 0x8):
            raise OSError("could not durably replace the hold store")
        return
    os.replace(source, target, **dirs)
    os.fsync(dirs["dst_dir_fd"])


def _update(
    config: RuntimeConfig, change: Callable[[_Store], _Store], *, wait: float, opening: bool = False
) -> _Store | None:
    with _lock(config, wait) as locked:
        if not locked:
            return None
        stored = _read(config)
        if stored is None:
            return None
        updated = change(stored)
        if updated == stored and not opening:
            return stored
        data: dict[str, Any] = {"v": 1, "sessions": updated.sessions}
        if updated.opened_after:
            data["opened_after"] = {
                sid: generation if observed is None else (generation, observed)
                for sid, (generation, observed) in updated.opened_after.items()
            }
        payload = json.dumps(data, separators=(",", ":"))
        pending = sum(
            windows[-1][1] is None and updated.opened_after.get(sid, ("", None))[1] is None
            for sid, windows in updated.sessions.items()
        )
        reserve = pending * _CLOSURE_RESERVE_BYTES if opening else 0
        if len(payload) + reserve > _READ_CAP_BYTES:
            return None
        try:
            runtime_io.atomic_write_owner_only(
                store_path(config),
                payload,
                root=str(config.state_home),
                sync=True,
                replace=_replace_durable,
            )
        except (OSError, ValueError):
            return None
        return updated


class NativeReference(TypedDict):
    fact_id: str
    at: float


def native_reference(raw: Any) -> NativeReference | None:
    ref = records.as_dict(raw)
    fact_id, at = ref.get("fact_id"), _time(ref.get("at"))
    if isinstance(fact_id, str) and fact_id and at:
        # JavaScript serializes a whole-second timestamp without a decimal point.
        return {"fact_id": fact_id, "at": float(at)}
    return None


def fact_reference(fact: Any, sid: str) -> NativeReference | None:
    if _fact_sid(fact) != sid or not sid:
        return None
    return native_reference(fact)


def prompt_reference(row: Mapping[str, Any], source: str) -> NativeReference | None:
    return native_reference(
        records.as_dict(row.get(NATIVE_FIELDS)).get(SOURCE_FIELDS.get(source, ""))
    )


def held(windows: _Windows | None, reference: NativeReference | None) -> bool:
    """Only a classified native message supplies the identity and time."""
    if windows is None or reference is None:
        return True
    stamp = reference["at"]
    return any(
        opened <= stamp and (closed is None or stamp <= closed) for opened, closed in windows
    )


def _coalesce(windows: _Windows) -> _Windows:
    merged: list[_Window] = []
    for start, end in windows:
        if merged and (previous_end := merged[-1][1]) is not None and start <= previous_end:
            merged[-1] = (merged[-1][0], None if end is None else max(previous_end, end))
        else:
            merged.append((start, end))
    return tuple(merged)


def _close_sessions(stored: _Store, completed: Mapping[str, Completion]) -> _Store:
    sessions = stored.sessions.copy()
    opened_after = stored.opened_after.copy()
    for sid, (generation, stamp) in completed.items():
        windows = sessions.get(sid, ())
        if not windows or windows[-1][1] is not None:
            continue
        opened = windows[-1][0]
        previous, observed = opened_after.get(sid, ("", None))
        if not generation or generation == previous or stamp < opened:
            continue
        closed = (*windows[:-1], (opened, max(stamp, observed or 0.0)))
        sessions[sid] = _coalesce(tuple(sorted(closed, key=lambda pair: pair[0])))
        opened_after.pop(sid, None)
    return _Store(sessions, opened_after)


def _advanced(stored: _Store, sightings: Mapping[str, float]) -> _Store:
    opened_after = stored.opened_after.copy()
    for sid, at in sightings.items():
        windows = stored.sessions.get(sid, ())
        generation, observed = opened_after.get(sid, ("", None))
        if windows and windows[-1][1] is None and at >= windows[-1][0] and at > (observed or 0):
            opened_after[sid] = (generation, at)
    return _Store(stored.sessions, opened_after)


def _observe(
    config: RuntimeConfig, stored: _Store | None, sightings: Mapping[str, float]
) -> _Store | None:
    if stored is None or not sightings or _advanced(stored, sightings) == stored:
        return stored
    # Polls can see a pending window while a check is committing. Serialize
    # the observed times with closure without waiting for the annotation writer.
    return _update(config, lambda current: _advanced(current, sightings), wait=_LOCK_WAIT_SECONDS)


def _latest(config: RuntimeConfig, sids: set[str], sightings: Mapping[str, float]) -> _Store | None:
    from . import annotations  # noqa: PLC0415 - annotation publication also writes holds

    stored = _read(config)
    if stored is None:
        return None
    pending = {
        sid for sid in sids if stored.sessions.get(sid) and stored.sessions[sid][-1][1] is None
    }
    if not pending:
        return stored
    # The lock order is annotation publication, then the hold file. A poll that
    # cannot take the writer lock leaves the pending window in force.
    with annotations.hold_completions(config, pending, wait=0.0, make_home=False) as completed:
        stored = _read(config) if completed is None else close_locked(config, completed)
        return _observe(config, stored, sightings)


def close_locked(config: RuntimeConfig, completed: Mapping[str, Completion]) -> _Store | None:
    stored = _read(config)
    if stored is None or _close_sessions(stored, completed) == stored:
        return stored
    return _update(config, lambda current: _close_sessions(current, completed), wait=0.0) or _read(
        config
    )


@contextlib.contextmanager
def for_publication(
    config: RuntimeConfig, sid: str, references: Iterable[NativeReference]
) -> Iterator[_Windows | None]:
    """Keep the last citation check and the background publication ordered with Copy."""
    from . import annotations  # noqa: PLC0415 - annotation publication also writes holds

    with annotations.hold_completions(
        config, {sid}, wait=_LOCK_WAIT_SECONDS, make_home=True
    ) as completed:
        stored = None if completed is None else close_locked(config, completed)
        stored = _observe(config, stored, {sid: _greatest_time(references)})
        yield None if stored is None else stored.sessions.get(sid, ())


def completion_through(
    config: RuntimeConfig, state: RuntimeState, sid: str, stamp: float
) -> float | None:
    """Capture the closing endpoint at publication so a later retry reads the same boundary."""
    from . import observer  # noqa: PLC0415 - the parser reads holds

    checkpoint = state.codex_hold_scans.pop(sid, None)
    stored = _read(config)
    if stored is None:
        return None
    windows = stored.sessions.get(sid, ())
    if not windows or windows[-1][1] is not None:
        return None
    path = observer.resolve_transcript(config, state, "codex", sid)
    if path is None:
        return None
    opening = (windows[-1][0], stored.opened_after.get(sid, ("", None))[0])
    if checkpoint is not None and checkpoint.opening != opening:
        checkpoint = None
    verified = _scan_completion(config, path, sid, opening, checkpoint)
    if verified is None:
        return None
    if verified.end == 0:
        return max(stamp, verified.greatest)
    # A record remains pending until adjacent scans reach byte zero on the
    # same snapshot. An edit or append starts the proof again at the new end.
    runtime_state.bounded_put(state.codex_hold_scans, sid, verified, limit=config.max_cache_entries)
    return None


def _scan_completion(
    config: RuntimeConfig,
    path: str,
    sid: str,
    opening: tuple[float, str],
    checkpoint: HoldScanCheckpoint | None,
) -> HoldScanCheckpoint | None:
    from . import project_context, record_pages  # noqa: PLC0415 - the parser reads holds

    greatest = checkpoint.greatest if checkpoint is not None else 0.0

    def visit(line: bytes) -> None:
        nonlocal greatest
        for _, fact, _ in project_context._instruction_facts(config, line, "codex", sid):  # noqa: SLF001
            if (reference := fact_reference(fact, sid)) is not None:
                greatest = max(greatest, reference["at"])

    deadline = time.monotonic() + config.direction_scan_max_seconds

    def read(prior: HoldScanCheckpoint | None) -> record_pages.SourceScan:
        return record_pages.scan_source(
            config,
            path,
            visit,
            max_bytes=config.direction_scan_max_bytes,
            deadline=deadline,
            end=prior.end if prior is not None else None,
            expected_source=prior.source_stamp if prior is not None else None,
            complete_records=True,
        )

    scan = read(checkpoint)
    if checkpoint is not None and scan.state == "stale" and not scan.scanned_bytes:
        greatest = 0.0
        scan = read(None)
    if scan.state != "ok" or scan.skipped or scan.source_stamp is None:
        return None
    return HoldScanCheckpoint(opening, scan.source_stamp, scan.start, greatest)


def first_prompt_facts(config: RuntimeConfig, path: str, sid: str) -> list[dict[str, Any]]:
    """Verify the opening and check for conflicts in the captured tail."""
    from . import project_context, record_pages  # noqa: PLC0415 - the parser reads holds

    scans: list[record_pages.SourceScan] = []

    def read(visit: Callable[[bytes], None]) -> None:
        scans.append(
            record_pages.scan_source(
                config,
                path,
                visit,
                max_bytes=config.direction_scan_max_bytes,
                deadline=time.monotonic() + config.direction_scan_max_seconds,
                append_safe=True,
                opening_bytes=project_context.SEMANTIC_BACKFILL_MAX_BYTES - 1,
            )
        )

    facts = project_context._transcript_user_scan(  # noqa: SLF001 - reuse native admission and ambiguity
        config, b"", "codex", sid, goal_choices=True, read=read
    )
    scan = scans[0]
    return facts if scan.state == "ok" and scan.bound != "time" and not scan.skipped else []


def register(config: RuntimeConfig, sid: str, at: float) -> bool:
    """Open a window ordered against committed readings, including tied wall times."""
    from . import annotations  # noqa: PLC0415 - annotation publication also writes holds

    stamp = _time(at)
    if not stamp:
        return False
    with annotations.hold_completions(
        config, {sid}, wait=_LOCK_WAIT_SECONDS, make_home=True
    ) as completed:
        if completed is None:
            return False
        generation = completed.get(sid, ("", 0.0))[0]

        def change(stored: _Store) -> _Store:
            stored = _close_sessions(stored, completed)
            windows = stored.sessions.get(sid, ())
            _, observed = stored.opened_after.get(sid, ("", None))
            if windows and windows[-1][1] is None:
                # Moving the opening back can make an earlier check's wall time
                # cross the new boundary. Anchor the repeated press too.
                stamp_at_open = min(stamp, windows[-1][0])
                windows = windows[:-1]
            else:
                stamp_at_open = stamp
                if len(windows) == WINDOWS_PER_SESSION:
                    windows = ((windows[0][0], windows[1][1]), *windows[2:])
            return _Store(
                {**stored.sessions, sid: (*windows, (stamp_at_open, None))},
                {**stored.opened_after, sid: (generation, observed)},
            )

        return _update(config, change, wait=_LOCK_WAIT_SECONDS, opening=True) is not None


def _greatest_time(references: Iterable[NativeReference | None]) -> float:
    return max((reference["at"] for reference in references if reference is not None), default=0.0)


def for_session(
    config: RuntimeConfig, sid: str, references: Iterable[NativeReference | None] = ()
) -> _Windows | None:
    stored = _latest(config, {sid}, {sid: _greatest_time(references)})
    return None if stored is None else stored.sessions.get(sid, ())


def before_save(
    config: RuntimeConfig,
    sid: str,
    completed: Completion,
    references: Iterable[NativeReference | None],
) -> _Windows | None:
    """Recheck under the annotation writer, using the completion it already holds."""
    stored = close_locked(config, {sid: completed})
    stored = _observe(config, stored, {sid: _greatest_time(references)})
    return None if stored is None else stored.sessions.get(sid, ())


def version(windows: _Windows | None) -> str | None:
    return hashlib.sha256(repr(windows).encode()).hexdigest() if windows is not None else None


def published(row: Mapping[str, Any], windows: _Windows | None) -> dict[str, Any]:
    native = {field: prompt_reference(row, source) for source, field in SOURCE_FIELDS.items()}
    withheld = [
        field for field, reference in native.items() if row.get(field) and held(windows, reference)
    ]
    return {
        PROMPT_FIELDS: None if windows is None else withheld,
        NATIVE_FIELDS: native,
        WINDOW_FIELD: windows,
        "codex_hold_version": version(windows),
    }


def attach(config: RuntimeConfig, rows: Iterable[dict[str, Any]]) -> None:
    codex = [row for row in rows if row.get("harness") == "codex"]
    if not config.annotations_enabled or not codex:
        return
    sightings = {
        str(row["sid"]): _greatest_time(prompt_reference(row, source) for source in SOURCE_FIELDS)
        for row in codex
    }
    stored = _latest(config, set(sightings), sightings)
    for row in codex:
        row.update(
            published(row, None if stored is None else stored.sessions.get(str(row["sid"]), ()))
        )


def prompt_held(row: Mapping[str, Any], source: str) -> bool:
    field = SOURCE_FIELDS.get(source)
    fields = row.get(PROMPT_FIELDS, [])
    return field is not None and (fields is None or (isinstance(fields, list) and field in fields))


def _fact_sid(fact: Any) -> str:
    if not isinstance(fact, dict) or fact.get("type") != "user_message":
        return ""
    source = records.as_dict(fact.get("source_session"))
    return str(source.get("sid") or "") if source.get("harness") == "codex" else ""


def eligible_facts(facts: Iterable[Any]) -> list[Any]:
    return [fact for fact in facts if not marked_held(fact)]


def marked_held(fact: Any) -> bool:
    return isinstance(fact, dict) and fact.get(HELD_FLAG) is True


def held_ids(facts: Iterable[Any], harness: str, sid: str) -> frozenset[str]:
    if harness != "codex":
        return frozenset()
    return frozenset(
        ref["fact_id"]
        for fact in facts
        if marked_held(fact) and (ref := fact_reference(fact, sid)) is not None
    )


def mark_facts(config: RuntimeConfig, facts: list[Any]) -> list[Any]:
    # Only native user facts reach this pass. Their producer admits them on the
    # original content blocks, including the shared Codex command exclusion.
    sids = [_fact_sid(fact) for fact in facts]
    if not config.annotations_enabled or not any(sids):
        return facts
    references = [fact_reference(fact, sid) for fact, sid in zip(facts, sids, strict=True)]
    sightings: dict[str, float] = {}
    for sid, reference in zip(sids, references, strict=True):
        if reference is not None:
            sightings[sid] = max(sightings.get(sid, 0.0), reference["at"])
    stored = _latest(config, set(sids) - {""}, sightings)
    return [
        {**fact, HELD_FLAG: True}
        if sid and held(None if stored is None else stored.sessions.get(sid, ()), reference)
        else fact
        for fact, sid, reference in zip(facts, sids, references, strict=True)
    ]


def mark(config: RuntimeConfig, context: dict[str, Any]) -> dict[str, Any]:
    semantic = records.as_dict(context.get("semantic"))
    facts = semantic.get("facts")
    if isinstance(facts, list):
        return {**context, "semantic": {**semantic, "facts": mark_facts(config, facts)}}
    return context
