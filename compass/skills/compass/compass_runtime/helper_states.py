"""What a Claude Code helper's own log says it is doing: finished, in a tool call, or neither.

`active` on a helper only says its file was written in the last `working_threshold_sec`, so a
helper three minutes into a command read the same as one that had finished. The log tells the two
apart. Each state is a record in it, and where none settles the question the state says so:

- ``finished``: a subagent's final message, or a result it handed back through a return tool,
  with no call open and no background work still running.
- ``turn_ended``: a teammate's final message. It may be waiting for another message, and no
  record says it will never work again, so this is not called finished.
- ``tool``: a tool call with no result yet, up to `claude_tool_in_flight_max_sec`. Past that an
  unanswered call no longer tells a long command from a killed process.
- ``working``: written to recently, with none of the above. Dated from the message that started
  this stretch of work, so a helper sent more work later is not said to have worked all along.
- ``quiet``: not written to recently, with none of the above.
- ``not_started``: on the team roster with no log. The collector says this one.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, BinaryIO, Final

from compass_runtime import claude_checks, claude_data, records, tool_entries
from compass_runtime import io as runtime_io
from compass_runtime import sessions as runtime_sessions
from compass_runtime import state as runtime_state

if TYPE_CHECKING:
    from compass_runtime.config import RuntimeConfig
    from compass_runtime.state import RuntimeState

WORKING: Final = "working"
TOOL: Final = "tool"
QUIET: Final = "quiet"
FINISHED: Final = "finished"
TURN_ENDED: Final = "turn_ended"
NOT_STARTED: Final = "not_started"

# What this reader may take from helper logs in one collection. A first read runs at about 250 MB
# a second, so this is half a second of it; a log it leaves behind has no state until a later
# collection catches up.
COLLECTION_READ_BYTES = 128 * 1024 * 1024
# A record longer than this ends the reading of its log for good. The longest in 13,986 real
# helper logs was 17.6 MB (2026-12-29).
LINE_MAX_BYTES = 64 * 1024 * 1024
# How much of the log before the held offset must be unchanged for a read to go on from there.
# It spans at least one record's own id and time.
CHECKPOINT_BYTES = 1024
_CHUNK_BYTES: Final = 1024 * 1024

# The tools a subagent returns its result through. Its log then ends on their result with no
# final message: 38 of 432 subagent logs over 21 days (2026-12-29).
RETURN_TOOLS: Final = frozenset({"SubagentHandback", "StructuredOutput"})

# Tools whose result names background work as a plain ``taskId``, the key a task list also uses.
_WATCH_TOOLS: Final = frozenset({"Monitor", "Workflow"})
# One notice can report many tasks, so its ids are read past the default text bound.
NOTICE_CAP_CHARS: Final = 100_000
# How a result says its work went on in the background. Logs from some clients carry these words
# and no structured result. The first pattern is the tool report's own.
_BACKGROUND_STARTS: Final = (
    tool_entries._MOVED_TO_BACKGROUND_RE,  # noqa: SLF001
    re.compile(r"\ACommand was (?:moved to the background|manually backgrounded)\b"),
    re.compile(r"\A(?:Monitor started|Async agent launched)\b"),
)
_STARTED_ID: Final = re.compile(r"(?:\bID: |\(task |\bagentId: )([\w-]+)")
_NOTICE: Final = re.compile(r"<task-notification>(.*?)</task-notification>", re.DOTALL)
_ENDED_STATUSES: Final = frozenset({"completed", "failed", "killed"})
# A queue record says the helper was handed a message only with one of these reasons. Any other
# is a message still waiting, or one taken back.
_DELIVERED: Final = frozenset({"delivered_to_agent", "absorbed_mid_turn"})
_INTERRUPTED: Final = "[Request interrupted by user"
# A lead stops a teammate with this message. The process exits on agreeing and its reply is often
# never logged, so the request is the last thing said: 9 of 11 teammate logs in 21 days that held
# no finish ended this way.
_STOP_REQUEST: Final = re.compile(
    r"""\A\s*<teammate-message\s[^>]*>\s*\{\s*"type"\s*:\s*"shutdown_request\""""
)
# What a teammate calls to answer one, which is not new work.
_STOP_REPLY_TOOLS: Final = frozenset({"ToolSearch", "SendMessage"})


@dataclass(slots=True)
class _Call:
    name: str
    at: float | None
    # The background task it asks to stop.
    stops: str | None = None


@dataclass(slots=True)
class HelperLog:
    """One helper's log as read so far. A later read goes on from ``offset``."""

    identity: tuple[int, int]
    # The file's size and modification time when it was read.
    seen: tuple[int, int] = (0, 0)
    offset: int = 0
    # Where the search for the end of an unfinished last line goes on from.
    scanned: int = 0
    checkpoint: bytes = b""
    # The ceiling stopped the reading short of the end, or a record was too long to read.
    behind: bool = False
    unreadable: bool = False
    message_id: str | None = None
    # Unanswered calls by id.
    calls: dict[str, _Call] = field(default_factory=dict)
    # Work the helper started in the background that has not reported an end, with its call id.
    background: dict[str, str] = field(default_factory=dict)
    last_at: float | None = None
    # The newest time it was given work or made a call. An end dated before this answers older work.
    work_at: float | None = None
    # When this stretch of work was asked for, and whether the next message starts another.
    asked_at: float | None = None
    resting: bool = True
    # Set by the newest conversation record and cleared by the next one, so a helper sent more
    # work after it finished is working again. ``ended_at`` is that record's own time or None.
    returned: bool = False
    final_message: bool = False
    ended_at: float | None = None
    # When a teammate since asked to stop had ended its turn, until it takes up other work.
    stopped_after: float | None = None

    def visit(self, record: dict[str, Any]) -> None:
        kind = record.get("type")
        if kind == "attachment":
            self._attachment(record)
        elif kind == "assistant":
            self._assistant(record, self._stamp(record))
        elif kind == "user":
            ended = self.ended_at if self.final_message else self.stopped_after
            self._user(record, self._stamp(record), ended)
        elif kind == "system" and record.get("subtype") == "compact_boundary":
            self._stamp(record)
            self.calls.clear()
            self.message_id = None
        elif (
            kind == "queue-operation"
            and record.get("operation") == "remove"
            and record.get("reason") in _DELIVERED
        ):
            self._told(self._stamp(record))

    def _stamp(self, record: dict[str, Any]) -> float | None:
        self.returned = self.final_message = False
        self.ended_at = None
        at = records.parse_ts(record.get("timestamp")) or None
        self.last_at = _newest(self.last_at, at)
        return at

    def _told(self, at: float | None) -> None:
        """The helper was given a message. One that finds it at rest starts a stretch of work."""
        if self.resting:
            self.asked_at = at
        self.resting = False
        self.stopped_after = None
        self.work_at = _newest(self.work_at, at)

    def _end(self, at: float | None) -> bool:
        """Whether an end recorded now can answer the newest work, by the times both carry."""
        self.ended_at = at
        return at is None or self.work_at is None or at >= self.work_at

    def _attachment(self, record: dict[str, Any]) -> None:
        attachment = records.as_dict(record.get("attachment"))
        if attachment.get("type") != "queued_command":
            return
        # A message delivered to the helper, which it has yet to answer.
        self._told(self._stamp(record))
        if attachment.get("commandMode") == "task-notification":
            self._settle(records.extract_text(attachment.get("prompt"), cap=NOTICE_CAP_CHARS))

    def _assistant(self, record: dict[str, Any], at: float | None) -> None:
        message = records.message_dict(record)
        message_id = message.get("id")
        # A new model step abandons the calls of an earlier one, as `_PendingForeground` has it.
        if not isinstance(message_id, str) or message_id != self.message_id:
            self.calls.clear()
        self.message_id = message_id if isinstance(message_id, str) else None
        blocks = [b for b in records.as_list(message.get("content")) if isinstance(b, dict)]
        for block in blocks:
            call_id, name = block.get("id"), str(block.get("name"))
            if block.get("type") != "tool_use" or not isinstance(call_id, str):
                continue
            if name not in _STOP_REPLY_TOOLS:
                self.stopped_after = None
            asked = records.as_dict(block.get("input"))
            target = asked.get("task_id") or asked.get("shell_id")
            stops = name in {"TaskStop", "KillShell"} and isinstance(target, str)
            self.calls[call_id] = _Call(name, at, target if stops else None)
            self.work_at = _newest(self.work_at, at)
        self.resting = not self.calls
        # `end_turn` alone is not a finish: it was recorded on tool calls 14 times in 432 logs, and
        # on a thinking block just before the message. An API error is also written as a message.
        self.final_message = (
            message.get("stop_reason") == "end_turn"
            and record.get("isApiErrorMessage") is not True
            and not self.calls
            and any(b.get("type") == "text" for b in blocks)
            and self._end(at)
        )

    def _user(self, record: dict[str, Any], at: float | None, ended: float | None) -> None:
        content = records.message_dict(record).get("content")
        results = [
            b
            for b in records.as_list(content)
            if isinstance(b, dict) and b.get("type") == "tool_result"
        ]
        if results:
            self._results(record, results, at)
            return
        # New work, a notification or an interruption: no earlier call is still being waited on.
        self.calls.clear()
        self._told(at)
        words = records.extract_text(content, cap=NOTICE_CAP_CHARS)
        self.resting = words.startswith(_INTERRUPTED)
        if isinstance(content, str) and _STOP_REQUEST.match(content):
            self.stopped_after = ended
        if _is_notice(record, words):
            self._settle(words)

    def _results(
        self, record: dict[str, Any], results: list[dict[str, Any]], at: float | None
    ) -> None:
        structured = records.as_dict(record.get("toolUseResult"))
        watching = returned = False
        launched_by = ""
        for block in results:
            call_id = block.get("tool_use_id")
            if not isinstance(call_id, str):
                continue
            call = self.calls.pop(call_id, None) or _Call("", None)
            launched_by = call_id
            self._launch(block, call_id, structured.get("backgroundTaskId"))
            if block.get("is_error") is True:
                continue
            if call.stops is not None:
                self.background.pop(call.stops, None)
            watching = watching or call.name in _WATCH_TOOLS
            # A rejected return is retried, so only an accepted one counts.
            returned = returned or call.name in RETURN_TOOLS
        for task in (
            structured.get("backgroundTaskId"),
            structured.get("agentId") if structured.get("isAsync") is True else None,
            structured.get("taskId") if watching else None,
        ):
            if isinstance(task, str) and task:
                self.background[task] = launched_by
        self.returned = returned and self._end(at)
        self.resting = returned

    def _launch(self, block: dict[str, Any], call_id: str, structured: object) -> None:
        text = records.extract_text(block.get("content"))
        if any(start.match(text) for start in _BACKGROUND_STARTS) and not structured:
            named = _STARTED_ID.search(text)
            # One wording names no task. Its notice still names the call.
            self.background[named.group(1) if named else call_id] = call_id

    def _settle(self, text: str) -> None:
        """Let go of each task a notice says ended. Progress on one has no status and ends none."""
        for found in _NOTICE.finditer(text):
            task, call_id, status = (
                claude_checks._notification_field(found.group(1), name)  # noqa: SLF001
                for name in ("task-id", "tool-use-id", "status")
            )
            if status in _ENDED_STATUSES:
                for held, launched_by in list(self.background.items()):
                    if held == task or (call_id and launched_by == call_id):
                        del self.background[held]


def _newest(held: float | None, at: float | None) -> float | None:
    return at if held is None else held if at is None else max(held, at)


def _is_notice(record: dict[str, Any], words: str) -> bool:
    """Whether a user record is a task notification and not a message that quotes one."""
    if "origin" in record:
        return records.as_dict(record["origin"]).get("kind") == "task-notification"
    # Claude Code recorded no origin on 168 of 418 of these, all from before it had the field.
    return words.lstrip().startswith("<task-notification>") and words.rstrip().endswith(
        "</task-notification>"
    )


def _digest(source: BinaryIO, end: int, budget: runtime_io.ReadBudget) -> bytes:
    """A fingerprint of the bytes before ``end``, so none of the log's text is kept."""
    start = max(0, end - CHECKPOINT_BYTES)
    source.seek(start)
    raw = source.read(end - start)
    budget.charge(raw)
    return hashlib.blake2b(raw, digest_size=16).digest()


def _line_ends(source: BinaryIO, log: HelperLog, end: int, budget: runtime_io.ReadBudget) -> bool:
    """Whether the line left unfinished last time has ended, looking only at what was added."""
    source.seek(log.scanned)
    while log.scanned < end and budget.remaining:
        raw = source.read(min(_CHUNK_BYTES, end - log.scanned, budget.remaining))
        if not raw:
            break
        budget.charge(raw)
        if b"\n" in raw:
            return True
        log.scanned += len(raw)
    log.behind = log.scanned < end
    log.unreadable = log.scanned - log.offset > LINE_MAX_BYTES
    return False


def _advance(source: BinaryIO, log: HelperLog, end: int, budget: runtime_io.ReadBudget) -> None:
    """Read whole records up to ``end``, or until the collection's ceiling is spent."""
    log.behind = False
    if log.scanned > log.offset and not _line_ends(source, log, end, budget):
        return
    source.seek(log.offset)
    while log.offset < end:
        limit = min(end - log.offset, LINE_MAX_BYTES + 1, budget.remaining)
        raw = source.readline(limit) if limit else b""
        budget.charge(raw)
        if not raw.endswith(b"\n"):
            log.unreadable = len(raw) > LINE_MAX_BYTES
            # A line still being written is read whole next time, and so is one the ceiling cut.
            unfinished = log.offset + len(raw) >= end
            log.scanned = end if unfinished else log.offset
            log.behind = not unfinished
            return
        log.offset += len(raw)
        log.scanned = log.offset
        try:
            record = records.decode_line(raw)
        except ValueError:
            continue
        if isinstance(record, dict):
            log.visit(record)


def _identity(info: os.stat_result) -> tuple[tuple[int, int], tuple[int, int]]:
    return (info.st_dev, info.st_ino), (info.st_size, info.st_mtime_ns)


def _goes_on(
    source: BinaryIO, held: HelperLog, info: os.stat_result, budget: runtime_io.ReadBudget
) -> bool:
    """Whether the file still holds what was read of it, with more after that.

    Claude Code only appends. A file rewritten in place keeps its identity, so growth alone does
    not show that the part already read is still there.
    """
    identity, seen = _identity(info)
    if held.unreadable or held.identity != identity:
        return False
    # Written to without growing: something before the checkpoint may have changed.
    if seen[0] == held.seen[0] and seen != held.seen:
        return False
    # A shorter file fails here too, since the bytes before the checkpoint are not all there.
    return _digest(source, held.scanned, budget) == held.checkpoint


def read_log(
    config: RuntimeConfig,
    state: RuntimeState,
    path: str,
    budget: runtime_io.ReadBudget | None = None,
) -> HelperLog | None:
    """A helper's log read to its end, or None when it was not.

    Every helper on the board is asked for on every collection, so a log is read once and then only
    where it has grown. ``budget`` is what the collection may still read. The cached reading is
    replaced, never changed, because another collection may be holding it.
    """
    budget = runtime_io.ReadBudget(COLLECTION_READ_BYTES) if budget is None else budget
    with state.cache_lock:
        held = state.helper_log_cache.get(path)
    try:
        identity, seen = _identity(os.stat(path))
        if held is not None and held.identity == identity:
            if held.unreadable and seen[0] >= held.seen[0]:
                return None
            if held.seen == seen and not held.behind:
                return held
        if not budget.remaining:
            return None
        with os.fdopen(runtime_io.open_harness(path), "rb") as source:
            info = os.fstat(source.fileno())
            if held is not None and _goes_on(source, held, info, budget):
                log = replace(held, calls=dict(held.calls), background=dict(held.background))
            else:
                log = HelperLog(_identity(info)[0])
            log.seen = _identity(info)[1]
            _advance(source, log, info.st_size, budget)
            log.checkpoint = _digest(source, log.scanned, budget)
    except OSError:
        return None
    with state.cache_lock:
        runtime_state.bounded_put(state.helper_log_cache, path, log, limit=config.max_cache_entries)
    return None if log.behind or log.unreadable else log


def note_stop(config: RuntimeConfig, state: RuntimeState, helper: str, at: float) -> None:
    """Keep the stop a helper's own hook reported, for the next reading of its log."""
    with state.cache_lock:
        newest = max(at, state.helper_stops.get(helper, 0.0))
        runtime_state.bounded_put(
            state.helper_stops, helper, newest, limit=config.max_cache_entries
        )


def reported_stop(state: RuntimeState, path: str, log: HelperLog | None) -> bool:
    """Whether the helper's stop hook fired after everything its log records.

    The hook names a helper as its transcript does. A record newer than the stop is the helper at
    work again, as when a hook refused the stop.
    """
    helper = os.path.basename(path).removesuffix(".jsonl").removeprefix("agent-")
    with state.cache_lock:
        at = state.helper_stops.get(helper)
    return at is not None and log is not None and (log.last_at is None or at >= log.last_at)


def lease_until(state: RuntimeState, leases: dict[str, float]) -> float | None:
    """When the last of a session's `work_leases` stops counting, or None with none standing."""
    with state.cache_lock:
        logs = {path: state.helper_log_cache.get(path) for path in leases}
    return max(
        (until for path, until in leases.items() if not reported_stop(state, path, logs[path])),
        default=None,
    )


def settle_lease(state: RuntimeState, session: runtime_sessions.Session) -> None:
    """Drop from a collected row the helpers that reported their stop since their logs were read."""
    leases = state.work_leases.get(str(session["sid"])) if session["harness"] == "claude" else None
    if leases is not None:
        session["work_in_flight_until"] = lease_until(state, leases)


def read_helper(
    config: RuntimeConfig,
    state: RuntimeState,
    path: str,
    now: float,
    budget: runtime_io.ReadBudget | None,
    *,
    active: bool,
    teammate: bool = False,
    left: bool = False,
) -> tuple[tuple[str | None, float | None], float | None]:
    """What one helper is doing, and when the command it runs stops keeping its session Working.

    The second is None for a helper with no command open. It is `_state`'s own answer over the
    calls that run something, so the bound on a helper killed mid-command is the one that turns
    its state to ``quiet``. A question waits for the person, so it runs nothing.
    """
    log = read_log(config, state, path, budget)
    left = left or reported_stop(state, path, log)
    doing = helper_state(config, log, now, active=active, teammate=teammate, left=left)
    if log is None:
        return doing, None
    commands = {k: c for k, c in log.calls.items() if c.name not in claude_data.INPUT_TOOLS}
    running, since = _state(
        config, replace(log, calls=commands), now, active=active, teammate=teammate, left=left
    )
    if running != TOOL or since is None:
        return doing, None
    return doing, since + config.claude_tool_in_flight_max_sec


def helper_state(
    config: RuntimeConfig,
    log: HelperLog | None,
    now: float,
    *,
    active: bool,
    teammate: bool = False,
    left: bool = False,
) -> tuple[str | None, float | None]:
    """The state a log supports and the time it dates from, or ``(None, None)`` for an unread one.

    ``left`` is a teammate its team marks inactive, or a helper that reported its stop: nothing is
    running its open call. A time after ``now`` is not published: it cannot say how long ago
    anything was.
    """
    if log is None:
        return None, None
    state, at = _state(config, log, now, active=active, teammate=teammate, left=left)
    return state, at if at is not None and at <= now else None


def _state(
    config: RuntimeConfig,
    log: HelperLog,
    now: float,
    *,
    active: bool,
    teammate: bool,
    left: bool,
) -> tuple[str | None, float | None]:
    ended = (log.returned or log.final_message) and not log.calls
    if teammate and ended:
        return TURN_ENDED, log.ended_at
    # A subagent waiting on its own background command also ends its turn, and is started again
    # when the command reports: 14 times in 21 days. That is not a finish.
    if ended and not log.background:
        return FINISHED, log.ended_at
    if teammate and log.stopped_after is not None and not active:
        return TURN_ENDED, log.stopped_after
    called = min((call.at for call in log.calls.values() if call.at is not None), default=None)
    if (
        called is not None
        and not left
        and runtime_sessions.is_fresh(config, now, called, config.claude_tool_in_flight_max_sec)
    ):
        return TOOL, called
    if log.last_at is None:
        return None, None
    return (WORKING, log.asked_at) if active else (QUIET, log.last_at)
