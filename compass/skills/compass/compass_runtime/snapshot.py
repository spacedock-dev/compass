"""The published dashboard snapshot: one built response per variant, versioned.

The revision is a pair, not an integer. A counter alone restarts at zero with
the process, so a tab frozen at revision 512 across a dashboard restart would
treat every later revision as older and never refetch again. Pairing it with
the server start stamp makes a restart visibly discontinuous, and a client
discards its cursor when the first element changes.

The counter is per process rather than per variant, so it orders every
published state a client could hold a cursor against.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from _thread import LockType
    from collections.abc import Callable

# Keyed as the memo keyed it: window hours paired with the show-all flag, so the
# two response variants stay separate.
SnapshotKey = tuple[float, bool]
# The server start stamp paired with a per-process counter. See the module
# docstring for why a bare counter is not enough.
Revision = tuple[float, int]
# Harness, published session ID, private working directory, and whether the board row
# recorded the session's end, in board order. An empty directory field means the live row
# supplied no usable path. Only the plan's lane join reads these.
SessionFolders = tuple[tuple[str, str, str, bool], ...]
SessionWaits = tuple[tuple[str, str, str], ...]
# Harness, published session ID, and the session's first and latest prompts as the board row
# publishes them: the person's, or for the first a message another local session sent it
# (`first_prompt_sender`). Only the plan's lane join reads these, for an issue a prompt named.
SessionPrompts = tuple[tuple[str, str, str, str], ...]
# Harness, published session ID, and the private folders of files the running session or its
# subagents wrote, newest first. Only the plan's lane join reads these.
SessionEdits = tuple[tuple[str, str, tuple[str, ...]], ...]


class PlanSessions(NamedTuple):
    folders: SessionFolders
    complete: bool
    waiting: SessionWaits = ()
    unread_stores: tuple[str, ...] = ()
    prompts: SessionPrompts = ()
    edits: SessionEdits = ()


class PlanCoverage(NamedTuple):
    collector_failed: bool = False
    aged_out_unended: bool = False
    unread_stores: tuple[str, ...] = ()

    def complete(self, *, show_all: bool) -> bool:
        return not (self.collector_failed or (self.aged_out_unended and not show_all))


_COMPLETE_COVERAGE = PlanCoverage()


class Entry(NamedTuple):
    revision: Revision
    body: bytes
    published_at: float
    published_monotonic: float | None
    validate: Callable[[], bool] | None
    folders: SessionFolders
    coverage: PlanCoverage
    waiting: SessionWaits
    prompts: SessionPrompts = ()
    edits: SessionEdits = ()
    generation: int = 0


def format_revision(revision: Revision) -> str:
    """The wire form: restart stamp, a dot, the counter."""
    started, counter = revision
    return f"{started:.0f}.{counter}"


class Snapshot:
    """One process's published responses, guarded by its own lock.

    The lock is held only across a dict read or write, never across collection
    and never across a socket write. A published entry is an immutable tuple, so
    a reader that has taken one cannot be torn by a concurrent publish.
    """

    def __init__(self, *, server_started: float) -> None:
        self.server_started = server_started
        self._lock: LockType = threading.Lock()
        self._counter = 0
        self._generation = 0
        self._last_clear = 0
        self._entries: dict[SnapshotKey, Entry] = {}

    def generation(self) -> int:
        """Read before collecting to detect saves and progress changes during the scan."""
        with self._lock:
            return self._generation

    def progress_changed(self) -> None:
        """Leave validated evidence for badges until the next board poll.

        A poll already in flight may carry an urgent event. Let it publish and
        announce that event, but make the next poll pick up the memo it missed.
        """
        with self._lock:
            self._generation += 1

    def publish(  # noqa: PLR0913 - body and private metadata share a revision fence
        self,
        key: SnapshotKey,
        body: bytes,
        *,
        now: float = 0.0,
        monotonic_now: float | None = None,
        generation: int | None = None,
        validate: Callable[[], bool] | None = None,
        folders: SessionFolders = (),
        coverage: PlanCoverage = _COMPLETE_COVERAGE,
        waiting: SessionWaits = (),
        prompts: SessionPrompts = (),
        edits: SessionEdits = (),
    ) -> tuple[Revision, bool]:
        """Mint a revision for `body`, and keep it unless a clear crossed the collection.

        Returns the revision and whether the body was kept: a body not kept is
        never served again, so the caller does not announce it.

        A body collected across a `clear` is answered to the request that
        collected it and never kept. A collection reads its stores near its
        start and publishes seconds later, so without this a save's clear
        landing in between was overwritten by the pre-save words with a fresh
        stamp, and the saving page's own refresh was served them (DRC-4760).
        The revision is still minted so the counter keeps ordering every body
        a client was handed.
        """
        with self._lock:
            self._counter += 1
            revision = (self.server_started, self._counter)
            kept = generation is None or self._last_clear <= generation <= self._generation
            if kept:
                self._entries[key] = Entry(
                    revision,
                    body,
                    now,
                    monotonic_now,
                    validate,
                    folders,
                    coverage,
                    waiting,
                    prompts,
                    edits,
                    self._generation if generation is None else generation,
                )
            return revision, kept

    def current(self, key: SnapshotKey) -> tuple[Revision, bytes] | None:
        with self._lock:
            entry = self._entries.get(key)
        if entry is None:
            return None
        return entry.revision, entry.body

    def session_folders(self, key: SnapshotKey) -> SessionFolders | None:
        """Private folder evidence for the same board rows and generation as the payload."""
        with self._lock:
            entry = self._entries.get(key)
        return None if entry is None else entry.folders

    def plan_sessions(
        self, window_hours: float, *, now: float, max_age: float, monotonic_now: float
    ) -> PlanSessions | None:
        with self._lock:
            default = self._entries.get((window_hours, False))
            all_sessions = self._entries.get((window_hours, True))
        candidates = [entry for entry in (default, all_sessions) if entry is not None]
        if not candidates:
            return None
        newest = max(candidates, key=lambda entry: entry.revision)
        show_all = newest is all_sessions
        older = default if show_all else all_sessions
        complete = newest.coverage.complete(show_all=show_all)
        if older is not None:
            # Older keys can prove a coverage gap. Their folders and waits cannot fill it.
            keys = {(harness, sid) for harness, sid, _, _ in newest.folders}
            complete = complete and all(
                (harness, sid) in keys for harness, sid, _, _ in older.folders
            )
        # A folder can still explain an association after the board memo expires.
        # A live request needs the same freshness and validation as the board.
        waiting = (
            newest.waiting
            if newest.waiting
            and self._entry_is_fresh(
                (window_hours, show_all),
                newest,
                now=now,
                max_age=max_age,
                monotonic_now=monotonic_now,
            )
            else ()
        )
        if waiting:
            with self._lock:
                if (
                    self._entries.get((window_hours, False)) is not default
                    or self._entries.get((window_hours, True)) is not all_sessions
                ):
                    waiting = ()
        return PlanSessions(
            newest.folders,
            complete,
            waiting,
            newest.coverage.unread_stores,
            newest.prompts,
            newest.edits,
        )

    def _entry_is_fresh(
        self,
        key: SnapshotKey,
        entry: Entry,
        *,
        now: float,
        max_age: float,
        monotonic_now: float | None,
    ) -> bool:
        # After a setback, an old response can appear recent again once the wall clock catches up.
        if not 0 <= now - entry.published_at < max_age:
            return False
        if (
            monotonic_now is not None
            and entry.published_monotonic is not None
            and not 0 <= monotonic_now - entry.published_monotonic < max_age
        ):
            return False
        if entry.validate is not None and not entry.validate():
            return False
        with self._lock:
            return self._entries.get(key) is entry

    def fresh(
        self,
        key: SnapshotKey,
        *,
        now: float,
        max_age: float,
        monotonic_now: float | None = None,
        for_badges: bool = False,
    ) -> tuple[Revision, bytes] | None:
        """Check evidence outside the lock and never reuse a response cleared during that check."""
        with self._lock:
            entry = self._entries.get(key)
            if entry is None or (not for_badges and entry.generation != self._generation):
                return None
        if self._entry_is_fresh(key, entry, now=now, max_age=max_age, monotonic_now=monotonic_now):
            return entry.revision, entry.body
        return None

    def drop_variant(self, key: SnapshotKey) -> None:
        """A newly collected view can disprove an identity in the other view."""
        with self._lock:
            self._entries.pop(key, None)

    def clear(self) -> None:
        """Drop every published variant, so the next read collects.

        The counter is deliberately not rewound. A client holding a cursor must
        see strictly higher revisions after an invalidation, or it would ignore
        the state that follows one. The generation moves too, so a collection
        already running is not kept over the drop (see `publish`).
        """
        with self._lock:
            self._entries.clear()
            self._generation += 1
            self._last_clear = self._generation

    def age(self, key: SnapshotKey, *, now: float) -> float | None:
        """Seconds since this variant was published, or None if it never was.

        None rather than zero: zero reads as fresh, which would let a cold GET
        skip the collection it needs.
        """
        with self._lock:
            entry = self._entries.get(key)
        if entry is None:
            return None
        return now - entry.published_at
