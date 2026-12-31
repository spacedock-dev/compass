"""Kilo Code collection from its read-only SQLite store.

Kilo keeps OpenCode's 1.x layout, so `collectors/opencode.py` does the reading.
What differs is here: the file, the name on the rows, and the folder's
permissions, which Compass leaves alone because `KILO_DB` can name a file anywhere.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from compass_runtime import io as runtime_io
from compass_runtime import store_coverage
from compass_runtime.collectors import opencode

if TYPE_CHECKING:
    from compass_runtime.config import RuntimeConfig
    from compass_runtime.sessions import Session
    from compass_runtime.state import RuntimeState

KILO = opencode.Product("kilo", "Kilo Code", "check_kilo")


def discover(config: RuntimeConfig, _state: RuntimeState) -> bool:
    return store_coverage.discover_sqlite_store(config, "kilo.db", tighten_permissions=False)


def collect(
    config: RuntimeConfig,
    state: RuntimeState,
    now: float,
    window_hours: float,
    show_all: bool,
) -> list[Session]:
    if not runtime_io.sqlite_available():
        return []
    databases = store_coverage.existing_databases(config, "kilo.db", tighten_permissions=False)
    return opencode.collect_databases(config, state, databases, now, window_hours, show_all, KILO)
