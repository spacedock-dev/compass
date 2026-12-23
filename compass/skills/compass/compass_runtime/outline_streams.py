"""The outline over a session and its child files: which exist, resuming and confirming each."""

from __future__ import annotations

import hashlib
import os
import time
from dataclasses import replace
from typing import TYPE_CHECKING

from . import (
    check_results,
    claude_checks,
    compass_turns,
    declared_scripts,
    outline_scan,
    record_pages,
    session_source,
)
from . import io as runtime_io
from .outline_scan import _OutlineVerify
from .session_source import (
    _CODEX_NOTES,
    _Budget,
    _LineHash,
    _OutlineRestartError,
    _SourceChangedError,
    _StreamRead,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from .config import RuntimeConfig
    from .outline_scan import _OutlineCall


_OUTLINE_INVENTORY_ENTRIES = 4096
_OUTLINE_WITHDRAWAL_LIMIT = 512
# What one refresh may hash to confirm earlier bytes, beside the parse allowance and inside the
# same deadline. SHA-256 ran about 230 times cheaper per byte than the outline's parse
# (1.87 GiB/s measured), so 64 MiB is about 34 ms of the refresh.
_OUTLINE_VERIFY_BYTES = 64 * 1024 * 1024
_OUTLINE_VERIFY_CHUNK = 1024 * 1024
_OUTLINE_UNREADABLE_RETRIES = 8


def _outline_candidates(path: str) -> Iterator[str]:
    """Stream the two admitted layouts without glob's eager directory match list."""
    directory = os.path.join(path[: -len(".jsonl")], "subagents")
    if not path.endswith(".jsonl") or os.path.islink(directory) or not os.path.isdir(directory):
        return
    with os.scandir(directory) as entries:
        for entry in entries:
            yield entry.path
            if entry.name != "workflows" or not entry.is_dir(follow_symlinks=False):
                continue
            with os.scandir(entry.path) as workflows:
                for workflow in workflows:
                    yield workflow.path
                    if not workflow.is_dir(follow_symlinks=False):
                        continue
                    with os.scandir(workflow.path) as children:
                        for child in children:
                            yield child.path


def _outline_stamps(
    path: str, harness: str, *, deadline: float
) -> tuple[tuple[str, session_source.Stamp | None], ...]:
    """Bounded cache/source inventory; refusal raises ValueError with the coverage reason."""
    inventory: list[tuple[str, session_source.Stamp | None]] = [
        (path, session_source._stamp(os.stat(path)))  # noqa: SLF001
    ]
    if harness != "claude":
        return tuple(inventory)
    for count, candidate in enumerate(_outline_candidates(path), 1):
        if time.monotonic() >= deadline:
            raise ValueError("time")
        if count > _OUTLINE_INVENTORY_ENTRIES:
            raise ValueError("outline_stream_limit")
        if not claude_checks._admitted_subagent_paths(path, (candidate,)):  # noqa: SLF001
            continue
        if len(inventory) >= outline_scan._OUTLINE_STREAM_LIMIT:  # noqa: SLF001
            raise ValueError("outline_stream_limit")
        try:
            stamp = session_source._stamp(os.stat(candidate, follow_symlinks=False))  # noqa: SLF001
        except OSError:
            stamp = None
        inventory.append((candidate, stamp))
    return (inventory[0], *sorted(inventory[1:]))


# The floor of the finish re-check's allowance. 25 ms was too little: while a progress check
# runs in this process, 46 of 49 re-checks timed out on a 60 MB session with 37 subagent
# streams, and each one discarded a finished read. Measured on 2026-12-01.
_OUTLINE_FINISH_FLOOR_SEC = 0.1


def _outline_finish_stamps(
    path: str, harness: str, *, remaining: float = 0.0
) -> tuple[tuple[str, session_source.Stamp | None], ...]:
    # A bounded row/classification can cooperatively overrun its work deadline. Validate that
    # completed work with one fresh, bounded inventory pass; this allowance admits no content.
    allowance = max(_OUTLINE_FINISH_FLOOR_SEC, remaining)
    return _outline_stamps(path, harness, deadline=time.monotonic() + allowance)


def _outline_child(
    path: str, child: str, stamp: session_source.Stamp | None, sid: str
) -> outline_scan.OutlineCheckpoint:
    stream = session_source._child_stream(path, child)  # noqa: SLF001
    return outline_scan.OutlineCheckpoint(
        record_pages._identity(child, "claude", sid),  # noqa: SLF001
        stamp or (0, 0, 0, 0),
        (),
        confirmed=stamp or (0, 0, 0, 0),
        stream=stream,
        gaps=() if stamp else (session_source.UnreadRegion(0, 0, "unreadable_subagent", stream),),
        stopped=stamp is None,
    )


def _outline_unread(
    checkpoint: outline_scan.OutlineCheckpoint, reason: str
) -> tuple[session_source.UnreadRegion, ...]:
    regions = []
    pending = {stream for stream, _ in checkpoint.replay}
    for current in (checkpoint, *(child for _, child in checkpoint.children)):
        frontier = current.frontier
        missing_reason = (
            "children_not_read"
            if current.stream != "parent" and frontier is None
            else "outline_line_limit"
            if frontier is not None and frontier.discarding
            else "partial_line"
            if frontier is not None
            and frontier.offset == current.stamp[2]
            and frontier.end_offset < frontier.offset
            else reason
        )
        regions.extend(
            outline_scan._outline_missing(  # noqa: SLF001
                current.accepted,
                current.stamp[2],
                current.gaps,
                missing_reason,
                stream=current.stream,
            )
        )
        regions.extend(gap for gap in current.gaps if gap.start_offset == gap.end_offset)
        if current.confirmed != current.stamp:
            regions.append(session_source.UnreadRegion(0, 0, "unconfirmed", current.stream))
        if current.stream in pending:
            regions.append(
                session_source.UnreadRegion(0, 0, "classification_pending", current.stream)
            )
    return tuple(regions)


def _outline_dependency_map(
    checkpoint: outline_scan.OutlineCheckpoint | None,
) -> dict[tuple[str, str], _OutlineCall]:
    if checkpoint is None:
        return {}
    return {
        (current.stream, call.call_id): call
        for current in (checkpoint, *(child for _, child in checkpoint.children))
        for call in current.dependencies
    }


def _outline_reconcile(
    previous: outline_scan.OutlineCheckpoint | None,
    current: outline_scan.OutlineCheckpoint,
    *,
    initial_complete: bool = False,
) -> outline_scan.OutlineCheckpoint:
    known = set(previous.withdrawals if previous else ())
    written = known | set(current.withdrawals)
    for _, child in current.children:
        written.update(child.withdrawals)
    if len(written) > _OUTLINE_WITHDRAWAL_LIMIT:
        raise ValueError("outline_dependency_limit")
    new = _outline_dependency_map(current)
    if len(new) > outline_scan._OUTLINE_DEPENDENCY_LIMIT:  # noqa: SLF001
        raise ValueError("outline_dependency_limit")
    changed = (
        list(new)
        if (written != known or (previous is not None and current.head != previous.head))
        and not initial_complete
        else [key for key, call in new.items() if call.needs_replay]
    )
    revision = max(
        current.classification_revision, previous.classification_revision if previous else 0
    )
    return replace(
        current,
        withdrawals=tuple(sorted(written)),
        replay=tuple(dict.fromkeys((*current.replay, *changed))),
        classification_revision=revision + bool(changed),
    )


def _outline_replay(
    config: RuntimeConfig,
    path: str,
    harness: str,
    sid: str,
    checkpoint: outline_scan.OutlineCheckpoint,
    budget: _Budget,
) -> tuple[session_source.SourcePage, outline_scan.OutlineCheckpoint]:
    stream, call_id = checkpoint.replay[0]
    owner_path, owner = next(
        (p, state)
        for p, state in ((path, checkpoint), *checkpoint.children)
        if state.stream == stream
    )
    held = next(call for call in owner.dependencies if call.call_id == call_id)
    lines = tuple(
        dict.fromkeys(line for line in (held.line, held.rewrite, held.result) if line is not None)
    )
    required = sum(line.end - line.start for line in lines)
    if required > budget.used + budget.remaining:
        raise ValueError("outline_dependency_limit")
    if required > budget.available or budget.reason:
        return session_source.SourcePage("ok", harness, sid), checkpoint
    source = outline_scan._outline_rows(  # noqa: SLF001
        owner_path, harness, owner.stamp, lines, budget, _stream=stream
    )
    if source is None or time.monotonic() >= budget.deadline:
        return session_source.SourcePage("ok", harness, sid), checkpoint
    rows = [source[line] for line in sorted(lines, key=lambda line: line.start)]
    call = {item.call_id: item for item in session_source._pending_calls(rows, stream)}.get(call_id)  # noqa: SLF001
    if call is None:
        raise _SourceChangedError
    call = replace(call, position=held.position, fact_ids=held.fact_ids)
    declared = declared_scripts._declared_scripts(  # noqa: SLF001
        config,
        path,
        checkpoint.head[0],
        rows if stream == "parent" else [],
        [] if stream == "parent" else [rows],
        prior_writes=frozenset(checkpoint.withdrawals),
        known_start=(checkpoint.head[1],),
    )
    if time.monotonic() >= budget.deadline:
        return session_source.SourcePage("ok", harness, sid), checkpoint
    read = _StreamRead(session_source.StreamCursor(stream, owner.stamp), 0, owner_path)
    entries = tuple(
        session_source._classify(  # noqa: SLF001
            read,
            call,
            check_results._tool_result_blocks(rows, sidechain=stream != "parent"),  # noqa: SLF001
            -1,
            sid,
            checkpoint.head[0],
            declared,
        )
    )
    if time.monotonic() >= budget.deadline:
        return session_source.SourcePage("ok", harness, sid), checkpoint
    # Match the Compass-turn exclusion in _finish even when the call reappears.
    turns = compass_turns.spans(path)
    entries = tuple(entry for entry in entries if not compass_turns.within(turns, entry.at))
    revision = checkpoint.classification_revision
    ids = tuple(entry.fact_id for entry in entries)
    updated = replace(held, fact_ids=ids, revision=revision, needs_replay=False)
    owner = replace(
        owner,
        dependencies=tuple(
            updated if item.call_id == call_id else item for item in owner.dependencies
        ),
    )
    checkpoint = (
        replace(checkpoint, dependencies=owner.dependencies)
        if stream == "parent"
        else replace(
            checkpoint,
            children=tuple(
                (p, owner if state.stream == stream else state) for p, state in checkpoint.children
            ),
        )
    )
    offset = outline_scan._outline_call_offset(held)  # noqa: SLF001
    page = session_source.SourcePage(
        "ok",
        harness,
        sid,
        entries=entries,
        positions=tuple(
            (entry.fact_id, (*held.position, index)) for index, entry in enumerate(entries)
        ),
        observations=tuple((entry.fact_id, offset) for entry in entries),
        replacements=((held.fact_ids, ids),),
        replacement_observations=(offset,),
        classification_revision=revision,
    )
    return page, replace(checkpoint, replay=checkpoint.replay[1:])


def _outline_turn(checkpoint: outline_scan.OutlineCheckpoint) -> int | None:
    """The stream the next page reads: 0 for the main record, then each helper in order.

    One stream gets the poll's full allowance; round-robin avoids both starvation and a
    per-stream quota too small to fit a verified boundary plus one classifier input.
    """
    streams = [checkpoint, *(child for _, child in checkpoint.children)]
    for step in range(len(streams)):
        candidate = (checkpoint.next_stream + step) % len(streams)
        current = streams[candidate]
        if not current.stopped and (
            current.frontier is None or current.frontier.offset < current.stamp[2]
        ):
            return candidate
    return None


def outline_turn_position(checkpoint: outline_scan.OutlineCheckpoint) -> tuple[str, int]:
    """Which record the next read opens and where in it: `main` or `helper`, and a byte offset.

    A restart is raised by the read that opens this record, so the daemon log names it.
    """
    index = _outline_turn(checkpoint)
    if index is None:
        return "main", 0
    stream = checkpoint if index == 0 else checkpoint.children[index - 1][1]
    return ("main" if index == 0 else "helper"), (
        stream.frontier.end_offset if stream.frontier else 0
    )


def _outline_advance(
    config: RuntimeConfig,
    path: str,
    harness: str,
    sid: str,
    checkpoint: outline_scan.OutlineCheckpoint,
    budget: _Budget,
) -> tuple[session_source.SourcePage, outline_scan.OutlineCheckpoint | None]:
    streams = [(path, checkpoint), *checkpoint.children]
    index = _outline_turn(checkpoint)
    if index is None:
        return session_source.SourcePage("ok", harness, sid), checkpoint
    stream_path, current = streams[index]
    guard = outline_scan._call_guard(checkpoint)  # noqa: SLF001
    if index == 0:
        page, advanced = outline_scan._read_outline_parent(  # noqa: SLF001
            config,
            path,
            harness,
            sid,
            after=current,
            budget=budget,
            guard=guard,
        )
    else:
        try:
            page, advanced = outline_scan._outline_parent_page(  # noqa: SLF001
                config,
                stream_path,
                sid,
                current,
                budget,
                harness=harness,
                parent=(path, checkpoint),
                guard=guard,
            )
        except OSError:
            advanced = replace(
                current,
                stopped=True,
                gaps=(
                    *current.gaps,
                    session_source.UnreadRegion(
                        current.frontier.end_offset if current.frontier else 0,
                        current.stamp[2],
                        "unreadable_subagent",
                        current.stream,
                    ),
                ),
            )
            page = session_source.SourcePage("limited", harness, sid)
    if advanced is None or page.state not in {"ok", "limited"}:
        return page, None
    advanced = replace(
        advanced,
        accepted=outline_scan._outline_intervals(current.accepted, [page], stream=current.stream),  # noqa: SLF001
    )
    if index == 0:
        checkpoint = replace(advanced, children=checkpoint.children, inventory=checkpoint.inventory)
    else:
        children = list(checkpoint.children)
        children[index - 1] = (stream_path, advanced)
        checkpoint = replace(checkpoint, children=tuple(children), calls_since=guard.since)
    return page, replace(checkpoint, next_stream=(index + 1) % len(streams))


def _outline_unreadable(checkpoint: outline_scan.OutlineCheckpoint) -> bool:
    return checkpoint.stopped and any(
        gap.reason == "unreadable_subagent" for gap in checkpoint.gaps
    )


def outline_recovers(
    path: str,
    sid: str,
    checkpoint: outline_scan.OutlineCheckpoint | None,
    inventory: tuple[tuple[str, session_source.Stamp | None], ...],
) -> bool:
    """Whether a helper that stopped as unreadable opens now, so a finished read is not final."""
    if checkpoint is None or not any(
        _outline_unreadable(child) for _, child in checkpoint.children
    ):
        return False
    try:
        return _outline_retry_unreadable(path, sid, checkpoint, inventory) is not checkpoint
    except _OutlineRestartError:
        return True


def _outline_retry_unreadable(
    path: str,
    sid: str,
    after: outline_scan.OutlineCheckpoint,
    inventory: tuple[tuple[str, session_source.Stamp | None], ...],
) -> outline_scan.OutlineCheckpoint:
    """Open each unreadable helper again, at most a few per refresh, round-robin.

    A fixed permission changes no stamp, so waiting for one left the helper unread for good. A
    helper that opens is read from zero; one that already produced facts restarts the outline,
    because its facts are not this checkpoint's to retire alone.
    """
    stamps = dict(inventory[1:])
    candidates = [
        index
        for index, (child_path, child) in enumerate(after.children)
        if _outline_unreadable(child) and stamps.get(child_path) is not None
    ]
    if not candidates:
        return after
    turn = after.next_stream % len(candidates)
    children = list(after.children)
    changed = False
    for index in (candidates[turn:] + candidates[:turn])[:_OUTLINE_UNREADABLE_RETRIES]:
        child_path, child = children[index]
        try:
            with runtime_io._open_binary(child_path, follow_links=False):  # noqa: SLF001
                pass
        except OSError:
            continue
        if child.frontier is not None or child.accepted:
            raise _OutlineRestartError("outline_helper_recovered")
        children[index] = (
            child_path,
            _outline_child(path, child_path, stamps[child_path], sid),
        )
        changed = True
    return replace(after, children=tuple(children)) if changed else after


def _outline_unconfirm(
    checkpoint: outline_scan.OutlineCheckpoint,
) -> outline_scan.OutlineCheckpoint:
    """Ask for one stream's consumed bytes to be hashed again before it counts as complete.

    A stream stopped on a limit is never confirmed, so it is left as it is: marking it would
    say "checking again" for good about a stream nothing checks.
    """
    if checkpoint.frontier is None or checkpoint.stopped:
        return checkpoint
    return replace(checkpoint, confirmed=None, verify=None)


def _outline_resume_stream(  # noqa: PLR0911 - each refusal restarts the stream
    checkpoint: outline_scan.OutlineCheckpoint,
    stamp: session_source.Stamp | None,
    drops: dict[str, int],
) -> outline_scan.OutlineCheckpoint | None:
    """Carry one stream's progress to its new stamp, or None to read it from zero."""
    if checkpoint.stamp == stamp:
        # Its stamp held, but another stream's moved, and a restart-only reader would have read
        # this one again too. Its consumed bytes are hashed again rather than trusted for a
        # refresh in which the outline might otherwise complete over a rewrite that left its
        # size and time alone.
        return _outline_unconfirm(checkpoint)
    if (
        stamp is None
        or checkpoint.stopped
        or checkpoint.stamp[:2] != stamp[:2]
        or stamp[2] < checkpoint.stamp[2]
    ):
        return None
    frontier = checkpoint.frontier
    if frontier is None:
        return replace(checkpoint, stamp=stamp, confirmed=stamp)
    end = frontier.end_offset
    forward = outline_scan._outline_forward_range(checkpoint)  # noqa: SLF001
    if forward is None and end:
        return None
    ranges = tuple(r for r in checkpoint.ranges if r.end <= end)
    # What lies past the last whole line, or past the frontier in a newest-window preview, was
    # derived from bytes the resumed read is about to meet again. It is dropped, not carried.
    preview = len(ranges) != len(checkpoint.ranges) or any(
        stop > end for _start, stop in checkpoint.accepted
    )
    if preview and checkpoint.withdrawals:
        return None
    held = tuple(
        c
        for c in checkpoint.calls
        if all(line is None or line.end <= end for line in (c.line, c.rewrite, c.result))
    )
    if len(held) != len(checkpoint.calls):
        return None
    dependencies = tuple(
        c
        for c in checkpoint.dependencies
        if all(line is None or line.end <= end for line in (c.line, c.rewrite, c.result))
    )
    drops[checkpoint.stream] = end
    return replace(
        checkpoint,
        stamp=stamp,
        confirmed=None,
        verify=None,
        frontier=replace(
            frontier,
            offset=end,
            line_start=end,
            line_hash=_LineHash(),
            discarding=False,
            prefix=forward.hash if forward else _LineHash(),
        ),
        ranges=ranges,
        accepted=tuple((a, min(b, end)) for a, b in checkpoint.accepted if a < end),
        gaps=tuple(gap for gap in checkpoint.gaps if gap.end_offset <= end),
        dependencies=dependencies,
        resolved=tuple(
            c
            for c in checkpoint.resolved
            if outline_scan._outline_call_offset(c) < end  # noqa: SLF001
        ),
    )


def resume_outline(
    after: outline_scan.OutlineCheckpoint,
    inventory: tuple[tuple[str, session_source.Stamp | None], ...],
    harness: str,
    sid: str,
    path: str,
) -> tuple[outline_scan.OutlineCheckpoint, dict[str, int]] | None:
    """Carry a checkpoint across a stamp change, or None when it must be read from zero.

    A stream resumes only if its device and inode held, its size did not shrink, and nothing it
    kept lies past its last whole line. The result is unconfirmed until `_outline_confirm`
    re-hashes every byte it rests on under the new stamp. The second value maps a stream to the
    offset from which the caller drops the facts it retained for it.
    """
    if (
        after.identity != record_pages._identity(path, harness, sid)  # noqa: SLF001
        or after.stream != "parent"
        or after.fresh_only
        or after.replay
        or after.dependency_limited
    ):
        return None
    wanted = dict(inventory[1:])
    held = dict(after.children)
    if inventory[0][1] is None or any(child not in wanted for child in held):
        return None
    drops: dict[str, int] = {}
    root = _outline_resume_stream(replace(after, children=()), inventory[0][1], drops)
    if root is None:
        return None
    children: list[tuple[str, outline_scan.OutlineCheckpoint]] = []
    for child_path, stamp in inventory[1:]:
        old = held.get(child_path)
        if old is None or (_outline_unreadable(old) and stamp is not None):
            if old is not None and (old.frontier is not None or old.accepted):
                return None
            children.append((child_path, _outline_child(path, child_path, stamp, sid)))
        elif _outline_unreadable(old):
            children.append((child_path, old))
        else:
            resumed = _outline_resume_stream(old, stamp, drops)
            if resumed is None:
                return None
            children.append((child_path, resumed))
    return (
        replace(
            root,
            children=tuple(children),
            inventory=inventory,
            calls_before=after.calls_before | after.calls_since,
            calls_since=0,
        ),
        drops,
    )


def _outline_confirm_stream(  # noqa: C901 - hash allowance, deadline and stamp checks in order
    path: str, checkpoint: outline_scan.OutlineCheckpoint, budget: _Budget, left: list[int]
) -> outline_scan.OutlineCheckpoint:
    frontier = checkpoint.frontier
    if (
        checkpoint.confirmed == checkpoint.stamp
        or checkpoint.stopped
        or frontier is None
        or frontier.offset != checkpoint.stamp[2]
    ):
        return checkpoint
    ranges = checkpoint.ranges
    verify = (
        checkpoint.verify
        if checkpoint.verify and checkpoint.verify.stamp == checkpoint.stamp
        else None
    )
    index = verify.index if verify else 0
    position = verify.offset if verify else (ranges[0].start if ranges else 0)
    state = verify.hash.state.copy() if verify else hashlib.sha256()
    try:
        source_file = runtime_io._open_binary(path, follow_links=checkpoint.stream == "parent")  # noqa: SLF001
    except OSError as error:
        # What it rests on can no longer be read, and keeping its facts unconfirmed would wait
        # for good. A fresh read reports the stream as unreadable instead.
        raise _OutlineRestartError("outline_unreadable") from error
    try:
        with source_file as source:
            if session_source._stamp(os.fstat(source.fileno())) != checkpoint.stamp:  # noqa: SLF001
                return checkpoint
            while index < len(ranges):
                span = ranges[index]
                source.seek(position)
                while position < span.end:
                    if left[0] <= 0 or time.monotonic() >= budget.deadline:
                        return replace(
                            checkpoint,
                            verify=_OutlineVerify(
                                checkpoint.stamp, index, position, _LineHash(state.copy())
                            ),
                        )
                    raw = source.read(min(_OUTLINE_VERIFY_CHUNK, span.end - position, left[0]))
                    if not raw:
                        raise _OutlineRestartError("outline_digest")
                    state.update(raw)
                    position += len(raw)
                    left[0] -= len(raw)
                if state.hexdigest() != span.hash.digest():
                    raise _OutlineRestartError("outline_digest")
                index += 1
                if index < len(ranges):
                    position, state = ranges[index].start, hashlib.sha256()
        if session_source._stamp(os.stat(path)) != checkpoint.stamp:  # noqa: SLF001
            return checkpoint
    except OSError:
        return checkpoint
    return replace(checkpoint, confirmed=checkpoint.stamp, verify=None)


def _outline_confirm(
    path: str, checkpoint: outline_scan.OutlineCheckpoint, budget: _Budget
) -> outline_scan.OutlineCheckpoint:
    """Re-hash what each resumed stream's checkpoint rests on, under its current stamp.

    Runs only for a stream whose forward read reached its end this refresh, from the hash
    allowance and the refresh's deadline. A match confirms the stamp. A mismatch restarts. Running
    out of either keeps the offset and state, good for this stamp only.
    """
    left = [_OUTLINE_VERIFY_BYTES]
    root = _outline_confirm_stream(path, checkpoint, budget, left)
    children = tuple(
        (child_path, _outline_confirm_stream(child_path, child, budget, left))
        for child_path, child in checkpoint.children
    )
    return replace(root, children=children)


def _outline_streams(  # noqa: C901, PLR0913 - ordered resume, retry, confirm and read steps
    config: RuntimeConfig,
    path: str,
    harness: str,
    sid: str,
    after: outline_scan.OutlineCheckpoint | None,
    budget: _Budget,
    opening_bytes: int,
    inventory: tuple[tuple[str, session_source.Stamp | None], ...],
    *,
    fresh_only: bool = False,
) -> tuple[session_source.SourcePage, outline_scan.OutlineCheckpoint | None]:
    checkpoint: outline_scan.OutlineCheckpoint | None
    if after is not None and (
        after.inventory != inventory
        or after.identity != record_pages._identity(path, harness, sid)  # noqa: SLF001
        or after.stream != "parent"
    ):
        raise _SourceChangedError
    if after is not None:
        after = _outline_retry_unreadable(path, sid, after, inventory)
    if after is not None and after.dependency_limited:
        page, checkpoint = session_source.SourcePage("limited", harness, sid), after
    elif after is not None and after.replay:
        page, checkpoint = _outline_replay(config, path, harness, sid, after, budget)
    elif after is None:
        page, checkpoint = outline_scan._outline_bootstrap(  # noqa: SLF001
            config, path, sid, None, budget, opening_bytes, harness, inventory
        )
        if checkpoint is not None:
            checkpoint = replace(
                checkpoint,
                inventory=inventory,
                next_stream=1 if len(inventory) > 1 else 0,
                children=tuple(
                    (child, _outline_child(path, child, stamp, sid))
                    for child, stamp in inventory[1:]
                ),
            )
    else:
        page, checkpoint = _outline_advance(config, path, harness, sid, after, budget)
    if checkpoint is None:
        return page, None
    checkpoint = _outline_reconcile(
        after,
        checkpoint,
        initial_complete=bool(after is None and page.coverage and page.coverage.complete),
    )
    checkpoint = _outline_confirm(path, checkpoint, budget)
    checkpoint = replace(
        checkpoint, fresh_only=(fresh_only or checkpoint.fresh_only) and not checkpoint.complete
    )
    outline_scan._outline_bound(checkpoint)  # noqa: SLF001
    try:
        if _outline_finish_stamps(path, harness) != inventory:
            raise _SourceChangedError
    except ValueError as error:
        if str(error) != "outline_stream_limit":
            raise
        return _outline_finish_refusal(harness, sid, budget.used), None
    previous = page.coverage
    coverage = session_source.SourceCoverage(
        bool(after is None and checkpoint.complete and previous and previous.complete),
        previous.starts_at if previous else None,
        checkpoint.accepted[0][0] if checkpoint.accepted else 0,
        checkpoint.accepted[-1][1] if checkpoint.accepted else 0,
        _outline_unread(checkpoint, budget.reason or "bytes"),
        "read" if harness == "claude" else "not_read",
        "read" if harness == "claude" else "not_admitted",
        (
            ("children_not_read",)
            if any(not child.parent_complete for _, child in checkpoint.children)
            else ()
        )
        if harness == "claude"
        else _CODEX_NOTES,
    )
    return replace(page, coverage=coverage, bytes_read=budget.used), checkpoint


def _read_outline(  # noqa: PLR0913 - the restart flag rides beside the existing read limits
    config: RuntimeConfig,
    path: str,
    harness: str,
    sid: str,
    *,
    after: outline_scan.OutlineCheckpoint | None = None,
    max_bytes: int | None = None,
    opening_bytes: int | None = None,
    deadline: float | None = None,
    fresh_only: bool = False,
) -> tuple[session_source.SourcePage, outline_scan.OutlineCheckpoint | None]:
    """Cold parent opening/tail preview, then fair bounded stream pages; no retained words.

    A page in state `restart` says the retained checkpoint no longer matches the record: the
    caller drops what it kept for this session and reads again from zero.
    """
    if harness not in session_source.HARNESSES:
        return session_source.read(
            config, path, harness, sid, max_bytes=max_bytes, deadline=deadline
        ), None
    now = time.monotonic()
    end = now + config.session_outline_max_seconds if deadline is None else deadline
    budget = _Budget(
        max(0, config.session_outline_max_bytes if max_bytes is None else max_bytes),
        end,
        now + max(0.0, end - now) * (1 - config.session_source_classify_share),
    )
    inventory: tuple[tuple[str, session_source.Stamp | None], ...] = ()
    try:
        inventory = _outline_stamps(path, harness, deadline=budget.deadline)
        return _outline_streams(
            config,
            path,
            harness,
            sid,
            after,
            budget,
            config.session_outline_head_bytes if opening_bytes is None else opening_bytes,
            inventory,
            fresh_only=fresh_only,
        )
    except _OutlineRestartError as error:
        notes = ("outline_fresh_only",) if error.fresh_only else ()
        return session_source.SourcePage(
            "restart", harness, sid, notes=notes, bytes_read=budget.used
        ), None
    except _SourceChangedError:
        return session_source.SourcePage("stale", harness, sid, bytes_read=budget.used), None
    except OSError:
        return session_source.SourcePage(
            "stale" if after else "unavailable", harness, sid, bytes_read=budget.used
        ), None
    except ValueError as error:
        if str(error) not in {
            "outline_state_limit",
            "outline_stream_limit",
            "outline_dependency_limit",
            "time",
        }:
            raise
        return _outline_refusal(path, harness, sid, after, inventory, budget.used, str(error))


def _outline_refusal(
    path: str,
    harness: str,
    sid: str,
    after: outline_scan.OutlineCheckpoint | None,
    inventory: tuple[tuple[str, session_source.Stamp | None], ...],
    bytes_read: int,
    reason: str,
) -> tuple[session_source.SourcePage, outline_scan.OutlineCheckpoint | None]:
    stopped = None
    stream = after.replay[0][0] if after and after.replay else "parent"
    if reason == "outline_dependency_limit":
        try:
            # Recovery validates the original admitted inventory, never stamps a new source
            # generation as a successful refusal. No source content is read in this pass.
            if _outline_finish_stamps(path, harness) != inventory:
                return session_source.SourcePage("stale", harness, sid, bytes_read=bytes_read), None
            stamp = inventory[0][1]
            if stamp is None:
                return session_source.SourcePage("stale", harness, sid, bytes_read=bytes_read), None
            stopped = after or outline_scan.OutlineCheckpoint(
                record_pages._identity(path, harness, sid),  # noqa: SLF001
                stamp,
                (),
                inventory=inventory,
            )
            stopped = replace(
                stopped,
                dependency_limited=True,
                replay=(),
                gaps=(
                    *stopped.gaps,
                    session_source.UnreadRegion(0, 0, "outline_dependency_limit", stream),
                ),
            )
        except OSError:
            return session_source.SourcePage(
                "stale" if after else "unavailable", harness, sid, bytes_read=bytes_read
            ), None
        except ValueError as error:
            if str(error) not in {"time", "outline_stream_limit"}:
                raise
            if str(error) == "outline_stream_limit":
                return _outline_finish_refusal(harness, sid, bytes_read), None
            reason = str(error)
    coverage = session_source.SourceCoverage(
        False,
        None,
        0,
        0,
        (session_source.UnreadRegion(0, 0, reason, stream),),
        "read" if harness == "claude" else "not_read",
        "read" if harness == "claude" else "not_admitted",
        () if harness == "claude" else _CODEX_NOTES,
    )
    return session_source.SourcePage(
        "limited", harness, sid, notes=(reason,), bytes_read=bytes_read, coverage=coverage
    ), stopped


def _outline_finish_refusal(harness: str, sid: str, bytes_read: int) -> session_source.SourcePage:
    return session_source.SourcePage(
        "unavailable", harness, sid, notes=("outline_finish_stream_limit",), bytes_read=bytes_read
    )
