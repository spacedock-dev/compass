"""Compass's deterministic grouping of a focused session's bounded record."""

from __future__ import annotations

import hashlib
import heapq
import logging
import math
import os
import sys
import threading
import time
from collections import Counter
from contextlib import contextmanager, nullcontext
from dataclasses import asdict, dataclass, field, is_dataclass, replace
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from . import outline_scan, outline_streams, session_source, session_summary, transcript_lookup

if TYPE_CHECKING:
    from _thread import LockType
    from collections.abc import Iterable, Iterator, Mapping, Sequence

    from .config import RuntimeConfig
    from .state import RuntimeState


@dataclass(frozen=True, slots=True)
class _FactLimits:
    bytes: int = 8 * 1024 * 1024
    objects: int = 131_072
    facts: int = 32_768


@dataclass(frozen=True, slots=True)
class _FactObservation:
    """Transient adapter input; authority is (dependency revision, observation offset).

    A retirement has no entry. Replacement adapters retire only old_ids minus new_ids,
    then upsert new_ids, including same-id updates exactly once: a same-authority tombstone
    wins over an upsert. Retirements include ids never emitted. Position is native order.
    """

    fact_id: str
    entry: session_source.SourceEntry | None
    position: tuple[int, int, int]
    authority: tuple[int, int]


@dataclass(frozen=True, slots=True)
class _Fact:
    fact_id: str
    fingerprint: str
    kind: str
    actor: str
    stream: str
    at: float
    title: str
    result: str | None
    path: str | None
    folder: str | None
    subject: str | None
    position: tuple[int, int, int]
    authority: tuple[int, int]


@dataclass(frozen=True, slots=True)
class _FactGraph:
    facts: Mapping[str, _Fact]
    retired: Mapping[str, tuple[int, int]]
    # Caller supplies the combined sanitized checkpoint/answer/plan/identity graph.
    extras: object = None


@dataclass(frozen=True, slots=True)
class _FactAdmission:
    graph: _FactGraph | None
    limited: bool = False
    reason: str | None = None


_FACT_FORBIDDEN_FIELDS = frozenset(
    {"words", "raw", "raw_record", "fragment", "input", "input_json"}
)
_FACT_HASH_TYPE = type(hashlib.sha256())
_FACT_LIMITS = _FactLimits()


def _fact_children(value: object) -> Iterator[object]:
    if isinstance(value, (dict, MappingProxyType)):
        for key, child in value.items():
            yield key
            yield child
    elif isinstance(value, (tuple, list, set, frozenset)):
        yield from value
    elif is_dataclass(value) and not isinstance(value, type):
        if hasattr(value, "__dict__"):
            yield vars(value)
        # Mixed dict/slot dataclasses need both stores. Shared values count once.
        for name in value.__dataclass_fields__:
            yield getattr(value, name)


def _fact_storage(item: object) -> int | None:
    if isinstance(
        item,
        (
            session_source.SourceEntry,
            session_source.SourcePage,
            session_source.SourceCursor,
            session_source.SourceSnapshot,
            session_source.PendingCall,
        ),
    ):
        return None
    if isinstance(item, (dict, MappingProxyType)):
        if any(key in item for key in _FACT_FORBIDDEN_FIELDS):
            return None
        return 256 + 96 * len(item) if isinstance(item, MappingProxyType) else 0
    if is_dataclass(item) and not isinstance(item, type):
        return None if _FACT_FORBIDDEN_FIELDS.intersection(item.__dataclass_fields__) else 0
    if isinstance(item, _FACT_HASH_TYPE):
        return 256  # Opaque native SHA context has fixed storage; never inspect inputs.
    return (
        0
        if type(item) in (str, int, float, bool, type(None), tuple, list, set, frozenset)
        else None
    )


def _measure_facts(value: object, limits: _FactLimits) -> tuple[int, int] | None:
    """Bounded unique-object getsizeof accounting, not an RSS measurement.

    Iterator frames avoid an eager copy of wide containers. The traversal's seen ids,
    set table, frames and iterators are charged, with a fixed 1 KiB scalar/frame reserve.
    Proxy backing tables use a conservative 256 + 96/entry charge without copying them.
    Only intentional containers/dataclasses/scalars and fixed opaque SHA state are allowed.
    """
    seen: set[int] = set()
    pending = [iter((value,))]
    frame_bytes = sys.getsizeof(pending[0])
    size = 0
    peak_scratch = 0
    peak_frames = 1
    while pending:
        try:
            item = next(pending[-1])
        except StopIteration:
            frame_bytes -= sys.getsizeof(pending.pop())
            continue
        identity = id(item)
        if identity in seen:
            continue
        seen.add(identity)
        extra = _fact_storage(item)
        if extra is None:
            return None
        size += sys.getsizeof(item) + extra
        scratch = (
            1024
            + sys.getsizeof(seen)
            + len(seen) * sys.getsizeof(identity)
            + sys.getsizeof(pending)
            + frame_bytes
            + 192 * len(pending)  # Internal child iterators and mapping-item tuples.
        )
        peak_scratch = max(peak_scratch, scratch)
        peak_frames = max(peak_frames, len(pending))
        if (
            size + peak_scratch > limits.bytes
            or 2 * len(seen) + 3 * peak_frames + 8 > limits.objects
        ):
            return None
        frame = _fact_children(item)
        pending.append(frame)
        frame_bytes += sys.getsizeof(frame)
    return size + peak_scratch, 2 * len(seen) + 3 * peak_frames + 8


def _copy_fact(observation: _FactObservation) -> _Fact | None:
    entry = observation.entry
    if entry is None:
        return None
    return _Fact(
        observation.fact_id,
        entry.fingerprint,
        entry.kind,
        entry.actor,
        entry.stream,
        entry.at,
        entry.title,
        entry.result,
        entry.path,
        entry.folder,
        entry.subject,
        observation.position,
        observation.authority,
    )


def _merge_facts(
    previous: _FactGraph | None,
    observations: Iterable[_FactObservation],
    *,
    extras: object = None,
    limits: _FactLimits = _FACT_LIMITS,
) -> _FactAdmission:
    """Admit one bounded candidate atomically; refusal never advances its extras/frontier.

    Admission charges the old graph, new extras, candidate tables and each incoming fact
    before insertion. The incremental ledger deliberately overcounts shared/replaced values;
    this keeps candidate work linear and bounded from the first insertion. Final measurement
    checks the combined retained graph. Retired ids consume the same fact allowance.

    Projection/replay scratch reserves 2 KiB and 32 objects per admitted id (entries,
    sorting, grouping, run sets and counters), capped at four times the retained budgets.
    Caller-owned transient source pages and its already bounded reader are outside this
    helper's accounting. Answers/plans must be supplied in extras before final publication.
    """
    refused = _FactAdmission(previous, limited=True, reason="outline_state_limit")
    measured = _measure_facts((previous, extras), limits)
    if measured is None:
        return refused
    size, units = measured
    count = len(previous.facts) + len(previous.retired) if previous else 0
    # Both mutable candidate tables coexist with the previous immutable graph.
    size += 512 + 192 * count
    units += 2
    if (
        count > limits.facts
        or size > limits.bytes
        or units > limits.objects
        or count * 2048 > limits.bytes * 4
        or count * 32 > limits.objects * 4
    ):
        return refused
    facts = dict(previous.facts) if previous else {}
    retired = dict(previous.retired) if previous else {}
    for observation in observations:
        current = facts.get(observation.fact_id)
        authority = current.authority if current else retired.get(observation.fact_id)
        if authority is not None and (
            observation.authority < authority
            or (
                observation.authority == authority
                and (current is None or observation.entry is not None)
            )
        ):
            continue
        # The source-owned display fields are bounded by admission without slicing or
        # retaining the full-word SourceEntry. No full record is copied into the graph.
        fact = _copy_fact(observation)
        payload = fact if fact is not None else (observation.fact_id, observation.authority)
        measured = _measure_facts(payload, limits)
        if measured is None:
            return refused
        size += measured[0] + 192
        units += measured[1] + 2
        if current is None and observation.fact_id not in retired:
            count += 1
        if (
            count > limits.facts
            or size > limits.bytes
            or units > limits.objects
            or count * 2048 > limits.bytes * 4
            or count * 32 > limits.objects * 4
        ):
            return refused
        if fact is None:
            facts.pop(observation.fact_id, None)
            retired[observation.fact_id] = observation.authority
        else:
            retired.pop(observation.fact_id, None)
            facts[observation.fact_id] = fact
    graph = _FactGraph(MappingProxyType(facts), MappingProxyType(retired), extras)
    if _measure_facts((previous, graph), limits) is None:
        return refused
    return _FactAdmission(graph)


def _ordered_entries(graph: _FactGraph) -> tuple[session_source.SourceEntry, ...]:
    """Preserve each stream's physical order; merge heads with parent-first clock ties."""
    groups: dict[str, list[session_source.SourceEntry]] = {}
    for fact in sorted(graph.facts.values(), key=lambda fact: fact.position):
        groups.setdefault(fact.stream, []).append(
            session_source.SourceEntry(
                fact.fact_id,
                fact.fingerprint,
                fact.kind,
                fact.actor,
                fact.stream,
                fact.at,
                fact.title,
                fact.result,
                fact.path,
                fact.folder,
                fact.subject,
            )
        )
    streams = sorted(groups, key=lambda stream: (stream != "parent", stream))
    return tuple(heapq.merge(*(groups[stream] for stream in streams), key=lambda entry: entry.at))


@dataclass(frozen=True)
class _Opening:
    """The session's first prompt and the work under it, read from the start of the record."""

    entries: tuple[session_source.SourceEntry, ...]
    # The read stopped before the next prompt, so the counts under the first prompt are a floor.
    partial: bool
    # The head read ended before the window began, so work between them is unread.
    gap: bool = False


def _groups(
    entries: Iterable[session_source.SourceEntry],
    breaks: frozenset[str] = frozenset(),
) -> list[list[session_source.SourceEntry]]:
    groups: list[list[session_source.SourceEntry]] = []
    for entry in entries:
        if entry.kind == "person" or entry.fact_id in breaks or not groups:
            groups.append([])
        groups[-1].append(entry)
    return groups


@dataclass
class _Runs:
    """How check runs relate across parts, read once over every entry the outline holds.

    A failure is an episode: the failed runs of one check with no pass between them. A part says
    an episode once, in the first part it failed in, so a failure that spans two parts is not
    counted or listed twice, while a failure after a fix is a new episode and is.
    """

    # Failed runs a later passing run of the same check followed: a red test that was fixed.
    fixed: set[str]
    episode: dict[str, str]
    # Episodes already counted fixed, or listed as still failing, by an earlier part.
    counted: set[str]
    listed: set[str]


def _runs(entries: Iterable[session_source.SourceEntry]) -> _Runs:
    ordered = [
        (entry.subject, entry)
        for entry in entries
        if entry.kind == "check" and entry.subject is not None
    ]
    passed: set[str] = set()
    fixed: set[str] = set()
    for subject, entry in reversed(ordered):
        if entry.result == "passed":
            passed.add(subject)
        elif entry.result == "failed" and subject in passed:
            fixed.add(entry.fact_id)
    current: dict[str, str] = {}
    episode: dict[str, str] = {}
    for subject, entry in ordered:
        if entry.result == "passed":
            current.pop(subject, None)
        elif entry.result == "failed":
            episode[entry.fact_id] = current.setdefault(subject, entry.fact_id)
    return _Runs(fixed, episode, set(), set())


def _block(
    entries: Sequence[session_source.SourceEntry],
    highlights: int,
    runs: _Runs,
    *,
    opening: bool = False,
    partial: bool = False,
    unread_after: bool = False,
) -> dict[str, Any]:
    first, last = entries[0], entries[-1]
    checks = [entry for entry in entries if entry.kind == "check"]
    folders = Counter(entry.folder for entry in entries if entry.kind == "file")
    # One row per check, its newest failed run in the part: the same failure listed twice was two
    # runs of one check. A run that a later pass followed is fixed, not failing.
    latest = {entry.subject or entry.fact_id: entry for entry in checks if entry.result == "failed"}
    unfixed = {key: entry for key, entry in latest.items() if entry.fact_id not in runs.fixed}
    # A failure in a part whose own tail or following work was not read may have been fixed there:
    # it is unknown, not failing, and nothing later in the outline can say which.
    unknown = unfixed if unread_after else {}

    # A check still red from an earlier part is the same failure, so only the part it first
    # failed in lists it. An unknown one is not listed, so a later part that fails it again is.
    # What the highlight cap drops was never shown, so it is not marked listed either.
    def episode(entry: session_source.SourceEntry) -> str:
        return runs.episode.get(entry.fact_id, entry.fact_id)

    fresh = [
        entry
        for key, entry in unfixed.items()
        if key not in unknown and episode(entry) not in runs.listed
    ]
    failures = fresh
    shown = failures[-highlights:] if highlights else []
    runs.listed.update(episode(entry) for entry in shown)
    # A failure that spans parts and was then fixed is counted fixed where it first failed.
    mended = [entry for entry in latest.values() if entry.fact_id in runs.fixed]
    new_mended = [entry for entry in mended if episode(entry) not in runs.counted]
    runs.counted.update(episode(entry) for entry in new_mended)

    def check(entry: session_source.SourceEntry) -> dict[str, Any]:
        public = session_source.entry_for_page(entry)
        return {key: public[key] for key in ("fact_id", "title", "result")}

    return {
        "prompt": {"fact_id": first.fact_id, "title": first.title, "at": first.at}
        if first.kind == "person"
        else None,
        "opening": opening,
        "partial": partial,
        "span": {
            "first": first.fact_id,
            "last": last.fact_id,
            "entries": len(entries),
            "from_at": first.at,
            "to_at": last.at,
        },
        "counts": {
            "checks": len(checks),
            "checks_failed": len(failures),
            "checks_fixed": len(new_mended),
            "checks_unknown": len(unknown),
            "files": sum(entry.kind == "file" for entry in entries),
            "agent_messages": sum(entry.kind == "agent" for entry in entries),
            "subagent_entries": sum(entry.actor == "subagent" for entry in entries),
        },
        "failures": [check(entry) for entry in shown],
        "folders": [
            {"folder": folder, "files": count}
            for folder, count in sorted(folders.items(), key=lambda row: (-row[1], row[0] or ""))[
                :highlights
            ]
        ],
        "checks": [check(entry) for entry in checks[-highlights:]] if highlights else [],
    }


def build(
    page: session_source.SourcePage,
    config: RuntimeConfig,
    opening: _Opening | None = None,
    *,
    breaks: frozenset[str] = frozenset(),
    opening_known: bool | None = None,
) -> dict[str, Any]:
    """One block per person's message, opening with the session's first one.

    `opening` is the first prompt's part, read from the start when the newest window began after
    it. The first part is always shown; the block cap bounds the newest parts after it. A window
    that began after the start with no `opening` has no first part to show.
    """
    groups = _groups(page.entries, breaks)
    head = opening
    # A window that began after byte zero has no known first prompt: when the head read found none
    # (a first line past its budget), the window's first part is an ordinary part, not the opening.
    from_start = (
        (page.coverage is None or page.coverage.start_offset == 0)
        if opening_known is None
        else opening_known
    )
    if head is None and groups and from_start:
        head = _Opening(tuple(groups[0]), partial=False)
        groups = groups[1:]
    cap = max(0, config.session_outline_max_blocks)
    more = max(0, len(groups) - cap) if cap else len(groups) + (head is not None)
    highlights = max(0, config.session_outline_highlights)
    runs = _runs([*(opening.entries if opening else ()), *page.entries])
    blocks = (
        [
            *(
                [
                    _block(
                        head.entries,
                        highlights,
                        runs,
                        opening=True,
                        partial=head.partial,
                        unread_after=head.partial or head.gap,
                    )
                ]
                if head
                else []
            ),
            *(_block(group, highlights, runs) for group in groups[more:]),
        ]
        if cap
        else []
    )
    coverage = asdict(page.coverage) if page.coverage else None
    if coverage is not None:
        coverage["unread"] = list(coverage["unread"])
        coverage["notes"] = list(coverage["notes"])
    return {
        "state": page.state,
        "made_by": "compass",
        "basis": "grouping",
        "reason": "no_paged_record"
        if page.state == "unsupported"
        else None
        if page.state == "ok"
        else page.state,
        "harness": page.harness,
        "coverage": coverage,
        "blocks": blocks,
        "more_blocks": more,
    }


def unmatched(config: RuntimeConfig, harness: str, sid: str) -> dict[str, Any]:
    """The same labelled shape when the focus matches no single row; nothing is read."""
    return {
        **build(session_source.SourcePage("unavailable", harness, sid), config),
        "reason": "session_not_matched",
    }


def _plan(
    page: session_source.SourcePage, config: RuntimeConfig, *, deadline: float | None = None
) -> dict[str, Any] | None:
    if page.state != "ok" or page.harness != "claude":
        return None
    complete = page.coverage is not None and page.coverage.complete
    # An optional partial estimate must not spend another full word-processing pass after the
    # source's budget. Keep small estimates within one existing summary window, or defer them.
    if (
        not complete
        and deadline is not None
        and (
            time.monotonic() >= deadline
            or sum(len((entry.words or "").encode("utf-8")) for entry in page.entries)
            > config.session_summary_window_bytes
        )
    ):
        return None
    planned = session_summary.plan(page.entries, page.harness, config=config)
    ceilings = planned["largest_read"]
    parts = int(planned["parts"])
    # The outline reads a newest window; the job reads the whole source. Off a partial read the
    # parts are a floor, so the call count falls back to the whole-job ceiling to stay an upper
    # bound, as [the focused plan](docs/design-session-summary.md#the-focused-plan) records.
    calls = int(ceilings["calls"])
    if complete:
        calls = min(calls, parts * config.session_summary_attempts_per_part)
    return {
        "reason": planned["reason"],
        "complete": complete,
        "parts": parts,
        "windows": max(0, parts - 1),
        "calls": calls,
        "minutes": math.ceil(min(calls * ceilings["call_timeout"], ceilings["seconds"]) / 60),
        "largest_read": ceilings,
    }


@dataclass(frozen=True, slots=True)
class _Progress:
    identity: tuple[object, ...]
    checkpoint: outline_scan.OutlineCheckpoint | None
    coverage: session_source.SourceCoverage | None
    result: tuple[dict[str, Any], dict[str, Any] | None]
    terminal: bool = False
    # The inventory this progress was built from. A cached answer, a sticky refusal and a
    # finished read are terminal only for these stamps; a change resumes or restarts.
    stamps: tuple[tuple[str, session_source.Stamp | None], ...] = ()
    # A refusal that kept an old checkpoint: never resumed from, since it stopped on a limit.
    refusal: bool = False


def _observations(page: session_source.SourcePage) -> Iterator[_FactObservation]:
    positions, observations = dict(page.positions), dict(page.observations)
    entries = {entry.fact_id: entry for entry in page.entries}
    identities = entries.keys()
    if (
        len(positions) != len(page.positions)
        or len(observations) != len(page.observations)
        or positions.keys() != identities
        or observations.keys() != identities
        or any(observed < 0 for observed in observations.values())
    ):
        raise ValueError("missing or conflicting source observation")
    for (old, new), observed in zip(page.replacements, page.replacement_observations, strict=True):
        for fact_id in old:
            if fact_id not in new:
                yield _FactObservation(
                    fact_id, None, (-1, 0, 0), (page.classification_revision, observed)
                )
    for entry in entries.values():
        yield _FactObservation(
            entry.fact_id,
            entry,
            positions[entry.fact_id],
            (page.classification_revision, observations[entry.fact_id]),
        )


def _project_parent(
    graph: _FactGraph, progress: _Progress, config: RuntimeConfig, harness: str, sid: str
) -> dict[str, Any]:
    entries = _ordered_entries(graph)
    checkpoint, coverage = progress.checkpoint, progress.coverage
    opening = None
    breaks: set[str] = set()
    if checkpoint and checkpoint.accepted:
        for current in (checkpoint, *(child for _, child in checkpoint.children)):
            for start, _end in current.accepted:
                if start == 0:
                    continue
                following = next(
                    (
                        entry
                        for entry in entries
                        if entry.stream == current.stream
                        and graph.facts[entry.fact_id].position[0] >= start
                    ),
                    None,
                )
                if following:
                    breaks.add(following.fact_id)
        if checkpoint.accepted[0][0] == 0:
            prefix = [
                entry
                for entry in entries
                if entry.stream == "parent"
                and graph.facts[entry.fact_id].position[0] < checkpoint.accepted[0][1]
            ]
            groups = _groups(prefix)
            combined = _groups(entries, frozenset(breaks))
            if groups and combined:
                opening = _Opening(
                    tuple(combined[0]),
                    partial=len(groups) == 1 and not checkpoint.parent_complete,
                    gap=bool(coverage and coverage.unread),
                )
                entries = entries[len(combined[0]) :]
    page = session_source.SourcePage("ok", harness, sid, entries, coverage)
    known = bool(
        checkpoint
        and (checkpoint.parent_complete or (checkpoint.accepted and checkpoint.accepted[0][0] == 0))
    )
    answer = build(page, config, opening, breaks=frozenset(breaks), opening_known=known)
    if checkpoint and coverage and not coverage.complete:
        _report_records(answer["coverage"], checkpoint, checkpoint.inventory)
    return answer


def _report_records(
    coverage: dict[str, Any],
    checkpoint: outline_scan.OutlineCheckpoint | None,
    stamps: tuple[tuple[str, session_source.Stamp | None], ...],
) -> None:
    if len(stamps) < 2:
        return
    current_stamps = dict(stamps)
    coverage["records"] = {
        "main_complete": bool(
            checkpoint and checkpoint.read_through and checkpoint.stamp == stamps[0][1]
        ),
        "helpers_complete": sum(
            child.read_through and child.stamp == current_stamps.get(path)
            for path, child in (checkpoint.children if checkpoint else ())
        ),
        "helpers_total": len(stamps) - 1,
    }


def _limit_parent(
    previous: _FactGraph | None,
    identity: tuple[object, ...],
    config: RuntimeConfig,
    harness: str,
    sid: str,
    *,
    reason: str = "outline_state_limit",
    stamps: tuple[tuple[str, session_source.Stamp | None], ...],
) -> tuple[tuple[dict[str, Any], dict[str, Any] | None], _FactGraph | None]:
    old = previous.extras if previous and isinstance(previous.extras, _Progress) else None
    coverage = old.coverage if old else None
    start = (
        old.checkpoint.frontier.offset if old and old.checkpoint and old.checkpoint.frontier else 0
    )
    end = old.checkpoint.stamp[2] if old and old.checkpoint else start
    region = session_source.UnreadRegion(start, end, reason)
    coverage = (
        replace(
            coverage,
            complete=False,
            unread=coverage.unread if region in coverage.unread else (*coverage.unread, region),
        )
        if coverage
        else session_source.SourceCoverage(
            False,
            None,
            0,
            0,
            (region,),
            "read" if harness == "claude" else "not_read",
            "read" if harness == "claude" else "not_admitted",
            () if harness == "claude" else session_source._CODEX_NOTES,  # noqa: SLF001
        )
    )
    answer = (
        dict(old.result[0])
        if old
        else build(session_source.SourcePage("ok", harness, sid, coverage=coverage), config)
    )
    public_coverage = asdict(coverage)
    public_coverage["unread"] = list(public_coverage["unread"])
    public_coverage["notes"] = list(public_coverage["notes"])
    _report_records(public_coverage, old.checkpoint if old else None, stamps)
    answer.update(reason=reason, coverage=public_coverage)
    result = (answer, old.result[1] if old and old.stamps == stamps else None)
    progress = _Progress(
        identity,
        old.checkpoint if old else None,
        coverage,
        result,
        terminal=reason != "time",
        stamps=stamps,
        refusal=reason != "time",
    )
    admitted = _merge_facts(previous, (), extras=progress, limits=_FACT_LIMITS)
    return result, admitted.graph if not admitted.limited else None


def _log_outline(event: str, reason: str, after: outline_scan.OutlineCheckpoint | None) -> None:
    """One line when the outline starts over or is refused: the record, a reason token, an offset.

    The record and offset are those of the read that stopped: the stream whose turn it was in
    `after`, at its own frontier. Nothing the session said goes in, so a report can be matched
    to the log without leaking it.
    """
    kind, offset = (
        outline_streams.outline_turn_position(after) if after is not None else ("main", 0)
    )
    logging.getLogger(__name__).warning(
        "Outline %s: reason=%s record=%s offset=%d", event, reason, kind, offset
    )


class _Restart(Exception):  # noqa: N818 - control flow inside this module, never raised out
    """What a retained checkpoint rests on no longer matches the record: read it from zero."""

    def __init__(self, *, fresh_only: bool) -> None:
        super().__init__()
        self.fresh_only = fresh_only


def _drop_facts(graph: _FactGraph | None, drops: Mapping[str, int]) -> _FactGraph | None:
    """Retire what a resumed stream retained from bytes its read is about to meet again."""
    if graph is None or not drops:
        return graph
    kept = {
        fact_id: fact
        for fact_id, fact in graph.facts.items()
        if fact.stream not in drops or fact.position[0] < drops[fact.stream]
    }
    if len(kept) == len(graph.facts):
        return graph
    return _FactGraph(MappingProxyType(kept), graph.retired, graph.extras)


def _advance_parent(
    config: RuntimeConfig,
    request: _Request,
    previous: _FactGraph | None,
) -> tuple[tuple[dict[str, Any], dict[str, Any] | None], _FactGraph | None]:
    try:
        return _advance_once(config, request, previous)
    except _Restart as restart:
        return _advance_once(config, request, None, fresh_only=restart.fresh_only, retry=False)


def _without_finished_history(progress: _Progress) -> _Progress:
    checkpoint = progress.checkpoint
    if checkpoint is None:
        return progress

    def trim(stream: outline_scan.OutlineCheckpoint) -> outline_scan.OutlineCheckpoint:
        # Until forward EOF these locators still reconcile the preview. After EOF
        # the filters alone can safely force a fresh read on the next repeat.
        if stream.resolved and stream.frontier and stream.frontier.end_offset == stream.stamp[2]:
            return replace(stream, resolved=())
        return stream

    root = trim(checkpoint)
    children = tuple((path, trim(child)) for path, child in checkpoint.children)
    if root is checkpoint and children == checkpoint.children:
        return progress
    return replace(progress, checkpoint=replace(root, children=children))


def _admit_progress(
    previous: _FactGraph | None, progress: _Progress, page: session_source.SourcePage | None = None
) -> _FactGraph | None:
    # Reserve half the combined graph budget for a sticky refusal and its prior projection.
    working = replace(
        _FACT_LIMITS, bytes=_FACT_LIMITS.bytes // 2, objects=_FACT_LIMITS.objects // 2
    )
    admitted = _merge_facts(
        previous, _observations(page) if page else (), extras=progress, limits=working
    )
    if not admitted.limited:
        return admitted.graph
    # Admission charges both checkpoints. Evict optional history from both together.
    trimmed = _without_finished_history(progress)
    prior = previous
    if previous and isinstance(previous.extras, _Progress):
        old = _without_finished_history(previous.extras)
        if old is not previous.extras:
            prior = replace(previous, extras=old)
    if trimmed is progress and prior is previous:
        return None
    retry = _merge_facts(prior, _observations(page) if page else (), extras=trimmed, limits=working)
    return None if retry.limited else retry.graph


def _advance_once(  # noqa: C901, PLR0911, PLR0912 - resume, restart and unconfirmed answers in one ordered flow
    config: RuntimeConfig,
    request: _Request,
    previous: _FactGraph | None,
    *,
    fresh_only: bool = False,
    retry: bool = True,
) -> tuple[tuple[dict[str, Any], dict[str, Any] | None], _FactGraph | None]:
    started = time.monotonic()
    harness, sid = request.harness, request.sid
    identity, stamps, deadline = request.identity, request.stamps, request.deadline
    old = previous.extras if previous and isinstance(previous.extras, _Progress) else None
    after = old.checkpoint if old else None
    if old is not None and old.stamps != stamps:
        # A record one refresh can read whole is read again from zero: only a whole read plans
        # the summary exactly, and a resumed read never does (design rule 1). The test is the
        # fresh read's own allowance, the one `_read_outline` gives this refresh.
        fits = (
            sum(stamp[2] for _, stamp in stamps if stamp is not None)
            <= config.session_outline_max_bytes
        )
        resumed = (
            outline_streams.resume_outline(after, stamps, harness, sid, request.path)
            if after is not None and not old.refusal and not fits
            else None
        )
        if resumed is None:
            # A fresh-only read stays fresh-only until it completes once (design rule 5).
            # A record one refresh reads whole is meant to start over. A fresh-only read was logged
            # when it began, and refuses to resume on every growth after, so it is not logged again.
            if not fits and not (after is not None and after.fresh_only):
                _log_outline("restart", "resume_refused", after)
            raise _Restart(fresh_only=bool(after is not None and after.fresh_only))
        after, drops = resumed
        previous = _drop_facts(previous, drops)
    refusal, refusal_graph = _limit_parent(previous, identity, config, harness, sid, stamps=stamps)
    if refusal_graph is None:
        _log_outline("refused", "outline_state_limit", after)
        return refusal, None
    # The checks above measure the whole stored outline, so their cost grows with the session
    # (about 0.06 ms per stored fact: 215 ms of a 250 ms budget at 1,200 facts). That time is
    # not reading time, so a long outline cannot leave this record's turn with nothing to read.
    # Time spent before the slot was admitted still counts, as the design record says.
    deadline += time.monotonic() - started
    page, checkpoint = outline_streams._read_outline(  # noqa: SLF001
        config,
        request.path,
        harness,
        sid,
        after=after,
        opening_bytes=min(config.session_outline_head_bytes, config.session_outline_max_bytes // 2),
        deadline=deadline,
        fresh_only=fresh_only,
    )
    if retry and old is not None and page.state in {"restart", "stale"}:
        # The same stamps with different bytes is a rewrite the retained progress cannot be
        # trusted across; a stamp that moved during the read is only a busy record, retried later.
        try:
            current = outline_streams._outline_finish_stamps(request.path, harness)  # noqa: SLF001
        except (OSError, ValueError):
            current = None
        if page.state == "restart" or current == stamps:
            _log_outline(
                "restart",
                "outline_call_filter" if "outline_fresh_only" in page.notes else page.state,
                after,
            )
            raise _Restart(fresh_only="outline_fresh_only" in page.notes)
    if page.state == "restart":
        return (_status(config, harness, sid, "stale")[0], None), None
    if page.state == "limited" and checkpoint is None:
        reason = (
            page.coverage.unread[-1].reason
            if page.coverage and page.coverage.unread
            else "outline_state_limit"
        )
        _log_outline("refused", reason, after)
        return _limit_parent(previous, identity, config, harness, sid, reason=reason, stamps=stamps)
    if page.state not in {"ok", "limited"} or checkpoint is None:
        answer = build(page, config)
        if page.notes == ("outline_finish_stream_limit",):
            answer["reason"] = page.notes[0]
        return (answer, _plan(page, config)), None
    plan = _plan(page, config, deadline=deadline)  # Exact plans need the transient complete page.
    if (
        old
        and old.stamps == stamps
        and old.result[1]
        and (plan is None or (not plan["complete"] and old.result[1]["parts"] >= plan["parts"]))
    ):
        # A time cut within one generation keeps its plan; a resumed record grew past it.
        plan = old.result[1]
    coverage = replace(page.coverage, complete=checkpoint.complete) if page.coverage else None
    terminal = checkpoint.done and not checkpoint.confirming
    progress = _Progress(identity, checkpoint, coverage, ({}, plan), terminal, stamps)
    admitted = _admit_progress(previous, progress, page)
    if admitted is None or not isinstance(admitted.extras, _Progress):
        return _limit_parent(previous, identity, config, harness, sid, stamps=stamps)
    answer = _project_parent(admitted, admitted.extras, config, harness, sid)
    progress = replace(admitted.extras, result=(answer, plan))
    published = _admit_progress(admitted, progress)
    if published is None:
        return _limit_parent(previous, identity, config, harness, sid, stamps=stamps)
    # Do not cache an evidence-free time cut; retain an accepted prefix across time cuts.
    empty = (
        not previous
        # Comparing a later result can exhaust the clock before the restart reads a byte.
        and not checkpoint.fresh_only
        and not published.facts
        and not checkpoint.accepted
        and page.bytes_read == 0
        and not checkpoint.complete
        and not checkpoint.children
    )
    return progress.result, None if empty else published


def for_session(
    config: RuntimeConfig, state: RuntimeState, harness: str, sid: str
) -> dict[str, Any]:
    """The deterministic grouping from the shared focused source pass."""
    return for_session_with_plan(config, state, harness, sid)[0]


@dataclass(slots=True)
class _Slot:
    identity: tuple[object, ...]
    generation: int = 0
    unconfirmed: bool = False
    focus: _Focus | None = None
    lock: LockType = field(default_factory=threading.Lock)


@dataclass(frozen=True, slots=True)
class _Request:
    path: str
    harness: str
    sid: str
    key: str
    identity: tuple[object, ...]
    stamps: tuple[tuple[str, session_source.Stamp | None], ...]
    deadline: float


@dataclass(frozen=True, slots=True)
class _Lease:
    slot: _Slot
    generation: int
    cached: Any


# Each bounded identity reserves 64 KiB/1024 accounting units plus fixed slot/lock
# storage. Active work is separately bounded even if a slot is externally evicted.
_SLOT_LIMITS = _FactLimits(bytes=64 * 1024, objects=1024)
_MAX_ACTIVE = 16


def _matching_result(
    cached: Any,
    identity: tuple[object, ...],
    stamps: tuple[tuple[str, session_source.Stamp | None], ...] | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None] | None:
    if isinstance(cached, _FactGraph):
        progress = cached.extras
        return (
            progress.result
            if isinstance(progress, _Progress)
            and progress.identity == identity
            and (stamps is None or progress.stamps == stamps)
            else None
        )
    if cached is not None and cached[0] == identity[1:]:
        result: tuple[dict[str, Any], dict[str, Any] | None] = cached[1]
        return result
    return None


class _PageBusyError(Exception):
    """A competing page owns this turn."""


def _select_path(state: RuntimeState, focus: _Focus) -> bool:
    # A slow path lookup may return after a newer page has already selected another file.
    ticket = state.session_outline_requests[focus.sequence]
    if ticket.observed is not None:
        focus.ended = ticket.observed
    for other in state.session_outline_slots.values():
        previous = other.focus
        if previous and (previous.harness, previous.sid) == (focus.harness, focus.sid):
            if previous.sequence > focus.sequence:
                return False
            other.focus = None
    return True


def _evict_idle(state: RuntimeState, capacity: int) -> None:
    while len(state.session_outline_slots) >= capacity > 0:
        idle = next(
            (key for key, value in state.session_outline_slots.items() if not value.lock.locked()),
            None,
        )
        if idle is None:
            break
        del state.session_outline_slots[idle]
        state.session_outlines.pop(idle, None)


def _claim(
    state: RuntimeState,
    request: _Request,
    capacity: int,
    focus: _Focus | None = None,
    expected: _Focus | None = None,
) -> tuple[_Lease | None, tuple[dict[str, Any], dict[str, Any] | None] | None]:
    with state.session_outline_lock:
        slot = state.session_outline_slots.get(request.key)
        if expected is not None and (
            slot is None
            or slot.focus is not expected
            or slot.identity != request.identity
            or not expected.ended
            or expected.stopping.is_set()
        ):
            return None, None
        if focus is not None and not _select_path(state, focus):
            return None, None
        if slot is None:
            _evict_idle(state, capacity)
            if capacity <= 0 or len(state.session_outline_slots) >= capacity:
                return None, None
            slot = _Slot(request.identity)
            state.session_outline_slots[request.key] = slot
        if slot.identity != request.identity:
            slot.generation += 1
            slot.identity = request.identity
            slot.focus = None
            slot.unconfirmed = False
            state.session_outlines.pop(request.key, None)
        if focus is not None:
            slot.focus = focus
        cached = state.session_outlines.get(request.key)
        if state.session_outline_active >= capacity or not slot.lock.acquire(blocking=False):
            if expected is not None:
                raise _PageBusyError
            return None, _matching_result(cached, request.identity, request.stamps)
        state.session_outline_active += 1
        return _Lease(slot, slot.generation, cached), None


def _publish(
    state: RuntimeState, request: _Request, lease: _Lease, cached: Any, *, confirmed: bool = True
) -> bool:
    with state.session_outline_lock:
        current = state.session_outline_slots.get(request.key)
        valid = (
            current is lease.slot
            and current.generation == lease.generation
            and current.identity == request.identity
        )
        if valid and cached is not None:
            lease.slot.unconfirmed = not confirmed
            state.session_outlines[request.key] = cached
        return valid


def _release(state: RuntimeState, lease: _Lease) -> None:
    with state.session_outline_lock:
        lease.slot.lock.release()
        state.session_outline_active -= 1


def _read_candidate(
    config: RuntimeConfig, request: _Request, cached: Any
) -> tuple[tuple[dict[str, Any], dict[str, Any] | None], Any]:
    previous = (
        cached
        if isinstance(cached, _FactGraph) and _matching_result(cached, request.identity) is not None
        else None
    )
    progress = previous.extras if previous and isinstance(previous.extras, _Progress) else None
    if (
        progress
        and progress.terminal
        and progress.stamps == request.stamps
        and not outline_streams.outline_recovers(
            request.path, request.sid, progress.checkpoint, request.stamps
        )
    ):
        return progress.result, previous
    return _advance_parent(config, request, previous)


def _bounds(config: RuntimeConfig) -> tuple[object, ...]:
    return (
        config.session_outline_max_bytes,
        config.session_outline_head_bytes,
        config.session_outline_max_seconds,
        config.session_outline_max_blocks,
        config.session_outline_highlights,
        tuple(
            (name, getattr(config, name))
            for name in config.__dataclass_fields__
            if name.startswith("session_summary_")
        ),
    )


def _status(
    config: RuntimeConfig, harness: str, sid: str, state: str, reason: str | None = None
) -> tuple[dict[str, Any], None]:
    answer = build(session_source.SourcePage(state, harness, sid), config)
    if reason is not None:
        answer["reason"] = reason
    return answer, None


def _unconfirmed(
    result: tuple[dict[str, Any], dict[str, Any] | None],
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    answer, plan = result
    coverage = answer.get("coverage")
    if not isinstance(coverage, dict):
        return result
    unread = list(coverage["unread"])
    marker = {"start_offset": 0, "end_offset": 0, "reason": "unconfirmed", "stream": "parent"}
    if marker not in unread:
        unread.append(marker)
    return {**answer, "coverage": {**coverage, "complete": False, "unread": unread}}, plan


def _owned_poll(
    config: RuntimeConfig, state: RuntimeState, request: _Request, lease: _Lease
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    try:
        result, candidate = _read_candidate(config, request, lease.cached)
        moved = False
        try:
            unchanged = (
                outline_streams._outline_finish_stamps(  # noqa: SLF001
                    request.path,
                    request.harness,
                    remaining=request.deadline - time.monotonic(),
                )
                == request.stamps
            )
            moved = not unchanged
        except OSError:
            unchanged = False
        except ValueError as error:
            if str(error) not in {"time", "outline_stream_limit"}:
                raise
            if str(error) == "time":
                # The read finished; only its confirmation ran out of time. The checkpoint is
                # kept, and a later poll resumes it, confirming under whatever stamps it sees.
                _publish(state, request, lease, candidate, confirmed=False)
            reason = (
                "outline_finish_stream_limit" if str(error) == "outline_stream_limit" else "time"
            )
            return _status(config, request.harness, request.sid, "unavailable", reason)
        if moved and candidate is not None:
            # The record moved while this refresh ran. Its progress is kept and published with
            # every stream unconfirmed, and the outline says so rather than calling itself whole.
            if not _publish(state, request, lease, candidate, confirmed=False):
                return _status(config, request.harness, request.sid, "stale")
            return _unconfirmed(result)
        if not unchanged or not _publish(state, request, lease, candidate):
            return _status(config, request.harness, request.sid, "stale")
        return result
    finally:
        _release(state, lease)


# One turn per admitted stream still leaves room for retries and multi-page records.
_FINISH_PASSES = 1024
_STALL_LIMIT = 3


@dataclass(slots=True)
class _Focus:
    harness: str
    sid: str
    stopping: threading.Event
    ended: bool
    sequence: int
    remaining: int = field(default_factory=lambda: _FINISH_PASSES)
    stalled: int = 0


@dataclass(slots=True)
class Ticket:
    session: tuple[str, str]
    sequence: int
    observed: bool | None = None


@contextmanager
def watch(state: RuntimeState, session: tuple[str, str] | None) -> Iterator[Ticket | None]:
    # A first request has no slot yet. Keep its board decisions only until the request exits.
    if session is None:
        yield None
        return
    with state.session_outline_lock:
        state.session_outline_sequence += 1
        ticket = Ticket(session, state.session_outline_sequence)
        state.session_outline_requests[ticket.sequence] = ticket
    try:
        yield ticket
    finally:
        with state.session_outline_lock:
            state.session_outline_requests.pop(ticket.sequence)


def observe_ends(
    config: RuntimeConfig, state: RuntimeState, rows: Iterable[Mapping[str, Any]]
) -> None:
    """A SessionEnd drives a collection even when the last browser stream has closed."""
    with state.session_outline_lock:
        watched = {
            (f.harness, f.sid)
            for slot in state.session_outline_slots.values()
            if (f := slot.focus) is not None
        }
        watched.update(t.session for t in state.session_outline_requests.values())
    if not watched:
        return
    observed = {
        (row["harness"], row["sid"]): bool(row.get("ended_at"))
        for row in rows
        if (row["harness"], row["sid"]) in watched
    }
    with state.session_outline_lock:
        for ticket in state.session_outline_requests.values():
            if ticket.session in observed:
                ticket.observed = observed[ticket.session]
        for slot in state.session_outline_slots.values():
            focus = slot.focus
            if focus is None or (focus.harness, focus.sid) not in observed:
                continue
            ended = observed[focus.harness, focus.sid]
            if ended and not focus.ended:
                focus.remaining = _FINISH_PASSES
                focus.stalled = 0
            focus.ended = ended
        _start_worker(config, state)


def _pending(state: RuntimeState) -> Iterator[tuple[str, _Focus]]:
    for key, slot in state.session_outline_slots.items():
        focus = slot.focus
        if not focus or not focus.ended or focus.stopping.is_set() or not focus.remaining:
            continue
        cached = state.session_outlines.get(key)
        if (
            isinstance(cached, _FactGraph)
            and isinstance(cached.extras, _Progress)
            and not cached.extras.terminal
        ) or slot.unconfirmed:
            yield key, focus


def _start_worker(config: RuntimeConfig, state: RuntimeState) -> None:
    # Called under the registry lock, including the handoff at worker exit.
    if state.session_outline_worker is None and any(_pending(state)):
        worker = threading.Thread(target=_finish, args=(config, state), daemon=True)
        state.session_outline_worker = worker
        try:
            worker.start()
        except RuntimeError:
            state.session_outline_worker = None


def _finish(config: RuntimeConfig, state: RuntimeState) -> None:
    try:
        _run_turns(config, state)
    finally:
        with state.session_outline_lock:
            if state.session_outline_worker is threading.current_thread():
                state.session_outline_worker = None


def _run_turns(config: RuntimeConfig, state: RuntimeState) -> None:
    while True:
        with state.session_outline_lock:
            turns = list(_pending(state))
            if not turns:
                state.session_outline_worker = None
                return
        for key, focus in turns:
            if not focus.stopping.wait(0.05):
                _take_turn(config, state, key, focus)


def _take_turn(config: RuntimeConfig, state: RuntimeState, key: str, focus: _Focus) -> None:
    with state.session_outline_lock:
        slot = state.session_outline_slots.get(key)
        if slot is None or slot.focus is not focus or not focus.ended:
            return
        cached = state.session_outlines.get(key)
        if not isinstance(cached, _FactGraph) or not isinstance(cached.extras, _Progress):
            return
        before = cached.extras.checkpoint
    try:
        for_session_with_plan(config, state, focus.harness, focus.sid, expected=focus)
    except _PageBusyError:
        # Contention costs a scheduled turn, but says nothing about record progress.
        with state.session_outline_lock:
            focus.remaining -= 1
        return
    except Exception:  # noqa: BLE001 - one unreadable record must not strand the others
        with state.session_outline_lock:
            focus.remaining = 0
        return
    with state.session_outline_lock:
        cached = state.session_outlines.get(key)
        after = cached.extras if isinstance(cached, _FactGraph) else None
    # Comparing a checkpoint can walk every helper. Keep it outside the registry lock.
    advanced = isinstance(after, _Progress) and after.checkpoint != before
    with state.session_outline_lock:
        focus.stalled = 0 if advanced else focus.stalled + 1
        focus.remaining = 0 if focus.stalled >= _STALL_LIMIT else focus.remaining - 1


def for_session_with_plan(
    config: RuntimeConfig,
    state: RuntimeState,
    harness: str,
    sid: str,
    *,
    stopping: threading.Event | None = None,
    ended: bool = False,
    expected: _Focus | None = None,
    ticket: Ticket | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Poll one bounded source generation; registry locks never cover source or projection work."""
    registration = (
        watch(state, (harness, sid))
        if stopping is not None and ticket is None
        else nullcontext(ticket)
    )
    with registration as pending:
        sequence = pending.sequence if pending else 0
        focus = _Focus(harness, sid, stopping, ended, sequence) if stopping is not None else None
        return _poll(config, state, harness, sid, focus, expected)


def _poll(
    config: RuntimeConfig,
    state: RuntimeState,
    harness: str,
    sid: str,
    focus: _Focus | None,
    expected: _Focus | None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    supported = harness in session_source.HARNESSES
    path = transcript_lookup.resolve_transcript(config, state, harness, sid) if supported else None
    if path is None:
        return _status(config, harness, sid, "unavailable" if supported else "unsupported")
    # After the lookup: it globs thousands of transcripts (26 ms measured on 9,642 files) and
    # is no part of the outline's own work.
    deadline = time.monotonic() + config.session_outline_max_seconds
    try:
        stamps = outline_streams._outline_stamps(path, harness, deadline=deadline)  # noqa: SLF001
    except ValueError as error:
        if str(error) not in {"time", "outline_stream_limit"}:
            raise
        return _status(config, harness, sid, "unavailable", str(error))
    except OSError:
        return _status(config, harness, sid, "unavailable")
    key = f"{os.path.abspath(path)}\0{harness}\0{sid}"
    # The identity names the session and the bounds only. Stamps live in the checkpoint, per
    # stream, so a changed record resumes or restarts instead of dropping what was read.
    identity = (key, _bounds(config))
    if _measure_facts(identity, _SLOT_LIMITS) is None:
        return _status(config, harness, sid, "unavailable", "outline_state_limit")
    request = _Request(path, harness, sid, key, identity, stamps, deadline)
    lease, accepted = _claim(
        state, request, min(config.session_outline_cache_limit, _MAX_ACTIVE), focus, expected
    )
    if lease is None:
        return (
            accepted
            if accepted is not None
            else _status(config, harness, sid, "unavailable", "outline_busy")
        )
    result = _owned_poll(config, state, request, lease)
    if focus is not None:
        with state.session_outline_lock:
            _start_worker(config, state)
    return result
