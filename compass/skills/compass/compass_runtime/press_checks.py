"""The checks and delegated work a press reads, whichever harness ran the session."""

from __future__ import annotations

import dataclasses
import os
from typing import TYPE_CHECKING, Any

from . import (
    claude_checks,
    codex_checks,
    frozen_facts,
    records,
    tool_entries,
    tool_tally,
    transcript_lookup,
    transcript_words,
)
from . import sessions as runtime_sessions
from . import state as runtime_state

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from . import git_status
    from .config import RuntimeConfig
    from .state import RuntimeState


def claude_check_press(
    config: RuntimeConfig,
    transcript_path: str,
    *,
    max_bytes: int | None = None,
    goal_texts: Iterable[str] = (),
    remotes: git_status.StampCache | None = None,
) -> tool_entries.PressChecks:
    """The output tails, later-command flags and incomplete-read flags a press
    may carry, keyed by the call's record id and check line, and the record
    id and time of each pass and write.

    Read again at the press rather than published: the owner ruled that the
    model sees each check's redacted tail (DRC-4677, Q1), and it stays off the
    fact, the page and history, so only a reading the reader allowed tool
    output for ever holds it. The same scan and bounds as
    `claude_tool_reports`, so both belong to the run that fact lists.
    """
    tally = claude_checks._claude_tally(  # noqa: SLF001
        config, transcript_path, max_bytes=max_bytes, goal_texts=goal_texts, remotes=remotes
    )
    return tool_tally._press(tally)  # noqa: SLF001


def claude_check_tails(
    config: RuntimeConfig, transcript_path: str, *, max_bytes: int | None = None
) -> dict[str, str]:
    """The output tails `claude_check_press` reads, alone."""
    return claude_check_press(config, transcript_path, max_bytes=max_bytes).tails


def scan_of(context: dict[str, Any], harness: str, sid: str) -> dict[str, Any]:
    """The full-scan metadata for this session, beside its bounded fact ledger."""
    work = (context.get("sources") or {}).get("work") or {}
    scans = work.get("tool_reports") if isinstance(work, dict) else None
    return next(
        (
            s
            for s in (scans if isinstance(scans, list) else [])
            if isinstance(s, dict) and s.get("harness") == harness and s.get("sid") == sid
        ),
        {},
    )


def command_counts_of(context: dict[str, Any], harness: str, sid: str) -> dict[str, Any]:
    """Session counts from the scan that produced the listing, including any gaps."""
    scan = scan_of(context, harness, sid)
    counts: dict[str, Any] = {
        k: scan[k]
        for k in ("other_commands", "read_only_commands", "work_commands", "work_results")
        if k in scan
    }
    if (
        scan.get("reads_from") is not None
        or scan.get("parent_failed")
        or scan.get("subagent_transcripts_unread")
        or scan.get("unread_calls")
    ):
        # Seeing none in a partial scan cannot establish a session total of zero.
        for total, subset in (
            ("other_commands", "read_only_commands"),
            ("work_commands", "work_results"),
        ):
            if counts.get(total) == 0:
                counts.pop(total)
                counts.pop(subset, None)
        if counts:
            counts[records.COMMANDS_FLOOR_KEY] = True
    return counts


def helper_counts_of(context: dict[str, Any], harness: str, sid: str) -> dict[str, Any]:
    """How many helper records this session's scan read and left unread, or nothing.

    The cutoff names them (`reading_prompt._helpers_note`), so a reader of a session that launched
    helpers learns whether their checks and writes are in the counts (#1411).
    """
    scan = scan_of(context, harness, sid)
    return {
        k: scan[k]
        for k in ("subagent_transcripts", "subagent_transcripts_unread", "ambiguous_parent")
        if k in scan
    }


def session_tail_coverage(
    config: RuntimeConfig,
    state: RuntimeState,
    harness: str,
    sid: str,
    *,
    expected_stamp: tuple[int, int, int, int] | None = None,
) -> dict[str, Any]:
    """`transcript_tail_coverage` for one session's transcript, found as `collect` finds it.

    `expected_stamp` is the stamp taken before the facts were collected. A transcript that grew
    since then is not the file the facts and counts came from, so its coverage is unknown. With no
    stamp given, the file's own is used, which only guards a change during this one read.
    """
    transcript = transcript_lookup.resolve_transcript(config, state, harness, sid) or ""
    stamp = expected_stamp or transcript_words.transcript_stamp(transcript)
    return (
        transcript_words.transcript_tail_coverage(config, transcript, expected_stamp=stamp)
        if stamp
        else {}
    )


def press_checks(
    config: RuntimeConfig,
    state: RuntimeState,
    harness: str,
    sid: str,
    goal_texts: Iterable[str] = (),
    scan_bytes: int | None = None,
    *,
    bound_path: str | None = None,
) -> tool_entries.PressChecks:
    """`claude_check_press` or `codex_check_press` for one session, found as `collect` finds it;
    empty elsewhere.

    `goal_texts` are the session's own, as `goal_texts_of` reads them from its row, so a CI poll
    is bound here exactly as the published fact bound it. With none, a poll naming a pull request
    is unbound and its output is withheld.
    """
    transcript_path = (
        (
            bound_path
            if bound_path is not None
            else transcript_lookup.resolve_transcript(config, state, harness, sid)
        )
        if harness in ("claude", "codex")
        else None
    )
    if not transcript_path:
        return tool_entries.PressChecks({}, frozenset())
    if scan_bytes:
        # The bound the press's own listing read under, so the tails belong to the checks it lists.
        config = dataclasses.replace(config, turn_scan_max_bytes=scan_bytes)
    if harness == "codex":
        return codex_checks.codex_check_press(
            config,
            transcript_path,
            goal_texts=goal_texts,
            remotes=state.ci_remotes,
            child_paths=transcript_lookup.codex_child_rollouts(config, state, transcript_path),
            cache=state.codex_check_cache,
        )
    return claude_check_press(
        config, transcript_path, goal_texts=goal_texts, remotes=state.ci_remotes
    )


def local_helpers(
    config: RuntimeConfig,
    state: RuntimeState,
    row: Mapping[str, Any],
    facts: Sequence[Any],
    lines: Sequence[str],
    *,
    path: str | None = None,
    scan_bytes: int | None = None,
) -> dict[str, str]:
    harness, sid = str(row.get("harness")), str(row.get("sid"))
    if (
        harness not in ("claude", "codex")
        or not any(map(claude_checks._activity, lines))  # noqa: SLF001
        or not any(isinstance(f, dict) and f.get("subject") == "helper" for f in facts)
    ):
        return {}
    path = path or transcript_lookup.resolve_transcript(config, state, harness, sid)
    if not path:
        return {}
    if scan_bytes:
        config = dataclasses.replace(config, turn_scan_max_bytes=scan_bytes)
    goals = frozen_facts.goal_texts_of(row)
    tally = (
        claude_checks._claude_tally(config, path, goal_texts=goals, remotes=state.ci_remotes)  # noqa: SLF001
        if harness == "claude"
        else codex_checks._codex_tally(  # noqa: SLF001
            config,
            path,
            goal_texts=goals,
            remotes=state.ci_remotes,
            child_paths=transcript_lookup.codex_child_rollouts(config, state, path),
        )
    )
    return claude_checks.helper_matches(tally, sid, lines, facts) if tally else {}


def _delegated_tally(
    config: RuntimeConfig, transcript_path: str, paths: Sequence[str]
) -> tool_tally._ToolReportTally:
    scan = claude_checks._live_check_scan(  # noqa: SLF001
        config, transcript_path, child_paths=paths, launches_only=True
    )
    session_id = os.path.basename(transcript_path).removesuffix(".jsonl")
    # Calls, acknowledgements, completion pairing and turn boundaries must all
    # share the parent's native identity before they can earn a Stop exception.
    parent = [
        row
        for row in scan.parent
        if row.get("sessionId") == session_id and row.get("isSidechain") is not True
    ]
    return claude_checks._tally_from_scan(scan._replace(parent=parent), launches_only=True)  # noqa: SLF001


def delegated_work_status(
    config: RuntimeConfig,
    transcript_path: str | None,
    *,
    own_activity: float,
    now: float,
    state: RuntimeState | None = None,
    child_paths: Sequence[str] | None = None,
) -> tuple[dict[str, Any], float | None, int]:
    """Published counts and times, plus current-turn background task evidence.

    The collector's activity cap must start at that launch, not at a newer
    completed launch or a child's most recent write. Reuse this cached pairing
    so state and delegated counts cannot disagree about a completion.

    [DEC-23](docs/design-reading-a-session.md#amended-2026-10-04-owner-delegated-launches)
    """
    launches: list[dict[str, Any]] = []
    partial = False
    last_turn_floor = 0.0
    if transcript_path:
        stamps: list[tuple[str, int, int]] = []
        paths = claude_checks._admitted_subagent_paths(transcript_path, child_paths)  # noqa: SLF001
        for path in [transcript_path, *paths]:
            try:
                stat_result = os.stat(path)
                stamps.append((path, stat_result.st_size, stat_result.st_mtime_ns))
            except OSError:
                stamps.append((path, -1, -1))
        stamp = tuple(stamps)
        hit = None
        if state is not None:
            with state.cache_lock:
                hit = state.delegated_work_cache.get(transcript_path)
        if hit is not None and hit[0] == stamp:
            launches, partial, last_turn_floor = hit[1:]
        else:
            tally = _delegated_tally(config, transcript_path, paths)
            launches = []
            for call_id, launch in tally.launches.items():
                if call_id in tally.unwatched_calls:
                    continue
                result = tally.results.get(tool_entries._launch_record_id(call_id, "parent"))  # noqa: SLF001
                launches.append(
                    {
                        **launch,
                        "explicit_background": call_id in tally.explicit_background_calls,
                        "acknowledged": result is not None
                        and result.block.get("is_error") is not True,
                    }
                )
            partial = tally.reads_from is not None or tally.parent_failed
            last_turn_floor = tally.last_turn_floor
            if state is not None:
                with state.cache_lock:
                    runtime_state.bounded_put(
                        state.delegated_work_cache,
                        transcript_path,
                        (stamp, launches, partial, last_turn_floor),
                        limit=config.max_cache_entries,
                    )
    unpaired = [
        row for row in launches if row["completed_at"] is None and not row.get("worker_kind")
    ]
    latest = max((row["at"] for row in launches), default=None)
    activity = max((row["last_activity_at"] for row in unpaired), default=None)
    last_turn_launch = any(row["at"] >= last_turn_floor for row in unpaired)
    quiet = max(activity, own_activity) if activity is not None and last_turn_launch else None
    published = {
        "delegated_launches": sum(row["count"] for row in launches)
        if transcript_path and (launches or not partial)
        else None,
        "delegated_unpaired": sum(row["count"] for row in unpaired)
        if transcript_path and (launches or not partial)
        else None,
        "delegated_latest_launch_at": latest,
        "delegated_last_activity_at": activity,
        "delegated_quiet_since": quiet if quiet is not None and now - quiet >= 30 * 60 else None,
        "delegated_visibility": (
            "not-recorded"
            if transcript_path is None
            else "partial"
            if partial
            else "unattributed"
            if any(not row["activity_seen"] for row in unpaired)
            else "linked"
            if unpaired
            else "recorded"
        ),
    }

    # Explicit Bash background tasks share the measured notification completion join.
    # Shell `&` lists and auto-backgrounded calls do not earn the parent Stop exception.
    waiting = [
        row
        for row in unpaired
        if row["at"] >= last_turn_floor
        and row["acknowledged"]
        and (
            row["source"] in {"Claude Agent call", "Claude Task call"}
            or (row["source"] == "Claude Bash call" and row.get("explicit_background") is True)
        )
        and runtime_sessions.is_fresh(config, now, row["at"], config.claude_tool_in_flight_max_sec)
    ]
    return (
        published,
        max((row["at"] for row in waiting), default=None),
        sum(row["count"] for row in waiting),
    )


def delegated_work_published(
    config: RuntimeConfig,
    transcript_path: str | None,
    *,
    own_activity: float,
    now: float,
    state: RuntimeState | None = None,
    child_paths: Sequence[str] | None = None,
) -> dict[str, Any]:
    published, _newest_unpaired, _waiting_count = delegated_work_status(
        config,
        transcript_path,
        own_activity=own_activity,
        now=now,
        state=state,
        child_paths=child_paths,
    )
    return published
