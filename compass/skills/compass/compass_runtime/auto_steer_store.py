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
    from collections.abc import Callable, Iterator, Mapping

FOLDER: Final = "auto-steer"
RECORD_CAP_BYTES: Final = 512 * 1024
# Shorter than the hook waits for a claim, so a busy record is a refusal and not a late note.
LOCK_WAIT_SEC: Final = 0.5
PAUSE_CAP_BYTES: Final = 1024
RELEASED: Final = "released.json"
# The pause of a hook still at work. One that stays so was cut short, and got no answer.
ASKING: Final = "asking"
# The words of a note, which an old one gives up when the record grows. The limits need the rest.
WORDS: Final = ("text", "asked", "reply", "says")
SESSION: Final = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def _number(value: Any) -> bool:
    return type(value) in (int, float) and 0 <= value < 1e12  # Also refuses NaN and infinity.


def _texts(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(text, str) for text in value)


def _sound_note(note: Any) -> bool:
    if not isinstance(note, dict) or not _number(note.get("at")):
        return False
    if not re.fullmatch(r"[0-9a-f]{1,64}", str(note.get("id"))):
        return False
    says, asked = note.get("says"), note.get("asked")
    if "text" not in note:
        return True
    return (
        isinstance(note["text"], str)
        and isinstance(asked, list)
        and _texts(asked)
        and isinstance(note.get("reply", ""), str | None)
        and (says is None or (_texts(says) and len(says) == len(asked)))
    )


def _sound(record: Mapping[str, Any]) -> bool:
    """Whether every part another function reads has the shape Compass writes."""
    press, approved, offer = (record.get(name) for name in ("press", "approved", "offer"))
    notes = record.get("notes")
    return (
        isinstance(notes, list)
        and all(map(_sound_note, notes))
        and isinstance(record.get("setting", ""), str)
        and isinstance(record.get("stepped_from"), str | None)
        and type(record.get("forgiven", 0)) is int
        and (record.get("pressed_at") is None or _number(record["pressed_at"]))
        and (
            press is None
            or (
                isinstance(press, dict)
                and all(_number(press.get(name)) for name in ("at", "until", "revision"))
                and isinstance(press.get("words"), str)
            )
        )
        and (
            approved is None
            or (
                isinstance(approved, dict)
                and isinstance(approved.get("words"), str)
                and _number(approved.get("at"))
            )
        )
        and (
            offer is None
            or (
                isinstance(offer, dict)
                and isinstance(offer.get("id"), str)
                and _number(offer.get("until"))
            )
        )
    )


class Store:
    """One session's permission and notes."""

    def __init__(self, home: str | os.PathLike[str], session_id: str) -> None:
        if not SESSION.fullmatch(session_id):
            raise ValueError("not a Claude Code session id")
        self.home = str(home)
        self.session_id = session_id
        self.path = Path(home) / FOLDER / f"{session_id}.json"
        self.pause_path = self.path.with_suffix(".pause.json")

    def read(self) -> dict[str, Any]:
        """The record; an absent, damaged or oversized one is an empty one, which allows nothing.

        The Claude collector reads this for every session, so a wrong shape must stop here.
        """
        try:
            with os.fdopen(runtime_io.open_regular(self.path, root=self.home), "rb") as stream:
                raw = stream.read(RECORD_CAP_BYTES + 1)
            value = json.loads(raw) if len(raw) <= RECORD_CAP_BYTES else None
        except (OSError, ValueError, RecursionError):
            return {}
        if not isinstance(value, dict) or value.get("session_id") != self.session_id:
            return {}
        return value if _sound(value) else {}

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
        """Save it, taking the words of the oldest notes out until it is one `read` accepts."""
        notes = list(record["notes"])
        whole = [n for n, sent in enumerate(notes) if isinstance(sent, dict) and "text" in sent]
        while len(text := self._text({**record, "notes": notes})) > RECORD_CAP_BYTES and whole:
            oldest = whole.pop(0)
            notes[oldest] = {k: v for k, v in notes[oldest].items() if k not in WORDS}
        runtime_io.atomic_write_owner_only(str(self.path), text, root=self.home)

    def _text(self, record: Mapping[str, Any]) -> str:
        """As ASCII, so that its length is its size on disk."""
        return json.dumps({**record, "v": 1, "session_id": self.session_id}, separators=(",", ":"))

    def last_pause(self) -> dict[str, Any] | None:
        """The last pause the Stop hook marked: when, and why no check went in ("" when one did)."""
        try:
            with os.fdopen(runtime_io.open_regular(self.pause_path, root=self.home), "rb") as file:
                value = json.loads(file.read(PAUSE_CAP_BYTES))
        except (OSError, ValueError, RecursionError):
            return None
        sound = isinstance(value, dict) and _number(value.get("at"))
        return value if sound and isinstance(value.get("why"), str) else None

    def mark_pause(self, at: float, why: str) -> None:
        """Replace the last pause. Its own file, so it neither waits for the record nor harms it."""
        with contextlib.suppress(OSError):
            runtime_io.atomic_write_owner_only(
                str(self.pause_path), json.dumps({"at": at, "why": why}), root=self.home
            )

    def switch(
        self,
        *,
        on: bool,
        now: float,
        still: Callable[[Mapping[str, Any]], bool] = lambda _: True,
        **changed: Any,
    ) -> bool:
        """Save the permission; the notes and their count stay. False when it was not saved.

        `still` is asked again under the lock, for a change that is allowed only from what is saved.
        """
        if not on and self.read().get("on") is not True:
            return True  # Nothing is allowed already, a damaged record included.
        fresh = {"offer": None, "stepped_from": None, **({} if on else {"press": None})}
        try:
            with self.held() as record:
                if not still(record):
                    return False
                self.write({**record, **fresh, **changed, "on": on, "changed_at": now})
        except OSError:
            return False
        return True

    def miss(self, asked_at: float) -> bool:
        """End the press asked for at `asked_at`, which the card is about to call missed.

        It keeps its place so the card can say so. False when that press is gone or was not saved.
        """
        try:
            with self.held() as record:
                press = record.get("press")
                if not press or press["at"] != asked_at:
                    return False
                missed = {**press, "missed": True}
                self.write({**record, "press": missed, "pressed_at": None})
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


def _times(path: Path, home: str) -> list[float] | None:
    if not os.path.lexists(path):
        return []
    try:
        with os.fdopen(runtime_io.open_regular(path, root=home), "rb") as stream:
            times = json.loads(stream.read(RECORD_CAP_BYTES))
    except (OSError, ValueError, RecursionError):
        return None
    return times if isinstance(times, list) and all(map(_number, times)) else None


def _count(
    home: str, now: float, window: float, limit: int, *, one_more: bool
) -> tuple[list[float], bool] | None:
    """This window's releases and whether one more was counted, saved under the machine's lock.

    A time later than `now` was counted by a clock that ran ahead. It is saved as now: dropping it
    would let a clock change open the limit, and keeping it would close the limit until that date.
    """
    path = Path(home) / FOLDER / RELEASED
    try:
        with runtime_io.held_file_lock(f"{path}.lock", wait=LOCK_WAIT_SEC, root=home) as lock:
            if lock != runtime_io.LOCK_HELD or (times := _times(path, home)) is None:
                return None
            recent = [min(at, now) for at in times if at > now - window]
            counted = one_more and len(recent) < limit
            recent += [now] if counted else []
            if recent != times:
                runtime_io.atomic_write_owner_only(str(path), json.dumps(recent), root=home)
    except OSError:
        return None
    return recent, counted


def released(home: str, *, now: float, window: float) -> list[float] | None:
    """When this machine's notes inside the window were released; None when it can't be read."""
    times = _times(Path(home) / FOLDER / RELEASED, home)
    if times is None:
        return None
    if any(at > now for at in times):
        _count(home, now, window, 0, one_more=False)
    return [min(at, now) for at in times if at > now - window]


def count_release(home: str, *, now: float, limit: int, window: float) -> bool | None:
    """Count one note against the whole machine before it is released. False when over the limit.

    None when the count could not be read or saved, which also releases nothing.
    """
    found = _count(home, now, window, limit, one_more=True)
    return None if found is None else found[1]


def named(home: str, sid: str) -> list[Store]:
    """The records whose session id is `sid`, or starts with it when `sid` is the short form."""
    if SESSION.fullmatch(sid):
        return [Store(home, sid)]
    if re.fullmatch(r"[0-9a-f]{8}", sid) is None:
        return []
    found = sorted((Path(home) / FOLDER).glob(f"{sid}-*.json"))
    return [Store(home, path.stem) for path in found if SESSION.fullmatch(path.stem)]
