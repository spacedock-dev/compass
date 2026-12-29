"""One session's permission for Compass's goal checks, and every note sent into it.

One private file per session, named by Claude Code's full session id. The Stop hook looks for that
file before anything else, so a session nobody allowed costs it one stat. The terminal turns notes
off here directly, so off works with no dashboard running.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from compass_runtime import io as runtime_io

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

FOLDER: Final = "auto-steer"
RECORD_CAP_BYTES: Final = 512 * 1024
# Shorter than the hook waits for a claim, so a busy record is a refusal and not a late note.
LOCK_WAIT_SEC: Final = 0.5
RELEASED: Final = "released.json"
SESSION: Final = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


class Store:
    """One session's permission and notes."""

    def __init__(self, home: str | os.PathLike[str], session_id: str) -> None:
        if not SESSION.fullmatch(session_id):
            raise ValueError("not a Claude Code session id")
        self.home = str(home)
        self.session_id = session_id
        self.path = Path(home) / FOLDER / f"{session_id}.json"

    def read(self) -> dict[str, Any]:
        """The record; an absent, damaged or oversized one is an empty one, which allows nothing."""
        try:
            with os.fdopen(runtime_io.open_regular(self.path, root=self.home), "rb") as stream:
                raw = stream.read(RECORD_CAP_BYTES + 1)
            value = json.loads(raw) if len(raw) <= RECORD_CAP_BYTES else None
        except (OSError, ValueError, RecursionError):
            return {}
        if not isinstance(value, dict) or value.get("session_id") != self.session_id:
            return {}
        return value if isinstance(value.get("notes"), list) else {}

    @contextlib.contextmanager
    def held(self) -> Iterator[dict[str, Any]]:
        """The record under its lock. The caller writes with `write` before leaving."""
        runtime_io.ensure_owner_dir(self.home)
        runtime_io.ensure_owner_dir(str(self.path.parent), root=self.home)
        with runtime_io.held_file_lock(
            f"{self.path}.lock", wait=LOCK_WAIT_SEC, root=self.home
        ) as lock:
            if lock != runtime_io.LOCK_HELD:
                raise OSError("the notes record is busy")
            if os.path.lexists(self.path) and not (record := self.read()):
                # Starting again from empty would forget how many notes were sent.
                raise OSError("the notes record is unreadable")
            yield record if os.path.lexists(self.path) else {"notes": []}

    def write(self, record: Mapping[str, Any]) -> None:
        runtime_io.atomic_write_owner_only(
            str(self.path),
            json.dumps({**record, "v": 1, "session_id": self.session_id}, separators=(",", ":")),
            root=self.home,
        )

    def switch(self, *, on: bool, now: float, **changed: Any) -> bool:
        """Save the permission; the notes and their count stay. False when it was not saved."""
        if not on and self.read().get("on") is not True:
            return True  # Nothing is allowed already, a damaged record included.
        fresh = {"offer": None, "stepped_from": None, **({} if on else {"press": None})}
        try:
            with self.held() as record:
                self.write({**record, **fresh, **changed, "on": on, "changed_at": now})
        except OSError:
            return False
        return True

    def cancel(self) -> bool | None:
        """Drop a waiting press: whether there was one, or None when that could not be saved."""
        if not self.read().get("press"):
            return False
        try:
            with self.held() as record:
                waiting = bool(record.get("press"))
                # Nothing was sent, so the next press need not wait out the minute.
                self.write({**record, "press": None, "pressed_at": None})
        except OSError:
            return None
        return waiting


def kept_going(home: str, session_id: str, *, after: float, stop: float) -> bool:
    """Whether the stop recorded at `stop` is one a note answered, so the turn went on.

    Claude Code writes its stop record either way. A printed note between the agent's last words
    (`after`) and that record tells the two apart, until the reply lands and settles it.
    """
    if not SESSION.fullmatch(session_id):
        return False
    return any(
        sent.get("printed") is True and after <= sent["at"] <= stop
        for sent in Store(home, session_id).read().get("notes", [])
    )


def released(home: str, *, now: float, window: float) -> list[float] | None:
    """When this machine's notes inside the window were released; None when it can't be read."""
    path = Path(home) / FOLDER / RELEASED
    if not os.path.lexists(path):
        return []
    try:
        with os.fdopen(runtime_io.open_regular(path, root=home), "rb") as stream:
            times = json.loads(stream.read(RECORD_CAP_BYTES))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(times, list) or any(type(at) not in (int, float) for at in times):
        return None
    return [at for at in times if at > now - window]


def count_release(home: str, *, now: float, limit: int, window: float) -> bool | None:
    """Count one note against the whole machine before it is released. False when over the limit.

    None when the count could not be read or saved, which also releases nothing. A time later than
    `now` still counts, so a clock set back does not open the limit.
    """
    path = Path(home) / FOLDER / RELEASED
    try:
        with runtime_io.held_file_lock(f"{path}.lock", wait=LOCK_WAIT_SEC, root=home) as lock:
            if lock != runtime_io.LOCK_HELD:
                return None
            recent = released(home, now=now, window=window)
            if recent is None:
                return None
            if len(recent) >= limit:
                return False
            runtime_io.atomic_write_owner_only(str(path), json.dumps([*recent, now]), root=home)
    except OSError:
        return None
    return True


def named(home: str, sid: str) -> list[Store]:
    """The records whose session id is `sid`, or starts with it when `sid` is the short form."""
    if SESSION.fullmatch(sid):
        return [Store(home, sid)]
    if re.fullmatch(r"[0-9a-f]{8}", sid) is None:
        return []
    found = sorted((Path(home) / FOLDER).glob(f"{sid}-*.json"))
    return [Store(home, path.stem) for path in found if SESSION.fullmatch(path.stem)]
