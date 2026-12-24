"""Checks and messages read as they stood at a cutoff, and the private Codex copies used."""

from __future__ import annotations

import contextlib
import json
import math
import os
import re
import stat
import tempfile
import time
from typing import TYPE_CHECKING, Any

from . import (
    claude_checks,
    codex_checks,
    codex_transcripts,
    declared_scripts,
    entry_numbers,
    message_events,
    message_records,
    record_text,
    records,
    semantic_facts,
    shell_calls,
    tool_entries,
    tool_tally,
    transcript_words,
)
from . import io as runtime_io
from .claude_checks import _CheckScan
from .semantic_facts import _SEMANTIC_FACT_TYPES

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence

    from .config import RuntimeConfig
    from .state import RuntimeState


class FrozenCheckCutoffUnreachableError(RuntimeError):
    """The parent's first future stamp or EOF is outside the check budget."""


def _frozen_check_scan(config: RuntimeConfig, transcript_path: str, until: float) -> _CheckScan:
    """One bounded forward pass finds each moment's cutoff and its evidence."""
    budget = claude_checks._scan_budget(config)  # noqa: SLF001

    def future(raw: bytes) -> bool:
        record = record_text._json_dict(raw)  # noqa: SLF001
        return (
            record is not None
            and (at := record_text._record_timestamp(record)) is not None  # noqa: SLF001
            and at > until
        )

    parent_read = runtime_io.scan_stood_lines(transcript_path, budget, future)
    if not parent_read.cutoff_reached:
        raise FrozenCheckCutoffUnreachableError(
            "parent check cutoff unreachable within byte budget"
        )
    parent = claude_checks._scan_records(parent_read)  # noqa: SLF001
    session_dir = transcript_path[: -len(".jsonl")]
    paths = sorted(
        claude_checks._subagent_transcripts(transcript_path),  # noqa: SLF001
        key=lambda path: os.path.relpath(path, session_dir),
    )
    children: list[list[dict[str, Any]]] = []
    child_ids: list[str] = []
    source_reads: list[tuple[str, runtime_io.TranscriptRead | None]] = [
        (transcript_path, parent_read)
    ]
    read_ids: set[str] = set()
    unread_ids: set[str] = set()
    unread = 0
    horizon: float | None = None
    for path in paths:
        read = (
            runtime_io.scan_stood_lines(path, budget, future, follow_links=False)
            if budget.remaining
            else None
        )
        source_reads.append((path, read))
        if read is not None and read.cutoff_reached:
            got = claude_checks._scan_records(read)  # noqa: SLF001
            if got:
                children.append(got)
                child_ids.append(claude_checks._child_id(path))  # noqa: SLF001
                read_ids.add(claude_checks._child_id(path))  # noqa: SLF001
                continue
            if read.byte_end and not read.lines:
                # Its first stamped record is later than the frozen moment.
                continue
        unread += 1
        unread_ids.add(claude_checks._child_id(path))  # noqa: SLF001
        mtime = record_text._mtime(path)  # noqa: SLF001
        horizon = claude_checks._later(horizon, until if mtime is None else min(mtime, until))  # noqa: SLF001
    missing = claude_checks._named_agent_ids(parent) - read_ids  # noqa: SLF001
    unread += len(missing - unread_ids)
    began_in = claude_checks._session_directory(config, transcript_path, parent)  # noqa: SLF001
    return _CheckScan(
        parent,
        children,
        unread,
        horizon,
        # The parent is read from its start, so every unread child's work lies inside it.
        bool(missing or unread_ids),
        parent_read.failed,
        False,
        budget,
        tuple(source_reads),
        began_in,
        declared_scripts._declared_scripts(config, transcript_path, began_in, parent, children),  # noqa: SLF001
        shell_calls._CiBinding(config, transcript_path),  # noqa: SLF001
        tuple(child_ids),
    )


def codex_source_prefix(config: RuntimeConfig, path: str, until: float) -> bytes:
    """A stable, bounded native prefix, ending before the first future record.

    Untimed records belong to the prefix in file order. They are never assigned a
    fabricated timestamp; the lifecycle parser decides whether they retire a stop.
    """
    before = transcript_words.transcript_stamp(path)
    if before is None:
        raise FrozenCheckCutoffUnreachableError("codex source unavailable")
    chunks: list[bytes] = []
    used = 0
    with os.fdopen(runtime_io.open_harness(path), "rb") as handle:
        while raw := handle.readline(config.turn_scan_max_bytes - used + 1):
            used += len(raw)
            if used > config.turn_scan_max_bytes:
                raise FrozenCheckCutoffUnreachableError("codex cutoff exceeds byte budget")
            record = record_text._json_dict(raw)  # noqa: SLF001
            if record is None or not raw.endswith(b"\n"):
                raise FrozenCheckCutoffUnreachableError("codex source incomplete")
            at = record_text._record_timestamp(record)  # noqa: SLF001
            if at is not None and at > until:
                break
            chunks.append(raw)
    if transcript_words.transcript_stamp(path) != before:
        raise FrozenCheckCutoffUnreachableError("codex source moved")
    return b"".join(chunks)


_CUT_PREFIX = "compass-codex-cut-"


@contextlib.contextmanager
def _cut_directory(name: str, parent: int | None = None, *, lease: bool = False) -> Iterator[int]:
    fd = os.open(name, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY, dir_fd=parent)
    try:
        if lease:
            runtime_io._try_lock(fd)  # noqa: SLF001 - nonblocking flock without creating a lock file
        yield fd
    finally:
        os.close(fd)


def _old_private(info: os.stat_result, before: float) -> bool:
    return info.st_uid == os.geteuid() and not info.st_mode & 0o077 and info.st_mtime < before


def _cut_entries(parent: int, limit: int) -> list[str]:
    names: list[str] = []
    with os.scandir(parent) as entries:
        for entry in entries:
            if len(names) >= limit:
                raise ValueError
            names.append(entry.name)
    return names


def _cut_leaf(child: int, before: float) -> tuple[str, os.stat_result] | None:
    entries = _cut_entries(child, 1)
    if not entries:
        return None
    leaf = entries[0]
    info = os.stat(leaf, dir_fd=child, follow_symlinks=False)
    if (
        not re.fullmatch(r"rollout-[\w.-]+\.jsonl", leaf)
        or not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or not _old_private(info, before)
    ):
        raise ValueError
    return leaf, info


def _remove_old_cut(root: int, name: str, before: float) -> None:
    # Pre-lease versions left no marker. Require the entire private native
    # layout, including the numbering, before removing even the first leaf.
    with _cut_directory(name, root, lease=True) as folder, contextlib.ExitStack() as stack:
        if not _old_private(os.fstat(folder), before):
            return
        names = _cut_entries(folder, 256)
        if set(names) != {str(i) for i in range(len(names))}:
            return
        children = {}
        leaves = {}
        for index in names:
            child = stack.enter_context(_cut_directory(index, folder))
            if not _old_private(os.fstat(child), before):
                return
            children[index] = child
            if leaf_info := _cut_leaf(child, before):
                leaves[child] = leaf_info
        _unlink_cut(root, name, folder, children, leaves)


def _unlink_cut(
    root: int,
    name: str,
    folder: int,
    children: dict[str, int],
    leaves: dict[int, tuple[str, os.stat_result]],
) -> None:
    if not os.path.samestat(os.fstat(folder), os.stat(name, dir_fd=root, follow_symlinks=False)):
        return
    for index, child in children.items():
        if not os.path.samestat(
            os.fstat(child), os.stat(index, dir_fd=folder, follow_symlinks=False)
        ):
            return
        if child in leaves:
            leaf, info = leaves[child]
            if not os.path.samestat(info, os.stat(leaf, dir_fd=child, follow_symlinks=False)):
                return
            os.unlink(leaf, dir_fd=child)
        os.rmdir(index, dir_fd=folder)
    if os.path.samestat(os.fstat(folder), os.stat(name, dir_fd=root, follow_symlinks=False)):
        os.rmdir(name, dir_fd=root)


def sweep_codex_cuts(config: RuntimeConfig) -> None:
    """Skip platforms without verifiable ownership and directory leases."""
    if os.name != "posix":
        return
    before = time.time() - config.reading_scratch_stale_sec
    with (
        contextlib.suppress(OSError),
        _cut_directory(os.path.realpath(tempfile.gettempdir())) as root,
        os.scandir(root) as entries,
    ):
        candidates = 0
        for index, entry in enumerate(entries):
            if index >= 16384 or candidates >= 128:
                break
            if re.fullmatch(_CUT_PREFIX + r"[a-z0-9_]{8}", entry.name):
                candidates += 1
                with contextlib.suppress(OSError, ValueError):
                    _remove_old_cut(root, entry.name, before)


@contextlib.contextmanager
def frozen_codex_sources(
    config: RuntimeConfig, transcript_path: str, *, until: float, child_paths: Sequence[str] = ()
) -> Iterator[tuple[str, tuple[str, ...]]]:
    """Private transient native cuts; every derivation sees only these bytes."""
    with (
        tempfile.TemporaryDirectory(prefix=_CUT_PREFIX) as folder,
        _cut_directory(folder, lease=True) if os.name == "posix" else contextlib.nullcontext(),
    ):
        paths: list[str] = []
        remaining = config.turn_scan_max_bytes
        for index, source in enumerate((transcript_path, *child_paths)):
            prefix = codex_source_prefix(config, source, until)
            remaining -= len(prefix)
            if remaining < 0:
                raise FrozenCheckCutoffUnreachableError("codex bundle exceeds byte budget")
            # Preserve the native filename: the check parser derives worker IDs from it.
            directory = os.path.join(folder, str(index))
            os.mkdir(directory, 0o700)
            path = os.path.join(directory, os.path.basename(source))
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(prefix)
            paths.append(path)
        yield paths[0], tuple(paths[1:])


def frozen_codex_checks(
    config: RuntimeConfig,
    transcript_path: str,
    sid: str,
    *,
    until: float,
    child_paths: Sequence[str] = (),
    listed_cap: int = tool_entries.TOOL_REPORT_MAX_ENTRIES,
) -> tuple[list[dict[str, Any]], tool_entries.PressChecks]:
    """Derive latest checks and changed-after only after freezing every rollout.

    Uses the production Codex tally, including missing children and unread calls.
    No current-file fact is filtered into a historical pass.
    """
    with frozen_codex_sources(config, transcript_path, until=until, child_paths=child_paths) as (
        path,
        children,
    ):
        tally = codex_checks._codex_tally(config, path, child_paths=children)  # noqa: SLF001
        if tally is None:
            raise FrozenCheckCutoffUnreachableError("codex commands unreadable")
        if (
            tally.named_unread
            or tally.parent_failed
            or tally.scan.get("subagent_transcripts_unread")
            or tally.scan.get("unread_calls")
        ):
            raise FrozenCheckCutoffUnreachableError("codex checks incomplete")
        facts = [
            semantic_facts._semantic_fact_from_event(  # noqa: SLF001
                row, str(row["kind"]), _SEMANTIC_FACT_TYPES[row["kind"]], ""
            )
            for row in tally.entries(sid, cap=listed_cap)
        ]
        return facts, tool_tally._press(tally)  # noqa: SLF001


def codex_person_record(record: dict[str, Any]) -> bool:
    """Native provenance, when present, must name the person for every content item.

    Older rollouts have no provenance. Offline admission accepts only a single
    plain text item, then applies the reader parser's existing refusals.
    """
    payload = records.as_dict(record.get("payload"))
    metadata = payload.get("internal_chat_message_metadata_passthrough")
    if metadata is None:
        content = payload.get("content")
        if not isinstance(content, list) or len(content) != 1:
            return False
        body = records.as_dict(content[0]).get("text")
        if not isinstance(body, str):
            return False
        body = body.lstrip("\ufeff \t\r\n")
        if re.match(r"^</?[A-Za-z][A-Za-z0-9_:-]*[\s>/]", body):
            return False
        if body.startswith("Another language model started to solve this problem"):
            return False
        return message_records.parse_reader_record(record, cap=len(json.dumps(record))) is not None
    items = records.as_dict(metadata).get("content_item_metadata")
    content = payload.get("content")
    return (
        isinstance(items, list)
        and isinstance(content, list)
        and len(items) == len(content)
        and bool(items)
        and all(
            records.as_dict(records.as_dict(item).get("provenance")).get("type") == "user"
            for item in items
        )
    )


def _codex_message_facts(
    config: RuntimeConfig,
    lines: Iterable[str],
    sid: str,
) -> list[dict[str, Any]]:
    facts: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in lines:
        record = record_text._json_dict(raw.encode())  # noqa: SLF001
        if record is None or record.get("type") != "response_item":
            continue
        payload = records.as_dict(record.get("payload"))
        if payload.get("type") != "message" or payload.get("role") != "user":
            continue
        event = (
            message_events._instruction_event(config, record, "codex", sid)  # noqa: SLF001
            if codex_person_record(record)
            else None
        )
        if event is None:
            continue
        fact = semantic_facts._semantic_fact_from_event(  # noqa: SLF001
            event, "steer", _SEMANTIC_FACT_TYPES["steer"], ""
        )
        key = str(fact["fact_id"])
        if key not in seen:
            facts.append(fact)
            seen.add(key)
    return facts


def frozen_codex_user_messages(
    config: RuntimeConfig,
    transcript_path: str,
    sid: str,
    *,
    until: float,
    size: int | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """All and bounded-tail attributable person messages in a historical Codex cut."""
    with frozen_codex_sources(config, transcript_path, until=until) as (path, _children):
        if size is not None and os.path.getsize(path) != size:
            raise FrozenCheckCutoffUnreachableError("codex message prefix differs")
        with open(path, encoding="utf-8") as handle:
            whole = _codex_message_facts(config, handle, sid)
        tail = _codex_message_facts(config, runtime_io.read_tail(config, path), sid)
        return whole, tail


def codex_activity_between(transcript_path: str, after: float, until: float) -> bool:
    """Use the collector's measured closed-turn rules, including late command results.

    A new turn, unknown untimed record or abort retires the stop. Settings and
    same-turn late results do not. Unknown shapes are work, never evidence of rest.
    """
    closed: set[str] = set()
    with os.fdopen(runtime_io.open_harness(transcript_path), "rb") as handle:
        for raw in handle:
            record = record_text._json_dict(raw)  # noqa: SLF001
            if record is None:
                return True
            at = record_text._record_timestamp(record)  # noqa: SLF001
            if at is not None and at > until:
                break
            payload = records.as_dict(record.get("payload"))
            if (at is None or at > after) and not codex_transcripts._codex_non_turn_record(  # noqa: SLF001 - same measured lifecycle rule as collector
                record.get("type"), payload, closed
            ):
                return True
            if record.get("type") == "event_msg" and payload.get("type") in {
                "task_complete",
                "turn_aborted",
            }:
                turn = payload.get("turn_id")
                if isinstance(turn, str):
                    closed.add(turn)
    return False


def frozen_claude_checks(
    config: RuntimeConfig, transcript_path: str, sid: str, *, until: float
) -> tuple[list[dict[str, Any]], tool_entries.PressChecks]:
    """The check facts and press reads as the transcript stood at `until`.

    For the abstention packet (DRC-4666). The latest run, `earlier_failed` and
    `before_last_change` are computed over the whole transcript, so filtering
    today's facts to those dated at or before `until` would keep a pass a later
    run overturned. The transcript is append-only, so its prefix up to the
    first record stamped after `until` is what a press at that moment read.
    The bounded forward lookup spends from the same check budget as its
    children; an unreachable parent cutoff refuses the frozen read.
    """
    scan = _frozen_check_scan(config, transcript_path, until)
    tally = claude_checks._tally_of(  # noqa: SLF001
        scan.parent,
        scan.children,
        scan.unread,
        scan.horizon,
        named_unread=scan.named_unread,
        parent_failed=scan.parent_failed,
        session_dir=scan.session_dir,
        declared=scan.declared,
        ci_binding=scan.ci_binding,
        compass_calls=claude_checks._compass_launcher_calls(scan),  # noqa: SLF001
        helpers=claude_checks._claude_helpers(scan),  # noqa: SLF001
    )
    facts = [
        semantic_facts._semantic_fact_from_event(  # noqa: SLF001
            row, str(row["kind"]), _SEMANTIC_FACT_TYPES[row["kind"]], ""
        )
        for row in tally.entries(sid)
    ]
    return facts, tool_tally._press(tally)  # noqa: SLF001


def _user_message_facts(
    config: RuntimeConfig, lines: Iterable[str], sid: str, until: float
) -> list[dict[str, Any]]:
    """`instruction_events` over these lines, cut at `until`, as `collect` publishes them."""
    facts: list[dict[str, Any]] = []
    seen: set[tuple[object, ...]] = set()
    for raw in lines:
        if not raw or not raw.lstrip().startswith("{"):
            continue
        try:
            record = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        event = message_events._instruction_event(config, record, "claude", sid)  # noqa: SLF001
        if event is None or float(event["at"]) > until:
            continue
        key = record_text._message_key(event)  # noqa: SLF001
        if key in seen:
            continue
        seen.add(key)
        facts.append(
            semantic_facts._semantic_fact_from_event(  # noqa: SLF001
                event, "steer", _SEMANTIC_FACT_TYPES["steer"], ""
            )
        )
    return facts


def frozen_claude_user_messages(
    config: RuntimeConfig, transcript_path: str, sid: str, *, until: float, size: int | None = None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The user-message facts a Claude Code transcript held at `until`: all, and the board's tail.

    For the abstention scorer's score-time check (DRC-4711), beside
    `frozen_claude_checks`. Measured 2026-09-27 on a scratch board over three
    recorded sessions: a user message is the only non-check fact such a case
    carries, and this reproduced the board's ledger rows for it. The first
    list reads the whole file; the second reads the bounded tail `collect`
    reads (`io.read_tail`), ending at `size`, the file's length when the case
    was frozen. The board read a file no larger than that, so its tail reached
    at least as far back; ending at today's length instead lets a session that
    ran on past `tail_bytes` leave that tail holding no message (review N3).
    """
    with runtime_io.open_harness_text(transcript_path, errors="replace") as handle:
        whole = _user_message_facts(config, handle, sid, until)
    lines = runtime_io.read_tail(config, transcript_path, end=size)
    tail = _user_message_facts(config, lines, sid, until)
    return whole, tail


def frozen_claude_agent_messages(
    config: RuntimeConfig, transcript_path: str, sid: str, *, until: float, size: int | None = None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The agent-message facts a Claude Code transcript held at `until`: all, and the board's tail.

    `frozen_claude_user_messages`' twin, so an offline replay builds the ledger the board
    builds now that the agent's messages are evidence (owner ruling, 2026-10-03). The same
    two reads, each cut at `until`; the tail ends at `size` for the same reason.
    """

    def facts(lines: Iterable[str]) -> list[dict[str, Any]]:
        return [
            semantic_facts._semantic_fact_from_event(  # noqa: SLF001
                event,
                record_text._AGENT_SAY,  # noqa: SLF001
                _SEMANTIC_FACT_TYPES[record_text._AGENT_SAY],  # noqa: SLF001
                "",
            )
            for event in message_events._agent_message_lines(config, lines, "claude", sid)  # noqa: SLF001
            if float(event["at"]) <= until
        ]

    with runtime_io.open_harness_text(transcript_path, errors="replace") as handle:
        whole = facts(handle)
    return whole, facts(runtime_io.read_tail(config, transcript_path, end=size))


def claude_activity_between(transcript_path: str, after: float, until: float) -> bool:
    """Whether a user/assistant message was recorded after `after` and through `until`.

    Administrative records such as trailing turn_duration do not resume work.
    Tool results remain messages (Claude serializes them in user records).
    """
    with os.fdopen(runtime_io.open_harness(transcript_path), "rb") as handle:
        for raw in handle:
            try:
                record = json.loads(raw)
            except (ValueError, RecursionError):
                continue
            if not isinstance(record, dict) or record.get("type") not in {"user", "assistant"}:
                continue
            at = record_text._record_timestamp(record)  # noqa: SLF001
            if at is not None and after < at <= until:
                return True
    return False


def _window_start(value: Any) -> float | None:
    return (
        float(value)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
        else None
    )


def _assessment_window_start(session: Mapping[str, Any]) -> float | None:
    """The stored reading's cutoff, not the newest intent revision's cutoff."""
    assessment = session.get("annotation_assessment")
    if not isinstance(assessment, dict):
        return None
    opened = _window_start(assessment.get("window_start"))
    if opened is not None:
        return opened
    fallback = (
        assessment.get("goal_source_at")
        if assessment.get("goal_source") in records.PROMPT_SOURCES
        else assessment.get("revision_read_at")
    )
    return _window_start(fallback)


def _index_provider(
    config: RuntimeConfig, state: RuntimeState, transcript_path: str, harness: str, sid: str
) -> Callable[[], entry_numbers.MessageIndex | None]:
    """The session's message index, asked for when its entries are counted rather than when read."""

    def provide() -> entry_numbers.MessageIndex | None:
        return entry_numbers.message_index(config, state, transcript_path, harness, sid)

    return provide


def goal_texts_of(session: Mapping[str, Any]) -> tuple[str, ...]:
    """The reader's own words for the goal, as the press binds a pull request from them."""
    goal = session.get("session_goal")
    return (
        str(goal.get("text") or "") if isinstance(goal, dict) else "",
        str(session.get("annotation_goal") or ""),
    )
