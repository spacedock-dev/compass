"""A Claude Code session's tool report: its own calls, its helpers' calls and background work."""

from __future__ import annotations

import contextlib
import contextvars
import dataclasses
import heapq
import json
import os
import re
from collections import Counter
from typing import TYPE_CHECKING, Any, NamedTuple

from . import (
    check_results,
    claude_data,
    declared_scripts,
    harness_prompts,
    message_records,
    project_scripts,
    record_text,
    records,
    semantic_facts,
    shell_calls,
    tool_entries,
    tool_tally,
)
from . import io as runtime_io

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Sequence

    from . import git_status
    from .config import RuntimeConfig


# A subagent's own transcript sits under its parent's session directory, flat
# for a Task or Agent call and one level deeper for a workflow's run, as the
# collector lists them (`collectors.claude.SUBAGENT_GLOBS`). Only a plain
# `agent-<hex>` file is a subagent: compaction (`agent-acompact-*`), an aside
# question and a prompt suggestion fork the parent's context and replay its
# calls under the parent's own ids, measured 2026-09-28 in 15 of 16 aside
# questions and 21 of 39 compactions that held a call. `_subagent_transcripts`
# cites the ruling.
_SUBAGENT_GLOBS = (
    ("subagents", "agent-*.jsonl"),
    ("subagents", "workflows", "*", "agent-*.jsonl"),
)
_SUBAGENT_FILE_RE = re.compile(r"agent-[0-9a-f]+\.jsonl")


def _admitted_subagent_path(transcript_path: str, path: str) -> bool:
    session_dir = transcript_path[: -len(".jsonl")]
    try:
        relative = os.path.relpath(path, session_dir)
    except ValueError:
        return False
    parts = relative.split(os.sep)
    shape = (len(parts) == 2 and parts[0] == "subagents") or (
        len(parts) == 4 and parts[:2] == ["subagents", "workflows"]
    )
    return bool(
        transcript_path.endswith(".jsonl")
        and shape
        and _SUBAGENT_FILE_RE.fullmatch(os.path.basename(path))
        and not os.path.islink(path)
        and os.path.realpath(path) == os.path.join(os.path.realpath(session_dir), relative)
    )


def _subagent_transcripts(transcript_path: str) -> list[str]:
    """Every owned, plain-hex child; copied-context forks and links are refused.

    [DEC-23](docs/design-reading-a-session.md#amended-2026-09-28-a-subagents-checks-and-writes-are-the-parents)
    """
    if not transcript_path.endswith(".jsonl"):
        return []
    session_dir = transcript_path[: -len(".jsonl")]
    if not os.path.isdir(session_dir):
        return []
    return [
        path
        for pattern in _SUBAGENT_GLOBS
        for path in runtime_io.glob_under(session_dir, *pattern)
        if _admitted_subagent_path(transcript_path, path)
    ]


def _admitted_subagent_paths(transcript_path: str, supplied: Sequence[str] | None) -> list[str]:
    return (
        _subagent_transcripts(transcript_path)
        if supplied is None
        else [path for path in supplied if _admitted_subagent_path(transcript_path, path)]
    )


def _later(a: float | None, b: float | None) -> float | None:
    return b if a is None else a if b is None else max(a, b)


def _scan_budget(config: RuntimeConfig, max_bytes: int | None = None) -> runtime_io.ReadBudget:
    limit = config.turn_scan_max_bytes
    return runtime_io.ReadBudget(limit if max_bytes is None else min(limit, max(0, max_bytes)))


def _scan_records(read: runtime_io.TranscriptRead) -> list[dict[str, Any]]:
    return [record for raw in read.lines if (record := record_text._json_dict(raw)) is not None]  # noqa: SLF001


_TEAMMATE_SPAWNED = "teammate_spawned"


def _result_agent_id(result: dict[str, Any]) -> str | None:
    """The helper an Agent result names: a plain-hex subagent, or a teammate by its own id.

    A teammate's record is never opened. An in-process one writes `agent-a<name>-<hex>.jsonl`,
    which the plain-hex rule refuses, and a pane one a top-level transcript of its own, so its
    id is never among those read and it counts as a helper whose record was not read (#1503).
    Both shapes are measured in `docs/captures/claude/teammate-launch-2.1.347-macos.jsonl`.
    """
    agent_id = result.get("agentId")
    if not isinstance(agent_id, str) or not agent_id.strip():
        return None
    if result.get("status") == _TEAMMATE_SPAWNED:
        return agent_id
    return agent_id if re.fullmatch(r"[0-9a-f]+", agent_id) else None


def _agent_result_ids(parent: list[dict[str, Any]]) -> tuple[set[str], set[str]]:
    """Pair known Agent results; keep valid orphan results private for clipped reads."""
    calls = {
        call_id
        for _at, _cwd, call_id, name, _tool_input, _worker in check_results._claude_tool_uses(  # noqa: SLF001
            parent
        )
        if name in {"Agent", "Task"}
    }
    named: set[str] = set()
    orphan: set[str] = set()
    for record in parent:
        if record.get("type") != "user" or record.get("isSidechain") is True:
            continue
        result = record.get("toolUseResult")
        if not isinstance(result, dict):
            continue
        agent_id = _result_agent_id(result)
        if agent_id is None:
            continue
        content = records.message_dict(record).get("content")
        result_ids = (
            {
                block["tool_use_id"]
                for block in content
                if isinstance(block, dict)
                and block.get("type") == "tool_result"
                and isinstance(block.get("tool_use_id"), str)
                and block["tool_use_id"]
            }
            if isinstance(content, list)
            else set()
        )
        if result_ids & calls:
            named.add(agent_id)
        elif result_ids:
            orphan.add(agent_id)
    return named, orphan


def _named_agent_ids(parent: list[dict[str, Any]]) -> set[str]:
    """Only a paired parent Agent/legacy Task result may name missing work."""
    return _agent_result_ids(parent)[0]


def _child_id(path: str) -> str:
    return os.path.basename(path)[len("agent-") : -len(".jsonl")]


def _session_directory(
    config: RuntimeConfig, transcript_path: str, parent: list[dict[str, Any]]
) -> str:
    """The directory the session began in: the transcript head's, since a clipped
    read starts after any `cd`; the first record read stands in when the head
    carries none."""
    return claude_data.head_cwd(config, transcript_path) or next(
        (record["cwd"] for record in parent if isinstance(record.get("cwd"), str)), ""
    )


class _CheckScan(NamedTuple):
    parent: list[dict[str, Any]]
    children: list[list[dict[str, Any]]]
    unread: int
    horizon: float | None
    named_unread: bool
    parent_failed: bool
    orphan_unread: bool
    budget: runtime_io.ReadBudget
    source_reads: tuple[tuple[str, runtime_io.TranscriptRead | None], ...]
    session_dir: str = ""
    declared: project_scripts.Declarations | None = None
    ci_binding: shell_calls._CiBinding | None = None
    child_ids: tuple[str, ...] = ()


def _live_check_scan(
    config: RuntimeConfig,
    transcript_path: str,
    *,
    max_bytes: int | None = None,
    child_paths: Sequence[str] | None = None,
    goal_texts: Iterable[str] = (),
    remotes: git_status.StampCache | None = None,
    launches_only: bool = False,
) -> _CheckScan:
    """Parent-first actual bytes; metadata sorts children without spending B.

    `launches_only` leaves out the project's declared scripts, which take git reads and which only
    a check is judged by.
    """
    budget = _scan_budget(config, max_bytes)
    parent_read = runtime_io.scan_reverse_lines(config, transcript_path, budget)
    parent = _scan_records(parent_read)
    horizon = (
        None
        if parent_read.complete
        else record_text._oldest_at(parent) or record_text._mtime(transcript_path)  # noqa: SLF001
    )
    read_from = horizon
    session_dir = transcript_path[: -len(".jsonl")]
    paths = _admitted_subagent_paths(transcript_path, child_paths)
    paths.sort(
        key=lambda path: (-(record_text._mtime(path) or 0), os.path.relpath(path, session_dir))  # noqa: SLF001
    )
    children: list[list[dict[str, Any]]] = []
    child_ids: list[str] = []
    source_reads: list[tuple[str, runtime_io.TranscriptRead | None]] = [
        (transcript_path, parent_read)
    ]
    unread_ids: set[str] = set()
    read_ids: set[str] = set()
    complete_ids: set[str] = set()
    unread = 0
    running_unread = False
    for path in paths:
        mtime = record_text._mtime(path)  # noqa: SLF001
        read = (
            runtime_io.scan_reverse_lines(config, path, budget, follow_links=False)
            if budget.remaining
            else None
        )
        source_reads.append((path, read))
        got = _scan_records(read) if read is not None else []
        if got:
            children.append(got)
            child_ids.append(_child_id(path))
            read_ids.add(_child_id(path))
            if read is not None and read.complete:
                complete_ids.add(_child_id(path))
            if read is not None and not read.complete:
                horizon = _later(horizon, record_text._oldest_at(got) or mtime)  # noqa: SLF001
        else:
            unread += 1
            unread_ids.add(_child_id(path))
            horizon = _later(horizon, mtime)
            # Its last write bounds what it wrote, not a call it left running, and it may hold a
            # failure no row lists: one whose last write falls inside the part of the parent read
            # withholds every pass, as a named one does. An older one only moves the horizon.
            running_unread = running_unread or (
                read_from is None or mtime is None or mtime >= read_from
            )
    named, orphan = _agent_result_ids(parent)
    missing = named - read_ids
    unread += len(missing - unread_ids)
    # A clipped parent may keep a result but lose its earlier Agent call. It
    # cannot prove a named missing child, yet neither can its pass prove that
    # unread delegated work did not change files.
    orphan_unread = not parent_read.complete and bool(orphan - complete_ids)
    began_in = _session_directory(config, transcript_path, parent)
    return _CheckScan(
        parent,
        children,
        unread,
        horizon,
        bool(missing) or running_unread,
        parent_read.failed,
        orphan_unread,
        budget,
        tuple(source_reads),
        began_in,
        None
        if launches_only
        else declared_scripts._declared_scripts(  # noqa: SLF001
            config, transcript_path, began_in, parent, children
        ),
        shell_calls._CiBinding(config, transcript_path, goal_texts, remotes),  # noqa: SLF001
        tuple(child_ids),
    )


# Whole imperatives only. A shared file name says nothing about the activity,
# and a second clause could qualify or negate it. Preserve path case.
_HELPER_ACTIVITY = re.compile(
    r"(?i:(?:please )?(review|edit)) (?:\./)?((?:[\w-]+/)*[\w-]+(?:\.[\w-]+)+)\.?", re.ASCII
)


def _activity(text: Any) -> tuple[str, str] | None:
    if not isinstance(text, str) or len(text) > 800:
        return None
    match = _HELPER_ACTIVITY.fullmatch(text.strip())
    return (match[1].lower(), match[2]) if match else None


class _HelperRun(dict[str, Any]):
    # Never a mapping key. Only the generic row enters the listing or its cache.
    activity: tuple[str, str] | None = None


def _finished_helper(
    source: str,
    identity: tuple[str, ...],
    at: float,
    returned: float,
    activity: tuple[str, str] | None = None,
) -> _HelperRun:
    # Anchor the new number at arrival. Inserting it back at launch would renumber work
    # already cited while the helper was running.
    key = record_text._semantic_id("helper", source, json.dumps(identity))  # noqa: SLF001
    run = _HelperRun(
        {
            "kind": "helper_finished",
            "subject": "helper",
            "at": at,
            "result_at": returned,
            "record_id": key,
            "title": "The helper ran. Its report and the outcome are unverified.",
            "source": source,
            "worker_kind": check_results.SUBAGENT_WORKER,
            "rank": 4,
            "_key": key,
            "_first_at": returned,
        }
    )
    run.activity = activity
    return run


def helper_matches(
    tally: tool_tally._ToolReportTally, sid: str, lines: Sequence[str], facts: Iterable[Any]
) -> dict[str, str]:
    """Rejoin a verified launch to a listed fact, counting ambiguity before the display cap."""
    targets = [_activity(line) for line in lines]
    runs = [run for run in tally.helpers if isinstance(run, _HelperRun) and run.activity]
    counts = Counter(run.activity for run in runs)
    shown = Counter(
        (f["fact_id"], f.get("at"), f.get("result_at"))
        for f in facts
        if isinstance(f, dict)
        and f.get("subject") == "helper"
        and f.get("type") == "tool_report"
        and f.get("source_session") == {"harness": tally.edges.harness, "sid": sid}
        and isinstance(f.get("fact_id"), str)
        and isinstance(f.get("at"), (float, int))
        and isinstance(f.get("result_at"), (float, int))
    )
    matches = {}
    for run in runs:
        if counts[run.activity] != 1 or targets.count(run.activity) != 1:
            continue
        event = {**run, "harness": tally.edges.harness, "sid": sid}
        key = semantic_facts._semantic_fact_from_event(event, "helper_finished", "tool_report", "")[  # noqa: SLF001
            "fact_id"
        ]
        if shown[key, run["at"], run["result_at"]] == 1:
            matches[key] = f"line_{targets.index(run.activity) + 1}"
    return matches


def _helper_notice(record: dict[str, Any]) -> tuple[str, str, str] | None:
    # Attention can use a pasted notification to stop a clock. Evidence needs the
    # harness envelope, and only its header, before any helper-authored output.
    attachment = records.as_dict(record.get("attachment"))
    origin = records.as_dict(attachment.get("origin"))
    text = attachment.get("prompt")
    if (
        record.get("type") != "attachment"
        or attachment.get("commandMode") != "task-notification"
        or origin.get("kind") != "task-notification"
        or origin.get("producer") != "session-task"
        or not isinstance(text, str)
        or text.count("<task-notification>") != 1
        or text.count("</task-notification>") != 1
        or not text.strip().endswith("</task-notification>")
    ):
        return None
    header = re.split(r"<(?:result|summary)>", text.strip(), maxsplit=1)[0]
    header = header.removesuffix("</task-notification>")
    # Only complete, flat header fields are admissible. An attributed or nested
    # report opener must never leave its contents looking like header fields.
    if not re.fullmatch(r"<task-notification>(?:\s*<([a-z-]+)>[^<>]*</\1>)*\s*", header) or any(
        header.count(f"<{name}>") != 1 for name in ("task-id", "tool-use-id", "status")
    ):
        return None
    return (
        _notification_field(header, "tool-use-id"),
        _notification_field(header, "task-id"),
        _notification_field(header, "status"),
    )


def _helper_blocks(record: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    content = records.message_dict(record).get("content")
    if not isinstance(content, list):
        return
    for block in content:
        if not isinstance(block, dict):
            continue
        if record.get("type") == "assistant" and block.get("type") == "tool_use":
            key = block.get("id")
        elif record.get("type") == "user" and block.get("type") == "tool_result":
            key = block.get("tool_use_id")
        else:
            continue
        if isinstance(key, str) and key:
            yield key, block


@dataclasses.dataclass
class _HelperStream:
    # Keep these joins separate from Attention. A failure stops its clock, but
    # cannot establish that a helper finished the assigned work.
    directory: str = ""
    redirects: dict[str, list[float]] = dataclasses.field(default_factory=dict)
    names: dict[str, str] = dataclasses.field(default_factory=dict)
    activities: dict[str, tuple[str, str] | None] = dataclasses.field(default_factory=dict)
    calls: dict[str, float] = dataclasses.field(default_factory=dict)
    polls: dict[str, tuple[str, float]] = dataclasses.field(default_factory=dict)
    results: dict[str, tuple[float, str, str]] = dataclasses.field(default_factory=dict)
    notices: dict[tuple[str, str], tuple[float, str]] = dataclasses.field(default_factory=dict)
    outputs: dict[str, tuple[float, str]] = dataclasses.field(default_factory=dict)
    ambiguous: set[str] = dataclasses.field(default_factory=set)
    acknowledged: dict[str, str] = dataclasses.field(default_factory=dict)
    # An older dispatch can return last on the same tick. Preserve the
    # transcript order of terminal records independently of launch order.
    arrivals: dict[str, None] = dataclasses.field(default_factory=dict)

    def add(self, record: dict[str, Any], at: float) -> None:
        if notice := _helper_notice(record):
            call, task, status = notice
            if call in self.results and self.results[call][1] == task:
                self.arrivals[call] = None
            first = self.notices.setdefault((call, task), (at, status))
            if first[1] != status:
                self.ambiguous.add(call)
        blocks = list(_helper_blocks(record))
        for call, block in blocks:
            if block["type"] == "tool_use":
                self.launch(call, block, at, record.get("cwd"))
            elif len(blocks) != 1 or block.get("is_error", False) is not False:
                self.ambiguous.add(call)
            else:
                self.result(call, records.as_dict(record.get("toolUseResult")), at)

    def launch(self, call: str, block: dict[str, Any], at: float, cwd: Any) -> None:
        if call in self.calls or call in self.polls:
            self.ambiguous.add(call)
        args = block.get("input")
        if not isinstance(args, dict):
            self.ambiguous.add(call)
        elif block.get("name") in ("Agent", "Task"):
            self.calls[call] = at
            if isinstance(args.get("name"), str):
                self.names[call] = args["name"]
            self.activities[call] = (
                _activity(args.get("prompt"))
                if self.directory
                and cwd == self.directory
                and not args.get("isolation")
                and args.get("cwd", cwd) == cwd
                else None
            )
        elif block.get("name") == "SendMessage":
            target = args.get("to") or args.get("recipient")
            if isinstance(target, str):
                self.redirects.setdefault(target, []).append(at)
        elif block.get("name") == "TaskOutput" and isinstance(args.get("task_id"), str):
            task = args["task_id"]
            if task not in self.acknowledged:
                self.ambiguous.add(call)
            self.polls[call] = (task, at)
        else:
            self.ambiguous.add(call)

    def result(self, call: str, meta: dict[str, Any], at: float) -> None:
        if call in self.polls:
            task, started = self.polls[call]
            output = records.as_dict(meta.get("task"))
            state = output.get("status")
            if (
                output.get("task_id") == task
                and started <= at
                and state in ("completed", "failed", "killed")
            ):
                if output.get("task_type", "local_agent") != "local_agent":
                    state = "conflict"
                if task in self.acknowledged:
                    self.arrivals[self.acknowledged[task]] = None
                first = self.outputs.setdefault(call, (at, state))
                if first[1] != state:
                    self.ambiguous.add(call)
            return
        agent = _result_agent_id(meta)
        status = meta.get("status")
        if (
            not agent
            or status not in ("completed", "async_launched")
            or call not in self.calls
            or (call in self.results and self.results[call][1:] != (agent, status))
        ):
            self.ambiguous.add(call)
            return
        self.results.setdefault(call, (at, agent, status))
        self.acknowledged[agent] = call
        if status == "completed":
            self.arrivals[call] = None

    def finished(self, session: str, stream: str) -> Iterator[dict[str, Any]]:
        # A TaskOutput result names the task alone. It cannot disambiguate two
        # calls with the same agent id, even when the calls have different names.
        counts = Counter(agent for _, agent, _ in self.results.values())
        polled: dict[str, tuple[float, str]] = {}
        for poll, answer in self.outputs.items():
            task, started = self.polls[poll]
            owner = self.acknowledged.get(task)
            if owner is None or started < self.results[owner][0]:
                continue
            first = polled.setdefault(task, answer)
            if poll in self.ambiguous or first[1] != answer[1]:
                polled[task] = (answer[0], "conflict")
        for call in self.arrivals:
            ack, agent, status = self.results[call]
            if call in self.ambiguous or ack < self.calls[call]:
                continue
            ends = [
                self.notices.get((call, agent)),
                polled.get(agent) if counts[agent] == 1 else None,
            ]
            if status == "completed":
                ends.append((ack, status))
            valid = [end for end in ends if end and end[0] >= ack]
            if not valid or any(state != "completed" for _, state in valid):
                continue
            returned = min(valid)[0]
            yield _finished_helper(
                "Claude helper launch and return",
                (session, stream, call),
                self.calls[call],
                returned,
                None
                if any(
                    self.calls[call] <= at <= returned
                    for name in (agent, self.names.get(call, ""), "*")
                    for at in self.redirects.get(name, ())
                )
                else self.activities.get(call),
            )


def _helper_stream(
    rows: list[dict[str, Any]], session: str, directory: str, child: str = ""
) -> _HelperStream:
    pairs = _HelperStream(directory=directory)
    for record in rows:
        if (
            record.get("sessionId") != session
            or record.get("session_id", session) != session
            or record.get("isSidechain") is not bool(child)
            or record.get("agentId", "") != child
        ):
            continue
        at = record_text._record_timestamp(record)  # noqa: SLF001
        if at and at > 0:
            pairs.add(record, at)
    return pairs


def _claude_helpers(scan: _CheckScan) -> Iterator[dict[str, Any]]:
    if scan.parent_failed:
        return
    session = os.path.basename(scan.source_reads[0][0]).removesuffix(".jsonl")
    yield from _helper_stream(scan.parent, session, scan.session_dir).finished(session, "parent")
    # Workflow and flat layouts can hold copies. Compare the joins before
    # publishing any of them, including failures that produced no return.
    streams: dict[str, _HelperStream] = {}
    conflicts: set[str] = set()
    for child, rows in zip(scan.child_ids, scan.children, strict=True):
        pairs = _helper_stream(rows, session, scan.session_dir, child)
        if streams.setdefault(child, pairs) != pairs:
            conflicts.add(child)
    for child, pairs in streams.items():
        if child not in conflicts:
            yield from pairs.finished(session, child)


def _tally_of(  # noqa: PLR0913 - the scan's own facts ride beside what it reads
    parent: list[dict[str, Any]],
    subagents: list[list[dict[str, Any]]],
    unread: int,
    reads_from: float | None = None,
    *,
    session_dir: str,
    named_unread: bool = False,
    parent_failed: bool = False,
    orphan_unread: bool = False,
    declared: project_scripts.Declarations | None = None,
    ci_binding: shell_calls._CiBinding | None = None,
    compass_calls: frozenset[str] = frozenset(),
    helpers: Iterable[dict[str, Any]] = (),
    launches_only: bool = False,
) -> tool_tally._ToolReportTally:
    """One tally over a parent's calls and its subagents', in call time order.

    Each transcript keeps its own order and the streams are merged by call
    time, the parent's first at a tie, so a session with no subagent reads
    exactly as it did. Call time, not result time, orders them, because every
    change comparison is by call time (the 2026-09-27 amendment's item 4); the
    result time still picks a check's latest run, across both.

    `reads_from` is the latest of where a cut read begins and the newest time
    an unread child can hold. A pass before it is incomplete rather than
    dropped, since dropping calls would drop an older failure too. A named
    unavailable child makes every held pass incomplete without inventing a
    timestamp. A measured failure remains a failure.

    `launches_only` lists the background launches and nothing else (`_LaunchTally`).
    """
    kind = tool_tally._LaunchTally if launches_only else tool_tally._ToolReportTally  # noqa: SLF001
    tally = kind(_merged_check_results(parent, subagents), session_dir, declared, ci_binding)
    tally.compass_calls = compass_calls
    tally.reads_from = reads_from
    if not launches_only:
        tally.scan["last_user_at"] = _last_person_at(parent)
    tally.named_unread = named_unread
    tally.parent_failed = parent_failed
    tally.orphan_unread = orphan_unread
    tally.helpers.extend(helpers)
    tally.completed_launch_calls = _stream_completed_background_calls(parent, subagents)
    for call in _merged_check_calls(parent, subagents):
        tally.add(*call)
    tally.last_turn_floor = _delegated_last_turn_floor(parent)
    _pair_background_launches(tally, parent, subagents)
    tally.scan["background_unpaired"] = sum(
        row["count"] for row in tally.launches.values() if row["completed_at"] is None
    )
    tally.scan.update(subagent_transcripts=len(subagents), subagent_transcripts_unread=unread)
    if reads_from is not None:
        tally.scan["reads_from"] = reads_from
    return tally


def _merged_check_results(
    parent: list[dict[str, Any]], subagents: list[list[dict[str, Any]]]
) -> dict[str, check_results._Result]:
    """Keep check collisions parent-first; launch result aliases stay stream-owned."""
    results = check_results._CheckResults()  # noqa: SLF001
    results.index_stream(parent, "")
    results.update(check_results._tool_result_blocks(parent))  # noqa: SLF001
    results.update(
        {
            tool_entries._launch_record_id(key, "parent"): found  # noqa: SLF001
            for key, found in list(results.items())
        }
    )
    for index, records_ in enumerate(subagents):
        results.index_stream(records_, f"{check_results.SUBAGENT_WORKER}:{index}")
        for call_id, found in check_results._tool_result_blocks(records_, sidechain=True).items():  # noqa: SLF001
            results.setdefault(call_id, found)
            results[
                tool_entries._launch_record_id(call_id, f"{check_results.SUBAGENT_WORKER}:{index}")  # noqa: SLF001
            ] = found
    return results


def _child_check_calls(
    child: list[dict[str, Any]], stream: str
) -> Iterator[tuple[float, str, str, str, dict[str, Any], str]]:
    for call in check_results._claude_tool_uses(child, sidechain=True):  # noqa: SLF001
        yield (*call[:-1], stream)


def _merged_check_calls(
    parent: list[dict[str, Any]], subagents: list[list[dict[str, Any]]]
) -> Iterator[tuple[float, str, str, str, dict[str, Any], str]]:
    """Parent first at equal call times, matching the published work record."""
    streams = [
        check_results._claude_tool_uses(parent),  # noqa: SLF001
        *(
            _child_check_calls(child, f"{check_results.SUBAGENT_WORKER}:{index}")
            for index, child in enumerate(subagents)
        ),
    ]
    return heapq.merge(*streams, key=lambda row: row[0])


# The tallies one press has built, keyed by what built them. A press lists its checks through
# `collect` and reads their output tails through `press_checks`, and each built the whole tally: on
# an 18-hour session whose 282 subagents a press reads, that was 34 seconds each (2026-10-28).
_PRESS_TALLIES: contextvars.ContextVar[
    dict[tuple[object, ...], tool_tally._ToolReportTally] | None
] = contextvars.ContextVar("press_tallies", default=None)


@contextlib.contextmanager
def shared_tallies() -> Iterator[None]:
    """Within the block, one tally per session and bounds, built once and read by every caller."""
    token = _PRESS_TALLIES.set({})
    try:
        yield
    finally:
        _PRESS_TALLIES.reset(token)


def _claude_tally(
    config: RuntimeConfig,
    transcript_path: str,
    *,
    max_bytes: int | None = None,
    child_paths: Sequence[str] | None = None,
    goal_texts: Iterable[str] = (),
    remotes: git_status.StampCache | None = None,
) -> tool_tally._ToolReportTally:
    shared = _PRESS_TALLIES.get()
    goal_texts = tuple(goal_texts)
    key = (
        transcript_path,
        config.turn_scan_max_bytes,
        max_bytes,
        None if child_paths is None else tuple(child_paths),
        goal_texts,
        id(remotes),
    )
    if shared is not None and key in shared:
        return shared[key]
    tally = _built_tally(
        config,
        transcript_path,
        max_bytes=max_bytes,
        child_paths=child_paths,
        goal_texts=goal_texts,
        remotes=remotes,
    )
    if shared is not None:
        shared[key] = tally
    return tally


def _built_tally(
    config: RuntimeConfig,
    transcript_path: str,
    *,
    max_bytes: int | None = None,
    child_paths: Sequence[str] | None = None,
    goal_texts: Iterable[str] = (),
    remotes: git_status.StampCache | None = None,
) -> tool_tally._ToolReportTally:
    scan = _live_check_scan(
        config,
        transcript_path,
        max_bytes=max_bytes,
        child_paths=child_paths,
        goal_texts=goal_texts,
        remotes=remotes,
    )
    return _tally_from_scan(scan)


def _compass_launcher_calls(scan: _CheckScan) -> frozenset[str]:
    # The turn detector imports the reading producer, which imports this module.
    from . import compass_turns  # noqa: PLC0415

    return compass_turns.launcher_calls(
        scan.source_reads[0][0],
        check_results._claude_tool_uses(scan.parent),  # noqa: SLF001
    )


def _tally_from_scan(
    scan: _CheckScan, *, launches_only: bool = False
) -> tool_tally._ToolReportTally:
    return _tally_of(
        scan.parent,
        scan.children,
        scan.unread,
        scan.horizon,
        named_unread=scan.named_unread,
        parent_failed=scan.parent_failed,
        orphan_unread=scan.orphan_unread,
        session_dir=scan.session_dir,
        declared=scan.declared,
        ci_binding=scan.ci_binding,
        compass_calls=frozenset() if launches_only else _compass_launcher_calls(scan),
        helpers=() if launches_only else _claude_helpers(scan),
        launches_only=launches_only,
    )


class _WindowNotRequested:
    __slots__ = ()


_WINDOW_NOT_REQUESTED = _WindowNotRequested()


def _last_person_at(parent: list[dict[str, Any]], harness: str = "claude") -> float | None:
    """Parent-only human boundary, excluding tool results and injected messages."""
    times = []
    for record in parent:
        if message_records.message_record_role(record) != "user":
            continue
        message = message_records.parse_message_record(record)
        if message is not None and message.get("role") == "user":
            text = str(message.get("text") or "")
            if text and not harness_prompts.injected_prompt(text, harness):
                at = record_text._record_timestamp(record)  # noqa: SLF001
                if at is not None:
                    times.append(at)
    return max(times, default=None)


def _delegated_last_turn_floor(parent: list[dict[str, Any]]) -> float:
    stops = []
    conversation: str | None = None
    directions = []
    for record in parent:
        if claude_data.is_turn_stop_record(record, conversation):
            stops.append(record_text._record_timestamp(record) or 0)  # noqa: SLF001
        if record.get("type") in ("user", "assistant"):
            conversation = record["type"]
        if claude_data.is_human_prompt_record(record):
            directions.append(record_text._record_timestamp(record) or 0)  # noqa: SLF001
    stops.sort()
    return max([*directions, stops[-2] if len(stops) > 1 else 0])


def _notification_field(text: str, field: str) -> str:
    found = re.search(rf"<{field}>([^<>]*)</{field}>", text)
    return found.group(1).strip() if found else ""


def _result_metadata(
    parent: list[dict[str, Any]], *, sidechain: bool = False
) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for record in parent:
        if record.get("type") != "user" or (record.get("isSidechain") is True) is not sidechain:
            continue
        metadata = record.get("toolUseResult")
        content = records.message_dict(record).get("content")
        if not isinstance(metadata, dict) or not isinstance(content, list):
            continue
        for block in content:
            call_id = block.get("tool_use_id") if isinstance(block, dict) else None
            if isinstance(call_id, str):
                found[call_id] = metadata
    return found


def _launch_task_calls(
    metadata: dict[str, dict[str, Any]],
) -> dict[str, str]:
    found: dict[str, str] = {}
    for call_id, result in metadata.items():
        task_id = result.get("backgroundTaskId") or result.get("agentId")
        if isinstance(task_id, str):
            found[task_id] = call_id
    return found


# What a `TaskStop` result says when it stopped the task.
_STOPPED_TASK = "Successfully stopped task"


def _stopped_task(text: str, task_id: str) -> bool:
    """Whether a `TaskStop` result says it stopped this task.

    Claude Code writes a JSON object holding `message` and `task_id`. Plain text
    counts only if it opens with the phrase and names the task, so a result that
    merely quotes it keeps the launch listed.
    """
    try:
        found = json.loads(text)
    except (ValueError, RecursionError):
        named = rf"(?<![\w-]){re.escape(task_id)}(?![\w-])"
        return text.startswith(_STOPPED_TASK) and re.search(named, text) is not None
    if not isinstance(found, dict) or found.get("task_id") != task_id:
        return False
    message = found.get("message")
    return isinstance(message, str) and message.startswith(_STOPPED_TASK)


def _task_output_completions(
    parent: list[dict[str, Any]],
    task_calls: dict[str, str],
    metadata: dict[str, dict[str, Any]],
    *,
    sidechain: bool = False,
) -> dict[str, float]:
    found: dict[str, float] = {}
    results = check_results._tool_result_blocks(parent, sidechain=sidechain)  # noqa: SLF001
    for at, _cwd, call_id, name, tool_input, _worker in check_results._claude_tool_uses(  # noqa: SLF001
        parent, sidechain=sidechain
    ):
        if name not in ("TaskOutput", "TaskStop"):
            continue
        result = results.get(call_id)
        task_id = tool_input.get("task_id")
        paired = task_calls.get(task_id) if isinstance(task_id, str) else None
        if not paired or result is None or result.block.get("is_error") is True:
            continue
        if name == "TaskStop":
            stopped = check_results._tool_result_text(result.block)  # noqa: SLF001
            ended = _stopped_task(stopped, str(task_id))
        else:
            task = metadata.get(call_id, {}).get("task")
            ended = isinstance(task, dict) and task.get("status") in {
                "completed",
                "failed",
                "killed",
            }
        if ended:
            found[paired] = result.at or at
    return found


def _queued_notice(record: dict[str, Any]) -> str | None:
    """A queue record's text, where it is one task notification with nothing after it.

    A notice the session closed on is recorded here and nowhere else. A person's queued message
    has the same shape, so only one whole notice counts; the caller requires it to open the text.
    """
    text = record.get("content")
    if not isinstance(text, str):
        return None
    opening, closing = "<task-notification>", "</task-notification>"
    one = text.count(opening) == text.count(closing) == 1
    return text if one and text.rstrip().endswith(closing) else None


def _notification_completions(
    parent: list[dict[str, Any]],
    task_calls: dict[str, str],
    *,
    sidechain: bool = False,
) -> dict[str, float]:
    found: dict[str, float] = {}
    call_tasks = {call_id: task_id for task_id, call_id in task_calls.items()}
    for record in parent:
        if (record.get("isSidechain") is True) is not sidechain:
            continue
        at = record_text._record_timestamp(record)  # noqa: SLF001
        attachment = record.get("attachment")
        queued = record.get("type") == "queue-operation"
        if (
            record.get("type") == "attachment"
            and isinstance(attachment, dict)
            and attachment.get("commandMode") == "task-notification"
        ):
            text = attachment.get("prompt")
        elif queued:
            text = _queued_notice(record)
        elif record.get("type") == "user":
            text = check_results._tool_result_text(records.message_dict(record))  # noqa: SLF001
        else:
            continue
        if (
            at is None
            or not isinstance(text, str)
            or not text.lstrip().startswith("<task-notification>")
        ):
            continue
        for match in re.finditer(r"<task-notification>(.*?)</task-notification>", text, re.DOTALL):
            block = match.group(1)
            tool_id = _notification_field(block, "tool-use-id")
            task_id = _notification_field(block, "task-id")
            expected_task = call_tasks.get(tool_id)
            if task_id and expected_task is not None and task_id != expected_task:
                continue
            call_id = tool_id or task_calls.get(task_id, "")
            # A queued record must also name the task its launch recorded.
            unnamed = queued and call_tasks.get(call_id) != task_id
            status = _notification_field(block, "status")
            terminal = status in {"completed", "failed", "killed"} or (
                not status and "<result>" in block and "</result>" in block
            )
            if call_id and terminal and not unnamed:
                found[call_id] = at
    return found


def _completed_background_calls(
    parent: list[dict[str, Any]], *, sidechain: bool = False
) -> dict[str, float]:
    metadata = _result_metadata(parent, sidechain=sidechain)
    task_calls = _launch_task_calls(metadata)
    return {
        **_task_output_completions(parent, task_calls, metadata, sidechain=sidechain),
        **_notification_completions(parent, task_calls, sidechain=sidechain),
    }


def _stream_completed_background_calls(
    parent: list[dict[str, Any]],
    subagents: list[list[dict[str, Any]]],
) -> dict[str, float]:
    found = _completed_background_calls(parent)
    for index, child in enumerate(subagents):
        found.update(
            {
                tool_entries._launch_record_id(  # noqa: SLF001
                    call_id, f"{check_results.SUBAGENT_WORKER}:{index}"
                ): at
                for call_id, at in _completed_background_calls(child, sidechain=True).items()
            }
        )
    return found


def _pair_child_activity(
    tally: tool_tally._ToolReportTally,
    subagents: list[list[dict[str, Any]]],
    task_calls: dict[str, str],
) -> None:
    for child in subagents:
        task_ids = {row.get("agentId") for row in child if isinstance(row.get("agentId"), str)}
        activity = max((record_text._record_timestamp(row) or 0 for row in child), default=0)  # noqa: SLF001
        for task_id in task_ids:
            call_id = task_calls.get(str(task_id))
            if call_id in tally.launches and activity >= tally.launches[call_id]["at"]:
                tally.launches[call_id]["last_activity_at"] = activity
                tally.launches[call_id]["activity_seen"] = True


def _pair_background_launches(
    tally: tool_tally._ToolReportTally,
    parent: list[dict[str, Any]],
    subagents: list[list[dict[str, Any]]],
) -> None:
    metadata = _result_metadata(parent)
    task_calls = _launch_task_calls(metadata)
    _pair_child_activity(tally, subagents, task_calls)
    for launch in tally.launches.values():
        if launch["completed_at"] is not None:
            launch["last_activity_at"] = max(launch["last_activity_at"], launch["completed_at"])


def claude_tool_reports(  # noqa: PLR0913 - each is one keyword its caller names
    config: RuntimeConfig,
    transcript_path: str,
    sid: str,
    *,
    max_bytes: int | None = None,
    window_start: float | _WindowNotRequested | None = _WINDOW_NOT_REQUESTED,
    index_provider: Callable[[], Any] | None = None,
    goal_texts: Iterable[str] = (),
    remotes: git_status.StampCache | None = None,
    listed_cap: int = tool_entries.TOOL_REPORT_MAX_ENTRIES,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The listed checks and written paths, and the full-scan counts behind them,
    a subagent's included and labelled.

    Claude Code only, and published into the observed record only:
    [DEC-23](docs/design-reading-a-session.md#dec-23-a-claude-code-sessions-record-of-its-checks-may-show-the-work)
    """
    tally = _claude_tally(
        config, transcript_path, max_bytes=max_bytes, goal_texts=goal_texts, remotes=remotes
    )
    # Asked for after the tally has read. A message written meanwhile is later than every entry the
    # tally read, so it cannot belong to the position of one of them.
    entries = tally.entries(
        sid, index_provider() if index_provider is not None else None, cap=listed_cap
    )
    if not isinstance(window_start, _WindowNotRequested):
        tally.scan["window_start"] = window_start
        tally.scan["window_written_paths"] = sum(
            write["at"] > 0 and (window_start is None or write["at"] >= window_start)
            for write in tally.writes.values()
        )
    return entries, tally.report_scan()


def claude_open_call_at(config: RuntimeConfig, transcript_path: str) -> float | None:
    """When the newest tool call the transcript's tail has no result for was made, or None.

    Nothing records a call in flight until its result arrives, so a running turn's next step is
    invisible to the checks and writes the observed record lists. This reads it from the transcript
    itself, for the running-turn guard
    (`docs/design-reading-a-session.md#amended-2026-10-21-a-running-turn-is-unfinished`).
    A question put to the reader is not work going on, and a message the reader sent after a call
    closes it: an interrupted call is never answered, and nothing is running then. Read at press
    time and never stored.
    """
    open_calls: dict[str, float] = {}
    for line in runtime_io.read_tail(config, transcript_path):
        if not line.startswith("{"):
            continue
        record = record_text._json_dict(line.encode("utf-8", "replace"))  # noqa: SLF001
        if record is None or record.get("isSidechain") is True:
            continue
        kind = record.get("type")
        blocks = records.as_list(records.message_dict(record).get("content"))
        if kind == "assistant":
            at = record_text._record_timestamp(record)  # noqa: SLF001
            for block in blocks:
                if (
                    at is not None
                    and isinstance(block, dict)
                    and block.get("type") == "tool_use"
                    and block.get("name") not in claude_data.INPUT_TOOLS
                ):
                    open_calls[str(block.get("id"))] = at
        elif kind == "user":
            answered = [
                block.get("tool_use_id")
                for block in blocks
                if isinstance(block, dict) and block.get("type") == "tool_result"
            ]
            for call_id in answered:
                open_calls.pop(str(call_id), None)
            if len(answered) < len(blocks) or isinstance(
                records.message_dict(record).get("content"), str
            ):
                open_calls.clear()
    return max(open_calls.values(), default=None)
