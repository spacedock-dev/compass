"""Private observations of Claude Code progress check context limits."""

from __future__ import annotations

import hashlib
import json
import os
import threading
from typing import TYPE_CHECKING, Any, NamedTuple

from . import analyze_diagnostics, settings
from . import io as runtime_io
from .config import remove_state_file

if TYPE_CHECKING:
    from .config import RuntimeConfig

FILENAME = "compass-context-windows.json"
MAX_LIMIT_TOKENS = 999_999_999
MAX_EPOCH_SECONDS = analyze_diagnostics.MAX_LEARNED_EPOCH
_MAX_ROWS = 32
_MAX_BYTES = 4096
_KEY_LIMIT = 2**128
_WRITE_LOCK = threading.Lock()


class Window(NamedTuple):
    limit_tokens: int
    learned_at: int
    # Older records lack the setting and calibrated cap. Start with the default setting and
    # the reserve-based allowance until a reader tries another setting.
    configured_bytes: int = settings.DEFAULTS.analyze_prompt_bytes
    sized_bytes: int = 0

    def applies(self, configured: int) -> bool:
        return self.configured_bytes == configured


def route_key(provider: str, model: str, destination: str) -> int | None:
    # An unnamed destination could be a different deployment on the next press.
    if provider != "claude" or not destination:
        return None
    route = json.dumps([provider, model, destination]).encode()
    return int.from_bytes(hashlib.blake2b(route, digest_size=16).digest())


def _path(config: RuntimeConfig) -> str:
    return str(config.state_dir / FILENAME)


def _valid_row(row: Any) -> bool:
    return (
        isinstance(row, list)
        and len(row) in (3, 5)
        and all(type(value) is int for value in row)
        and 0 <= row[0] < _KEY_LIMIT
        and 0 < row[1] <= MAX_LIMIT_TOKENS
        and 0 < row[2] <= MAX_EPOCH_SECONDS
        and (
            len(row) == 3
            or analyze_diagnostics.SIZING_FLOOR_BYTES
            <= min(row[3:])
            <= max(row[3:])
            <= analyze_diagnostics.SIZING_CEILING_BYTES
        )
    )


def _read(config: RuntimeConfig) -> dict[int, Window]:
    try:
        fd = runtime_io.open_regular(_path(config), root=config.state_home)
        with os.fdopen(fd, "rb") as stream:
            if os.fstat(stream.fileno()).st_nlink != 1:
                return {}
            raw = stream.read(_MAX_BYTES + 1)
        if len(raw) > _MAX_BYTES:
            return {}
        rows = json.loads(raw)
    except (OSError, ValueError, RecursionError):
        return {}
    if (
        not isinstance(rows, list)
        or len(rows) > _MAX_ROWS
        or not all(_valid_row(row) for row in rows)
    ):
        return {}
    windows = {row[0]: Window(*row[1:]) for row in rows}
    return windows if len(windows) == len(rows) else {}


def lookup(config: RuntimeConfig | None, key: int | None) -> Window | None:
    return _read(config).get(key) if config is not None and key is not None else None


def observe(
    config: RuntimeConfig,
    key: int,
    *,
    at: int,
    limit: int | None,
    successful_estimate: int | None,
    configured_bytes: int = 0,
    sized_bytes: int = 0,
    retried: Window | None = None,
) -> None:
    """Update an observation or reapply it after a trial at a changed setting."""
    with (
        _WRITE_LOCK,
        runtime_io.held_file_lock(
            _path(config) + ".lock", wait=0.2, root=config.state_home
        ) as held,
    ):
        if held != runtime_io.LOCK_HELD:
            return
        windows = _read(config)
        current = windows.get(key)
        if limit is not None and (current is None or limit < current.limit_tokens):
            row = [key, limit, at]
            if configured_bytes or sized_bytes:
                row.extend((configured_bytes, sized_bytes))
            if not _valid_row(row):
                return
            windows[key] = Window(*row[1:])
        elif (
            current is not None
            and successful_estimate is not None
            and successful_estimate > current.limit_tokens
        ):
            del windows[key]
        elif current is not None and current == retried:
            updated = current._replace(
                configured_bytes=configured_bytes,
                sized_bytes=current.sized_bytes or analyze_diagnostics.SIZING_CEILING_BYTES,
            )
            if not _valid_row([key, *updated]):
                return
            windows[key] = updated
        else:
            return
        newest = sorted(windows, key=lambda key: windows[key].learned_at, reverse=True)[:_MAX_ROWS]
        try:
            runtime_io.atomic_write_owner_only(
                _path(config),
                json.dumps(
                    [
                        [
                            key,
                            *(windows[key] if windows[key].sized_bytes else windows[key][:2]),
                        ]
                        for key in newest
                    ]
                ),
                root=config.state_home,
                sync=True,
            )
        except OSError:
            # This optional observation cannot prevent the check outcome from being saved.
            return


def forget(config: RuntimeConfig) -> bool:
    """Called with the lifecycle lock held and all dashboards for this home stopped."""
    path = _path(config)
    try:
        os.close(runtime_io.open_regular(path, root=config.state_home))
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return remove_state_file(path)
