"""Private coverage of the primary harness stores read for a board snapshot."""

from __future__ import annotations

import fnmatch
import glob
import os
import stat
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, NoReturn

from . import io as runtime_io

if TYPE_CHECKING:
    import sqlite3 as sqlite3_types
    from collections.abc import Callable, Generator, Iterable, Iterator
    from collections.abc import Set as AbstractSet

    from .config import RuntimeConfig
    from .state import RuntimeState


@dataclass
class SessionStoreCoverage:
    incomplete: bool = False
    discovered: dict[tuple[str, str | None], tuple[int, int, int]] = field(default_factory=dict)
    accounted_for: set[tuple[str, str | None]] = field(default_factory=set)
    harness: str | None = None
    unread_stores: set[str] = field(default_factory=set)
    aged_out_unended: bool = False
    end_observed: Callable[[str, str, float, float], bool] | None = None


_session_store_coverage: ContextVar[SessionStoreCoverage | None] = ContextVar(
    "session_store_coverage", default=None
)


@contextmanager
def capture(
    *, enabled: bool, end_observed: Callable[[str, str, float, float], bool] | None = None
) -> Iterator[SessionStoreCoverage]:
    coverage = SessionStoreCoverage(end_observed=end_observed)
    token = _session_store_coverage.set(coverage if enabled else None)
    try:
        yield coverage
        # A store can be back in place by this check even if collection missed it.
        for (path, harness), identity in coverage.discovered.items():
            with collecting(harness):
                info = _store_stat(path, observed=True)
                if (path, harness) not in coverage.accounted_for or (
                    info is not None and _store_identity(info) != identity
                ):
                    mark_unread()
    finally:
        _session_store_coverage.reset(token)


@dataclass
class HarnessReport:
    unread: bool = False
    error: str | None = None
    next_step: str | None = None


# The board needs store warnings even when Work map coverage is off.
_harness_report: ContextVar[HarnessReport | None] = ContextVar("harness_report", default=None)


@contextmanager
def collecting(harness: str | None) -> Iterator[HarnessReport]:
    report = HarnessReport()
    token = _harness_report.set(report)
    coverage = _session_store_coverage.get()
    previous = coverage.harness if coverage is not None else None
    if coverage is not None:
        coverage.harness = harness
    try:
        yield report
    finally:
        _harness_report.reset(token)
        if coverage is not None:
            coverage.harness = previous


def report_unread_store(message: str, *, next_step: str | None = None) -> None:
    """Keep readable siblings while warning both views about a whole missing store."""
    mark_unread()
    report = _harness_report.get()
    # A retry for another database cannot resolve an incomplete listing, whichever
    # tool asked the reader to check it.
    if report is not None and report.next_step in (None, "refresh_board"):
        report.error = message
        report.next_step = next_step


def tracking() -> bool:
    return _session_store_coverage.get() is not None


def mark_unread() -> None:
    if (report := _harness_report.get()) is not None:
        report.unread = True
    coverage = _session_store_coverage.get()
    if coverage is not None:
        coverage.incomplete = True
        if coverage.harness is not None:
            coverage.unread_stores.add(coverage.harness)


def _store_identity(info: os.stat_result) -> tuple[int, int, int]:
    return info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode)


def remember_discovered(path: str, *, file_type: int = stat.S_IFREG) -> None:
    coverage = _session_store_coverage.get()
    if coverage is not None:
        info = _store_stat(path, observed=True)
        if info is not None:
            coverage.discovered[path, coverage.harness] = (info.st_dev, info.st_ino, file_type)


def _account_for_store(path: str) -> bool:
    coverage = _session_store_coverage.get()
    if coverage is None:
        return True
    key = path, coverage.harness
    identity = coverage.discovered.get(key)
    if identity is None:
        return True
    info = _store_stat(path, observed=True)
    if info is None:
        return False
    if _store_identity(info) != identity:
        mark_unread()
        return False
    coverage.accounted_for.add(key)
    return True


def needs_age_evidence(now: float, activity: float) -> bool:
    return _age_coverage(now, activity) is not None


def _age_coverage(now: float, activity: float) -> SessionStoreCoverage | None:
    coverage = _session_store_coverage.get()
    if (
        coverage is not None
        and coverage.end_observed is not None
        and not coverage.aged_out_unended
        and 0 < activity < now
    ):
        return coverage
    return None


def note_age_omission(
    harness: str,
    sid: str | None,
    now: float,
    activity: float,
    *,
    is_session: Callable[[], bool] | None = None,
) -> None:
    # Only call from row-window exclusions. A missing or future timestamp fails
    # the same freshness check as an old one, but supplies no evidence of age.
    coverage = _age_coverage(now, activity)
    if coverage is None or coverage.end_observed is None:
        return
    if sid is not None and coverage.end_observed(harness, sid, now, activity):
        return
    if is_session is None or is_session():
        coverage.aged_out_unended = True


def keep_row(
    harness: str, sid: str, now: float, activity: float, *, active: bool, show_all: bool
) -> bool:
    if active or show_all:
        return True
    note_age_omission(harness, sid, now, activity)
    return False


def note_aged_stores(
    harness: str,
    now: float,
    candidates: Iterable[tuple[str, float]],
    read_link: Callable[[str], tuple[str, float] | None],
    visible: AbstractSet[str],
) -> None:
    """Follow old stores to the row they belong to, without adding them to the board."""
    owners: dict[str, tuple[str | None, float]] = {}
    for candidate, stamp in candidates:
        if not needs_age_evidence(now, stamp):
            continue
        trail: dict[str, float] = {}
        sid = candidate
        while sid not in owners:
            if sid in trail or (link := read_link(sid)) is None:
                owners[sid] = (None, 0.0)
                break
            parent, activity = link
            if not parent or parent == sid:
                owners[sid] = (sid, activity)
                break
            trail[sid] = activity
            sid = parent
        owner, activity = owners[sid]
        # Memoize suffixes so a deep worker chain is read once per collection.
        for child in reversed(trail):
            activity = max(activity, trail[child])
            owners[child] = (owner, activity)
        if owner is None:
            note_age_omission(harness, None, now, stamp)
        elif owner not in visible:
            note_age_omission(harness, owner, now, max(stamp, activity))


def _store_stat(
    path: str, *, follow_symlinks: bool = True, observed: bool = False
) -> os.stat_result | None:
    try:
        return os.stat(path, follow_symlinks=follow_symlinks)
    except (FileNotFoundError, NotADirectoryError):
        if observed:
            mark_unread()
        return None
    except OSError:
        mark_unread()
        return None


def is_store_dir(path: str) -> bool:
    if not tracking():
        return os.path.isdir(path)
    info = _store_stat(path)
    return info is not None and stat.S_ISDIR(info.st_mode)


def admit_root(path: str, *, tighten_permissions: bool = True) -> bool:
    if runtime_io.admit_harness_root(path, tighten_permissions=tighten_permissions):
        return True
    if tracking() and is_store_dir(path):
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
    directory: str, pattern: tuple[str, ...], *, collecting_stores: bool, observed: bool = True
) -> Generator[str, None, None]:
    if collecting_stores:
        _account_for_store(directory)
    component, rest = pattern[0], pattern[1:]
    if not glob.has_magic(component):
        path = os.path.join(directory, component)
        if rest:
            yield from _matches(path, rest, collecting_stores=collecting_stores, observed=False)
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
                yield from _matches(entry.path, rest, collecting_stores=collecting_stores)
    finally:
        entries.close()


def glob_under(root: str, *pattern: str, tighten_permissions: bool = True) -> list[str]:
    if not tracking():
        return runtime_io.glob_under(root, *pattern, tighten_permissions=tighten_permissions)
    if not admit_root(root, tighten_permissions=tighten_permissions):
        return []
    return sorted(_matches(root, pattern, collecting_stores=True))


def any_glob_under(root: str, *pattern: str) -> bool:
    if not tracking():
        return runtime_io.any_glob_under(root, *pattern)
    if not admit_root(root):
        return False
    matches = _matches(root, pattern, collecting_stores=False)
    try:
        path = next(matches, None)
        if path is None:
            return False
        remember_discovered(path)
        return True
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


def any_store_dir(
    config: RuntimeConfig, key: str, *parts: str, include_children: bool = False
) -> bool:
    if not tracking():
        return runtime_io.any_store_dir(config, key, *parts)
    found = False
    for root in config.store_roots.get(key, ()):
        path = os.path.join(root, *parts)
        if admit_root(root) and is_store_dir(path):
            remember_discovered(path, file_type=stat.S_IFDIR)
            if not include_children:
                return True
            found = True
            for entry in _matching_entries(path, "*", observed=True):
                if is_store_dir(entry.path):
                    remember_discovered(entry.path, file_type=stat.S_IFDIR)
    return found


def existing_databases(
    config: RuntimeConfig, key: str, *, tighten_permissions: bool = True
) -> list[str]:
    if not tracking():
        return runtime_io.existing_stores(config, key, tighten_permissions=tighten_permissions)
    found = []
    for path in config.store_roots.get(key, ()):
        if admit_root(os.path.dirname(path), tighten_permissions=tighten_permissions):
            info = _store_stat(path)
            if info is not None and stat.S_ISREG(info.st_mode):
                found.append(path)
    return found


def discover_sqlite_store(
    config: RuntimeConfig, key: str, *pattern: str, tighten_permissions: bool = True
) -> bool:
    """``tighten_permissions`` applies to a store named by its files, not by a pattern."""
    available = runtime_io.sqlite_available()
    if not available and not tracking():
        return False
    if pattern:
        found = any_glob_stores(config, key, *pattern)
    else:
        paths = existing_databases(config, key, tighten_permissions=tighten_permissions)
        for path in paths:
            remember_discovered(path)
        found = bool(paths)
    if found and not available:
        mark_unread()
    return found and available


def mtime(path: str) -> float | None:
    try:
        stamp = os.path.getmtime(path)
    except OSError:
        mark_unread()
        return None
    _account_for_store(path)
    return stamp


_FD_DIRECTORIES = ("/dev/fd", "/proc/self/fd")
# Other threads' opens make a window ambiguous. Measured with two to four threads opening files in
# a tight loop, three immediate attempts refused 1% to 43% of unchanged databases; yielding, then
# sleeping 0.5 ms and growing to 3 ms, bounds the added wait near 40 ms.
_BIND_BACKOFF = (0.0, 0.0005, 0.001, 0.002, *(0.003,) * 12)
_BIND_ATTEMPTS = len(_BIND_BACKOFF) + 1
_OPEN_NOTICE = "Compass couldn't open a session database. Try refreshing the board."
_CHANGED_DURING_OPEN = "database changed during open"
_UNBOUND_OPEN = "database open could not be bound to the checked file"


def _regular_file_descriptors() -> dict[int, tuple[int, int]] | None:
    """Identity of every regular file this process holds open, or None where it can't be read."""
    for directory in _FD_DIRECTORIES:
        try:
            names = os.listdir(directory)
        except OSError:
            continue
        found: dict[int, tuple[int, int]] = {}
        for name in names:
            try:
                info = os.fstat(int(name))
            except (OSError, ValueError):
                continue  # the listing's own descriptor, or one closed since
            if stat.S_ISREG(info.st_mode):
                found[int(name)] = (info.st_dev, info.st_ino)
        return found
    return None


def _open_bound(
    path: str, state: RuntimeState, identity: tuple[int, int, int]
) -> sqlite3_types.Connection | str:
    """Open the database, or return why the connection can't be shown to hold the checked file.

    Python's sqlite3 exposes no descriptor, and SQLite opens the main file by pathname inside
    `connect`, so the path can name another file by then. Descriptors that appear across the
    open are the only evidence of what it opened. Exactly
    one new regular file must appear: another thread's open lands in the same window, and a
    second descriptor that happens to match the checked file must not vouch for a replacement.
    """
    for attempt in range(_BIND_ATTEMPTS):
        if attempt:
            time.sleep(_BIND_BACKOFF[attempt - 1])
        before = _regular_file_descriptors()
        connection = runtime_io.open_sqlite_read_only(path, state)
        after = _regular_file_descriptors()
        if before is None or after is None:
            mark_unread()  # No descriptor table (Windows): nothing binds this open to the file.
            return connection
        opened = {fd: ident for fd, ident in after.items() if before.get(fd) != ident}
        if len(opened) == 1:
            if next(iter(opened.values())) == identity[:2]:
                return connection
            connection.close()
            return _CHANGED_DURING_OPEN  # one new file, and not the checked one: no retry
        connection.close()
    return _UNBOUND_OPEN


def open_database(path: str, state: RuntimeState) -> sqlite3_types.Connection:
    coverage = _session_store_coverage.get()
    if coverage is not None and (path, coverage.harness) not in coverage.discovered:
        remember_discovered(path)
    # Never hand SQLite a path that no longer names the file Compass checked.
    if not _account_for_store(path):
        return _refuse_open(path, state)
    try:
        if coverage is None:
            connection = runtime_io.open_sqlite_read_only(path, state)
        else:
            identity = coverage.discovered.get((path, coverage.harness))
            bound = _CHANGED_DURING_OPEN if identity is None else _open_bound(path, state, identity)
            if isinstance(bound, str):
                return _refuse_open(path, state, bound)
            connection = bound
    except runtime_io.sqlite_module.Error:
        report_unread_store(_OPEN_NOTICE)
        raise
    # Check while the new connection is open. A replacement can be gone
    # again by the time capture checks what is left at the path.
    if _account_for_store(path):
        return connection
    connection.close()
    return _refuse_open(path, state)


def _refuse_open(path: str, state: RuntimeState, message: str = _CHANGED_DURING_OPEN) -> NoReturn:
    report_unread_store(_OPEN_NOTICE)
    error = runtime_io.sqlite_module.OperationalError(message)
    runtime_io.record_store_error(state, path, error)
    raise error


def record_database_error(
    state: RuntimeState,
    path: str,
    exc: BaseException,
    *,
    check_empty: sqlite3_types.Connection | None = None,
) -> None:
    if tracking() and (check_empty is None or not database_has_no_schema(check_empty)):
        mark_unread()
    runtime_io.record_store_error(state, path, exc)


def database_has_no_schema(connection: sqlite3_types.Connection) -> bool:
    try:
        return connection.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone() is None
    except runtime_io.sqlite_module.Error:
        return False
