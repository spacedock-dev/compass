"""Private coverage of the primary harness stores read for a board snapshot."""

from __future__ import annotations

import fnmatch
import glob
import os
import stat
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import io as runtime_io

if TYPE_CHECKING:
    import sqlite3 as sqlite3_types
    from collections.abc import Generator, Iterator

    from .config import RuntimeConfig
    from .state import RuntimeState


@dataclass
class SessionStoreCoverage:
    incomplete: bool = False


_session_store_coverage: ContextVar[SessionStoreCoverage | None] = ContextVar(
    "session_store_coverage", default=None
)


@contextmanager
def capture(*, enabled: bool) -> Iterator[SessionStoreCoverage]:
    coverage = SessionStoreCoverage()
    token = _session_store_coverage.set(coverage if enabled else None)
    try:
        yield coverage
    finally:
        _session_store_coverage.reset(token)


def tracking() -> bool:
    return _session_store_coverage.get() is not None


def mark_unread() -> None:
    coverage = _session_store_coverage.get()
    if coverage is not None:
        coverage.incomplete = True


def _store_stat(path: str, *, follow_symlinks: bool = True) -> os.stat_result | None:
    try:
        return os.stat(path, follow_symlinks=follow_symlinks)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError:
        mark_unread()
        return None


def admit_root(path: str) -> bool:
    if runtime_io.admit_harness_root(path):
        return True
    if tracking():
        info = _store_stat(path)
        if info is not None and stat.S_ISDIR(info.st_mode):
            mark_unread()
    return False


def _matching_entries(
    directory: str, component: str, *, observed: bool
) -> Generator[os.DirEntry[str], None, None]:
    # glob suppresses directory and literal lookup errors. Walk the same fixed-depth
    # patterns for Plan so an inaccessible store differs from a missing one.
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                if not entry.name.startswith(".") and fnmatch.fnmatch(entry.name, component):
                    yield entry
    except (FileNotFoundError, NotADirectoryError):
        if observed:
            mark_unread()
    except OSError:
        mark_unread()


def _matches(
    directory: str, pattern: tuple[str, ...], *, observed: bool = True
) -> Generator[str, None, None]:
    component, rest = pattern[0], pattern[1:]
    if not glob.has_magic(component):
        path = os.path.join(directory, component)
        if rest:
            yield from _matches(path, rest, observed=False)
        elif _store_stat(path, follow_symlinks=False) is not None:
            yield path
        return
    entries = _matching_entries(directory, component, observed=observed)
    try:
        for entry in entries:
            if not rest:
                yield entry.path
                continue
            try:
                is_directory = entry.is_dir()
            except OSError:
                mark_unread()
                continue
            if is_directory:
                yield from _matches(entry.path, rest)
    finally:
        entries.close()


def glob_under(root: str, *pattern: str) -> list[str]:
    if not tracking():
        return runtime_io.glob_under(root, *pattern)
    if not admit_root(root):
        return []
    return sorted(_matches(root, pattern))


def any_glob_under(root: str, *pattern: str) -> bool:
    if not tracking():
        return runtime_io.any_glob_under(root, *pattern)
    if not admit_root(root):
        return False
    matches = _matches(root, pattern)
    try:
        return next(matches, None) is not None
    finally:
        matches.close()


def glob_stores(config: RuntimeConfig, key: str, *pattern: str) -> list[str]:
    if not tracking():
        return runtime_io.glob_stores(config, key, *pattern)
    return [path for root in config.store_roots.get(key, ()) for path in glob_under(root, *pattern)]


def any_glob_stores(config: RuntimeConfig, key: str, *pattern: str) -> bool:
    if not tracking():
        return runtime_io.any_glob_stores(config, key, *pattern)
    return any(any_glob_under(root, *pattern) for root in config.store_roots.get(key, ()))


def any_store_dir(config: RuntimeConfig, key: str, *parts: str) -> bool:
    if not tracking():
        return runtime_io.any_store_dir(config, key, *parts)
    for root in config.store_roots.get(key, ()):
        if admit_root(root):
            info = _store_stat(os.path.join(root, *parts))
            if info is not None and stat.S_ISDIR(info.st_mode):
                return True
    return False


def existing_databases(config: RuntimeConfig, key: str) -> list[str]:
    if not tracking():
        return runtime_io.existing_stores(config, key)
    found = []
    for path in config.store_roots.get(key, ()):
        if admit_root(os.path.dirname(path)):
            info = _store_stat(path)
            if info is not None and stat.S_ISREG(info.st_mode):
                found.append(path)
    return found


def mtime(path: str) -> float | None:
    try:
        return os.path.getmtime(path)
    except OSError:
        mark_unread()
        return None


def open_database(path: str, state: RuntimeState) -> sqlite3_types.Connection:
    try:
        return runtime_io.open_sqlite_read_only(path, state)
    except runtime_io.sqlite_module.Error:
        mark_unread()
        raise


def record_database_error(
    state: RuntimeState,
    path: str,
    exc: BaseException,
    *,
    check_empty: sqlite3_types.Connection | None = None,
) -> None:
    if tracking() and (check_empty is None or not _database_has_no_schema(check_empty)):
        mark_unread()
    runtime_io.record_store_error(state, path, exc)


def _database_has_no_schema(connection: sqlite3_types.Connection) -> bool:
    try:
        return connection.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone() is None
    except runtime_io.sqlite_module.Error:
        return False
