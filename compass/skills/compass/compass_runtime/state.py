"""Mutable process state owned by one Compass runtime."""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, NamedTuple, TypedDict

from compass_runtime import asks as runtime_asks
from compass_runtime import git_status as runtime_git_status
from compass_runtime import snapshot as runtime_snapshot
from compass_runtime import stream as runtime_stream

if TYPE_CHECKING:
    import os
    from _thread import LockType
    from array import array

    from compass_runtime.config import RuntimeConfig
    from compass_runtime.helper_states import HelperLog
    from compass_runtime.plan.tracker_refresh import TrackerRefresh
    from compass_runtime.row_progress import Memo


class UsageFetchEntry(TypedDict):
    ts: float
    entries: list[dict[str, Any]]


CodexOwner = tuple[int, int, str, str, bool]
CodexStamp = tuple[int, int, int, int, int]
CodexHeads = dict[str, tuple[CodexStamp, dict[str, Any]]]
SubagentTreeStamp = dict[str, tuple[int, int, int, int] | None]


class CodexKey(NamedTuple):
    stamp: CodexStamp
    owner: CodexOwner | None


def codex_stamp(info: os.stat_result) -> CodexStamp:
    # An in-place rewrite can restore size and mtime. Change time belongs
    # to this read, not the owner, which survives ordinary appends.
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _plan_trackers(state_home: str) -> TrackerRefresh:
    # The tracker commands use io, which imports state before any runtime exists.
    from compass_runtime.plan.tracker_refresh import TrackerRefresh  # noqa: PLC0415

    return TrackerRefresh(state_home=state_home)


@dataclass
class RuntimeState:
    config: RuntimeConfig
    server_started: float
    # The published responses live here rather than on the Application, exactly
    # where the memo they replace lived. Two applications over one state must
    # share one scan: that single-flight property is what stops concurrent tabs
    # stampeding a cold entry, and it is a property of the runtime, not of the
    # object that happens to serve a request.
    snapshot: runtime_snapshot.Snapshot = field(init=False)
    # Connected SSE clients, owned here for the same reason the snapshot is:
    # they belong to the runtime, not to whichever object serves a request.
    streams: runtime_stream.StreamRegistry = field(init=False)
    # Outstanding questions a session asked, owned here for the reason the
    # streams are: they belong to the runtime, not to whichever object serves a
    # request. No `ask_lock` beside this one -- the registry owns its own, and a
    # second lock at this level would only invite a caller to hold the wrong one.
    asks: runtime_asks.AskRegistry = field(init=False)
    hook_lock: LockType = field(default_factory=threading.Lock)
    reach_lock: LockType = field(default_factory=threading.Lock)
    reach_worker: threading.Thread | None = field(default=None, repr=False)
    last_reach_time: float = 0.0
    last_reach_counts: tuple[int, int] | None = None
    reach_zero_generation: int = 0
    cache_lock: LockType = field(default_factory=threading.Lock)
    scanner_lock: LockType = field(default_factory=threading.Lock)
    semantic_history_lock: LockType = field(default_factory=threading.Lock)
    # `semantic_history.mark_for`'s parse of the history file, keyed by the file's stat; held
    # under `semantic_history_lock`.
    semantic_history_marks: dict[str, Any] = field(default_factory=dict)
    # The history file's texts that masking left unchanged, so a request's several reads of the
    # file mask each one once. A text masking changed is never here, and neither is one the file
    # does not hold: a failed read empties it. Held under `semantic_history_lock`.
    semantic_history_clean: set[str] = field(default_factory=set, repr=False)
    # Named for the memo it used to guard, and still doing that memo's real job:
    # held across collection so concurrent readers share one filesystem and
    # SQLite scan. The published bytes moved to `snapshot`, which has its own
    # lock and never holds it across a collection or a socket write.
    collect_memo_lock: LockType = field(default_factory=threading.Lock)
    hook_notifications: dict[str, dict[str, Any]] = field(default_factory=dict)
    last_popup: dict[str, float] = field(default_factory=dict)
    last_popup_message: dict[str, tuple[str, float]] = field(default_factory=dict)
    last_session_state: dict[str, str] = field(default_factory=dict)
    hook_generation: dict[str, int] = field(default_factory=dict)
    store_errors: dict[str, str] = field(default_factory=dict)
    plan_trackers: TrackerRefresh = field(init=False)
    # Plan file dates use the same lock and a smaller cap because they hold a time per line.
    plan_blame_cache: dict[tuple[str, str, str, str], array[int]] = field(default_factory=dict)
    metadata_cache: dict[str, dict[str, Any]] = field(default_factory=dict)
    # One listing, replaced as a unit. A rotating cache evicts the next
    # rollout in scan order on every miss once a store outgrows it.
    codex_heads: CodexHeads = field(default_factory=dict)
    claude_transcript_owners: dict[str, str | None] | None = None
    claude_transcript_collisions: frozenset[str] = frozenset()
    # Claude short ids with a Live monitor lease, replaced whole by the lease table on each change,
    # so the transcript owner map keeps their history (`collectors.claude.retained_keys`).
    claude_lease_sids: frozenset[str] = frozenset()
    claude_title_cache: dict[str, tuple[int, int, str | None]] = field(default_factory=dict)
    claude_user_event_cache: dict[str, tuple[int, int, str | None]] = field(default_factory=dict)
    # One message index per transcript (`entry_numbers.MessageIndex`), keyed by its path, harness
    # and session. Typed `Any` because `state` imports no module that could name it without a cycle.
    entry_indexes: dict[str, Any] = field(default_factory=dict)
    entry_index_lock: LockType = field(default_factory=threading.Lock)
    # Focused drift views only: content digests retain no record bytes, bounded per application.
    drift_view_cache: dict[str, dict[str, Any]] = field(default_factory=dict)
    drift_view_lock: LockType = field(default_factory=threading.Lock)
    row_progress: dict[tuple[str, str], Memo] = field(default_factory=dict)
    row_progress_lock: LockType = field(default_factory=threading.Lock)
    session_outlines: dict[str, Any] = field(default_factory=dict)
    # Registry exchanges only; each outline slot owns its work outside this lock.
    session_outline_lock: LockType = field(default_factory=threading.Lock)
    session_outline_slots: dict[str, Any] = field(default_factory=dict)
    session_outline_sequence: int = 0
    session_outline_requests: dict[int, Any] = field(default_factory=dict)
    session_outline_active: int = 0
    session_outline_worker: threading.Thread | None = None
    # "harness:sid" -> the latest summary job this process knows, bounded by max_cache_entries.
    summary_jobs: dict[str, Any] = field(default_factory=dict)
    # (harness, sid) -> (source stamps and stored record identity, out-of-date report).
    summary_freshness: dict[tuple[str, str], Any] = field(default_factory=dict)
    summary_freshness_lock: LockType = field(default_factory=threading.Lock)
    transcript_user_cache: dict[
        tuple[str, str, str], tuple[tuple[int, int, int, int], list[dict[str, Any]]]
    ] = field(default_factory=dict)
    # transcript path -> ((mtime_ns, size), the published instruction reading).
    # Both are `bounded_put` at `config.max_cache_entries`, like every cache
    # above them.
    #
    # What these do NOT do is spare a live session: the key moves on every event,
    # and a live session is the whole point of the field. They pay for the
    # opposite case — an idle or `?all=1` row re-read on each refresh, where the
    # walk is over a file that stopped changing — and that is the population
    # where the walk is long, because it reaches back through a finished turn.
    codex_instruction_cache: dict[str, tuple[CodexKey, dict[str, Any]]] = field(
        default_factory=dict
    )
    claude_instruction_cache: dict[str, tuple[int, int, dict[str, Any] | None]] = field(
        default_factory=dict
    )
    # Same key and the same reasoning as `codex_instruction_cache` above, and a
    # separate entry rather than a key inside it: the plan walk stops at the
    # newest `update_plan` and the instruction walk at the newest prompt, so one
    # of them reaching its record says nothing about how far the other must go.
    codex_plan_cache: dict[str, tuple[CodexKey, list[dict[str, Any]]]] = field(default_factory=dict)
    # Same key and lock as the two caches above, for a read duplicated WITHIN
    # one cycle rather than across cycles: `Application.collect` calls
    # `spec.collect` and then `spec.usage` back to back, and Codex's two readers
    # overlap on any rollout that is both active and among the eight newest.
    # Only those files are ever analyzed, so the live entry count is the active
    # sessions plus at most eight and never approaches `max_cache_entries`.
    codex_analysis_cache: dict[str, tuple[CodexKey, dict[str, Any]]] = field(default_factory=dict)
    # transcript -> (directory mtimes, subagent transcript paths). Collection
    # prunes missing transcripts. FIFO would rescan every tree in a stable walk
    # over the limit, including workers that can reactivate archived parents.
    claude_subagent_index: dict[str, tuple[SubagentTreeStamp, list[str]]] = field(
        default_factory=dict
    )
    # (rollout path, the bounds a read depends on) -> (stamps of the root and every child, the
    # read), for `CODEX_CHECK_CACHE_SEC`.
    codex_check_cache: ExpiringCache = field(
        default_factory=lambda: ExpiringCache(CODEX_CHECK_CACHE_ENTRIES, CODEX_CHECK_CACHE_SEC)
    )
    # (the store directories' mtimes, every child rollout by its root's session id), so a collect
    # and a press list no store per session. See `transcript_lookup.codex_child_rollouts`.
    codex_child_index: tuple[tuple[Any, ...], dict[str, list[str]]] | None = None
    # What each rollout's head said when the index last read it: the root session id a child names,
    # or "" for a root. A head is written once, so a rebuild reads only the heads it has not read.
    codex_child_owners: dict[str, str] = field(default_factory=dict)
    delegated_work_cache: dict[
        str, tuple[tuple[tuple[str, int, int], ...], list[dict[str, Any]], bool, float]
    ] = field(default_factory=dict)
    # A folder's `origin`, so a session holding a CI poll starts no git on a collect or a live
    # replay that finds its repository unchanged (`ci_read.folder_remote`).
    ci_remotes: runtime_git_status.StampCache = field(default_factory=runtime_git_status.StampCache)
    cwd_cache: dict[str, str] = field(default_factory=dict)
    pi_scan: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Kimi Code `wire.jsonl` path -> what has been read of it and where the next read starts.
    kimi_scan: dict[str, Any] = field(default_factory=dict)
    # Qwen Code session id -> the process seen alive behind its open question.
    qwen_askers: dict[str, Any] = field(default_factory=dict)
    turn_scan: dict[str, Any] = field(default_factory=dict)
    agent_class_cache: dict[str, tuple[bool, str, str]] = field(default_factory=dict)
    # path -> ((mtime_ns, size), has a conversation). True is final because a
    # transcript only appends; False is re-read once the stat moves (DRC-4645).
    conversation_cache: dict[str, tuple[tuple[int, int], bool]] = field(default_factory=dict)
    spacedock_role_cache: dict[str, str] = field(default_factory=dict)
    # path -> ((mtime_ns, size), the start stamp or None). It joined the two
    # above when DRC-4344 widened the published roster past the freshness gate:
    # the roster then re-read a head per child and per grandchild on every
    # collection, measured at 170 reads a pass for a roster 91% inactive.
    # Stat-keyed rather than path-keyed, unlike `agent_class_cache` beside it,
    # because a start stamp is fixed only once the file HAS one -- a teammate
    # parked before its first turn has none, and that null is exactly the answer
    # worth remembering. Path-keying forced the null to be recomputed forever.
    agent_start_cache: dict[str, tuple[tuple[int, int], float | None]] = field(default_factory=dict)
    # helper transcript -> its log as read so far, extended by the bytes it gained. See
    # `helper_states.read_log`.
    helper_log_cache: dict[str, HelperLog] = field(default_factory=dict)
    # helper id -> when its stop hook last reported it stopped.
    helper_stops: dict[str, float] = field(default_factory=dict)
    # session -> what keeps it Working past its own stop: each helper transcript with a command
    # open, or "" for its background tasks, and when that stops counting.
    work_leases: dict[str, dict[str, float]] = field(default_factory=dict)
    spacedock_boot_cache: dict[str, tuple[list[dict[str, Any]], int]] = field(default_factory=dict)
    spacedock_workflow_cache: dict[tuple[str, int, int, int, int, int], dict[str, Any] | None] = (
        field(default_factory=dict)
    )
    # Canonical project root -> (observation time, detached discovery result).
    # The command is bounded, but it is still a subprocess; one project-context
    # poll must not spawn it again while its project declaration has not aged
    # past the short observation floor.
    spacedock_discovery_cache: dict[str, tuple[float, dict[str, Any]]] = field(default_factory=dict)
    spacedock_entity_cache: dict[tuple[str, int, int], str] = field(default_factory=dict)
    cursor_metadata_cache: dict[str, tuple[float, str | None, str]] = field(default_factory=dict)
    # The quota fetch. One cache entry per vendor key, stamped with the fetch
    # time so the five-minute floor is a comparison, and one in-flight marker
    # per vendor so a slow request cannot stack a second behind it. Guarded by
    # usage_fetch_lock, never cache_lock: the fetch thread holds its lock
    # across a cache write only, and must not contend with collectors.
    usage_fetch_lock: LockType = field(default_factory=threading.Lock)
    usage_fetch_cache: dict[str, UsageFetchEntry] = field(default_factory=dict)
    usage_fetch_inflight: set[str] = field(default_factory=set)
    # Receipts pushed in by a harness's own status-line command, keyed the same
    # way and guarded by the same lock: one cache, two ways to fill it. In
    # memory only, so Compass's two written paths are unchanged.
    usage_receipts: dict[str, UsageFetchEntry] = field(default_factory=dict)
    # Successive quota readings per vendor window, keyed "<harness>:<slot>", for
    # the recent-pace figure. One ring per key rather than one shared ring, and
    # that is the load-bearing part: `POST /api/usage` has no rate limit, so a
    # harness pushing receipts in a loop would evict the fetched Claude samples
    # the pace exists to read. Each ring is created with its bound on first
    # append, where `config` is in scope. Guarded by `usage_fetch_lock`, the same
    # lock the two caches these are derived from already use.
    usage_samples: dict[str, deque[tuple[float, int]]] = field(default_factory=dict)
    # State disputes: an overlay overruling a collector that had found a wait.
    # A running total that never resets, so a machine can report "this happened
    # 40 times" long after the ring has turned over, plus the ring itself. The
    # lock is its own for the reason `usage_fetch_lock` is: this is written
    # inside a collection and read by a request handler, and neither should wait
    # on the other's cache work.
    # The sessions the reader marked handled, as this process last read them off
    # disk. `None` means no collection has run yet, which is not the same claim
    # as "nothing is cleared": the notification path can fire first, and an empty
    # tuple there would raise a popup for a session already handled.
    #
    # Its own lock, for the reason `dispute_lock` has one: it is written by a
    # request handler and read inside a collection, and neither should wait on the
    # other's cache work. The file, not this tuple, is the record — a second
    # dashboard's write is picked up by the next `dismissals.refresh`.
    tripwire_lock: LockType = field(default_factory=threading.Lock)
    tripwire_memory: dict[str, Any] = field(default_factory=dict)
    dismissal_lock: LockType = field(default_factory=threading.Lock)
    dismissals: tuple[dict[str, Any], ...] | None = None
    # The reader's typed goal and expected output per session. Its own lock for
    # `dismissal_lock`'s reason, and `None` distinguishes "not loaded yet" from
    # "nobody has annotated anything", which the render treats differently: the
    # first is unknown and the second is an absence with a reason.
    annotation_lock: LockType = field(default_factory=threading.Lock)
    annotations: tuple[dict[str, Any], ...] | None = None
    # Whether the last read of the annotation store could read it whole. False
    # means a file exists this build cannot read, which the board says rather
    # than showing every session as one nobody typed against.
    annotations_trusted: bool = True
    annotation_repair_warning: bytes | None = None
    # The (harness, sid) keys whose entries the last read refused and kept raw.
    # Only recognized revisions with invalid numbers justify damage advice.
    annotations_held: frozenset[tuple[str, str]] = frozenset()
    annotations_damaged: frozenset[tuple[str, str]] = frozenset()
    # Board evidence, independent of which notes a store refresh can parse.
    codex_collisions: frozenset[str] = frozenset()
    codex_conflict_paths: dict[str, dict[str, set[str]]] = field(default_factory=dict)
    codex_note_paths: dict[str, str] = field(default_factory=dict)
    codex_note_witnesses: frozenset[tuple[str, str]] = frozenset()
    codex_scan_generation: int = 0
    codex_unverified: frozenset[str] = frozenset()
    codex_undeclared: frozenset[str] = frozenset()
    # Only the Claude keys held for lack of ownership proof get an identity warning.
    annotations_unproven: frozenset[str] = frozenset()
    # When a dashboard tab last reported a working notification lane in itself,
    # under
    # [DEC-19](docs/design-reading-a-session.md#dec-19-the-page-may-report-a-lane-never-a-delivery).
    # One float for the whole board and never a session: the page
    # may report that a lane EXISTS and may never report a delivery, so there is
    # nothing here to key by session.
    #
    # In memory, unlike the delivery record beside it, and the difference is the
    # claim each one makes. A delivery outcome is a fact about a raise that
    # happened and must survive a restart. This is a fact about a tab that was
    # open, and a restarted server has no open tabs it knows of; the page
    # re-reports when the payload disagrees with what it can see, so the truth
    # comes back rather than being remembered wrongly.
    lane_lock: LockType = field(default_factory=threading.Lock)
    lane_reported_at: float = 0.0
    # The unasked reading lane. `unasked_seen` is the last state each row was
    # observed in, which is what makes an evaluation fire on a CHANGE rather
    # than per collection; `unasked_inflight` holds the board's one reading slot;
    # `unasked_last` is the per-session floor a cap is not.
    #
    # In memory and bounded like the caches above, which is right for all three:
    # a restart means the board has observed nothing yet, and the first
    # collection after one must not read as a transition on every row. The
    # DEPARTURES survive a restart, in `departures.py`, because they are what
    # the reader came back for.
    unasked_lock: LockType = field(default_factory=threading.Lock)
    unasked_seen: dict[str, str] = field(default_factory=dict)
    unasked_inflight: set[str] = field(default_factory=set)
    unasked_last: dict[str, float] = field(default_factory=dict)
    dispute_lock: LockType = field(default_factory=threading.Lock)
    dispute_total: int = 0
    disputes: deque[dict[str, Any]] = field(default_factory=deque)
    # The open episode per session: its shape, and the record to update in place
    # while it lasts. Without this a standing disagreement writes one record per
    # collection, so a single 90-second one fills the ring and `dispute_total`
    # counts polls rather than faults.
    dispute_episodes: dict[tuple[str, str], tuple[tuple[str, str, int], dict[str, Any]]] = field(
        default_factory=dict
    )

    def codex_key(self, path: str, info: os.stat_result) -> CodexKey:
        stamp = codex_stamp(info)
        with self.cache_lock:
            head = self.codex_heads.get(path)
        return CodexKey(stamp, head[1].get("owner") if head and head[0] == stamp else None)

    def __post_init__(self) -> None:
        # Built here rather than by a default_factory because they need fields of
        # this same dataclass: the snapshot needs `server_started`, and the
        # dispute ring needs its bound from `config`.
        self.snapshot = runtime_snapshot.Snapshot(server_started=self.server_started)
        self.streams = runtime_stream.StreamRegistry()
        self.asks = runtime_asks.AskRegistry()
        self.plan_trackers = _plan_trackers(self.config.state_home)
        self.disputes = deque(self.disputes, maxlen=self.config.dispute_log_max)


def build_runtime_state(config: RuntimeConfig, *, started: float) -> RuntimeState:
    return RuntimeState(config=config, server_started=started)


# A Codex session's check read is kept while the rollout and every child's stat are unchanged, and
# at most this long: the read also depends on the work tree (a declared script), the reader's
# listed commands and the folder's remote, none of which a rollout stat can see. 64 entries because
# a held read keeps up to a listing's worth of 64 KiB output tails, and only analysis sessions read.
CODEX_CHECK_CACHE_SEC = 30.0
CODEX_CHECK_CACHE_ENTRIES = 64


class ExpiringCache:
    """A small keyed cache whose entries carry a stamp and a deadline, under its own lock.

    `get` returns a value only for the stamp it was put under and before its deadline, and drops
    an entry it finds expired. `put` first sweeps every expired entry, so what a held value
    outlives its deadline by is the gap to the next read or put, never an eviction at the limit.
    Its own lock and not `RuntimeState.cache_lock`, because a field default cannot see that lock
    and the read it guards is long: it never holds either while reading.
    """

    def __init__(self, limit: int, ttl: float) -> None:
        self._limit = max(1, limit)
        self._ttl = ttl
        self._lock = threading.Lock()
        self._held: dict[Any, tuple[Any, float, Any]] = {}

    def __len__(self) -> int:
        with self._lock:
            return len(self._held)

    def get(self, key: Any, stamp: Any, now: float) -> tuple[bool, Any]:
        with self._lock:
            held = self._held.get(key)
            if held is not None and now >= held[1]:
                del self._held[key]
                held = None
            if held is not None and held[0] == stamp:
                return True, held[2]
        return False, None

    def put(self, key: Any, stamp: Any, value: Any, now: float) -> None:
        with self._lock:
            for expired in [k for k, held in self._held.items() if now >= held[1]]:
                del self._held[expired]
            bounded_put(self._held, key, (stamp, now + self._ttl, value), limit=self._limit)


def bounded_put(
    cache: dict[Any, Any],
    key: Any,
    value: Any,
    *,
    limit: int,
) -> None:
    if key not in cache and len(cache) >= limit:
        cache.pop(next(iter(cache)))
    cache[key] = value
