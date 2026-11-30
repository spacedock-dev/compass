"""Time windows opened by Copy message on Codex sessions."""

from __future__ import annotations

import contextlib
import json
import os
import threading
from typing import TYPE_CHECKING, Any, Final

from . import io as runtime_io
from . import records

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping

    from .config import RuntimeConfig

WINDOWS_PER_SESSION: Final = 32
HELD_FLAG: Final = "codex_held"
PROMPT_FIELDS: Final = "codex_held_prompt_fields"
SOURCE_FIELDS: Final = {"first-prompt": "first_prompt", "latest-prompt": "title"}

# Refuse further writes at this limit. Evicting a session would release its held messages.
_READ_CAP_BYTES = 2 << 20
_LOCK_WAIT_SECONDS = 10.0
_WRITE_LOCK = threading.Lock()
_Window = tuple[float, float | None]
_Windows = tuple[_Window, ...]
_Store = dict[str, _Windows]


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
        if end is None or start <= end or (closed is not None and closed <= start):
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
            or data.keys() != {"v", "sessions"}
            or type(data["v"]) is not int
            or data["v"] != 1
        ):
            return None
        sessions = data["sessions"]
        if not isinstance(sessions, dict):
            return None
        return {sid: _windows(windows) for sid, windows in sessions.items()}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError):
        return None


@contextlib.contextmanager
def _lock(config: RuntimeConfig, wait: float) -> Iterator[bool]:
    if not _WRITE_LOCK.acquire(timeout=wait):
        yield False
        return
    try:
        with runtime_io.held_file_lock(store_path(config) + ".lock", wait=wait) as held:
            yield held in (runtime_io.LOCK_HELD, runtime_io.LOCK_UNSUPPORTED)
    finally:
        _WRITE_LOCK.release()


def _update(
    config: RuntimeConfig, change: Callable[[_Store], _Store], *, wait: float
) -> _Store | None:
    with _lock(config, wait) as locked:
        if not locked:
            return None
        stored = _read(config)
        if stored is None:
            return None
        updated = change(stored)
        if updated == stored:
            return stored
        payload = json.dumps({"v": 1, "sessions": updated}, separators=(",", ":"))
        if len(payload) > _READ_CAP_BYTES:
            return None
        try:
            runtime_io.atomic_write_owner_only(
                store_path(config), payload, root=str(config.state_home)
            )
        except (OSError, ValueError):
            return None
        return updated


def held(windows: _Windows | None, at: Any) -> bool:
    """The same inclusive time test for every source. Unreadable is fail-closed."""
    stamp = _time(at)
    return windows is None or any(
        not stamp or (opened <= stamp and (closed is None or stamp <= closed))
        for opened, closed in windows
    )


def _close(windows: _Windows, at: Any) -> _Windows:
    stamp = _time(at)
    if windows and windows[-1][1] is None and windows[-1][0] < stamp:
        return (*windows[:-1], (windows[-1][0], stamp))
    return windows


def _close_sessions(stored: _Store, completed: Mapping[str, Any]) -> _Store:
    return {sid: _close(windows, completed.get(sid)) for sid, windows in stored.items()}


def _completed(config: RuntimeConfig, sids: set[str]) -> dict[str, float]:
    from . import annotations  # noqa: PLC0415 - annotation saves also consult holds

    entries = annotations.load(config)
    return {
        entry["sid"]: entry["reading_completed_at"]
        for entry in entries
        if entry["harness"] == "codex" and entry["sid"] in sids and "reading_completed_at" in entry
    }


def _latest(config: RuntimeConfig, sids: set[str]) -> _Store | None:
    stored = _read(config)
    if stored is None:
        return None
    pending = {sid for sid in sids if stored.get(sid) and stored[sid][-1][1] is None}
    if not pending:
        return stored
    completed = _completed(config, pending)
    if _close_sessions(stored, completed) == stored:
        return stored
    # Keep an open window if closure could not be persisted. An unreadable
    # current file still withholds all Codex adoptions.
    return _update(config, lambda current: _close_sessions(current, completed), wait=0.0) or _read(
        config
    )


def close(config: RuntimeConfig, sid: str, completed_at: Any) -> None:
    """Called at successful reading publication, while that reading is still the latest."""
    stored = _read(config)
    windows = stored.get(sid, ()) if stored is not None else ()
    if _close(windows, completed_at) != windows:
        _update(config, lambda current: _close_sessions(current, {sid: completed_at}), wait=0.0)


def _coalesce(windows: _Windows) -> _Windows:
    merged: list[_Window] = []
    for start, end in windows:
        if merged and merged[-1][1] is None:
            break
        if merged and (previous_end := merged[-1][1]) is not None and start <= previous_end:
            merged[-1] = (merged[-1][0], None if end is None else max(previous_end, end))
        else:
            merged.append((start, end))
    return tuple(merged)


def register(config: RuntimeConfig, sid: str, at: float) -> bool:
    """Open a window for this press, preserving any hold that already covers it."""
    stamp = _time(at)
    if not stamp:
        return False
    # Annotation publication can close a window under its own writer lock.
    # Read the completion before taking the hold lock, so that order stays one-way.
    completed = _completed(config, {sid}).get(sid)

    def change(stored: _Store) -> _Store:
        windows = _close(stored.get(sid, ()), completed)
        if not held(windows, stamp) or any(closed == stamp for _, closed in windows):
            # Concurrent presses can reach the writer out of timestamp order.
            # If one opens inside an earlier gap, extending it only holds more.
            new = _close(((stamp, None),), completed)[0]
            windows = _coalesce(tuple(sorted((*windows, new), key=lambda pair: pair[0])))
            if len(windows) > WINDOWS_PER_SESSION:
                windows = ((windows[0][0], windows[1][1]), *windows[2:])
        return {**stored, sid: windows}

    try:
        runtime_io.ensure_owner_dir(str(config.state_home), root=str(config.state_home))
    except OSError:
        return False
    return _update(config, change, wait=_LOCK_WAIT_SECONDS) is not None


def for_session(config: RuntimeConfig, sid: str) -> _Windows | None:
    stored = _latest(config, {sid})
    return None if stored is None else stored.get(sid, ())


def before_save(config: RuntimeConfig, sid: str, completed_at: Any) -> _Windows | None:
    """Recheck under the annotation writer, using the completion it already holds."""
    close(config, sid, completed_at)
    stored = _read(config)
    return None if stored is None else stored.get(sid, ())


def published(row: Mapping[str, Any], windows: _Windows | None) -> dict[str, list[str] | None]:
    if windows is None:
        return {PROMPT_FIELDS: None}
    fields = {"first_prompt": row.get("first_prompt_at"), "title": row.get("prompt_at")}
    return {PROMPT_FIELDS: [field for field, at in fields.items() if held(windows, at)]}


def attach(config: RuntimeConfig, rows: Iterable[dict[str, Any]]) -> None:
    codex = [row for row in rows if row.get("harness") == "codex"]
    if not config.annotations_enabled or not codex:
        return
    stored = _latest(config, {str(row["sid"]) for row in codex})
    for row in codex:
        row.update(published(row, None if stored is None else stored.get(str(row["sid"]), ())))


def prompt_held(row: Mapping[str, Any], source: str) -> bool:
    field = SOURCE_FIELDS.get(source)
    fields = row.get(PROMPT_FIELDS, [])
    return field is not None and (fields is None or (isinstance(fields, list) and field in fields))


def _fact_sid(fact: Any) -> str:
    if not isinstance(fact, dict) or fact.get("type") != "user_message":
        return ""
    source = records.as_dict(fact.get("source_session"))
    return str(source.get("sid") or "") if source.get("harness") == "codex" else ""


def mark_facts(config: RuntimeConfig, facts: list[Any]) -> list[Any]:
    # Only native user facts reach this pass. Their producer admits them on the
    # original content blocks, including the shared Codex command exclusion.
    sids = [_fact_sid(fact) for fact in facts]
    if not config.annotations_enabled or not any(sids):
        return facts
    stored = _latest(config, set(sids) - {""})
    return [
        {**fact, HELD_FLAG: True}
        if sid and held(None if stored is None else stored.get(sid, ()), fact.get("at"))
        else fact
        for fact, sid in zip(facts, sids, strict=True)
    ]


def mark(config: RuntimeConfig, context: dict[str, Any]) -> dict[str, Any]:
    semantic = records.as_dict(context.get("semantic"))
    facts = semantic.get("facts")
    if isinstance(facts, list):
        return {**context, "semantic": {**semantic, "facts": mark_facts(config, facts)}}
    return context
