"""Kilo Code collection from its read-only SQLite store.

Kilo keeps OpenCode's 1.x layout, so `collectors/opencode.py` does the reading.
What differs is here: the file, the name on the rows, the folder's permissions,
which Compass leaves alone because `KILO_DB` can name a file anywhere, and the
waits, which Kilo's store marks on its own.

A tool part that is `running` with no `state.metadata` is an open permission
request or question. Measured on 7.11.3:
`docs/captures/kilo/plugin-waits-7.11.3-macos.jsonl`.
"""

from __future__ import annotations

import itertools
from typing import TYPE_CHECKING, Any, Final, NamedTuple

from compass_runtime import io as runtime_io
from compass_runtime import records, sessions, store_coverage
from compass_runtime.collectors import opencode

if TYPE_CHECKING:
    from compass_runtime.config import RuntimeConfig
    from compass_runtime.sessions import Session
    from compass_runtime.state import RuntimeState

KILO = opencode.Product("kilo", "Kilo Code", "check_kilo")

# Kilo's own tools that can ask. A custom or MCP tool keeps the open shape for
# its whole run and the store does not tell the two apart, so none is named here.
# `edit`, `apply_patch`, `webfetch` and `skill` are read from Kilo's source at
# 7.11.3 rather than captured. `websearch` writes metadata before it asks.
_ASKING_TOOLS: Final = frozenset(
    {
        "apply_patch",
        "bash",
        "edit",
        "glob",
        "grep",
        "question",
        "read",
        "skill",
        "task",
        "todowrite",
        "webfetch",
        "write",
    }
)
# A tool a rule allows passed through the open shape for 25 ms at most. The same
# floor as Copilot's, far above that and far below any answer a person gives.
_MIN_WAIT_STAND_SEC: Final = 2.0


class _Request(NamedTuple):
    since: float
    question: bool
    message_at: float


def _newest_reply(
    con: Any, config: RuntimeConfig, sid: str, gaps: set[str]
) -> tuple[Any, float] | None:
    """The id and start of the newest assistant message.

    A newer user message is read past: Kilo can save a prompt while a permission
    is still open. A newer message of any other kind means no claim.
    """
    rows = con.execute(
        "SELECT id, time_created, data FROM message WHERE session_id = ? "
        "ORDER BY time_created DESC, id DESC LIMIT ?",
        (sid, config.sql_message_limit),
    )
    for row in rows:
        role = opencode.history_data(row["data"], gaps).get("role")
        if role == "user":
            continue
        if role != "assistant":
            break
        return row["id"], records.norm_epoch(row["time_created"])
    return None


def _asked_at(
    config: RuntimeConfig, now: float, data: dict[str, Any], updated: Any
) -> float | None:
    """When the request on this part opened, or None when the part is not one."""
    tool = data.get("tool")
    state = records.as_dict(data.get("state"))
    if (
        data.get("type") != "tool"
        or not isinstance(tool, str)
        or tool not in _ASKING_TOOLS
        or state.get("status") != "running"
        # Presence only: nothing here reads what the tool was given.
        or "input" not in state
    ):
        return None
    since = records.norm_epoch(records.as_dict(state.get("time")).get("start"))
    if not since:
        return None
    if "metadata" in state:
        # A shell command asks again when it reaches outside the project: it has
        # its first approval and no output yet. A file tool's second request
        # looks the same as a slow edit, so it is not claimed.
        metadata = state["metadata"]
        if not (
            tool == "bash"
            and isinstance(metadata, dict)
            and "approval" in metadata
            and "output" not in metadata
        ):
            return None
        since = records.norm_epoch(updated)
    stood = sessions.age(config, now, since) if since else None
    return since if stood is not None and stood >= _MIN_WAIT_STAND_SEC else None


def _request(
    con: Any, config: RuntimeConfig, now: float, sid: str, gaps: set[str]
) -> _Request | None:
    """The oldest request open on the newest reply. An older reply's cannot be answered."""
    reply = _newest_reply(con, config, sid, gaps)
    if reply is None:
        return None
    message_id, message_at = reply
    found = []
    for row in con.execute(
        "SELECT data, time_updated FROM part WHERE message_id = ? ORDER BY id DESC LIMIT ?",
        (message_id, config.sql_message_limit),
    ):
        data = opencode.history_data(row["data"], gaps)
        since = _asked_at(config, now, data, row["time_updated"])
        if since is not None:
            found.append(_Request(since, data["tool"] == "question", message_at))
    return min(found, default=None)


def _chain(sid: str, parents: dict[str, str]) -> list[str] | None:
    """``sid`` and each session above it, or None when no listed session is at the top."""
    chain = [sid]
    while parent := parents[chain[-1]]:
        if parent not in parents or parent in chain:
            return None
        chain.append(parent)
    return chain


def _is_foreground_helper(
    con: Any, config: RuntimeConfig, parent: str, child: str, gaps: set[str]
) -> bool:
    """Whether the newest `task` part naming ``child`` blocks ``parent`` until it ends.

    `background` is read from Kilo's source at 7.11.3; no capture holds one.
    """
    for row in con.execute(
        "SELECT data FROM part WHERE session_id = ? AND instr(data, ?) "
        "ORDER BY time_created DESC, id DESC LIMIT ?",
        (parent, child, config.sql_message_limit),
    ):
        data = opencode.history_data(row["data"], gaps)
        metadata = records.as_dict(records.as_dict(data.get("state")).get("metadata"))
        if data.get("tool") == "task" and metadata.get("sessionId") == child:
            return metadata.get("background") is not True
    # Nothing links the two. A false clear is worse than a request that stays.
    return False


def _left_behind(
    con: Any, config: RuntimeConfig, chain: list[str], asked: float, gaps: set[str]
) -> bool:
    """Whether a session above has replied since, past a helper it was waiting for.

    A killed helper keeps the open shape for good, even once its parent is resumed.
    """
    for child, parent in itertools.pairwise(chain):
        reply = _newest_reply(con, config, parent, gaps)
        if reply is not None and reply[1] > asked:
            return _is_foreground_helper(con, config, parent, child, gaps)
    return False


def _waits(
    con: Any,
    config: RuntimeConfig,
    now: float,
    window_sec: float,
    rows: list[tuple[Any, float]],
) -> tuple[dict[str, opencode.Wait], set[str]]:
    parents = {row["id"]: row["parent_id"] for row, _ in rows}
    found: dict[str, opencode.Wait] = {}
    unread: set[str] = set()
    for row, updated in rows:
        sid = row["id"]
        # An abandoned request ages out with the activity window, and there is no
        # other limit on a real one.
        if not sessions.is_fresh(config, now, updated, window_sec):
            continue
        chain = _chain(sid, parents)
        if chain is None:
            continue
        gaps: set[str] = set()
        try:
            request = _request(con, config, now, sid, gaps)
            if request is not None and _left_behind(con, config, chain, request.message_at, gaps):
                request = None
        except runtime_io.sqlite_module.Error:
            gaps.add(sessions.UNREAD_HISTORY)
            request = None
        top = chain[-1]
        if gaps:
            unread.add(top)
        if request is None:
            continue
        asked = "question" if request.question else "permission request"
        wait = opencode.Wait(
            state="needs_input",
            since=request.since,
            detail=asked if sid == top else f"a helper's {asked}",
            helper=None if sid == top else sid,
        )
        held = found.get(top)
        # The session's own request first, then the one that has stood longest.
        if held is None or (wait.helper is not None, wait.since) < (
            held.helper is not None,
            held.since,
        ):
            found[top] = wait
    return found, unread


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
    return opencode.collect_databases(
        config, state, databases, now, window_hours, show_all, KILO, _waits
    )
