"""A session's native goal, from Claude Code, Codex or Antigravity records."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

from compass_runtime import config as runtime_config
from compass_runtime import io as runtime_io
from compass_runtime import records
from compass_runtime import state as runtime_state
from compass_runtime.redaction import prose
from compass_runtime.redaction import rows as redaction_rows

if TYPE_CHECKING:
    from collections.abc import Mapping

    from compass_runtime.config import RuntimeConfig
    from compass_runtime.state import RuntimeState


# The longest `/goal` condition published whole: the 4,000 characters Claude Code documents. The
# record reader's 2,000-character message cap was the first choice and was an interpretation, not a
# limit of the command: a condition between 2,000 and 4,000 was a real goal that published nothing.
# The Goal field holds 1,000 and `_with_excerpt` already offers a longer one cut and marked, so the
# whole words travel and nothing is clipped silently. Over the limit the record is not a goal
# Claude Code could have accepted, and publishes nothing.
GOAL_CAP_CHARS = 4000
# Antigravity's own bound is unmeasured: agy 1.4.7 accepted 5,000 characters and refused nothing
# (docs/captures/antigravity/goal-1.4.7-macos.jsonl). Owner ruling 2026-10-27: a higher bound than
# the other two, so a long agy goal is offered cut rather than published as nothing. 16,000 sits
# well above what was measured and still keeps one pasted document off every board payload.
ANTIGRAVITY_GOAL_CAP_CHARS = 16_000


# The longest evaluator reason published. The reason is the small fast model's own sentence or two,
# shown quoted on the card and read for the paths and checks it names; a cut one ends in an ellipsis
# and the page reads it as cut (DRC-4948).
VERDICT_REASON_CAP_CHARS = 500

GoalEvent = tuple[str, str, float | None, str]


def _goal_attachment_event(attachment: Any, at: float | None) -> GoalEvent | None:
    if not isinstance(attachment, dict) or attachment.get("type") != "goal_status":
        return None
    condition = attachment.get("condition")
    text = condition if isinstance(condition, str) else ""
    if attachment.get("sentinel") is True:
        # Measured on 2.1.309: the same sentinel carries `met: false` for a set and `met: true`
        # for a clear of an active goal, with no reason, just before `Goal cleared:` prints.
        # Only those two values are read; a missing or non-bool `met` is ignored, never a clear.
        met = attachment.get("met")
        if met is False:
            return ("set", text, at, "")
        return ("cleared", "", at, "") if met is True else None
    reason = attachment.get("reason")
    if attachment.get("met") is True:
        return ("verdict", text, at, reason if isinstance(reason, str) else "")
    if attachment.get("met") is False and attachment.get("failed") is True:
        # Measured (2.1.309): the evaluator giving up. Its own record carries the reason, and the
        # goal is ended afterwards, so this is neither a verdict nor a held goal.
        return ("gave_up", text, at, reason if isinstance(reason, str) else "")
    return None


def _goal_event(record: Any) -> GoalEvent | None:
    """One goal-relevant record as `(kind, condition, at, reason)`, or None.

    Kinds: `set` (the sentinel `goal_status` attachment that carries the condition and is
    stamped the moment the command ran), `verdict` (the evaluator's `met: true`, with its
    reason), `cleared` (the sentinel carrying `met: true`, or the command's own printed answer).
    `met: false` with `failed: true` is `gave_up`, the evaluator giving up: not a verdict, and
    the goal is ended afterwards. A subagent's record is never the session's. Shapes:
    docs/captures/claude/goal-2.1.308-macos.jsonl, goal-clear-replace-verdicts-2.1.309-macos.jsonl
    and goal-give-up-ends-goal-2.1.309-macos.jsonl.
    """
    if not isinstance(record, dict) or record.get("isSidechain") is True:
        return None
    at = records.parse_ts(record.get("timestamp") or "")
    if record.get("type") == "attachment":
        return _goal_attachment_event(record.get("attachment"), at)
    run = record.get("commandRun")
    content = record.get("content")
    if (
        record.get("type") != "system"
        or record.get("subtype") != "local_command"
        or not isinstance(run, dict)
        or run.get("command") != "goal"
        or not isinstance(content, str)
    ):
        return None
    printed = content.replace("<local-command-stdout>", "").strip()
    # `Goal cleared:` is measured for an active goal (2.1.309); a met goal had already cleared
    # itself and printed `No goal set`, which is not a clear.
    return ("cleared", "", at, "") if printed.startswith("Goal cleared") else None


# What Codex 0.164.0 stores as the objective of a goal over 4,000 characters, the words moved to an
# attachment file. The sentence is the harness's, not the reader's goal, and the file is not read.
CODEX_GOAL_FILE_POINTER = "Read the Codex goal objective file at "
CODEX_GOAL_CLEARED = "User cleared the goal."


def _codex_goal_event(record: Any) -> GoalEvent | None:
    """One goal-relevant Codex rollout record as `(kind, objective, at, "")`, or None.

    `set` is a `thread_goal_updated` event, which Codex writes for a set, an edit, a pause, a
    resume and the new goal of a replace, and never for a completion or for a goal the model
    creates itself. It is timed by the goal's own `createdAt`, which an edit keeps. `dropped` is
    the `user.goal` message saying `User cleared the goal.`; Codex also writes that for a clear
    with no goal and before every goal set over a completed one, so it ends only a goal the read
    holds. Completion reaches only `goals_1.sqlite`, so no verdict is read here. Shapes:
    docs/captures/codex/goal-0.164.0-macos.jsonl.
    """
    if not isinstance(record, dict) or not isinstance(record.get("payload"), dict):
        return None
    payload = record["payload"]
    if record.get("type") == "event_msg" and payload.get("type") == "thread_goal_updated":
        return _codex_goal_set(payload.get("goal"))
    if (
        record.get("type") == "response_item"
        and payload.get("type") == "message"
        and payload.get("role") == "user"
        and _codex_goal_cleared(payload)
    ):
        return ("dropped", "", records.parse_ts(record.get("timestamp") or ""), "")
    return None


# The fixed paragraph agy 1.4.7 adds to a `/goal` input's `<ADDITIONAL_METADATA>`, the same on all
# 9 goal inputs measured in print and interactive mode; a request that only starts with the word
# carries none.
ANTIGRAVITY_GOAL_MARKER = "/goal is a [Slash Command]"
_ANTIGRAVITY_REQUEST_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)


def _antigravity_goal_event(record: Any) -> GoalEvent | None:
    """A `/goal` an Antigravity person typed, as `("set", condition, at, "")`, or None.

    agy writes no goal record of its own: the goal is a `USER_INPUT` from `USER_EXPLICIT` whose
    request opens `/goal ` and whose metadata carries the slash command's fixed paragraph. Nothing
    ends one on the record: a met or cancelled goal is a marker in the model's own reply, which is
    not read (reading this harness's work is out of scope, owner 2026-09-27), and a replace writes
    only the next set. Shapes: docs/captures/antigravity/goal-1.4.7-macos.jsonl.
    """
    if not isinstance(record, dict):
        return None
    if record.get("type") != "USER_INPUT" or record.get("source") != "USER_EXPLICIT":
        return None
    content, stamp = record.get("content"), record.get("created_at")
    if not isinstance(content, str) or ANTIGRAVITY_GOAL_MARKER not in content:
        return None
    request = _ANTIGRAVITY_REQUEST_RE.search(content)
    words = request.group(1) if request else ""
    if not words.startswith("/goal") or not words[len("/goal") :][:1].isspace():
        return None
    at = records.iso_epoch(stamp) if isinstance(stamp, str) else None
    return ("set", words[len("/goal") :].strip(), at, "")


# Codex keeps each thread's current goal as one row of `thread_goals` in this file, beside
# `sessions/` under `CODEX_HOME`, and a completed goal reaches nothing else: across 21
# completions no rollout record said `complete` (codex-cli 0.164.0,
# docs/captures/codex/goal-0.164.0-macos.jsonl). The `_1` is the file's own schema version,
# measured from 0.149 to 0.164; a later name reads as no file.
CODEX_GOALS_DB = "goals_1.sqlite"
# A bound on what one read keeps. One row per thread that ever finished a goal; a person would need
# years of goals to reach it, and a file past it still answers for the newest rows.
CODEX_GOALS_ROW_CAP = 10_000


def _codex_goals_path(config: RuntimeConfig) -> str:
    sessions_root = runtime_config.primary_store(config, "codex.sessions")
    return os.path.join(os.path.dirname(sessions_root.rstrip(os.sep)), CODEX_GOALS_DB)


def _read_codex_goals(path: str) -> list[Any]:
    """The completed rows, read-only. Raises the SQLite error a failed open or query gives.

    Codex keeps the file in WAL mode, and once its last process closes SQLite removes the `-wal`
    and `-shm` beside it; a `mode=ro` open of such a file cannot create the `-shm` it needs and
    fails. With no pending `-wal` data the file on disk is the whole database, so it is read again
    as `immutable`, as the Antigravity stores are (`collectors/antigravity.py`). With pending WAL
    data an immutable read could miss committed rows, so the first error stands.
    """
    query = (
        "SELECT thread_id, objective, created_at_ms, updated_at_ms FROM thread_goals"
        " WHERE status = 'complete' AND length(objective) <= ?"
        " ORDER BY updated_at_ms DESC LIMIT ?"
    )

    def read(uri: str) -> list[Any]:
        runtime_io.check_sqlite_file(path, harness=True)
        con = runtime_io.sqlite_module.connect(uri, uri=True, timeout=0.2)
        try:
            return list(con.execute(query, (GOAL_CAP_CHARS, CODEX_GOALS_ROW_CAP)).fetchall())
        finally:
            con.close()

    try:
        return read(runtime_io.sqlite_ro_uri(path))
    except runtime_io.sqlite_module.Error:
        try:
            pending = os.path.getsize(path + "-wal") > 0
        except OSError:
            pending = False
        if pending:
            raise
        return read(runtime_io.sqlite_ro_uri(path, immutable=True))


def _codex_completed_goals(
    config: RuntimeConfig, state: RuntimeState
) -> Mapping[str, tuple[str, float, float]]:
    """Every completed goal in Codex's goal file, by thread id: `(objective, set, completed)`.

    Opened read-only; the database is never written, though SQLite's WAL index (`-shm`) records
    the reader as it does for any reader. Cached on the file's own size and mtime and on its `-wal`
    beside it, so a board with many Codex rows reads it once per change, a failed read included. No
    file, no `sqlite3`, or a read that fails is no completed goal; a failed read is recorded once
    as a store error. An objective over `GOAL_CAP_CHARS` is not read, since no published goal can
    hold it.
    """
    path = _codex_goals_path(config)
    try:
        stat = os.stat(path)
    except OSError:
        return {}
    try:
        wal = os.stat(path + "-wal")
        wal_key: tuple[int, int] = (wal.st_mtime_ns, wal.st_size)
    except OSError:
        wal_key = (0, 0)
    key, version = f"codex-goals:{path}", (stat.st_mtime_ns, stat.st_size, *wal_key)
    with state.cache_lock:
        cached = state.metadata_cache.get(key)
    if cached is not None and cached.get("version") == version:
        return cast("Mapping[str, tuple[str, float, float]]", cached["rows"])
    rows: dict[str, tuple[str, float, float]] = {}
    if runtime_io.sqlite_available():
        try:
            found = _read_codex_goals(path)
        except runtime_io.sqlite_module.Error as exc:
            runtime_io.record_store_error(state, path, exc)
            found = []
        for thread, objective, created, updated in found:
            if (
                isinstance(thread, str)
                and isinstance(objective, str)
                and isinstance(created, int)
                and isinstance(updated, int)
                and 0 < created <= updated
            ):
                rows[thread] = (objective, float(created // 1000), updated / 1000)
    with state.cache_lock:
        runtime_state.bounded_put(
            state.metadata_cache,
            key,
            {"version": version, "rows": rows},
            limit=config.max_cache_entries,
        )
    return rows


def codex_goal_verdict(
    config: RuntimeConfig, state: RuntimeState, sid: str, goal: dict[str, Any] | None
) -> dict[str, Any] | None:
    """Codex's own `complete` on the goal a Codex row holds, as `{met, at, reason}`, or None.

    The working model marks its own goal complete with `update_goal`, so this is a weaker claim
    than Claude Code's separate evaluator, and it is published the same way: as the harness's
    claim, which a reading tests. It carries no reason, because Codex records none. It is this
    goal's only when the row's set time and words match the file's: an edit keeps the set time and
    rewrites the words, a replace makes a new row, and a clear deletes it.
    """
    if goal is None or not sid:
        return None
    found = _codex_completed_goals(config, state).get(sid)
    if found is None:
        return None
    objective, created, completed = found
    if created != goal.get("at") or _goal_words(objective) != goal.get("text"):
        return None
    return {"met": True, "at": completed, "reason": ""}


def codex_session_goal(
    config: RuntimeConfig, state: RuntimeState, path: str, sid: str
) -> dict[str, Any] | None:
    """The `/goal` a Codex rollout holds, with Codex's own `complete` on it where recorded."""
    goal = session_goal(config, state, path, "codex", sid=sid)
    verdict = codex_goal_verdict(config, state, sid, goal)
    return {**goal, "verdict": verdict} if goal is not None and verdict is not None else goal


def _codex_goal_set(goal: Any) -> GoalEvent | None:
    if not isinstance(goal, dict):
        return None
    created, objective = goal.get("createdAt"), goal.get("objective")
    if isinstance(created, bool) or not isinstance(created, (int, float)) or created <= 0:
        return None
    text = objective if isinstance(objective, str) else ""
    if text.startswith(CODEX_GOAL_FILE_POINTER):
        text = ""
    return ("set", text, float(created), "")


def _codex_goal_cleared(payload: dict[str, Any]) -> bool:
    meta = payload.get("internal_chat_message_metadata_passthrough")
    kinds = meta.get("content_item_kinds") if isinstance(meta, dict) else None
    if not isinstance(kinds, list) or "user.goal" not in kinds:
        return False
    return CODEX_GOAL_CLEARED in records.extract_text(payload.get("content")).splitlines()


def _goal_words(condition: str, cap: int = GOAL_CAP_CHARS) -> str:
    """The condition as the one masked line a row publishes, or "" if it cannot be held whole."""
    if not condition.strip() or len(condition) > cap:
        return ""
    return redaction_rows.HEADERS.cover(_base_line(condition), condition)


def _base_line(text: str) -> str:
    masked = prose._base_prose(text)  # noqa: SLF001
    return " ".join(redaction_rows._base_text(masked, 2 * len(text) + 64).split())  # noqa: SLF001


def _verdict_reason(reason: str) -> str:
    """The evaluator's reason as one masked line within its bound, ending in an ellipsis if cut."""
    masked = _base_line(reason)
    if len(masked) > VERDICT_REASON_CAP_CHARS:
        masked = masked[:VERDICT_REASON_CAP_CHARS].rstrip() + "…"
    return redaction_rows.HEADERS.cover(masked, reason)


GoalState = dict[str, Any]


def _empty_goal_state() -> GoalState:
    return {"goal": None, "gave_up": None, "cleared": None}


def _earlier_goal(state: GoalState, at: float) -> dict[str, Any] | None:
    """What became of the goal a new `/goal` finds in the state, as `{"how", "at"}`, or None.

    `replaced` only when the earlier goal was still active, at the moment the next one arrived;
    a met or given-up goal is said to be that, at its own time. Never the earlier goal's words.
    """
    held, gave_up = state["goal"], state["gave_up"]
    if held is not None:
        verdict = held.get("verdict")
        if verdict is not None:
            return {"how": "met", "at": verdict["at"]}
        return {"how": "replaced", "at": at}
    if gave_up is not None:
        return {"how": "gave-up", "at": gave_up["at"]}
    return None


def _advance_goal(state: GoalState, event: GoalEvent, cap: int = GOAL_CAP_CHARS) -> GoalState:
    """The session's goal state after one more event: the latest set wins, a met one is kept.

    A verdict only confirms a goal already held, by its words, and is kept on it as the
    harness's claim; a later set or clear takes it away with the goal it was about. One for
    words not held, or with no set record behind it in the bytes read, has no known set
    time, and a time is never taken from the verdict instead.

    A give-up and a clear end the goal and are kept beside it, each under its own key and never
    as a verdict: `session_goal` stays None, so naming, drafting and adoption read as before. A
    second clear signal for the same clear (the sentinel, then the printed line in `claude -p`)
    changes nothing, so the first time wins. A new set takes both away and records, on the goal
    it holds, how the earlier one ended.
    """
    kind, condition, at, reason = event
    if kind == "cleared":
        return _after_clear(state, at)
    if kind == "dropped":
        return _after_clear(state, at) if state["goal"] is not None else state
    words = _goal_words(condition, cap)
    if kind == "set":
        return _after_set(state, words, at)
    if kind == "gave_up":
        return _after_give_up(state, words, at, reason)
    if kind == "verdict":
        return _after_verdict(state, words, at, reason)
    return state


def _after_clear(state: GoalState, at: float | None) -> GoalState:
    if state["goal"] is None and (state["cleared"] is not None or state["gave_up"] is not None):
        return state
    return {"goal": None, "gave_up": None, "cleared": {"at": at} if at is not None else None}


def _after_set(state: GoalState, words: str, at: float | None) -> GoalState:
    goal = state["goal"]
    if not words or at is None:
        return _empty_goal_state()
    if goal is not None and goal["text"] == words and goal["at"] == at:
        return state
    if goal is not None and goal["at"] == at:
        # A Codex edit rewrites the objective and keeps `createdAt`: the same goal in new words, so
        # it keeps how the earlier one ended and loses a verdict given on the old words. Claude
        # Code stamps each set when it runs, so no two of its sets share an instant.
        kept = {key: value for key, value in goal.items() if key != "verdict"}
        return {**state, "goal": {**kept, "text": words}}
    held: dict[str, Any] = {"text": words, "at": at}
    earlier = _earlier_goal(state, at)
    if earlier is not None:
        held["earlier"] = earlier
    return {"goal": held, "gave_up": None, "cleared": None}


def _after_give_up(state: GoalState, words: str, at: float | None, reason: str) -> GoalState:
    goal = state["goal"]
    if goal is None:
        return state
    if goal["text"] != words or at is None:
        return {**state, "goal": None}
    return {"goal": None, "gave_up": {"at": at, "reason": _verdict_reason(reason)}, "cleared": None}


def _after_verdict(state: GoalState, words: str, at: float | None, reason: str) -> GoalState:
    goal = state["goal"]
    if goal is None or goal["text"] != words:
        return {**state, "goal": None}
    if at is None:
        return state
    verdict = {"met": True, "at": at, "reason": _verdict_reason(reason)}
    return {**state, "goal": {**goal, "verdict": verdict}}


def _goal_file(
    state: RuntimeState, path: str, harness: str, sid: str
) -> tuple[os.stat_result, tuple[Any, ...] | None]:
    info = os.stat(path)
    owner = (info.st_dev, sid, state.codex_key(path, info).owner) if harness == "codex" else None
    return info, owner


def session_goal(
    config: RuntimeConfig, state: RuntimeState, path: str, harness: str = "claude", *, sid: str = ""
) -> dict[str, Any] | None:
    """The `/goal` this Claude, Codex or Antigravity session holds, `{"text", "at"}`, or None.

    `harness` picks the record reader (`_goal_event`, `_codex_goal_event` or
    `_antigravity_goal_event`); the state they advance, the cache and the published mapping are
    shared. A Codex or Antigravity goal carries no verdict, and an Antigravity one no `earlier`.

    Read forward and incrementally, as `turns.scan_turns` is: each call parses only the bytes
    appended since the last, because the newest goal can sit anywhere in a long file and a
    session with none would otherwise be reread end to end on every collection. A cold read
    starts at most `config.turn_scan_max_bytes` from the end; a goal set before that and not
    touched since is not seen, and publishes nothing rather than a guess. Only complete lines
    count, so a half-written record is read once it finishes. On Claude Code this same pass keeps
    the session's latest native entrypoint for `session_entrypoint`; it adds no separate file read.

    The published mapping is `{"text", "at"}`, with `offered` and `cut` added when the condition
    is longer than the Goal field holds (`_with_excerpt`), and `verdict` (`{met, at, reason}`, the
    harness's claim that the goal is met) once the evaluator has decided. The key is absent, not
    empty, before then. `earlier` (`{how, at}`, how being "replaced", "met" or "gave-up") is added
    when this goal followed one the read saw end, and carries never the earlier goal's words.
    """
    key = f"session-goal:{path}"
    try:
        stat, owner = _goal_file(state, path, harness, sid)
    except OSError:
        with state.cache_lock:
            state.metadata_cache.pop(key, None)
        return None
    read_event = _GOAL_READERS.get(harness, _goal_event)
    cap = ANTIGRAVITY_GOAL_CAP_CHARS if harness == "antigravity" else GOAL_CAP_CHARS
    with state.cache_lock:
        cached = state.metadata_cache.get(key)
    # A partial last record leaves pos behind size; only growth of the observed size is an append.
    if (
        cached is not None
        and cached.get("ino") == stat.st_ino
        and cached.get("owner") == owner
        and (owner is None or owner[2] is not None or cached["size"] == stat.st_size)
        and cached["size"] <= stat.st_size
        and (cached["size"] < stat.st_size or cached["mtime_ns"] == stat.st_mtime_ns)
        and cached["pos"] <= stat.st_size
        and stat.st_size - cached["pos"] <= config.turn_scan_max_bytes
    ):
        pos, goal_state, cold = cached["pos"], _cached_goal_state(cached), False
        seen = cached.get("seen", False)
    else:
        pos, goal_state, cold = (
            max(0, stat.st_size - config.turn_scan_max_bytes),
            _empty_goal_state(),
            True,
        )
        # A read from byte 0 has seen everything, so no goal event means none was ever recorded.
        seen = pos == 0
    headless = cached.get("headless") if not cold and cached is not None else None
    if pos < stat.st_size:
        try:
            with os.fdopen(runtime_io.open_harness(path), "rb") as source:
                source.seek(pos)
                data = source.read(stat.st_size - pos)
        except OSError:
            with state.cache_lock:
                state.metadata_cache.pop(key, None)
            return None
        if cold and pos > 0:
            # A cold read that starts mid-file starts mid-line.
            skip = data.find(b"\n")
            data, pos = (b"", pos) if skip < 0 else (data[skip + 1 :], pos + skip + 1)
        end = data.rfind(b"\n")
        if end >= 0:
            lines = data[:end].split(b"\n")
            if harness == "claude":
                headless = _latest_entrypoint(lines, path, headless)
            for raw in lines:
                if b"goal" not in raw or not raw.startswith(b"{"):
                    continue
                try:
                    event = read_event(json.loads(raw))
                except (ValueError, RecursionError):
                    continue
                if event is not None:
                    seen = True
                    goal_state = _advance_goal(goal_state, event, cap)
            pos += end + 1
    with state.cache_lock:
        runtime_state.bounded_put(
            state.metadata_cache,
            key,
            {
                "ino": stat.st_ino,
                "size": stat.st_size,
                "mtime_ns": stat.st_mtime_ns,
                "pos": pos,
                "owner": owner,
                **goal_state,
                "seen": seen,
                "headless": headless,
            },
            limit=config.max_cache_entries,
        )
    goal = goal_state["goal"]
    if goal is None:
        return None
    if harness == "antigravity":
        # agy records no end to a goal, so a later set says nothing true about the one before it.
        goal = {key: value for key, value in goal.items() if key != "earlier"}
    return _with_excerpt(goal, config.annotation_goal_cap_chars)


_GOAL_READERS = {"codex": _codex_goal_event, "antigravity": _antigravity_goal_event}


def _latest_entrypoint(lines: list[bytes], path: str, previous: bool | None) -> bool | None:
    native_id = os.path.splitext(os.path.basename(path))[0]
    native_bytes = json.dumps(native_id).encode()
    # Entrypoints repeat on ordinary turns. Decode from the end so their cost does not grow
    # with every turn in the window, while still accepting a changed mode on an appended resume.
    for raw in reversed(lines):
        if b'"entrypoint"' not in raw or native_bytes not in raw or not raw.startswith(b"{"):
            continue
        try:
            record = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        if (
            isinstance(record, dict)
            and record.get("sessionId") == native_id
            and record.get("isSidechain") is not True
            and "entrypoint" in record
        ):
            # Measured in the headless-command and scheduled-command 2.1.319 captures:
            # only sdk-cli and cli establish a mode; other values establish none.
            entrypoint = record["entrypoint"]
            return True if entrypoint == "sdk-cli" else False if entrypoint == "cli" else None
    return previous


@dataclass(frozen=True)
class SessionEntrypoint:
    headless: bool | None = None

    def published(self) -> dict[str, bool | None]:
        return {"headless": self.headless}


def session_entrypoint(state: RuntimeState, path: str) -> SessionEntrypoint:
    """The mode seen by the last `session_goal` read, without opening the transcript again."""
    with state.cache_lock:
        cached = state.metadata_cache.get(f"session-goal:{path}")
    value = cached.get("headless") if cached else None
    return SessionEntrypoint(value if isinstance(value, bool) else None)


def _cached_goal_state(cached: dict[str, Any]) -> GoalState:
    return {key: cached.get(key) for key in ("goal", "gave_up", "cleared")}


def _goal_ending(state: RuntimeState, path: str, key: str, sid: str = "") -> dict[str, Any] | None:
    with state.cache_lock:
        cached = state.metadata_cache.get(f"session-goal:{path}")
    if sid:
        try:
            info, owner = _goal_file(state, path, "codex", sid)
        except OSError:
            return None
        if not cached or cached.get("owner") != owner or cached["ino"] != info.st_ino:
            return None
    value = cached.get(key) if cached else None
    return dict(value) if value is not None else None


def session_goal_cleared(state: RuntimeState, path: str, *, sid: str = "") -> dict[str, Any] | None:
    """`{"at"}` when the last `session_goal` read saw this session clear its goal and none since.

    Read from the same cache entry, so call it after `session_goal`. None means no clear was seen
    in the bytes read, which is unknown and not "was not cleared": a cold read that starts
    mid-file publishes only what it saw.
    """
    return _goal_ending(state, path, "cleared", sid)


def session_goal_gave_up(state: RuntimeState, path: str) -> dict[str, Any] | None:
    """`{"at", "reason"}` when the harness gave up on the goal and no goal has been set since.

    The harness's claim, in a key of its own and never under `verdict`: every reader of a met
    goal keys on that. The reason is masked, one line, bounded. No iterations, tokens or
    duration are published. None is unknown, as for `session_goal_cleared`.
    """
    return _goal_ending(state, path, "gave_up")


def goal_history_known(state: RuntimeState, path: str) -> bool:
    """Whether the last `session_goal` read saw the whole file or at least one goal event.

    A cold read that starts mid-file returns None both when no goal event was seen and when one
    cleared the goal inside the window; only the second proves the goal is not held.
    """
    with state.cache_lock:
        cached = state.metadata_cache.get(f"session-goal:{path}")
    return bool(cached and cached.get("seen"))


def _with_excerpt(goal: dict[str, Any], cap: int) -> dict[str, Any]:
    """The goal as published, plus the excerpt the Goal field can hold when it cannot hold it whole.

    `offered` is what an adoption stores (`rows.safe_text` at the store's own bound), so the page
    and the server agree on the words without either clipping on its own. It and `cut` exist only
    for a goal over the bound: a key every row carried would say nothing about this goal.
    """
    words = goal["text"]
    offered = redaction_rows.safe_text(words, cap).strip()
    if offered == words:
        return dict(goal)
    return {**goal, "offered": offered, "cut": True}
