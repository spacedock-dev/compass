"""What a Claude Code helper's own log says it is doing: finished, in a tool call, or neither.

`active` on a helper only says its file was written in the last `working_threshold_sec`, so a
helper three minutes into a command read the same as one that had finished. The log tells the two
apart. Each state is a record in it, and where none settles the question the state says so:

- ``finished``: a subagent's final message, or a result it handed back through a return tool.
- ``turn_ended``: a teammate's final message. It may be waiting for another message, and no
  record says it will never work again, so this is not called finished.
- ``tool``: a tool call with no result yet, up to `claude_tool_in_flight_max_sec`. Past that an
  unanswered call no longer tells a long command from a killed process.
- ``working``: written to recently, with none of the above.
- ``quiet``: not written to recently, with none of the above.
- ``not_started``: on the team roster with no log. The collector says this one.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from compass_runtime import io as runtime_io
from compass_runtime import records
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

# The tools a subagent returns its result through. Its log then ends on their result with no
# final message: 38 of 432 subagent logs over 21 days (2026-12-29).
RETURN_TOOLS: Final = frozenset({"SubagentHandback", "StructuredOutput"})

# Tools whose result names background work as a plain ``taskId``, the key a task list also uses.
_WATCH_TOOLS: Final = frozenset({"Monitor", "Workflow"})
# One notice can report many tasks, so its ids are read past the default text bound.
NOTICE_CAP_CHARS: Final = 100_000
_STARTED_TEXT: Final = re.compile(r"\ACommand running in background with ID: ([\w-]+)")
# A lead stops a teammate with this message. The process exits on agreeing and its reply is often
# never logged, so the request is the last thing said: 9 of 11 teammate logs in 21 days that held
# no finish ended this way.
_STOP_REQUEST: Final = re.compile(
    r"""\A\s*<teammate-message\s[^>]*>\s*\{\s*"type"\s*:\s*"shutdown_request\""""
)
# What a teammate calls to answer one, which is not new work.
_STOP_REPLY_TOOLS: Final = frozenset({"ToolSearch", "SendMessage"})
_TASK_ID: Final = re.compile(r"<task-id>([^<]+)</task-id>")


@dataclass(slots=True)
class HelperLog:
    """One helper's log as read so far. A later read goes on from ``offset``."""

    identity: tuple[int, int]
    offset: int = 0
    message_id: str | None = None
    # Unanswered call id -> (tool name, when it was made).
    calls: dict[str, tuple[str, float | None]] = field(default_factory=dict)
    # Call id -> the background task it asks to stop.
    stops: dict[str, str] = field(default_factory=dict)
    # Work the helper started in the background that has not reported an end.
    background: set[str] = field(default_factory=set)
    last_at: float | None = None
    # Set by the newest conversation record and cleared by the next one, so a helper sent more
    # work after it finished is working again.
    returned: bool = False
    final_message: bool = False
    # When a teammate since asked to stop had ended its turn, until it takes up other work.
    stopped_after: float | None = None

    def visit(self, record: dict[str, Any]) -> None:
        kind = record.get("type")
        if kind == "attachment":
            self._attachment(record)
        elif kind == "assistant":
            self._stamp(record)
            self._assistant(record)
        elif kind == "user":
            ended = self.last_at if self.final_message else self.stopped_after
            self._stamp(record)
            self._user(record, ended)

    def _stamp(self, record: dict[str, Any]) -> None:
        self.returned = self.final_message = False
        self.last_at = records.parse_ts(record.get("timestamp")) or self.last_at

    def _attachment(self, record: dict[str, Any]) -> None:
        attachment = records.as_dict(record.get("attachment"))
        if attachment.get("type") != "queued_command":
            return
        # A message delivered to the helper, which it has yet to answer.
        self._stamp(record)
        if attachment.get("commandMode") == "task-notification":
            self._settle(records.extract_text(attachment.get("prompt"), cap=NOTICE_CAP_CHARS))

    def _assistant(self, record: dict[str, Any]) -> None:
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
            self.calls[call_id] = (name, records.parse_ts(record.get("timestamp")))
            asked = records.as_dict(block.get("input"))
            target = asked.get("task_id") or asked.get("shell_id")
            if name in {"TaskStop", "KillShell"} and isinstance(target, str):
                self.stops[call_id] = target
        # `end_turn` alone is not a finish: it was recorded on tool calls 14 times in 432 logs, and
        # on a thinking block just before the message. An API error is also written as a message.
        self.final_message = (
            message.get("stop_reason") == "end_turn"
            and record.get("isApiErrorMessage") is not True
            and not self.calls
            and any(b.get("type") == "text" for b in blocks)
        )

    def _user(self, record: dict[str, Any], ended: float | None) -> None:
        content = records.message_dict(record).get("content")
        results = [
            b
            for b in records.as_list(content)
            if isinstance(b, dict) and b.get("type") == "tool_result"
        ]
        if not results:
            # New work, a notification or an interruption: no earlier call is still being waited on.
            self.calls.clear()
            asked_to_stop = isinstance(content, str) and _STOP_REQUEST.match(content)
            self.stopped_after = ended if asked_to_stop else None
            if records.as_dict(record.get("origin")).get("kind") == "task-notification":
                self._settle(records.extract_text(content, cap=NOTICE_CAP_CHARS))
            return
        watching = False
        for block in results:
            call_id = block.get("tool_use_id")
            if not isinstance(call_id, str):
                continue
            name = self.calls.pop(call_id, ("", None))[0]
            stopped = self.stops.pop(call_id, None)
            if block.get("is_error") is True:
                continue
            if stopped is not None:
                self.background.discard(stopped)
            watching = watching or name in _WATCH_TOOLS
            # A rejected return is retried, so only an accepted one counts.
            self.returned = self.returned or name in RETURN_TOOLS
            started = _STARTED_TEXT.match(records.extract_text(block.get("content")))
            if started:
                self.background.add(started.group(1))
        result = records.as_dict(record.get("toolUseResult"))
        for task in (
            result.get("backgroundTaskId"),
            result.get("agentId") if result.get("isAsync") is True else None,
            result.get("taskId") if watching else None,
        ):
            if isinstance(task, str) and task:
                self.background.add(task)

    def _settle(self, text: str) -> None:
        # A notification without a status reports progress and ends nothing.
        if "<status>" in text:
            self.background.difference_update(_TASK_ID.findall(text))


def _advance(path: str, log: HelperLog) -> None:
    with os.fdopen(runtime_io.open_harness(path), "rb") as source:
        source.seek(log.offset)
        for raw in source:
            if not raw.endswith(b"\n"):
                break  # a line still being written is read whole next time
            log.offset += len(raw)
            try:
                record = json.loads(raw)
            except ValueError:
                continue
            if isinstance(record, dict):
                log.visit(record)


def read_log(config: RuntimeConfig, state: RuntimeState, path: str) -> HelperLog | None:
    """A helper's log read to its end, or None when it could not be read.

    Every helper on the board is asked for on every collection, so a log is read once and then only
    where it has grown. The cached reading is replaced, never changed, because another collection
    may be holding it.
    """
    try:
        info = os.stat(path)
    except OSError:
        return None
    identity = (info.st_dev, info.st_ino)
    with state.cache_lock:
        held = state.helper_log_cache.get(path)
    if held is not None and held.identity == identity and info.st_size == held.offset:
        return held
    log = HelperLog(identity)
    if held is not None and held.identity == identity and info.st_size > held.offset:
        log = HelperLog(
            identity,
            held.offset,
            held.message_id,
            dict(held.calls),
            dict(held.stops),
            set(held.background),
            held.last_at,
            held.returned,
            held.final_message,
            held.stopped_after,
        )
    try:
        _advance(path, log)
    except OSError:
        return None
    with state.cache_lock:
        runtime_state.bounded_put(state.helper_log_cache, path, log, limit=config.max_cache_entries)
    return log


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

    ``left`` is a teammate its team marks inactive: nothing is running its open call.
    """
    if log is None or log.last_at is None:
        return None, None
    # A subagent waiting on its own background command also ends its turn, and is started again
    # when the command reports: 14 times in 21 days. That is not a finish.
    if log.returned or (log.final_message and not teammate and not log.background):
        return FINISHED, log.last_at
    if teammate and log.final_message:
        return TURN_ENDED, log.last_at
    if teammate and log.stopped_after is not None and not active:
        return TURN_ENDED, log.stopped_after
    called = min((at for _, at in log.calls.values() if at is not None), default=None)
    if (
        called is not None
        and not left
        and runtime_sessions.is_fresh(config, now, called, config.claude_tool_in_flight_max_sec)
    ):
        return TOOL, called
    return (WORKING if active else QUIET), log.last_at
