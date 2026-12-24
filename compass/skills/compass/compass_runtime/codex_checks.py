"""A Codex session's tool report: its rollout, its scripts and its child threads."""

from __future__ import annotations

import dataclasses
import json
import math
import os
import re
import time
from collections import Counter
from typing import TYPE_CHECKING, Any, NamedTuple, cast

from . import (
    check_results,
    claude_checks,
    codex_transcripts,
    declared_scripts,
    record_text,
    records,
    shell_calls,
    tool_entries,
    tool_tally,
)
from . import io as runtime_io
from . import state as runtime_state
from .claude_checks import _PRESS_TALLIES, _WINDOW_NOT_REQUESTED, _WindowNotRequested

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence

    from . import git_status
    from .config import RuntimeConfig


CODEX_CHECK_CACHE_SEC = runtime_state.CODEX_CHECK_CACHE_SEC
CODEX_CHECK_CACHE_ENTRIES = runtime_state.CODEX_CHECK_CACHE_ENTRIES


# The first codex-cli whose rollout records a command's exit status as a field: every 0.149+
# rollout that ran a command carries a `CommandExecution` item and none before it does (1,086
# rollouts, `docs/captures/codex/tool-calls-0.149-0.164-macos.jsonl`).
CODEX_FIRST_STRUCTURED = (0, 149)
# How Codex runs a command: `[<shell>, -c | -lc, <script>]` on all 70,012 recorded items, the shell
# always `/bin/bash`. Any other shape is a call whose effect is not read.
_CODEX_SHELLS = frozenset({"bash", "sh", "zsh"})
_CODEX_SHELL_FLAGS = frozenset({"-c", "-lc"})
# The calls that ran a shell before 0.149 wrote a command item, by their names.
_CODEX_SHELL_CALLS = frozenset(
    {"shell", "shell_command", "exec_command", "exec", "local_shell_call"}
)
# Delegation: a child thread writes its commands into its own rollout (`_codex_children`). Where no
# caller looked for the children, each call that names a child marks the pass incomplete, so a read
# clipped past the spawn still sees one a later call waits on, messages or closes (local counts
# 1,549 `wait_agent`, 753 `send_message`).
_CODEX_SUBAGENT_CALLS = frozenset(
    {"spawn_agent", "wait_agent", "send_message", "followup_task", "interrupt_agent", "close_agent"}
)
# Input to a process an earlier call left running. What it ran is not read, so it ages a pass;
# an empty `chars` is a poll for output and changes nothing.
_CODEX_STDIN_CALL = "write_stdin"
_CODEX_SUBAGENT_ITEMS = frozenset({"SubAgentActivity", "CollabAgentToolCall"})
# A `spawn_agent` that failed, by the whole of its output: the four forms all 27 local text outputs
# take (19, 5, 2 and 1). A JSON object answers the other 588. Any other answer, text included, keeps
# the spawn counted, so a form this does not know can only hold a pass incomplete, never complete.
# A match is anchored and linear, and nothing is parsed.
_CODEX_SPAWN_FAILED_RE = re.compile(
    r"collab spawn failed: [^\n]*"
    r"|Full-history forked agents inherit the parent agent type[^\n]*"
    r"|agent path `[^`\n]*` already exists"
    r"|Provide either message or items, but not both"
)
# A command's output may reach about 1 MiB. Redaction runs over the window read, and only the last
# lines are ever read as a result, so the window is the output's end (p99 measured 65 KB).
CODEX_OUTPUT_READ_CHARS = 64 * 1024


def _codex_version(text: object) -> tuple[int, int] | None:
    found = re.match(r"(\d+)\.(\d+)", text) if isinstance(text, str) else None
    return (int(found[1]), int(found[2])) if found else None


def _codex_ms(value: object) -> float | None:
    """Milliseconds since the epoch, read only as a positive count below 2**53: an `Infinity` or
    `NaN` would otherwise be published, and a browser's `JSON.parse` refuses both."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not (math.isfinite(value) and 0 < value < 2**53):
        return None
    return float(value) / 1000


def _codex_cwd(raw: object) -> str:
    """The folder a command ran in, from Codex's `file://` URI, or "" where it is not plainly one.

    All 70,012 recorded items carry `file://` with an empty host and no percent-encoding. Anything
    else is not decoded and the folder is unknown, as for a `cd` Compass cannot follow: a host,
    another scheme, an encoding, a query or a relative form would otherwise publish a path that is
    not where the command ran.
    """
    if not isinstance(raw, str) or not raw.startswith("file:///"):
        return ""
    path = raw[len("file://") :]
    if any(mark in path for mark in "%?#\0"):
        return ""
    return path if os.path.isabs(path) else ""


@dataclasses.dataclass
class _CodexRead:
    assignments: dict[str, tuple[float, Any, str]] = dataclasses.field(default_factory=dict)
    redirects: dict[str, list[float]] = dataclasses.field(default_factory=dict)
    directory: str = ""
    calls: list[tuple[float, str, str, str, dict[str, Any], str]] = dataclasses.field(
        default_factory=list
    )
    results: dict[str, check_results._Result] = dataclasses.field(default_factory=dict)
    # When each call ended, by call id (`_ToolReportTally._changed_at`).
    ends: dict[str, float] = dataclasses.field(default_factory=dict)
    # Child threads the read names by their own ids ("" where an item names none), and how many
    # `spawn_agent` calls it holds; `_codex_children` compares both with the rollouts it found.
    launches: dict[str, list[tuple[str, float, str]]] = dataclasses.field(default_factory=dict)
    activities: dict[str, tuple[str, str] | None] = dataclasses.field(default_factory=dict)
    invalid_launches: set[str] = dataclasses.field(default_factory=set)
    launch_threads: dict[str, str] = dataclasses.field(default_factory=dict)
    threads: set[str] = dataclasses.field(default_factory=set)
    spawns: int = 0
    # The `spawn_agent` calls whose output says the spawn failed, by call id: no child follows them.
    spawn_failures: set[str] = dataclasses.field(default_factory=set)
    # Any other call that names a child: a wait, a message, a follow-up, an interrupt or a close.
    delegated: bool = False
    shell_calls: bool = False
    command_items: bool = False
    # The newest time any record read holds: the earliest an unreturned script can have ended.
    newest: float | None = None
    # `exec` scripts that sent input and never returned, by call id: `_codex_tally` dates each at
    # the newest record across the root and every child read, since a child can outlast its root.
    unreturned: list[str] = dataclasses.field(default_factory=list)
    # The latest "Process running" header Codex wrote for each session id: (time, call id).
    yields: dict[str, tuple[float, str]] = dataclasses.field(default_factory=dict)
    # The ids of the call items read, so a second item under one gets its own (`_codex_item`).
    item_ids: set[str] = dataclasses.field(default_factory=set)


def _codex_command(
    item: dict[str, Any], item_id: str, at: float, ended: float | None, found: _CodexRead
) -> None:
    """One `CommandExecution`: its script, folder, exit code and the end of its output.

    The script is read as Claude Code's `Bash` command is, through the same parser and lists. A
    nonzero exit is a failure. A negative one, a process Codex killed or timed out, and a missing or
    non-integer one record no result whatever the output's last line says: an unknown status is
    never success (item 1 of the ruling `codex_tool_reports` cites).
    """
    command = item.get("command")
    if not (
        isinstance(command, list)
        and len(command) == 3  # the measured shape: shell, flag, script
        and all(isinstance(word, str) for word in command)
        and os.path.basename(command[0]) in _CODEX_SHELLS
        and command[1] in _CODEX_SHELL_FLAGS
    ):
        found.calls.append((at, "", item_id, tool_entries.CODEX_UNREAD_TOOL, {}, ""))
        return
    found.calls.append(
        (at, _codex_cwd(item.get("cwd")), item_id, "Bash", {"command": command[2]}, "")
    )
    output = item.get("aggregated_output")
    block: dict[str, Any] = {
        "content": output[-CODEX_OUTPUT_READ_CHARS:] if isinstance(output, str) else ""
    }
    code = item.get("exit_code")
    exit_code = code if isinstance(code, int) and not isinstance(code, bool) else None
    known = exit_code is not None and exit_code >= 0
    if known:
        block["is_error"] = exit_code != 0
    found.results[item_id] = check_results._Result(  # noqa: SLF001
        block, ended if ended is not None else at, None, exit_code, status_unknown=not known
    )


def _codex_patch(item: dict[str, Any], item_id: str, at: float, found: _CodexRead) -> None:
    """One `FileChange`: each changed path and its kind, never the patch's `content` or diff.

    A deleted path and the old path of a move are removals, which age a pass and are never shown
    as written; the new path of a move is a write.
    """
    changes = item.get("changes")
    found.results[item_id] = check_results._Result(  # noqa: SLF001
        {"is_error": item.get("status") != "completed"}, at
    )
    for path, change in changes.items() if isinstance(changes, dict) else ():
        kind = change.get("type") if isinstance(change, dict) else None
        moved_to = change.get("move_path") if isinstance(change, dict) else None
        if kind == "delete":
            found.calls.append(
                (
                    at,
                    "",
                    item_id,
                    tool_entries.CODEX_PATCH_TOOL,
                    {"file_path": path, "removed": "deleted"},
                    "",
                )
            )
        elif kind == "update" and isinstance(moved_to, str) and moved_to:
            found.calls.append(
                (
                    at,
                    "",
                    item_id,
                    tool_entries.CODEX_PATCH_TOOL,
                    {"file_path": path, "removed": "moved"},
                    "",
                )
            )
            found.calls.append(
                (at, "", item_id, tool_entries.CODEX_PATCH_TOOL, {"file_path": moved_to}, "")
            )
        elif kind in ("add", "update"):
            found.calls.append(
                (at, "", item_id, tool_entries.CODEX_PATCH_TOOL, {"file_path": path}, "")
            )
        else:
            found.calls.append((at, "", item_id, tool_entries.CODEX_UNREAD_TOOL, {}, ""))


def _codex_stdin(record: dict[str, Any], payload: dict[str, Any], found: _CodexRead) -> None:
    """A `write_stdin` call that sent input, as a call whose effect is not read, at its record's
    time. Arguments that do not parse are read as input: a guess that they only polled is what
    would leave a pass current."""
    try:
        arguments = json.loads(payload.get("arguments") or "")
    except (TypeError, ValueError):
        arguments = None
    chars = arguments.get("chars", "") if isinstance(arguments, dict) else None
    at = record_text._record_timestamp(record)  # noqa: SLF001
    if (chars in ("", None) and isinstance(arguments, dict)) or at is None:
        return
    call_id = payload.get("call_id")
    found.calls.append(
        (
            at,
            "",
            call_id if isinstance(call_id, str) and call_id else f"stdin:{len(found.calls)}",
            tool_entries.CODEX_UNREAD_TOOL,
            {},
            "",
        )
    )


def _codex_own_id(item_id: str, at: float, taken: set[str]) -> str:
    """`item_id`, or where it is taken an id of its own from it and its start, which a later
    read of the same rollout gives it again."""
    if item_id not in taken:
        return item_id
    own = f"{item_id}@{round(at * 1000)}"
    while own in taken:
        own += "+"
    return own


_CODEX_CALL_ITEMS = frozenset({"CommandExecution", "FileChange", "McpToolCall"})


def _codex_item(
    record: dict[str, Any],
    payload: dict[str, Any],
    item: dict[str, Any],
    item_id: str,
    found: _CodexRead,
) -> None:
    """One completed item that is a call: its start is the call's time, and its end is kept.

    A second call item under an id already read is read under an id of its own, its id and start:
    under the first's, its result would replace the first's and its output travel as the first's
    tail, and refusing it outright turned a later failure into silence. No local rollout repeats
    one (0 of 87,106 call items; the 2,678 repeated ids are all `Reasoning` items).
    """
    started = _codex_ms(payload.get("started_at_ms"))
    ended = _codex_ms(payload.get("completed_at_ms"))
    at = started or ended or record_text._record_timestamp(record)  # noqa: SLF001
    item_type = item.get("type")
    if at is None or item_type not in _CODEX_CALL_ITEMS:
        return
    item_id = _codex_own_id(item_id, at, found.item_ids)
    found.item_ids.add(item_id)
    if ended is not None:
        found.ends[item_id] = ended
    if item_type == "CommandExecution":
        found.command_items = True
        _codex_command(item, item_id, at, ended, found)
    elif item_type == "FileChange":
        _codex_patch(item, item_id, at, found)
    elif item.get("tool") == "js" or item.get("readOnlyHint") is not True:
        found.calls.append((at, "", item_id, tool_entries.CODEX_UNREAD_TOOL, {}, ""))


# Codex's own line for a command it left running, in the header of an `exec_command` or
# `write_stdin` output: 569 local outputs carry it (257 and 312), every one before the header's
# "Output:" line. What follows that line is the command's own printing, which can copy it.
_CODEX_RUNNING_RE = re.compile(r"^Process running with session ID (\d+)\s*$", re.MULTILINE)
_CODEX_OUTPUT_MARK = "\nOutput:\n"
_CODEX_YIELDING_CALLS = frozenset({"exec_command", _CODEX_STDIN_CALL})
# A `write_stdin` an `exec` script makes, and the object literal it is given. 6,710 of 58,345
# local scripts make one. It is read as a poll only where every mention of the tool is a direct call
# whose one argument is an object literal of plain keys and plain values, with exactly one `chars`,
# a literal empty string. Anything else is input: an alias, a subscript or a destructured name
# (where the call went is not read), a computed, escaped or unread key (in a literal the later key
# wins), and a tool picked from `tools` by a subscript whose key is not a literal (a string literal
# naming another tool, or an index into a local array of that name, picks nothing that sends input).
# Against the first reading, this moved two of the 6,750 local scripts that call `write_stdin` to
# input (a poll with a conditional value, a malformed literal) and 38 that never name it, each with
# a computed key on `tools`, which could name it; none of them mentions `stdin`.
_CODEX_SCRIPT_TOOL_RE = re.compile(r"\bwrite_stdin\b")
_CODEX_SCRIPT_PICK_RE = re.compile(
    r"""\btools\s*(?:\?\.\s*)?\[\s*(?:(["'`])[^"'`\\\n$]*\1\s*\]|\d[\d_]*\s*\])?"""
)
_CODEX_SCRIPT_CALL_RE = re.compile(r"\s*\(")
_JS_NAME = r"[A-Za-z_$][\w$]*"
_CODEX_SCRIPT_KEY_RE = re.compile(rf"""\s*(?:({_JS_NAME})|"({_JS_NAME})"|'({_JS_NAME})')\s*(:)?""")
_CODEX_SCRIPT_VALUE_RE = re.compile(
    rf"""\s*(?:(""|''|``)|"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|`[^`\\$]*`"""
    rf"""|-?\d[\d_]*(?:\.[\d_]+)?|{_JS_NAME}(?:\s*\.\s*{_JS_NAME})*)"""
)
_CODEX_SCRIPT_MARK_RE = re.compile(r"\s*([{},)])")


def _codex_script_polls(script: str, pos: int) -> bool:
    """Whether the call whose arguments begin at `pos` is `({...})` with one empty `chars`."""
    mark = _CODEX_SCRIPT_MARK_RE.match(script, pos)
    if mark is None or mark[1] != "{":
        return False
    pos, chars, empty = mark.end(), 0, False
    closed = _CODEX_SCRIPT_MARK_RE.match(script, pos)
    while closed is None or closed[1] != "}":
        key = _CODEX_SCRIPT_KEY_RE.match(script, pos)
        if key is None or not (key[4] or key[1]):
            return False
        value = _CODEX_SCRIPT_VALUE_RE.match(script, key.end()) if key[4] else None
        if key[4] and value is None:
            return False
        if (key[1] or key[2] or key[3]) == "chars":
            chars, empty = chars + 1, value is not None and value[1] is not None
        after = _CODEX_SCRIPT_MARK_RE.match(script, value.end() if value else key.end())
        if after is None or after[1] not in ",}":
            return False
        pos = after.end()
        closed = after if after[1] == "}" else _CODEX_SCRIPT_MARK_RE.match(script, pos)
    end = _CODEX_SCRIPT_MARK_RE.match(script, closed.end())
    return end is not None and end[1] == ")" and chars == 1 and empty


def _codex_script_sends_input(script: str) -> bool:
    """Whether an `exec` script may send `write_stdin` anything but an empty poll."""
    # A literal key that names `write_stdin` is a mention of it, which the loop below reads.
    if any(pick[0].rstrip()[-1] != "]" for pick in _CODEX_SCRIPT_PICK_RE.finditer(script)):
        return True
    for tool in _CODEX_SCRIPT_TOOL_RE.finditer(script):
        call = _CODEX_SCRIPT_CALL_RE.match(script, tool.end())
        if call is None or not _codex_script_polls(script, call.end()):
            return True
    return False


def _codex_output(
    record: dict[str, Any],
    payload: dict[str, Any],
    names: Mapping[str, str],
    scripts: dict[str, float | None],
    found: _CodexRead,
) -> None:
    """A call's output: when an `exec` script that sent input returned, and Codex's own line for a
    command it left running, read once and only from the header before "Output:". Nothing else of
    the output is read or kept."""
    call_id = payload.get("call_id")
    at = record_text._record_timestamp(record)  # noqa: SLF001
    if not isinstance(call_id, str) or at is None:
        return
    if call_id in scripts:
        scripts[call_id] = at
    output = payload.get("output")
    if (
        names.get(call_id) == "spawn_agent"
        and call_id not in found.spawn_failures
        and isinstance(output, str)
        and _CODEX_SPAWN_FAILED_RE.fullmatch(output.strip())
    ):
        found.spawn_failures.add(call_id)
        found.spawns -= 1
    if names.get(call_id) not in _CODEX_YIELDING_CALLS or not isinstance(output, str):
        return
    header, mark, _printed = output.partition(_CODEX_OUTPUT_MARK)
    running = _CODEX_RUNNING_RE.search(header) if mark else None
    if running and at >= found.yields.get(running[1], (at, ""))[0]:
        found.yields[running[1]] = (at, call_id)


def _codex_running(found: _CodexRead) -> None:
    """Each session Codex reported a command still running in, as one call whose effect is not
    read, dated and ended at that session's latest header: Claude Code's background launch, dated
    where the record last says it ran. It ages a pass that began at or before then and none after.
    No item is matched to it: a command whose item was written began at or before the header and
    ended at or after it, so the item already ages every pass the header would.
    [amendment](docs/design-reading-a-session.md#amended-2026-10-30-owner-dec-23-applied-to-codex)
    """
    for session, (at, call_id) in found.yields.items():
        running = f"running:{call_id}:{session}"
        found.calls.append((at, "", running, tool_entries.CODEX_UNREAD_TOOL, {}, ""))
        found.ends[running] = at


def _unique_arguments(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def _codex_assignment(
    found: _CodexRead, payload: dict[str, Any], call_id: str, repeated: bool, at: float | None
) -> None:
    if repeated or call_id in found.launch_threads:
        found.activities[call_id] = None
        return
    name = payload.get("name")
    if payload.get("type") != "function_call" or name not in (
        "spawn_agent",
        "followup_task",
        "send_message",
    ):
        return
    raw = payload.get("arguments")
    try:
        args = (
            records.as_dict(json.loads(raw, object_pairs_hook=_unique_arguments))
            if isinstance(raw, str)
            else {}
        )
    except (ValueError, RecursionError):
        return
    target = args.get("target")
    if name == "send_message":
        if isinstance(target, str):
            found.redirects.setdefault(target, []).append(at or 0)
        return
    if not at or ("items" in args or (name == "followup_task" and not target)):
        return
    found.assignments[call_id] = (at, target, payload.get("turn_id", ""))
    found.activities[call_id] = claude_checks._activity(args.get("message"))  # noqa: SLF001


def codex_calls(rollout: list[dict[str, Any]]) -> _CodexRead:  # noqa: C901 - one branch per row kind
    """A Codex rollout's calls in the tally's `(at, cwd, call id, tool, input, worker)` shape.

    Read from `event_msg` rows of type `item_completed`: a command and a patch as the tally reads
    Claude Code's `Bash` and write calls, and a tool whose effect on files is not read as a call
    that ages every earlier pass (the `js` tool whatever its hint says, since it can write through
    Node, and any connector call not marked `readOnlyHint: true`), as is a `write_stdin` that sent
    input, top-level or inside an `exec` script, and a session Codex reported a command still
    running in (`_codex_running`). Codex writes an item only when the call ends, so the call's time
    is its `started_at_ms` and its `completed_at_ms` is kept as `ends`, the time a change is dated
    by. A script that never returned has no end here; `_codex_tally` gives it one.
    """
    found = _CodexRead()
    names: dict[str, str] = {}
    # `exec` scripts that sent input, by call id, and when each returned (None until it has).
    scripts: dict[str, float | None] = {}
    for record in rollout:
        payload = record.get("payload")
        if not isinstance(payload, dict):
            continue
        found.newest = claude_checks._later(found.newest, record_text._record_timestamp(record))  # noqa: SLF001
        kind = payload.get("type")
        if record.get("type") == "response_item" and kind in (
            "function_call",
            "custom_tool_call",
            "local_shell_call",
        ):
            name = "local_shell_call" if kind == "local_shell_call" else payload.get("name")
            call_id = payload.get("call_id")
            if isinstance(call_id, str) and isinstance(name, str):
                _codex_assignment(
                    found,
                    payload,
                    call_id,
                    call_id in names,
                    record_text._record_timestamp(record),  # noqa: SLF001
                )
                names[call_id] = name
            found.spawns += name == "spawn_agent"
            # A spawn is counted rather than flagged, so one that failed names no child.
            found.delegated = found.delegated or (
                name in _CODEX_SUBAGENT_CALLS and name != "spawn_agent"
            )
            found.shell_calls = found.shell_calls or name in _CODEX_SHELL_CALLS
            if name == _CODEX_STDIN_CALL and kind == "function_call":
                _codex_stdin(record, payload, found)
            elif name == "exec" and kind == "custom_tool_call":
                _codex_script(record, payload, scripts, found)
            continue
        if record.get("type") == "response_item" and kind in (
            "function_call_output",
            "custom_tool_call_output",
        ):
            _codex_output(record, payload, names, scripts, found)
            continue
        item = payload.get("item")
        if (
            record.get("type") != "event_msg"
            or kind != "item_completed"
            or not isinstance(item, dict)
        ):
            continue
        item_type, item_id = item.get("type"), item.get("id")
        if item_type in _CODEX_SUBAGENT_ITEMS:
            thread = item.get("agent_thread_id")
            if item_type == "SubAgentActivity" and item.get("kind") == "started":
                _record_dispatch(
                    found, records.as_dict(rollout[0].get("payload")).get("id"), payload, item
                )
            found.threads.add(thread if isinstance(thread, str) and thread else "")
            continue
        if isinstance(item_id, str) and item_id:
            _codex_item(record, payload, item, item_id, found)
    found.unreturned = [call_id for call_id, returned in scripts.items() if returned is None]
    found.ends.update({call_id: at for call_id, at in scripts.items() if at is not None})
    _codex_running(found)
    found.calls.sort(key=lambda call: call[0])
    return found


def _codex_script(
    record: dict[str, Any],
    payload: dict[str, Any],
    scripts: dict[str, float | None],
    found: _CodexRead,
) -> None:
    """An `exec` script that sends input to a running command, as a call whose effect is not read,
    from the script's start to its return: where in the script the input went is not recorded."""
    script = payload.get("input")
    at = record_text._record_timestamp(record)  # noqa: SLF001
    call_id = payload.get("call_id")
    if not isinstance(script, str) or at is None or not _codex_script_sends_input(script):
        return
    call_id = call_id if isinstance(call_id, str) and call_id else f"script:{len(found.calls)}"
    scripts[call_id] = None
    found.calls.append((at, "", call_id, tool_entries.CODEX_UNREAD_TOOL, {}, ""))


class _CodexScan(NamedTuple):
    rollout: list[dict[str, Any]]
    read: runtime_io.TranscriptRead
    session_dir: str
    unreadable: bool
    found: _CodexRead
    # The thread that spawned this rollout, "" for a root or where its head says nothing.
    parent: str = ""
    session: str = ""


def _codex_parent(head: dict[str, Any], _path: str = "") -> str:
    meta = records.as_dict(head.get("payload")) if head.get("type") == "session_meta" else {}
    return codex_transcripts.codex_parent(meta) or ""


def _codex_parent_of(config: RuntimeConfig, path: str) -> str:
    """`_codex_parent` for a rollout the budget did not reach. A link is not followed, as its body
    is not read."""
    if os.path.islink(path):
        return ""
    return _codex_parent(runtime_io.read_first_json(config, path))


def _codex_scan(
    config: RuntimeConfig,
    rollout_path: str,
    budget: runtime_io.ReadBudget,
    *,
    follow_links: bool = False,
) -> _CodexScan:
    """The rollout's newest records under the check scan's byte budget, and its own head."""
    read = runtime_io.scan_reverse_lines(config, rollout_path, budget, follow_links=follow_links)
    rollout = claude_checks._scan_records(read)  # noqa: SLF001
    head = runtime_io.read_first_json(config, rollout_path)
    meta = head.get("payload") if head.get("type") == "session_meta" else None
    meta = meta if isinstance(meta, dict) else {}
    version = _codex_version(meta.get("cli_version"))
    cwd = meta.get("cwd")
    found = codex_calls(rollout)
    found.directory = cwd if isinstance(cwd, str) and os.path.isabs(cwd) else ""
    # A rollout with no structured exit status is not read at all: zero commands counted on a
    # record whose commands are unreadable is the schema, not the session. Where the head names no
    # version, shell calls with no command item say the same.
    unreadable = (version is not None and version < CODEX_FIRST_STRUCTURED) or (
        version is None and found.shell_calls and not found.command_items
    )
    return _CodexScan(
        rollout,
        read,
        cwd if isinstance(cwd, str) and os.path.isabs(cwd) else "",
        unreadable,
        found,
        _codex_parent(head),
        meta.get("session_id", ""),
    )


def _codex_thread_of(path: str) -> str:
    """A rollout's thread id, from its file name: every local rollout's name ends with the id its
    head carries (1,087 of 1,087), so a child is known without reading it."""
    stem = os.path.basename(path)[: -len(".jsonl")]
    return stem[-36:]


class _CodexChildren(NamedTuple):
    calls: list[tuple[float, str, str, str, dict[str, Any], str]]
    results: dict[str, check_results._Result]
    ends: dict[str, float]
    read: int
    unread: int
    horizon: float | None
    # Children a read names, or spawned, that no rollout was found for.
    missing: int = 0
    # Whether every pass is incomplete whatever its time: a missing child, or an unread one inside
    # the part of the root read.
    withheld: bool = False
    # The newest record any child read holds, and its scripts that never returned, by prefixed id.
    newest: float | None = None
    unreturned: tuple[str, ...] = ()
    helpers: tuple[dict[str, Any], ...] = ()
    ambiguous_parent: bool = False


def _codex_child_calls(
    child: _CodexRead, prefix: str, worker: str, taken: set[str], found: _CodexChildren
) -> list[str]:
    """One child's calls, results and ends under its prefix, and its unreturned scripts' ids.

    An id already taken, by the root or an earlier child, keeps the first; the later one's calls,
    result and end are read under an id of their own (`_codex_own_id`), so neither a forged root id
    nor a second rollout can put its result in place of another's, and no failure becomes silence.
    """
    started = {call[2]: call[0] for call in reversed(child.calls)}
    ids = started.keys() | child.results.keys() | child.ends.keys()
    own: dict[str, str] = {}
    for key in sorted(ids):
        named = prefix + key
        if named in taken:
            named = _codex_own_id(named, started.get(key, child.ends.get(key, 0.0)), taken)
        taken.add(named)
        own[key] = named
    found.calls.extend(
        (at, cwd, own[call_id], tool, tool_input, worker)
        for at, cwd, call_id, tool, tool_input, _worker in child.calls
    )
    found.results.update({own[key]: result for key, result in child.results.items()})
    found.ends.update({own[key]: at for key, at in child.ends.items()})
    return [own[key] for key in child.unreturned]


def _agrees(fields: dict[str, Any], **expected: str) -> bool:
    return all(fields.get(key, value) == value for key, value in expected.items())


def _record_dispatch(
    found: _CodexRead, root: Any, payload: dict[str, Any], item: dict[str, Any]
) -> None:
    thread = item.get("agent_thread_id")
    call = item.get("id")
    turn = payload.get("turn_id")
    started = _codex_ms(payload.get("started_at_ms"))
    if not isinstance(thread, str) or not thread:
        found.invalid_launches.add("")
        return
    if (
        not isinstance(call, str)
        or not call
        or not isinstance(turn, str)
        or not turn
        or not started
        or payload.get("thread_id") != root
        or not _agrees(payload, session_id=root, call_id=call, root_turn_id=turn)
        or not _agrees(item, call_id=call, turn_id=turn, session_id=root)
        or not _agrees(
            records.as_dict(payload.get("turn_attribution")), turn_id=turn, root_turn_id=turn
        )
    ):
        found.invalid_launches.add(thread)
        return
    if call in found.launch_threads:
        found.invalid_launches.update((thread, found.launch_threads[call]))
    if call in found.assignments:
        at, target, source_turn = found.assignments[call]
        if at > started or target not in (None, thread) or source_turn not in ("", turn):
            found.activities[call] = None
    found.launch_threads[call] = thread
    found.launches.setdefault(thread, []).append((call, started, turn))


def _turn_matches(
    payload: dict[str, Any], root: str, thread: str, turn: str, dispatch: tuple[str, float, str]
) -> bool:
    call, _, parent_turn = dispatch
    attribution = payload.get("turn_attribution", {})
    return isinstance(attribution, dict) and all(
        _agrees(
            fields,
            session_id=root,
            root_thread_id=root,
            parent_thread_id=root,
            thread_id=thread,
            turn_id=turn,
            parent_turn_id=parent_turn,
            root_turn_id=parent_turn,
            call_id=call,
            parent_call_id=call,
        )
        for fields in (payload, attribution)
    )


def _codex_helpers(
    root: str,
    parent: str,
    thread: str,
    launches: list[tuple[str, float, str]],
    rows: list[dict[str, Any]],
    activities: Mapping[str, tuple[str, str] | None] | None = None,
    redirects: Sequence[float] = (),
) -> Iterator[dict[str, Any]]:
    # Validate the entire sequence before yielding. Skipping one bad interval
    # would let its neighbour inherit a completion in the same thread.
    if not launches or not rows or parent != root or thread == root:
        return
    meta = records.as_dict(rows[0].get("payload"))
    spawn = records.as_dict(
        records.as_dict(records.as_dict(meta.get("source")).get("subagent")).get("thread_spawn")
    )
    call, _, turn = launches[0]
    if (
        rows[0].get("type") != "session_meta"
        or meta.get("id") != thread
        or not _agrees(meta, session_id=root, thread_id=thread)
        or not all(
            _agrees(
                fields,
                parent_thread_id=root,
                root_thread_id=root,
                parent_call_id=call,
                call_id=call,
                parent_turn_id=turn,
                root_turn_id=turn,
            )
            for fields in (meta, spawn)
        )
    ):
        return
    yield from _paired_turns(root, thread, launches, rows[1:], activities, redirects)


def _paired_turns(  # noqa: C901, PLR0912 - refuse the sequence at its first ambiguous endpoint
    root: str,
    thread: str,
    launches: list[tuple[str, float, str]],
    rows: list[dict[str, Any]],
    activities: Mapping[str, tuple[str, str] | None] | None = None,
    redirects: Sequence[float] = (),
) -> Iterator[dict[str, Any]]:
    turns: dict[str, tuple[str, float, str]] = {}
    ends: dict[str, float] = {}
    failed: set[str] = set()
    current = ""
    previous = 0.0
    for row in rows:
        if row.get("type") == "session_meta":
            return
        payload = records.as_dict(row.get("payload"))
        kind = payload.get("type")
        if row.get("type") != "event_msg" or kind not in (
            "task_started",
            "task_complete",
            "turn_aborted",
        ):
            continue
        turn = payload.get("turn_id")
        at = record_text._record_timestamp(row)  # noqa: SLF001
        if not isinstance(turn, str) or not turn or not at or at < previous:
            return
        if kind == "task_started":
            if turn in turns or len(turns) >= len(launches) or (current and current not in ends):
                return
            dispatch = launches[len(turns)]
            if not previous < dispatch[1] <= at:
                return
            turns[turn] = dispatch
            current = turn
        if turn != current or not _turn_matches(payload, root, thread, turn, turns[turn]):
            return
        if kind != "task_started":
            ends.setdefault(turn, at)
            if (
                kind == "turn_aborted"
                or payload.get("error")
                or payload.get("status", "completed") != "completed"
            ):
                failed.add(turn)
        previous = at
    if len(turns) != len(launches):
        return
    for turn, (call, started, _) in turns.items():
        if turn in ends and turn not in failed:
            yield claude_checks._finished_helper(  # noqa: SLF001
                "Codex helper launch and return",
                (root, thread, call, turn),
                started,
                ends[turn],
                None
                if any(not at or started <= at <= ends[turn] for at in redirects)
                else (activities or {}).get(call),
            )


def _reaches_root(
    config: RuntimeConfig,
    root: str,
    parent: str,
    paths: dict[str, str],
    verified: dict[str, bool],
) -> bool:
    """Validate each intermediate head once, including ancestors outside the body budget."""
    seen = set()
    while parent not in verified:
        path = paths.get(parent)
        if not path or parent in seen or os.path.islink(path):
            break
        seen.add(parent)
        head = runtime_io.read_first_json(config, path)
        meta = records.as_dict(head.get("payload"))
        if meta.get("id") != parent or meta.get("session_id", root) != root:
            break
        parent = _codex_parent(head)
    reaches = verified.get(parent, False)
    verified.update(dict.fromkeys(seen, reaches))
    return reaches


def _codex_children(
    config: RuntimeConfig,
    root: _CodexRead,
    root_thread: str,
    child_paths: Sequence[str],
    budget: runtime_io.ReadBudget,
    horizon: float | None,
) -> _CodexChildren:
    """Each child rollout the root's session holds, read through the same adapter as the root.

    The bytes come from the root's own budget, newest child first, so reading the children never
    reads more than the root alone could; this is the Claude Code subagent read
    (`_live_check_scan`) on Codex's files. A child not read in it, one that failed, one whose
    version records no exit status, and a second rollout of a thread already read are unread, and
    a pass before its last write is incomplete, every pass where a read names it or its last write
    falls inside the part of the root read; a clipped one moves that line to the oldest record
    read. Every call id is prefixed with the child's thread, an id already taken gets one of its own
    (`_codex_child_calls`), and each call carries its child as its worker, which labels it subagent
    work.
    [amendment](docs/design-reading-a-session.md#amended-2026-10-30-owner-dec-23-applied-to-codex)
    """
    read_from = horizon
    paths = sorted(child_paths, key=lambda path: (-(record_text._mtime(path) or 0), path))  # noqa: SLF001
    found = _CodexChildren([], {}, {}, 0, 0, horizon)
    helpers: list[dict[str, Any]] = []
    counts = Counter(_codex_thread_of(path) for path in paths)
    unique = {_codex_thread_of(p): p for p in paths if counts[_codex_thread_of(p)] == 1}
    verified = {root_thread: True} if root_thread else {}
    named = {root_thread: {thread for thread in root.threads if thread}}
    anonymous = "" in root.threads or root.delegated
    spawns = {root_thread: root.spawns}
    parents: dict[str, str] = {}
    taken = {call[2] for call in root.calls} | root.results.keys() | root.ends.keys()
    threads_read: set[str] = set()
    newest: float | None = None
    unreturned: list[str] = []
    unread: list[tuple[str, float | None]] = []
    for index, path in enumerate(paths):
        mtime = record_text._mtime(path)  # noqa: SLF001
        thread = _codex_thread_of(path)
        scan = (
            _codex_scan(config, path, budget, follow_links=False)
            if budget.remaining and thread not in threads_read
            else None
        )
        if scan is not None and (
            scan.session not in ("", root_thread)
            or not _reaches_root(config, root_thread, scan.parent, unique, verified)
        ):
            parents[path] = ""
            found = found._replace(ambiguous_parent=True)
            scan = None
        if scan is None or scan.unreadable or scan.read.failed or not scan.rollout:
            found = found._replace(
                unread=found.unread + 1,
                horizon=claude_checks._later(found.horizon, mtime),  # noqa: SLF001
            )
            unread.append((path, mtime))
            continue
        if not scan.read.complete:
            found = found._replace(
                horizon=claude_checks._later(  # noqa: SLF001
                    found.horizon,
                    record_text._oldest_at(scan.rollout) or mtime,  # noqa: SLF001
                )
            )
        parents[path] = scan.parent
        if (
            counts[thread] == 1
            and scan.read.complete
            and not root.invalid_launches.intersection(("", thread))
        ):
            helpers.extend(
                _codex_helpers(
                    root_thread,
                    scan.parent,
                    thread,
                    root.launches.get(thread, []),
                    scan.rollout,
                    root.activities
                    if root.directory and scan.session_dir == root.directory
                    else None,
                    root.redirects.get(thread, ()),
                )
            )
        child = scan.found
        threads_read.add(thread)
        named[thread] = named.get(thread, set()) | {name for name in child.threads if name}
        anonymous = anonymous or "" in child.threads or child.delegated
        spawns[thread] = spawns.get(thread, 0) + child.spawns
        newest = claude_checks._later(newest, child.newest)  # noqa: SLF001
        worker = f"{check_results.SUBAGENT_WORKER}:{index}"
        unreturned += _codex_child_calls(child, f"{thread}/", worker, taken, found)
        found = found._replace(read=found.read + 1)
    missing = _codex_missing(config, paths, parents, named, spawns)
    if not missing and anonymous and not paths:
        missing = 1
    # An unread child the read names, or whose last write falls inside the part of the root read,
    # withholds every pass, as an unread Claude Code subagent the parent names does: its last write
    # bounds what it wrote, not a command it left running, and it may hold a failure no row lists.
    # An older one, unnamed, only moves the horizon.
    names = set().union(*named.values())
    within = any(
        _codex_thread_of(path) in names or read_from is None or mtime is None or mtime >= read_from
        for path, mtime in unread
    )
    return found._replace(
        unread=found.unread + missing,
        missing=missing,
        withheld=found.ambiguous_parent or bool(missing) or within,
        newest=newest,
        unreturned=tuple(unreturned),
        helpers=tuple(helpers),
    )


def _codex_missing(
    config: RuntimeConfig,
    paths: Sequence[str],
    parents: dict[str, str],
    named: dict[str, set[str]],
    spawns: dict[str, int],
) -> int:
    """Children a read names that the store does not hold, and each read rollout's spawns beyond
    the children whose heads name it as their parent. Counted per parent, so a child's child, found
    while its own parent went unread, never stands in for a sibling of that parent with no rollout.
    """
    found = {_codex_thread_of(path) for path in paths}
    absent = {thread: names - found for thread, names in named.items()}
    born: dict[str, int] = {}
    if any(spawns.values()):
        for path in paths:
            parent = parents[path] if path in parents else _codex_parent_of(config, path)
            born[parent] = born.get(parent, 0) + 1
    missing = len(set().union(*absent.values()))
    for thread, count in spawns.items():
        missing += max(0, count - born.get(thread, 0) - len(absent.get(thread, ())))
    return missing


def _codex_tally(
    config: RuntimeConfig,
    rollout_path: str,
    *,
    max_bytes: int | None = None,
    goal_texts: Iterable[str] = (),
    remotes: git_status.StampCache | None = None,
    child_paths: Sequence[str] | None = None,
) -> tool_tally._ToolReportTally | None:
    """The tally of a Codex rollout's own calls and its subagents', or None where its commands
    cannot be read.

    `child_paths` are the session's child rollouts (`transcript_lookup.codex_child_rollouts`), every
    descendant the store holds for it, wherever in the session it was spawned. None is a caller
    that did not look, and then every pass in a session whose read names a subagent is incomplete,
    as an unread Claude Code subagent's is: a child's write after a pass could otherwise leave the
    pass current.
    """
    shared = _PRESS_TALLIES.get()
    goal_texts = tuple(goal_texts)
    children_key = None if child_paths is None else tuple(child_paths)
    key = (
        "codex",
        rollout_path,
        config.turn_scan_max_bytes,
        max_bytes,
        children_key,
        goal_texts,
        id(remotes),
    )
    if shared is not None and key in shared:
        return shared[key]
    budget = claude_checks._scan_budget(config, max_bytes)  # noqa: SLF001
    scan = _codex_scan(config, rollout_path, budget)
    if scan.unreadable:
        return None
    horizon = (
        None
        if scan.read.complete
        else record_text._oldest_at(scan.rollout) or record_text._mtime(rollout_path)  # noqa: SLF001
    )
    children = _codex_children(
        config, scan.found, _codex_thread_of(rollout_path), child_paths or (), budget, horizon
    )
    calls = sorted([*scan.found.calls, *children.calls], key=lambda call: call[0])
    tally = tool_tally._ToolReportTally(  # noqa: SLF001
        {**scan.found.results, **children.results},
        scan.session_dir,
        declared_scripts._declared_scripts(  # noqa: SLF001
            config, rollout_path, scan.session_dir, scan.rollout, [], calls=calls
        ),
        shell_calls._CiBinding(config, rollout_path, goal_texts, remotes, claude_records=False),  # noqa: SLF001
        tool_entries._CODEX_EDGES,  # noqa: SLF001
    )
    root = _codex_thread_of(rollout_path)
    head = scan.rollout[0] if scan.rollout else {}
    meta = records.as_dict(head.get("payload"))
    if (
        scan.read.complete
        and not scan.read.failed
        and head.get("type") == "session_meta"
        and meta.get("id") == root
        and meta.get("session_id", root) == root
        and meta.get("thread_id", root) == root
        and not any(row.get("type") == "session_meta" for row in scan.rollout[1:])
    ):
        tally.helpers.extend(children.helpers)
    tally.reads_from = children.horizon
    tally.change_ends = {**scan.found.ends, **children.ends}
    # A script that sent input and never returned may still be writing at the newest record read
    # anywhere in the session: a child's can outlast the root's last record, and the root's a
    # child's.
    newest = claude_checks._later(scan.found.newest, children.newest) or 0.0  # noqa: SLF001
    for call_id in (*scan.found.unreturned, *children.unreturned):
        tally.change_ends[call_id] = newest
    tally.scan["last_user_at"] = claude_checks._last_person_at(scan.rollout, "codex")  # noqa: SLF001
    tally.named_unread = children.withheld
    tally.parent_failed = scan.read.failed
    for call in calls:
        tally.add(*call)
    tally.scan.update(
        background_unpaired=0,
        subagent_transcripts=children.read,
        subagent_transcripts_unread=children.unread,
        unread_calls=tally.scan.get("unread_calls", 0),
    )
    if children.ambiguous_parent:
        tally.scan["ambiguous_parent"] = True
    if children.horizon is not None:
        tally.scan["reads_from"] = children.horizon
    if shared is not None:
        shared[key] = tally
    return tally


class _CodexReport(NamedTuple):
    """A Codex check read as a cache holds it: no tally, so no records, only what a page takes."""

    listing: tool_entries._Listing
    scan: dict[str, Any]
    write_ats: tuple[float, ...]


def _codex_stamp(rollout_path: str, child_paths: Sequence[str] | None) -> tuple[Any, ...]:
    stamps: list[tuple[str, int, int]] = []
    for path in [rollout_path, *(child_paths or ())]:
        try:
            result = os.stat(path)
            stamps.append((path, result.st_size, result.st_mtime_ns))
        except OSError:
            stamps.append((path, -1, -1))
    return (child_paths is None, *stamps)


def _codex_cached[CachedT](
    cache: runtime_state.ExpiringCache | None,
    key: tuple[Any, ...],
    rollout_path: str,
    child_paths: Sequence[str] | None,
    read: Callable[[], CachedT],
) -> CachedT:
    """`read`'s result, held while the root's and every child's size and mtime stand and for
    `CODEX_CHECK_CACHE_SEC`. The key is the rollout and each bound the read depends on; the stamp
    carries the children, so one gained, lost or appended to is a different read.

    Without a cache, a caller that holds no state, it reads every time.
    """
    if cache is None:
        return read()
    key = (rollout_path, *key)
    stamp = _codex_stamp(rollout_path, child_paths)
    now = time.monotonic()
    hit, held = cache.get(key, stamp, now)
    if hit:
        return cast("CachedT", held)
    value = read()
    cache.put(key, stamp, value, now)
    return value


def codex_tool_reports(  # noqa: PLR0913 - each is one keyword its caller names
    config: RuntimeConfig,
    rollout_path: str,
    sid: str,
    *,
    max_bytes: int | None = None,
    window_start: float | _WindowNotRequested | None = _WINDOW_NOT_REQUESTED,
    index_provider: Callable[[], Any] | None = None,
    goal_texts: Iterable[str] = (),
    remotes: git_status.StampCache | None = None,
    listed_cap: int = tool_entries.TOOL_REPORT_MAX_ENTRIES,
    child_paths: Sequence[str] | None = None,
    cache: runtime_state.ExpiringCache | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """`claude_tool_reports` for a Codex session's rollout and its children's, codex-cli 0.149 and
    later.

    Reads each finished command's script, exit code, folder and output end, and each applied
    patch's paths and kinds, never its content, a subagent's included and labelled. A rollout with
    no structured exit status publishes no entry and only `commands_unreadable`, never a count.
    Published into the observed record only:
    [amendment](docs/design-reading-a-session.md#amended-2026-10-30-owner-dec-23-applied-to-codex)
    """

    def read() -> _CodexReport | None:
        tally = _codex_tally(
            config,
            rollout_path,
            max_bytes=max_bytes,
            goal_texts=goal_texts,
            remotes=remotes,
            child_paths=child_paths,
        )
        if tally is None:
            return None
        listing = tally.listing(listed_cap)
        return _CodexReport(
            listing, tally.report_scan(), tuple(w["at"] for w in tally.writes.values())
        )

    report = _codex_cached(
        cache,
        (
            "reports",
            config.turn_scan_max_bytes,
            config.git_probe_enabled,
            max_bytes,
            tuple(goal_texts),
            remotes is None,
            listed_cap,
        ),
        rollout_path,
        child_paths,
        read,
    )
    if report is None:
        return [], {"commands_unreadable": True}
    entries = tool_entries._assemble_entries(  # noqa: SLF001
        "codex", sid, index_provider() if index_provider is not None else None, report.listing
    )
    scan = dict(report.scan)
    if not isinstance(window_start, _WindowNotRequested):
        scan["window_start"] = window_start
        scan["window_written_paths"] = sum(
            at > 0 and (window_start is None or at >= window_start) for at in report.write_ats
        )
    return entries, scan


def codex_check_press(
    config: RuntimeConfig,
    rollout_path: str,
    *,
    max_bytes: int | None = None,
    goal_texts: Iterable[str] = (),
    remotes: git_status.StampCache | None = None,
    child_paths: Sequence[str] | None = None,
    cache: runtime_state.ExpiringCache | None = None,
) -> tool_entries.PressChecks:
    """`claude_check_press` for a Codex rollout: the same scan and bounds as `codex_tool_reports`.

    Nothing is synthesized into a tail: Codex's own exit code is a field, never words Compass
    writes into what the command printed.
    """

    def read() -> tool_entries.PressChecks:
        tally = _codex_tally(
            config,
            rollout_path,
            max_bytes=max_bytes,
            goal_texts=goal_texts,
            remotes=remotes,
            child_paths=child_paths,
        )
        return (
            tool_entries.PressChecks({}, frozenset()) if tally is None else tool_tally._press(tally)  # noqa: SLF001
        )

    return _codex_cached(
        cache,
        (
            "press",
            config.turn_scan_max_bytes,
            config.git_probe_enabled,
            max_bytes,
            tuple(goal_texts),
            remotes is None,
        ),
        rollout_path,
        child_paths,
        read,
    )
