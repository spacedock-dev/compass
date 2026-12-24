"""Who may write the annotation store now: the file lock and the writers in this process."""

from __future__ import annotations

import contextlib
import os
import threading
import time
from typing import TYPE_CHECKING

from compass_runtime import io as runtime_io

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from compass_runtime.config import RuntimeConfig
    from compass_runtime.state import RuntimeState


def store_path(config: RuntimeConfig) -> str:
    """Where annotations live: beside the state file, but not per port.

    The reader's words are the reader's, not the instance's, so they survive a
    restart and a different --port. Same placement and same reason as
    `dismissals.store_path`.
    """
    return os.path.join(config.state_home, "compass-annotations.json")


# How long a write waits for another dashboard's write before answering
# `unwritable`. A write holds the lock for one read, one fsync and one rename,
# so anything near this is a stuck holder rather than a queue.
_STORE_LOCK_WAIT_SECONDS = 10.0
# How long a collection's `annotation_file.refresh` waits for the same locks before keeping the
# copy it has. Long enough to outlast a write in progress, short because the
# board must not stall behind a stuck holder (`annotation_file._locked_store`'s
# measured stall); giving up costs one collection a copy that is one save old. A dashboard's
# first collection has no copy to keep, so it waits `_STORE_LOCK_WAIT_SECONDS`.
_REFRESH_LOCK_WAIT_SECONDS = 0.25
# What `_store_locks` yields when this process's own writer lock stayed held
# past the wait: a save here was queued behind one that is still waiting.
_QUEUED = "queued"
# What it yields when asked not to create a lock file that does not exist: this
# process's two locks are held and the OS lock is not taken.
_UNLOCKED = "unlocked"

# Why `annotation_file.fresh` has no store to give, spelled for the reading route's reply.
# Busy: another write held the store past the wait, so the words are there and
# unreadable for now. Unavailable: the lock file refuses this user, or the file
# cannot be read whole.
FRESH_BUSY = "annotation-store-busy"
FRESH_UNAVAILABLE = "annotation-store-unavailable"


def lock_path(config: RuntimeConfig) -> str:
    """The file every write locks, beside the store rather than the store itself.

    Not the store: the store is replaced by a rename on every write, so a lock
    on it would be a lock on a file the next writer no longer opens, and
    Windows refuses to replace a file another handle holds locked.
    """
    return f"{store_path(config)}.lock"


# Store paths this process has already said cannot be locked, so a board on a
# filesystem without locks says it once rather than on every save.
_UNLOCKABLE_NAMED: set[str] = set()
_UNLOCKABLE_NAMED_LOCK = threading.Lock()

# One writer per store per process, before the OS lock. Keyed by store path
# rather than held on a state, so two dashboards in one process share it, and
# never `annotation_lock`, so `annotation_file.active` does not wait behind it. A
# collection's `annotation_file.refresh` takes it too, for its own bounded wait.
_WRITERS: dict[str, threading.Lock] = {}
_WRITERS_LOCK = threading.Lock()
# The stores this thread is writing now. A writer that calls another writer
# would wait out its own lock and then blame another dashboard, so it raises.
_WRITING = threading.local()


def _writer_lock(path: str) -> threading.Lock:
    with _WRITERS_LOCK:
        return _WRITERS.setdefault(path, threading.Lock())


def _writing() -> set[str]:
    paths: set[str] | None = getattr(_WRITING, "paths", None)
    if paths is None:
        paths = set()
        _WRITING.paths = paths
    return paths


@contextlib.contextmanager
def _store_locks(
    config: RuntimeConfig,
    state: RuntimeState | None,
    *,
    wait: float,
    make_home: bool,
    create_lock: bool = True,
) -> Iterator[str]:
    """The three locks `_locked_store` describes, in its order, on one `wait` deadline.

    Yields the OS lock's answer from `held_file_lock`, or `_QUEUED` when this
    process's writer lock stayed held, or `_UNLOCKED` when `create_lock` is
    False and there is no lock file to take. `annotation_lock` is held under
    every answer but `_QUEUED` and `LOCK_BUSY`, which hold nothing the caller
    may read under.
    """
    path = store_path(config)
    writing = _writing()
    if path in writing:
        msg = f"already writing the annotation store {path}; a writer called a writer"
        raise RuntimeError(msg)
    deadline = time.monotonic() + wait
    writer = _writer_lock(path)
    if not writer.acquire(timeout=wait):
        yield _QUEUED
        return
    writing.add(path)
    try:
        if make_home:
            # The lock file sits in the state home, which the first save creates.
            with contextlib.suppress(OSError):
                runtime_io.ensure_owner_dir(str(config.state_home), root=str(config.state_home))
        if not create_lock and not os.path.lexists(lock_path(config)):
            with state.annotation_lock if state is not None else contextlib.nullcontext():
                yield _UNLOCKED
            return
        with runtime_io.held_file_lock(
            lock_path(config), wait=max(0.0, deadline - time.monotonic())
        ) as held:
            if held == runtime_io.LOCK_BUSY or state is None:
                yield held
            else:
                with state.annotation_lock:
                    yield held
    finally:
        writing.discard(path)
        writer.release()


def _name_unlockable(config: RuntimeConfig, diagnostic_sink: Callable[[str], None]) -> None:
    """Say once per process that this store's saves are exclusive only within it."""
    path = store_path(config)
    with _UNLOCKABLE_NAMED_LOCK:
        if path in _UNLOCKABLE_NAMED:
            return
        _UNLOCKABLE_NAMED.add(path)
    # Owner approval needed: the wording of this line.
    runtime_io.diag(
        f"Compass: the annotation store {runtime_io.value(path)} "
        "cannot be locked on this filesystem; "
        "saves from another dashboard sharing this home may overwrite each other",
        diagnostic_sink,
    )
