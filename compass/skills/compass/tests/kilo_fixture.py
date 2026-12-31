"""A Kilo Code store in the shape captured from 7.11.3.

The tables carry every column in `docs/captures/kilo/store-shapes-7.11.3-macos.jsonl`
and the JSON has its shapes. Tool parts take the `state.metadata` keys recorded
in `plugin-waits-7.11.3-macos.jsonl`; the values under them are made up.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

MODEL = "kilo-auto/free"

_SESSION = (
    "CREATE TABLE session (id TEXT PRIMARY KEY, project_id TEXT NOT NULL, workspace_id TEXT,"
    " parent_id TEXT, slug TEXT NOT NULL, directory TEXT NOT NULL, path TEXT,"
    " title TEXT NOT NULL, version TEXT NOT NULL, share_url TEXT, summary_additions INTEGER,"
    " summary_deletions INTEGER, summary_files INTEGER, summary_diffs TEXT, metadata TEXT,"
    " cost REAL NOT NULL DEFAULT 0, tokens_input INTEGER NOT NULL DEFAULT 0,"
    " tokens_output INTEGER NOT NULL DEFAULT 0, tokens_reasoning INTEGER NOT NULL DEFAULT 0,"
    " tokens_cache_read INTEGER NOT NULL DEFAULT 0,"
    " tokens_cache_write INTEGER NOT NULL DEFAULT 0, revert TEXT, permission TEXT, agent TEXT,"
    " model TEXT, time_created INTEGER NOT NULL, time_updated INTEGER NOT NULL,"
    " time_compacting INTEGER, time_archived INTEGER)"
)
_MESSAGE = (
    "CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT NOT NULL,"
    " time_created INTEGER NOT NULL, time_updated INTEGER NOT NULL, data TEXT NOT NULL)"
)
_PART = (
    "CREATE TABLE part (id TEXT PRIMARY KEY, message_id TEXT NOT NULL,"
    " session_id TEXT NOT NULL, time_created INTEGER NOT NULL,"
    " time_updated INTEGER NOT NULL, data TEXT NOT NULL)"
)
# Present and empty in the captured store.
_SESSION_MESSAGE = (
    "CREATE TABLE session_message (id TEXT PRIMARY KEY, session_id TEXT, type TEXT,"
    " seq INTEGER, time_created INTEGER, time_updated INTEGER, data TEXT)"
)
_SCHEMA = (_SESSION, _MESSAGE, _PART, _SESSION_MESSAGE)


def session_id(name: str) -> str:
    """A 30-character id, the captured length."""
    return f"ses_{name}".ljust(30, "0")


def _millis(when: float) -> int:
    return round(when * 1000)


@contextlib.contextmanager
def store(path: Path) -> Iterator[sqlite3.Connection]:
    """The database at ``path``, created with the captured tables when it is new."""
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with contextlib.closing(sqlite3.connect(path)) as db:
        if new:
            for statement in _SCHEMA:
                db.execute(statement)
        yield db
        db.commit()


def add_session(
    db: sqlite3.Connection,
    sid: str,
    *,
    when: float,
    title: str = "A Kilo session",
    parent: str | None = None,
    directory: str = "/w/proj",
    model: str = MODEL,
    created: float | None = None,
) -> None:
    """``when`` is the last update, and the creation too unless ``created`` says otherwise."""
    db.execute(
        "INSERT INTO session (id, project_id, parent_id, slug, directory, title, version,"
        " agent, model, time_created, time_updated)"
        " VALUES (?, 'prj', ?, 'slug', ?, ?, '7.11.3', 'code', ?, ?, ?)",
        (
            sid,
            parent,
            directory,
            title,
            json.dumps({"id": model, "providerID": "kilo", "variant": "default"}),
            _millis(when if created is None else created),
            _millis(when),
        ),
    )


def add_message(db: sqlite3.Connection, sid: str, mid: str, data: object, *, when: float) -> None:
    db.execute(
        "INSERT INTO message VALUES (?, ?, ?, ?, ?)",
        (
            mid,
            sid,
            _millis(when),
            _millis(when),
            data if isinstance(data, str) else json.dumps(data),
        ),
    )


def add_part(
    db: sqlite3.Connection,
    sid: str,
    mid: str,
    pid: str,
    data: object,
    *,
    when: float,
    updated: float | None = None,
) -> None:
    db.execute(
        "INSERT INTO part VALUES (?, ?, ?, ?, ?, ?)",
        (
            pid,
            mid,
            sid,
            _millis(when),
            _millis(when if updated is None else updated),
            data if isinstance(data, str) else json.dumps(data),
        ),
    )


def user_data(when: float) -> dict[str, Any]:
    return {
        "agent": "code",
        "editorContext": {"shell": "/bin/zsh"},
        "model": {"modelID": MODEL, "providerID": "kilo"},
        "role": "user",
        "summary": {"diffs": []},
        "system": "",
        "time": {"created": _millis(when)},
        "tools": {"question": True, "task": True},
    }


def assistant_data(when: float) -> dict[str, Any]:
    return {
        "agent": "code",
        "cost": 0,
        "mode": "code",
        "modelID": MODEL,
        "parentID": "msg_user",
        "path": {"cwd": "/w/proj", "root": "/w/proj"},
        "providerID": "kilo",
        "role": "assistant",
        "time": {"created": _millis(when)},
        "tokens": {
            "cache": {"read": 0, "write": 0},
            "input": 0,
            "output": 0,
            "reasoning": 0,
            "total": 0,
        },
    }


def add_prompt(db: sqlite3.Connection, sid: str, text: str, *, when: float, tag: str = "1") -> str:
    """One user message and its text part. Returns the message id."""
    mid = f"msg_u{tag}_{sid}"
    add_message(db, sid, mid, user_data(when), when=when)
    add_part(
        db,
        sid,
        mid,
        f"prt_u{tag}_{sid}",
        {"type": "text", "text": text, "time": {"start": _millis(when), "end": _millis(when)}},
        when=when,
    )
    return mid


def add_reply(
    db: sqlite3.Connection, sid: str, *, when: float, tag: str = "1", model_step: bool = True
) -> str:
    """One assistant message. Returns the message id.

    A model's reply opens with a `step-start` part. The message a `!` command
    leaves, and the one a named-agent `task` call leaves, have none.
    """
    mid = f"msg_a{tag}_{sid}"
    add_message(db, sid, mid, assistant_data(when), when=when)
    if model_step:
        # Sorts before every `prt_t` tool part, as Kilo's ascending ids do.
        data = {"type": "step-start", "snapshot": "x", "time": {"start": _millis(when)}}
        add_part(db, sid, mid, f"prt_0step{tag}_{sid}", data, when=when)
    return mid


# The `state.metadata` key names at each captured step. None is no `metadata` at all.
ALLOWED_RUNNING = ("approval", "output")
ASKED_TWICE = ("approval",)
HELPER_STARTED = ("approval", "model", "parentSessionId", "sessionId")


def tool_data(
    tool: str,
    status: str,
    *,
    started: float,
    metadata: tuple[str, ...] | None = None,
    helper: str | None = None,
    tool_input: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """One `tool` part. A running part has no `state.metadata` until Kilo writes one."""
    state: dict[str, Any] = {
        "input": {"command": "make"} if tool_input is None else tool_input,
        "status": status,
        "time": {"start": _millis(started)},
    }
    if status == "completed":
        state |= {"output": "done", "title": "done"}
        state["time"]["end"] = _millis(started + 1)
    if status == "error":
        state["error"] = "The user rejected permission to use this tool."
        state["time"]["end"] = _millis(started + 1)
    if metadata is not None:
        state["metadata"] = dict.fromkeys(metadata, "x")
        if helper is not None:
            state["metadata"]["sessionId"] = helper
    return {"callID": "call_1", "metadata": {}, "state": state, "tool": tool, "type": "tool"}


def add_tool(
    db: sqlite3.Connection,
    sid: str,
    mid: str,
    data: object,
    *,
    when: float,
    updated: float | None = None,
    tag: str = "1",
) -> str:
    pid = f"prt_t{tag}_{mid}"
    add_part(db, sid, mid, pid, data, when=when, updated=updated)
    return pid


def set_part(db: sqlite3.Connection, pid: str, data: object, *, updated: float) -> None:
    """Kilo rewrites a tool part in place as it moves from one step to the next."""
    db.execute(
        "UPDATE part SET data = ?, time_updated = ? WHERE id = ?",
        (json.dumps(data), _millis(updated), pid),
    )
