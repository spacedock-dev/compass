"""Time windows opened by Copy message on Codex sessions."""

from __future__ import annotations

import contextlib
import ctypes
import hashlib
import json
import os
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, TypedDict

from . import io as runtime_io
from . import records

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping

    from .config import RuntimeConfig

WINDOWS_PER_SESSION: Final = 32
HELD_FLAG: Final = "codex_held"
PROMPT_FIELDS: Final = "codex_held_prompt_fields"
NATIVE_FIELDS: Final = "codex_prompt_sources"
SOURCE_FIELDS: Final = {"first-prompt": "first_prompt", "latest-prompt": "title"}

# Refuse further writes at this limit. Evicting a session would release its held messages.
_READ_CAP_BYTES = 2 << 20
_LOCK_WAIT_SECONDS = 10.0
# Replacing null with any finite JSON float grows the file by fewer than 32 bytes.
_CLOSURE_RESERVE_BYTES = 32
_WRITE_LOCK = threading.Lock()
_Window = tuple[float, float | None]
_Windows = tuple[_Window, ...]
Completion = tuple[str, float]


@dataclass
class _Store:
    sessions: dict[str, _Windows]
    opened_after: dict[str, str]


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
    if not isinstance(pending, dict) or any(
        sid not in windows
        or windows[sid][-1][1] is not None
        or not isinstance(generation, str)
        or (
            generation
            and (len(generation) != 32 or any(c not in "0123456789abcdef" for c in generation))
        )
        for sid, generation in pending.items()
    ):
        return None
    return _Store(windows, pending)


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
            data["opened_after"] = updated.opened_after
        payload = json.dumps(data, separators=(",", ":"))
        pending = sum(windows[-1][1] is None for windows in updated.sessions.values())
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
        return {"fact_id": fact_id, "at": at}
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
        if not generation or generation == opened_after.get(sid) or stamp < opened:
            continue
        closed = (*windows[:-1], (opened, stamp))
        sessions[sid] = _coalesce(tuple(sorted(closed, key=lambda pair: pair[0])))
        opened_after.pop(sid, None)
    return _Store(sessions, opened_after)


def _latest(config: RuntimeConfig, sids: set[str]) -> _Store | None:
    from . import annotation_file  # noqa: PLC0415 - annotation publication also writes holds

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
    with annotation_file.hold_completions(config, pending, wait=0.0, make_home=False) as completed:
        if completed is None:
            return _read(config)
        return close_locked(config, completed)


def close_locked(config: RuntimeConfig, completed: Mapping[str, Completion]) -> _Store | None:
    stored = _read(config)
    if stored is None or _close_sessions(stored, completed) == stored:
        return stored
    return _update(config, lambda current: _close_sessions(current, completed), wait=0.0) or _read(
        config
    )


def register(config: RuntimeConfig, sid: str, at: float) -> bool:
    """Open a window ordered against committed readings, including tied wall times."""
    from . import annotation_file  # noqa: PLC0415 - annotation publication also writes holds

    stamp = _time(at)
    if not stamp:
        return False
    with annotation_file.hold_completions(
        config, {sid}, wait=_LOCK_WAIT_SECONDS, make_home=True
    ) as completed:
        if completed is None:
            return False
        generation = completed.get(sid, ("", 0.0))[0]

        def change(stored: _Store) -> _Store:
            stored = _close_sessions(stored, completed)
            windows = stored.sessions.get(sid, ())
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
                {**stored.opened_after, sid: generation},
            )

        return _update(config, change, wait=_LOCK_WAIT_SECONDS, opening=True) is not None


def for_session(config: RuntimeConfig, sid: str) -> _Windows | None:
    stored = _latest(config, {sid})
    return None if stored is None else stored.sessions.get(sid, ())


def before_save(config: RuntimeConfig, sid: str, completed: Completion) -> _Windows | None:
    """Recheck under the annotation writer, using the completion it already holds."""
    stored = close_locked(config, {sid: completed})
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
        "codex_hold_version": version(windows),
    }


def attach(config: RuntimeConfig, rows: Iterable[dict[str, Any]]) -> None:
    codex = [row for row in rows if row.get("harness") == "codex"]
    if not config.annotations_enabled or not codex:
        return
    stored = _latest(config, {str(row["sid"]) for row in codex})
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


def classify_facts(
    config: RuntimeConfig, facts: list[Any], *, focused_sid: str | None = None
) -> tuple[list[Any], dict[str, str | None]]:
    # Only native user facts reach this pass. Their producer admits them on the
    # original content blocks, including the shared Codex command exclusion.
    sids = [_fact_sid(fact) for fact in facts]
    named = set(sids) - {""}
    if focused_sid:
        named.add(focused_sid)
    if not config.annotations_enabled or not named:
        return facts, {}
    stored = _latest(config, named)
    ranges = {sid: None if stored is None else stored.sessions.get(sid, ()) for sid in named}
    return (
        [
            {**fact, HELD_FLAG: True}
            if sid and held(ranges[sid], fact_reference(fact, sid))
            else fact
            for fact, sid in zip(facts, sids, strict=True)
        ],
        {sid: version(windows) for sid, windows in ranges.items()},
    )


def mark_facts(config: RuntimeConfig, facts: list[Any]) -> list[Any]:
    return classify_facts(config, facts)[0]


def mark(
    config: RuntimeConfig, context: dict[str, Any], *, publish_versions: bool = False
) -> dict[str, Any]:
    semantic = records.as_dict(context.get("semantic"))
    facts = semantic.get("facts")
    if isinstance(facts, list):
        classified, versions = classify_facts(config, facts)
        return {
            **context,
            "semantic": {**semantic, "facts": classified},
            **({"codex_hold_versions": versions} if publish_versions and versions else {}),
        }
    return context
