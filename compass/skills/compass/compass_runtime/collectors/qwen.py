"""Qwen Code sessions, the helpers stored beside them, and whether a question's process is gone."""

from __future__ import annotations

import functools
import glob
import json
import os
import socket
from typing import TYPE_CHECKING, Any, Final, NamedTuple

from compass_runtime import (
    harness_prompts,
    process_facts,
    records,
    sessions,
    store_coverage,
    turns,
)
from compass_runtime import io as runtime_io
from compass_runtime import state as runtime_state
from compass_runtime.collectors import pi
from compass_runtime.redaction import rows

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from compass_runtime.config import RuntimeConfig
    from compass_runtime.sessions import Session
    from compass_runtime.state import RuntimeState

# Every record names its session and folder. The first is the typed prompt, which can be longer
# than one bounded read, so a few after it are tried too.
_HEADER_READS: Final = 20
_HELPER_NAME_CHARS: Final = 70
_META: Final = ".meta.json"
_ROLES: Final = {"user": "user", "assistant": "assistant", "tool_result": "toolResult"}
# More output tokens than one reply can hold. JSON has no largest number, and one past a float's
# range would raise in the rate and take every row with it.
_TOKENS_CAP: Final = 1_000_000_000

# Qwen's `started_at` was within 2 s of the process's own start and `ps` prints whole seconds, so
# a minute apart is another program.
_PID_REUSED_SEC: Final = 60.0
# Past any real clock. It also turns away NaN, infinity and integers no float can hold.
_LAST_EPOCH: Final = 1e11


class Asker(NamedTuple):
    """The process seen alive behind the question that arrived as event `opened`."""

    opened: int
    pid: int
    command: str
    started: float


def _text(value: Any, cap: int) -> str | None:
    return (rows.redact_clip(value, cap) or None) if isinstance(value, str) else None


def _prompt(record: dict[str, Any]) -> str | None:
    """The words the reader typed, or None for a message Qwen wrote into the user role itself."""
    if record.get("type") != "user" or record.get("provenance") != "real_user":
        return None
    for part in records.as_list(records.message_dict(record).get("parts")):
        text = records.as_dict(part).get("text")
        if isinstance(text, str) and text.strip():
            return text.strip()
    return None


def _projection(record: Any) -> dict[str, Any] | None:
    """One Qwen record in the shape `pi._projection` returns, for Pi's branch scanner.

    Every record with an id stays in the chain, known type or not, or the records after it would
    lose their way back to the first. `pi._info` leaves the unknown ones out of every figure.
    """
    if not isinstance(record, dict):
        return None
    entry_id, parent_id, kind = record.get("uuid"), record.get("parentUuid"), record.get("type")
    if parent_id is not None and not isinstance(parent_id, str):
        entry_id = None  # A damaged link is not a first record, which would cut off all before it.
    role = _ROLES.get(kind) if isinstance(kind, str) else None
    tokens = records.as_dict(record.get("usageMetadata")).get("candidatesTokenCount")
    return {
        "id": entry_id if isinstance(entry_id, str) and entry_id else None,
        "parent_id": parent_id if isinstance(parent_id, str) else None,
        "timestamp": records.parse_ts(record.get("timestamp")) or 0,
        "prompt": _prompt(record),
        "usage": tokens if type(tokens) is int and 0 <= tokens <= _TOKENS_CAP else None,
        # Qwen names a tool here only once it has finished, and `working_detail` would say
        # "running" about it.
        "tool": None,
        "name": None,
        "kind": "message" if role else "other",
        "role": role,
        # The file records no turn end: the Stop hook reports it.
        "stop_reason": None,
        "provider": None,
        "model": _text(record.get("model"), sessions.MODEL_CAP_CHARS)
        if role == "assistant"
        else None,
    }


def _projector(config: RuntimeConfig, now: float) -> pi.Project:
    """`_projection`, with no time on a record whose time is not this session's own.

    `/branch` copies its parent's records with the parent's times. Without one, a record still
    gives its words and adds nothing to the rate, a turn's length or when work was last done. A
    time too far ahead of the clock is dropped for the same figures.
    """

    def project(record: Any) -> dict[str, Any] | None:
        entry = _projection(record)
        if entry is not None and (
            record.get("forkedFrom") is not None
            or sessions.age(config, now, entry["timestamp"]) is None
        ):
            entry["timestamp"] = 0
        return entry

    return project


def _kept(
    config: RuntimeConfig,
    state: RuntimeState,
    path: str,
    parse: Callable[[RuntimeConfig, str], dict[str, Any]],
) -> dict[str, Any]:
    """What `parse` makes of one file, read again only once the file changes."""
    try:
        info = os.stat(path)
        stamp = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
        key = f"qwen:{path}"
        with state.cache_lock:
            cached = state.metadata_cache.get(key)
        if cached is not None and cached["stamp"] == stamp:
            return cached
        kept = {**parse(config, path), "stamp": stamp}
    except OSError:
        store_coverage.mark_unread()
        return {}
    with state.cache_lock:
        runtime_state.bounded_put(state.metadata_cache, key, kept, limit=config.max_cache_entries)
    return kept


def _loads(raw: bytes) -> dict[str, Any]:
    try:
        return records.as_dict(json.loads(raw))
    except (ValueError, RecursionError):
        return {}


def _header(config: RuntimeConfig, path: str) -> dict[str, Any]:
    sid = _sid(path)
    with os.fdopen(runtime_io.open_harness(path, follow_links=False), "rb") as source:
        for _ in range(_HEADER_READS):
            raw = source.readline(config.first_line_json_cap_bytes)
            if not raw:
                break
            record = _loads(raw)
            if record.get("sessionId") == sid:
                copied = record.get("forkedFrom") is not None
                return {
                    "sid": sid,
                    "cwd": sessions.usable_folder(record.get("cwd")),
                    "started_at": 0 if copied else records.parse_ts(record.get("timestamp")) or 0,
                }
    return {}


def _side_file(config: RuntimeConfig, path: str) -> dict[str, Any]:
    """One of the small JSON files Qwen keeps beside a transcript."""
    with os.fdopen(runtime_io.open_harness(path, follow_links=False), "rb") as source:
        return _loads(source.read(config.state_read_cap_bytes))


def _last_write(config: RuntimeConfig, path: str) -> dict[str, Any]:
    for raw in runtime_io.reverse_lines(config, path, follow_links=False):
        at = records.parse_ts(_loads(raw).get("timestamp"))
        if at:
            return {"at": at}
    return {}


def _sid(path: str) -> str:
    return os.path.basename(path).removesuffix(".jsonl")


def _transcripts(config: RuntimeConfig) -> Iterator[str]:
    for root in config.store_roots.get("qwen.projects", ()):
        yield from store_coverage.glob_under(
            root, "*", "chats", "*.jsonl", tighten_permissions=False
        )


def discover(config: RuntimeConfig, state: RuntimeState) -> bool:
    for path in _transcripts(config):
        if _kept(config, state, path, _header).get("sid"):
            store_coverage.remember_discovered(path)
            return True
    return False


def _helper_files(path: str) -> list[str]:
    """The transcripts and meta files of the helpers this transcript's session started."""
    project = os.path.dirname(os.path.dirname(path))
    folder = os.path.join(project, "subagents", _sid(path))
    if not store_coverage.is_store_dir(folder):
        return []
    found = store_coverage.glob_under(folder, "*", tighten_permissions=False)
    return [file for file in found if file.endswith((".jsonl", _META))]


def _newest_write(files: list[str]) -> list[float]:
    return [stamp for file in files if (stamp := store_coverage.mtime(file)) is not None]


def _lineage(agent: str, metas: dict[str, dict[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
    """The helpers above this one, nearest first, and whether they lead to the session."""
    seen, above = {agent}, []
    parent = metas[agent].get("parentAgentId")
    while isinstance(parent, str) and parent in metas and parent not in seen:
        seen.add(parent)
        above.append(metas[parent])
        parent = metas[parent].get("parentAgentId")
    return above, parent is None


def _helper_name(meta: dict[str, Any]) -> str:
    for key in ("description", "subagentName"):
        if name := _text(meta.get(key), _HELPER_NAME_CHARS):
            return name
    return "helper"


def _helpers(
    config: RuntimeConfig,
    state: RuntimeState,
    sid: str,
    files: list[str],
    now: float,
    prompted_at: float,
) -> tuple[list[dict[str, Any]], float, bool]:
    """The session's helpers, when one last did something, and whether all could be read."""
    metas: dict[str, dict[str, Any]] = {}
    paths: dict[str, str] = {}
    whole = True
    for path in files:
        if not path.endswith(_META):
            continue
        meta = _kept(config, state, path, _side_file)
        agent = meta.get("agentId")
        if meta.get("parentSessionId") == sid and isinstance(agent, str) and agent:
            metas[agent], paths[agent] = meta, path.removesuffix(_META) + ".jsonl"
        else:
            whole = False
    if {path for path in files if not path.endswith(_META)} - set(paths.values()):
        whole = False
    roster: list[dict[str, Any]] = []
    newest = 0.0
    for agent, meta in metas.items():
        started = records.parse_ts(meta.get("createdAt"))
        running = meta.get("status") == "running"
        # Finished helpers pile up in a long session, so only a running one's transcript is opened.
        # A killed session leaves its helpers "running" for good: recent work is what counts.
        last = records.parse_ts(meta.get("lastUpdatedAt"))
        if running:
            work = paths[agent]
            last = _kept(config, state, work, _last_write).get("at") if work in files else None
            whole = whole and last is not None
        activity = sessions.newest_plausible(config, now, (last or 0, started or 0))
        newest = max(newest, activity)
        above, linked = _lineage(agent, metas)
        whole = whole and linked
        parent = _helper_name(above[0]) if above else None
        # The session waits for a helper it did not put in the background, so a later prompt says
        # that one is over.
        waited_for = all(helper.get("isBackgrounded") is False for helper in (meta, *above))
        flags = records.as_dict(meta.get("persistedCliFlags"))
        roster.append(
            {
                "name": _helper_name(meta),
                "model": _text(flags.get("model"), sessions.MODEL_CAP_CHARS),
                "started_at": started,
                "active": running
                and not (waited_for and activity < prompted_at)
                and sessions.is_fresh(config, now, activity, config.working_threshold_sec),
                "parent": parent,
                "parent_name": parent,
                "depth": len(above) + 1,
            }
        )
    return roster, newest, whole


def _copies(config: RuntimeConfig) -> dict[str, list[str]]:
    """Each session's transcripts, newest first: one id can sit under two folders or two roots."""
    found: dict[str, list[tuple[float, str]]] = {}
    for path in _transcripts(config):
        mtime = store_coverage.mtime(path)
        if mtime is not None:
            found.setdefault(_sid(path), []).append((mtime, path))
    return {sid: [path for _, path in sorted(copies)[::-1]] for sid, copies in found.items()}


def _readable(
    config: RuntimeConfig, state: RuntimeState, paths: list[str]
) -> tuple[str, dict[str, Any]]:
    """The newest copy that is a session, with its header."""
    for path in paths:
        header = _kept(config, state, path, _header)
        if header.get("sid"):
            return path, header
    return "", {}


def _is_session(config: RuntimeConfig, state: RuntimeState, paths: list[str]) -> bool:
    return bool(_readable(config, state, paths)[1])


def _scan(
    config: RuntimeConfig, state: RuntimeState, path: str, header: dict[str, Any], now: float
) -> dict[str, Any]:
    project = _projector(config, now)
    try:
        return (
            pi.scan_pi_session(config, state, path, omp_stamp=header["stamp"], project=project)
            or {}
        )
    except (OSError, ValueError, RecursionError):
        store_coverage.mark_unread()
        return {}


def collect(
    config: RuntimeConfig, state: RuntimeState, now: float, window_hours: float, show_all: bool
) -> list[Session]:
    out: list[Session] = []
    window = window_hours * 3600
    for sid, paths in _copies(config).items():
        # File dates alone rule out most of a long history, before any file is opened. A helper
        # can outlive its parent's last write, so its files count too.
        files = {path: _helper_files(path) for path in paths}
        writes = _newest_write([file for path in paths for file in (path, *files[path])])
        newest = sessions.newest_plausible(config, now, writes)
        if not show_all and not sessions.is_fresh(config, now, newest, window):
            store_coverage.note_age_omission(
                "qwen",
                sid,
                now,
                newest,
                is_session=functools.partial(_is_session, config, state, paths),
            )
            continue
        path, header = _readable(config, state, paths)
        if not header:
            continue
        info = _scan(config, state, path, header, now)
        gaps = set() if info else {sessions.UNREAD_HISTORY, sessions.UNREAD_TOKENS}
        own_activity = sessions.newest_plausible(config, now, (info.get("last_event_ts", 0),))
        # With no message to date it by, the file's own date is all there is.
        own_activity = own_activity or sessions.newest_plausible(
            config, now, (header["stamp"][3] / 1e9,)
        )
        prompted_at = info.get("last_prompt_ts", 0)
        roster, helper_activity, whole = _helpers(config, state, sid, files[path], now, prompted_at)
        if not whole:
            gaps.add(sessions.UNREAD_HISTORY)
        activity = max(own_activity, helper_activity)
        active = sessions.is_fresh(config, now, activity, window)
        if not store_coverage.keep_row(
            "qwen", sid, now, activity, active=active, show_all=show_all
        ):
            continue
        status, detail = (
            pi.activity_state(config, info, now, own_activity)
            if info.get("last_event_ts")
            else ("idle", "awaiting your message")
        )
        turn = turns.turn_progress(info.get("turn"), status, now, config)
        running = [agent for agent in roster if agent["active"]]
        if running:
            status, detail = "working", sessions.working_detail(info, running)
        cwd = header["cwd"]
        row = sessions.base_session("qwen", sid, sessions.project_from_cwd(config, cwd) or "qwen")
        sessions.apply_project_identity(config, row, cwd)
        row["subagents"], row["subagents_omitted"] = sessions.cap_subagents_roster(roster)
        row.update(
            title=info.get("title"),
            last_prompt=rows.redact_clip(
                info.get("last_prompt") or "", harness_prompts.LAST_PROMPT_CAP_CHARS
            ),
            model=info.get("model"),
            state=status,
            state_detail=detail,
            active=active,
            started_at=sessions.newest_plausible(config, now, (header["started_at"],)) or None,
            last_activity=activity,
            own_activity=own_activity,
            prompt_at=prompted_at or None,
            rate_per_min=sessions.rate_from(info or None, now, config),
            turn=turn,
            source_gaps=sorted(gaps),
        )
        out.append(row)
    return out


def _pid_namespace() -> int | None:
    """The number Linux gives this process's pid namespace, which is what Qwen records."""
    try:
        return os.stat("/proc/self/ns/pid").st_ino
    except OSError:
        return None


def _asker(config: RuntimeConfig, sid: str, opened: int, asked_at: float) -> Asker | None:
    """The process Qwen's own file names for the session, if it was running when the question came.

    Alive now and started before the question is alive at the question. A dead process proves
    nothing: Qwen leaves the file naming a second terminal's process after that one has quit,
    while the first goes on asking.
    """
    name = glob.escape(f"{sid}.runtime.json")
    paths = [
        path
        for root in config.store_roots.get("qwen.projects", ())
        for path in runtime_io.glob_under(root, "*", "chats", name, tighten_permissions=False)
    ]
    if len(paths) != 1:
        return None
    try:
        run = _side_file(config, paths[0])
    except OSError:
        return None
    pid, started, namespace = run.get("pid"), run.get("started_at"), run.get("pid_ns")
    if (
        run.get("session_id") != sid
        or type(pid) is not int
        or not isinstance(started, (int, float))
        or not 0 < started < min(asked_at, _LAST_EPOCH)
        # Another machine's or container's process numbers mean nothing here.
        or run.get("hostname") != socket.gethostname()
        or (namespace is not None and namespace != _pid_namespace())
        or process_facts.process_exists(pid) is not True
    ):
        return None
    seen = process_facts.running(pid)
    if seen is None or abs(seen[1] - started) > _PID_REUSED_SEC:
        return None
    return Asker(opened, pid, *seen)


def question_abandoned(
    config: RuntimeConfig, state: RuntimeState, sid: str, opened: int, asked_at: float
) -> bool:
    """Whether the process behind an open question is gone, True only on proof.

    A killed Qwen sends nothing. So each question's process is looked up while it runs, and the
    question is abandoned once that process is gone. A failed lookup is not proof. There is no
    timer: a real wait can be long. `opened` tells one question of a session from the next.
    """
    asker: Asker | None = state.qwen_askers.get(sid)
    if asker is None or asker.opened != opened:
        asker = _asker(config, sid, opened, asked_at)
        if asker is not None:
            runtime_state.bounded_put(state.qwen_askers, sid, asker, limit=config.max_cache_entries)
        return False
    exists = process_facts.process_exists(asker.pid)
    if exists is not True:
        return exists is False
    # Its number may belong to another program now. Linux works a start time out from the clock,
    # so moving the clock shifts it, and a later start alone is not another program.
    seen = process_facts.running(asker.pid)
    return (
        seen is not None and seen[0] != asker.command and seen[1] > asker.started + _PID_REUSED_SEC
    )
