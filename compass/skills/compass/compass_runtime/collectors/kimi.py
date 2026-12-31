"""Kimi Code sessions, their helpers and what they are waiting on the reader for.

Below Kimi Code's `sessions` folder Compass opens `<workspace>/<session>/state.json`
and each agent's `agents/<id>/wire.jsonl`, a log Kimi appends to. From a tool call it
keeps the tool's name, and from a request to the reader that it is open and of which
kind. The record shapes are in `docs/captures/kimi/`.
"""

from __future__ import annotations

import json
import os
import re
from collections import deque
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, BinaryIO, Final, NamedTuple

from compass_runtime import harness_prompts, records, sessions, store_coverage, turns
from compass_runtime import io as runtime_io
from compass_runtime import state as runtime_state
from compass_runtime.collectors import pi
from compass_runtime.redaction import rows

if TYPE_CHECKING:
    from collections.abc import Iterator

    from compass_runtime.config import RuntimeConfig
    from compass_runtime.sessions import Session
    from compass_runtime.state import RuntimeState

KNOWN_PROTOCOLS: Final = frozenset({"1.5"})
MAIN: Final = "main"
# The kinds that need a person. `user_tool` was never raised in the capture, so it is
# not called a wait.
WAIT_DETAILS: Final = {"approval": "approval request", "question": "question"}
_UNREAD: Final = (sessions.UNREAD_BLOCK, sessions.UNREAD_HISTORY, sessions.UNREAD_TOKENS)
_DURATIONS: Final = 50
# Far more model calls than the rate window can hold.
_USAGE_EVENTS: Final = 1000
_NAME_CAP_CHARS: Final = 70
# More output tokens than one reply can hold. JSON has no largest number, and one past a
# float's range would raise in the rate and take every row with it.
_TOKENS_CAP: Final = 1_000_000_000
# A message the reader queued starts by itself. On 2.11.1 it came 6 ms after a turn's end
# and 11 ms after a `!` command's last message; every typed one came 5 s or more after the
# record before it.
_QUEUED_WITHIN_SEC: Final = 1.0
# What a first read of a long log still takes from the part it skips: what is open, what
# closed it and who is in the background. Its tokens and turn lengths are not counted.
_SETTLING: Final = frozenset(
    {
        "turn.prompt",
        "turn.ended",
        "interaction.request",
        "interaction.resolved",
        "subagent.spawned",
        "task.started",
        "forked",
        "context.undone",
    }
)
# Cheap enough to try on every skipped line; the line's own type is checked after it.
_SETTLING_LINE: Final = re.compile("|".join(f'"{re.escape(k)}"' for k in _SETTLING).encode())


class Spawn(NamedTuple):
    """What the log of the agent that started a helper says of it."""

    name: str | None
    background: bool
    at: float
    task: str = ""
    # When Kimi said, on reopening the session, that this helper had died with the process.
    lost_at: float = 0.0


# What is taken of a helper whose `subagent.spawned` is not in reach: a background one,
# which keeps its request until the reader speaks, where the other guess could hide it.
_UNKNOWN_SPAWN: Final = Spawn(None, True, 0)


@dataclass
class Wire:
    """What has been read of one agent's `wire.jsonl`."""

    identity: tuple[int, int] = (0, 0)
    pos: int = 0
    protocol: str | None = None
    first_ts: float = 0.0
    last_event_ts: float = 0.0
    # The time of the record before the one being read, of any type. 0 when it has none.
    previous_at: float = 0.0
    prompted_at: float = 0.0
    user_prompted_at: float = 0.0
    # The newest of the reader's prompts that was typed, not queued.
    typed_at: float = 0.0
    # When `kimi fork` made this log out of another one. 0 when it did not.
    forked_at: float = 0.0
    undone_at: float = 0.0
    turn_start: float = 0.0
    ended_at: float = 0.0
    # "open", "completed", or "ended" for any other way. None before any turn record.
    turn: str | None = None
    durations: deque[float] = field(default_factory=lambda: deque(maxlen=_DURATIONS))
    tools: dict[str, str] = field(default_factory=dict)
    requests: dict[str, tuple[float, str]] = field(default_factory=dict)
    spawned: dict[str, Spawn] = field(default_factory=dict)
    usage_events: deque[tuple[float, int]] = field(
        default_factory=lambda: deque(maxlen=_USAGE_EVENTS)
    )
    usage_seen: bool = False
    usage_model: str | None = None
    bound_model: str | None = None

    @property
    def model(self) -> str | None:
        return self.usage_model or self.bound_model


class Helper(NamedTuple):
    requests: list[tuple[float, str]]  # the ones the reader can still answer
    row: dict[str, Any]


def _at(value: Any) -> float:
    try:
        return records.norm_epoch(value)
    except OverflowError:  # an integer too long to be a float
        return 0


def _label(value: Any, limit: int) -> str | None:
    return (rows.safe_text(value, limit).strip() or None) if isinstance(value, str) else None


def _words(value: Any, limit: int) -> str:
    return rows.redact_clip(records.extract_text(value), limit) if isinstance(value, str) else ""


def _folder(value: Any) -> str:
    """`cwd` as a path, or "": a NUL or a lone surrogate raises where the folder is looked up."""
    if not isinstance(value, str) or "\x00" in value:
        return ""
    try:
        value.encode()
    except UnicodeEncodeError:
        return ""
    return value


def _prompted(wire: Wire, record: dict[str, Any], at: float) -> None:
    wire.turn, wire.turn_start = "open", at
    wire.prompted_at = at or wire.prompted_at
    origin = records.as_dict(record.get("origin"))
    if origin.get("status") == "lost" and (task := origin.get("taskId")):
        for agent, spawn in wire.spawned.items():
            if spawn.task == task:
                wire.spawned[agent] = spawn._replace(lost_at=at or spawn.lost_at)
    if origin.get("kind") == "user":
        wire.user_prompted_at = at or wire.user_prompted_at
        if at - wire.previous_at > _QUEUED_WITHIN_SEC:
            wire.typed_at = at
    # A killed process never closes what it asked; a later turn in the same file does.
    wire.requests.clear()
    wire.tools.clear()


def _ended(wire: Wire, record: dict[str, Any], at: float) -> None:
    if wire.turn_start and at > wire.turn_start:
        wire.durations.append(at - wire.turn_start)
    wire.turn_start = 0
    wire.turn = "completed" if record.get("reason") == "completed" else "ended"
    wire.ended_at = at
    wire.tools.clear()


def _looped(wire: Wire, record: dict[str, Any], _at: float) -> None:
    event = records.as_dict(record.get("event"))
    kind, call = event.get("type"), event.get("toolCallId")
    # A new step after a finished turn is work again. With no turn record at all, which
    # is the tail of one very long turn, any step says a turn is open.
    if kind == "step.begin" or wire.turn is None:
        wire.turn = "open"
    if not isinstance(call, str):
        return
    if kind == "tool.call":
        wire.tools[call] = _label(event.get("name"), sessions.TOOL_NAME_CAP_CHARS) or "tool"
    elif kind == "tool.result":
        wire.tools.pop(call, None)


def _asked(wire: Wire, record: dict[str, Any], at: float) -> None:
    request, kind = record.get("id"), record.get("kind")
    if isinstance(request, str) and isinstance(kind, str) and kind in WAIT_DETAILS:
        wire.requests[request] = (at, kind)


def _answered(wire: Wire, record: dict[str, Any], _at: float) -> None:
    request = record.get("id")
    if isinstance(request, str):
        wire.requests.pop(request, None)


def _used(wire: Wire, record: dict[str, Any], at: float) -> None:
    # Only this record is counted: `step.end` and `subagent.completed` repeat its tokens.
    if record.get("usageScope") == "prediction":
        return
    wire.usage_model = _label(record.get("model"), sessions.MODEL_CAP_CHARS) or wire.usage_model
    output = records.as_dict(record.get("usage")).get("output")
    if type(output) is int and 0 <= output <= _TOKENS_CAP:  # not a bool
        wire.usage_seen = True
        wire.usage_events.append((at, output))


def _bound(wire: Wire, record: dict[str, Any], _at: float) -> None:
    wire.bound_model = _label(record.get("modelAlias"), sessions.MODEL_CAP_CHARS) or (
        wire.bound_model
    )


def _forked(wire: Wire, _record: dict[str, Any], at: float) -> None:
    # The copy carries what the original had open, and nothing in the fork can answer
    # or finish it. Its tokens were the original's, so they are not counted twice.
    wire.forked_at = at or wire.forked_at
    wire.requests.clear()
    wire.tools.clear()
    wire.usage_events.clear()
    wire.turn_start = 0
    if wire.turn == "open":
        wire.turn = "ended"


def _undone(wire: Wire, _record: dict[str, Any], at: float) -> None:
    # While anything is asked Kimi's terminal takes the keyboard, so `/undo` means nothing
    # is, and it writes no `interaction.resolved` for what a killed process left.
    wire.undone_at = at or wire.undone_at
    wire.requests.clear()
    wire.tools.clear()
    wire.turn, wire.turn_start = "ended", 0


def _task_started(wire: Wire, record: dict[str, Any], _at: float) -> None:
    # Ctrl+B writes this and no new `subagent.spawned`. The record's own `agentId` is the
    # parent; a swarm member can have one that is not detached.
    info = records.as_dict(record.get("info"))
    agent = info.get("agentId")
    if info.get("detached") is True and isinstance(agent, str) and agent in wire.spawned:
        task = info.get("taskId")
        wire.spawned[agent] = wire.spawned[agent]._replace(
            background=True, task=task if isinstance(task, str) else ""
        )


def _spawned(wire: Wire, record: dict[str, Any], at: float) -> None:
    agent = record.get("subagentId")
    if not isinstance(agent, str):
        return
    # A damaged later record for the same helper leaves what was already read standing.
    known = wire.spawned.get(agent, _UNKNOWN_SPAWN)
    name = _label(record.get("description"), _NAME_CAP_CHARS) or _label(
        record.get("subagentName"), _NAME_CAP_CHARS
    )
    background = record.get("runInBackground")
    wire.spawned[agent] = known._replace(
        name=name or known.name,
        background=background if isinstance(background, bool) else known.background,
        at=at or known.at,
    )


_APPLY: Final = {
    "turn.prompt": _prompted,
    "turn.ended": _ended,
    "context.append_loop_event": _looped,
    "interaction.request": _asked,
    "interaction.resolved": _answered,
    "usage.record": _used,
    "profile.bind": _bound,
    "subagent.spawned": _spawned,
    "forked": _forked,
    "context.undone": _undone,
    "task.started": _task_started,
}


def _record(line: bytes) -> dict[str, Any] | None:
    try:
        record = json.loads(line)
    except (ValueError, RecursionError):
        return None
    return record if isinstance(record, dict) and isinstance(record.get("type"), str) else None


def _apply(wire: Wire, line: bytes, config: RuntimeConfig, now: float) -> None:
    if (record := _record(line)) is None:
        return
    kind = record["type"]
    if kind == "metadata":
        version = record.get("protocol_version")
        wire.protocol = version if isinstance(version, str) else None
        return
    at = _at(record.get("time"))
    # A time too far ahead of the clock cuts nothing off and publishes nothing.
    believed = sessions.newest_plausible(config, now, (at,))
    wire.first_ts = wire.first_ts or believed
    wire.last_event_ts = max(wire.last_event_ts, at)
    if apply := _APPLY.get(kind):
        apply(wire, record, believed)
    wire.previous_at = at


def _time_of(line: bytes) -> float:
    return _at((_record(line) or {}).get("time"))


def _skip_to_tail(
    config: RuntimeConfig, source: BinaryIO, wire: Wire, size: int, now: float
) -> None:
    """Start a first read of a very long log near its end.

    It keeps the version the log opens with, and what the skipped part settled, applied
    once and in order: without that a dead request comes back and an open one is lost.
    """
    if size <= config.turn_scan_max_bytes:
        return
    cut = size - config.turn_scan_max_bytes
    _apply(wire, source.readline(config.first_line_json_cap_bytes), config, now)
    before = b""  # the last whole record, for a queued prompt's timing
    while source.tell() <= cut:
        line = source.readline()
        if not line.endswith(b"\n"):
            source.seek(-len(line), os.SEEK_CUR)  # still being written
            break
        if _SETTLING_LINE.search(line) and (_record(line) or {}).get("type") in _SETTLING:
            wire.previous_at = _time_of(before) if before else wire.previous_at
            _apply(wire, line, config, now)
        if line.startswith(b"{") and line.rstrip().endswith(b"}"):
            before = line
    wire.previous_at = _time_of(before) if before else wire.previous_at
    wire.durations.clear()
    wire.pos = source.tell()


def scan_wire(config: RuntimeConfig, state: RuntimeState, path: str, now: float) -> Wire | None:
    """What one log holds, reading only the whole lines added since the last call."""
    try:
        with (
            os.fdopen(runtime_io.open_harness(path, follow_links=False), "rb") as source,
            state.scanner_lock,
        ):
            info = os.fstat(source.fileno())
            identity = info.st_dev, info.st_ino
            wire = state.kimi_scan.get(path)
            if wire is None or wire.identity != identity or info.st_size < wire.pos:
                wire = Wire(identity)
                _skip_to_tail(config, source, wire, info.st_size, now)
                runtime_state.bounded_put(
                    state.kimi_scan, path, wire, limit=config.max_cache_entries
                )
            source.seek(wire.pos)
            while (line := source.readline()).endswith(b"\n"):
                wire.pos += len(line)
                _apply(wire, line, config, now)
            # A copy, so another read cannot change what this caller is looking at.
            return replace(
                wire,
                durations=wire.durations.copy(),
                tools=dict(wire.tools),
                requests=dict(wire.requests),
                spawned=dict(wire.spawned),
                usage_events=wire.usage_events.copy(),
            )
    except OSError:
        store_coverage.mark_unread()
        return None


def _state_file(config: RuntimeConfig, state: RuntimeState, path: str) -> dict[str, Any] | None:
    """The fields of `state.json` a row uses, masked, or None when it cannot be read."""
    key = f"kimi:{path}"
    try:
        info = os.stat(path)
        stamp = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
        with state.cache_lock:
            cached = state.metadata_cache.get(key)
        if cached is not None and cached["stamp"] == stamp:
            return cached
        with os.fdopen(runtime_io.open_harness(path, follow_links=False), "rb") as source:
            # A file longer than this is cut short and so does not parse.
            fields = json.loads(source.read(config.turn_scan_max_bytes))
    except (OSError, ValueError, RecursionError):
        store_coverage.mark_unread()
        return None
    if not isinstance(fields, dict):
        store_coverage.mark_unread()
        return None
    meta = {
        "stamp": stamp,
        "title": _words(fields.get("title"), harness_prompts.PROMPT_TITLE_CAP_CHARS) or None,
        "last_prompt": _words(fields.get("lastPrompt"), harness_prompts.LAST_PROMPT_CAP_CHARS),
        "cwd": _folder(fields.get("cwd")),
        "started_at": _at(fields.get("createdAt")) or None,
        "archived": fields.get("archived") is True,
        # Only the link between agents. An entry's `homedir` is a path Compass never follows.
        "parents": {
            agent: parent
            for agent, entry in records.as_dict(fields.get("agents")).items()
            if isinstance(parent := records.as_dict(entry).get("parentAgentId"), str)
        },
    }
    with state.cache_lock:
        runtime_state.bounded_put(state.metadata_cache, key, meta, limit=config.max_cache_entries)
    return meta


def _linked(path: str) -> bool:
    """Whether the folder holding `path`, or the one above it, is a link to somewhere else."""
    folder = os.path.dirname(path)
    return os.path.islink(folder) or os.path.islink(os.path.dirname(folder))


def _sessions(config: RuntimeConfig) -> Iterator[tuple[float, str]]:
    """Each session's `state.json`, with its modification time."""
    for root in config.store_roots.get("kimi.sessions", ()):
        for path in store_coverage.glob_under(
            root, "*", "*", "state.json", tighten_permissions=False
        ):
            if not _linked(path) and (mtime := store_coverage.mtime(path)) is not None:
                yield mtime, path


def discover(config: RuntimeConfig, _state: RuntimeState) -> bool:
    first = next(_sessions(config), None)
    if first is None:
        return False
    store_coverage.remember_discovered(first[1])
    return True


def _logs(folder: str) -> dict[str, tuple[str, float]]:
    """Agent id -> its log and that log's modification time."""
    found: dict[str, tuple[str, float]] = {}
    for path in store_coverage.glob_under(
        folder, "agents", "*", "wire.jsonl", tighten_permissions=False
    ):
        if not _linked(path) and (mtime := store_coverage.mtime(path)) is not None:
            found[os.path.basename(os.path.dirname(path))] = path, mtime
    return found


def _activity(wire: Wire) -> dict[str, Any] | None:
    """What the log says its agent is doing, in the terms `pi.activity_state` reads."""
    if wire.tools:
        return {"kind": "tool_in_flight", "tool": list(wire.tools.values())[-1]}
    if wire.turn is None:
        return None
    return {"kind": "responding" if wire.turn == "open" else "awaiting"}


def _reading(config: RuntimeConfig, wire: Wire, now: float, stamp: float) -> tuple[str, str]:
    activity = _activity(wire)
    if activity is None:
        return "idle", "awaiting your message"
    info = {"activity": activity, "thinking": activity["kind"] == "responding"}
    return pi.activity_state(config, info, now, stamp)


def _depth(agent: str, parents: dict[str, str]) -> int | None:
    """How far below the session an agent is, or None when nothing links it to it."""
    seen: set[str] = set()
    while agent != MAIN:
        if agent in seen or agent not in parents:
            return None
        seen.add(agent)
        agent = parents[agent]
    return len(seen)


def _cutoffs(
    main: Wire,
    wires: dict[str, Wire],
    parents: dict[str, str],
    spawns: dict[str, Spawn],
    agent: str,
) -> tuple[float, float, float]:
    """For a helper: the time it must have written since to still be running, the time before
    which its requests are dead, and when Kimi last said it was lost.

    A killed helper's request is never resolved, and a later prompt, fork or undo anywhere
    above it says so. From the first background link up, only a prompt the reader typed
    does: on 2.11.1 Kimi prompted the parent itself (origin `task`) when one background
    helper finished, while another's approval was still open on screen. A lost helper is not
    running, but its request stays until the reader types: a second terminal on the same
    session could be the one that says it, with the first still asking.
    """
    over = main.forked_at  # a log a fork copied and nothing wrote since is not running
    dead = lost = 0.0
    background = False
    while agent != MAIN:
        above = parents[agent]
        background = background or spawns[agent].background
        lost = max(lost, spawns[agent].lost_at)
        if wire := wires.get(above):
            ended = max(wire.forked_at, wire.undone_at)
            dead = max(dead, ended, wire.typed_at if background else wire.prompted_at)
            if not background:
                over = max(over, ended, wire.prompted_at)
        agent = above
    return over, dead, lost


def _helpers(
    config: RuntimeConfig,
    state: RuntimeState,
    now: float,
    main: Wire,
    logs: dict[str, tuple[str, float]],
    linked: dict[str, str],
    gaps: set[str],
) -> tuple[list[Helper], float]:
    """The session's helpers, and the newest thing any of them wrote."""
    wires = {MAIN: main}
    for agent, (path, _) in logs.items():
        if agent == MAIN:
            continue
        wire = scan_wire(config, state, path, now)
        # Every real helper log opens with its version.
        if wire is not None and wire.protocol in KNOWN_PROTOCOLS:
            wires[agent] = wire
        else:
            gaps.add(sessions.UNREAD_BLOCK)
    parents = {child: agent for agent, wire in wires.items() for child in wire.spawned}
    parents.update(linked)
    known = {
        agent: depth
        for agent in wires
        if agent != MAIN and (depth := _depth(agent, parents)) is not None
    }
    # A linked helper with no readable log, or a log nothing links, could be asking.
    if parents.keys() - wires.keys() or wires.keys() - known.keys() - {MAIN}:
        gaps.add(sessions.UNREAD_BLOCK)
    spawns = {
        agent: wires[parent].spawned.get(agent, _UNKNOWN_SPAWN)
        if parent in wires
        else _UNKNOWN_SPAWN
        for agent, parent in parents.items()
    }
    names = {
        agent: spawns[agent].name or _label(agent, _NAME_CAP_CHARS) or "helper" for agent in known
    }
    helpers: list[Helper] = []
    newest = 0.0
    for agent, depth in known.items():
        wire, spawn, parent = wires[agent], spawns[agent], parents[agent]
        stamp = sessions.newest_plausible(config, now, (wire.last_event_ts,))
        stamp = stamp or sessions.newest_plausible(config, now, (logs[agent][1],))
        newest = max(newest, stamp)
        over_before, dead_before, lost_at = _cutoffs(main, wires, parents, spawns, agent)
        over = stamp < over_before
        row = {
            "name": names[agent],
            "model": wire.model,
            "started_at": spawn.at or wire.first_ts or None,
            "active": not over
            and stamp >= lost_at
            and _reading(config, wire, now, stamp)[0] == "working",
            "parent": names.get(parent),
            "parent_name": names.get(parent),
            "depth": depth,
        }
        requests = [] if over else list(wire.requests.values())
        requests = [asked for asked in requests if not 0 < asked[0] < dead_before]
        helpers.append(Helper(requests, row))
    return helpers, newest


def _standing_request(main: Wire, helpers: list[Helper]) -> tuple[float, str] | None:
    """The longest-standing open request of the session or of a helper."""
    found = list(main.requests.values())
    for helper in helpers:
        found += helper.requests
    return min(found, key=lambda asked: (not asked[0], asked[0]), default=None)


def _row(
    config: RuntimeConfig,
    state: RuntimeState,
    now: float,
    window: float,
    sid: str,
    meta: dict[str, Any],
    logs: dict[str, tuple[str, float]],
    written: float,
) -> Session:
    wire = scan_wire(config, state, logs[MAIN][0], now) if MAIN in logs else None
    read = wire is not None and wire.protocol in KNOWN_PROTOCOLS
    gaps: set[str] = set() if read else set(_UNREAD)
    stamp = wire.last_event_ts if wire else 0
    own = sessions.newest_plausible(config, now, (stamp,)) or written
    main = wire if wire is not None and read else Wire()
    helpers: list[Helper] = []
    activity = own
    if read:
        helpers, below = _helpers(config, state, now, main, logs, meta["parents"], gaps)
        activity = max(own, below)
    active = sessions.is_fresh(config, now, activity, window)

    status, detail = _reading(config, main, now, own)
    if wire is not None and not read:
        # A newer log still shows that something is writing, and no more than that.
        status, detail = pi.activity_state(config, {}, now, own)
    roster = [helper.row for helper in helpers]
    running = [agent for agent in roster if agent["active"]]
    asked = _standing_request(main, helpers) if active else None
    blocked_since = None
    if asked is not None:
        status, blocked_since = "needs_input", asked[0] or written
        waited = sessions.fmt_duration(sessions.age(config, now, blocked_since))
        detail = f"{WAIT_DETAILS[asked[1]]}, waiting {waited}"
    elif running:
        status, detail = "working", sessions.working_detail(None, running)
    finished = status == "idle" and main.turn == "completed"

    cwd = meta["cwd"]
    row = sessions.base_session("kimi", sid, sessions.project_from_cwd(config, cwd) or "kimi")
    sessions.apply_project_identity(config, row, cwd)
    row["subagents"], row["subagents_omitted"] = sessions.cap_subagents_roster(roster)
    spent = {"usage_events": main.usage_events}
    turn = {"turn_start": main.turn_start, "durations": list(main.durations)}
    row.update(
        {
            "title": meta["title"],
            "last_prompt": meta["last_prompt"],
            "model": main.model,
            "state": status,
            "state_detail": detail,
            "blocked_since": blocked_since,
            "active": active,
            "started_at": meta["started_at"],
            "last_activity": activity,
            "own_activity": own,
            "prompt_at": main.user_prompted_at or None,
            "rate_per_min": sessions.rate_from(spent, now, config) if main.usage_seen else None,
            "turn": turns.turn_progress(turn, status, now, config),
            "turn_end_at": (main.ended_at or None) if finished else None,
            "source_gaps": sorted(gaps),
        }
    )
    return row


def collect(
    config: RuntimeConfig, state: RuntimeState, now: float, window_hours: float, show_all: bool
) -> list[Session]:
    copies: dict[str, tuple[float, str]] = {}
    for mtime, path in _sessions(config):
        sid = os.path.basename(os.path.dirname(path))
        if sid not in copies or mtime > copies[sid][0]:
            copies[sid] = mtime, path
    window = window_hours * 3600
    out: list[Session] = []
    for sid, (mtime, path) in copies.items():
        logs = _logs(os.path.dirname(path))
        # A helper can outlive the session's last write, and an old family is not parsed.
        written = sessions.newest_plausible(
            config, now, (mtime, *(stamp for _, stamp in logs.values()))
        )
        if not show_all and not sessions.is_fresh(config, now, written, window):
            store_coverage.note_age_omission("kimi", sid, now, written)
            continue
        meta = _state_file(config, state, path)
        if meta is None or meta["archived"]:
            continue
        row = _row(config, state, now, window, sid, meta, logs, written)
        if store_coverage.keep_row(
            "kimi", sid, now, row["last_activity"], active=row["active"], show_all=show_all
        ):
            out.append(row)
    return out
