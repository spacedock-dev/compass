"""The one reading slot per session, and the jobs that hold it, under one lock."""

from __future__ import annotations

import json
import re
import secrets
import threading
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from . import reading_long_progress, supervise

if TYPE_CHECKING:
    from . import reading_policy
    from .config import RuntimeConfig


# The phases a reading job publishes, in the order they happen: background
# analysis in docs/design-reading-a-session.md names these three.
# Each starts at a real point in the work rather than on a timer: preparing at
# the press, waiting when the CLI exists, checking when its reply arrived.
PHASE_PREPARING = "preparing"
PHASE_WAITING = "waiting"
PHASE_CHECKING = "checking"
PHASES = (PHASE_PREPARING, PHASE_WAITING, PHASE_CHECKING)

_FLIGHT_LOCK = threading.Lock()
_IN_FLIGHT: set[tuple[str, str]] = set()


def claim(config: RuntimeConfig, session_key: str) -> bool:
    """Take the one reading slot for this session, or report it taken.

    Its own set rather than `observer._MODEL_IN_FLIGHT`, so a goal refresh and
    a reading do not block each other and the two spends stay countable apart.
    The shape contract allows one reading in flight per session and no retry on failure.
    """
    key = (str(config.state_dir), session_key)
    with _FLIGHT_LOCK:
        if key in _IN_FLIGHT:
            return False
        _IN_FLIGHT.add(key)
        return True


def release(config: RuntimeConfig, session_key: str) -> None:
    """Give the reading slot back."""
    with _FLIGHT_LOCK:
        _IN_FLIGHT.discard((str(config.state_dir), session_key))


# The words each phase is shown with. The provider's name comes from the route
# that runs, so "Waiting for" never names a receiver the page did not.
PHASE_TEXT = {
    PHASE_PREPARING: "Preparing what is sent",
    PHASE_WAITING: "Waiting for {label}",
    PHASE_CHECKING: "Checking the reply",
}


@dataclass
class Job:
    """One reader-pressed reading the server is running (DRC-4686)."""

    id: str
    harness: str
    sid: str
    provider: str
    label: str
    phase: str
    started_at: float
    phase_at: float
    # The supervised CLI once it exists: the cancel handle. Never published,
    # because a handle is not a thing a page may be shown.
    group: Any = None
    # When a Cancel was accepted, and whether the runner was already shut by
    # then: a cancel the reader made first is not retold as the stop.
    cancelled_at: float | None = None
    cancelled_after_close: bool = False
    # Set just before the outcome is written. A Cancel after it is refused,
    # because the result it would discard is already being stored.
    sealed: bool = False
    notice: reading_policy.Notice | None = None
    permission: reading_policy.LongPermission | None = None
    launch: supervise.Launch = field(default_factory=supervise.Launch, repr=False)
    # Encoded private snapshots cannot share mutable dictionaries with a caller.
    _long_plan: str | None = field(default=None, repr=False)
    _long_progress: str | None = field(default=None, repr=False)
    _long_stop: str = field(default="", repr=False)
    _long_blocked: str = field(default="", repr=False)


# Beside `_IN_FLIGHT` and under its lock rather than in a registry of its own:
# the unasked lane takes the same slot through `claim`, so the slot stays the
# one guard and a job is only ever the reader's half of it.
_JOBS: dict[tuple[str, str], Job] = {}


def _start_job(
    config: RuntimeConfig,
    session_key: str,
    *,
    provider: str,
    label: str,
    now: float,
    prepared_job_id: str | None = None,
    long_plan: str | None = None,
) -> Job | None:
    """Take the shared slot, or None when held; optionally use a prepared long ID.

    None keeps ordinary ID minting. A supplied ID identifies the UI job only:
    it grants no durable registration, live handle, permission, source access,
    or launch authority. The long-job protocol independently refuses replay.
    """
    if prepared_job_id is not None and (
        not isinstance(prepared_job_id, str)
        or re.fullmatch(r"[0-9a-f]{32}", prepared_job_id) is None
    ):
        raise ValueError("Invalid prepared reading job identity")
    key = (str(config.state_dir), session_key)
    harness, _, sid = session_key.partition(":")
    with _FLIGHT_LOCK:
        if key in _IN_FLIGHT:
            return None
        _IN_FLIGHT.add(key)
        job = Job(
            id=secrets.token_hex(8) if prepared_job_id is None else prepared_job_id,
            harness=harness,
            sid=sid,
            provider=provider,
            label=label,
            phase=PHASE_PREPARING,
            started_at=now,
            phase_at=now,
            _long_plan=long_plan,
            _long_progress=json.dumps(reading_long_progress.initial(json.loads(long_plan)))
            if long_plan is not None
            else None,
        )
        _JOBS[key] = job
        return job


def start_job(
    config: RuntimeConfig,
    session_key: str,
    *,
    provider: str,
    label: str,
    now: float,
    prepared_job_id: str | None = None,
) -> Job | None:
    """Take the shared slot. A prepared identity alone conveys no long authority."""
    return _start_job(
        config,
        session_key,
        provider=provider,
        label=label,
        now=now,
        prepared_job_id=prepared_job_id,
    )


def _start_long_job(
    config: RuntimeConfig,
    session_key: str,
    *,
    provider: str,
    label: str,
    now: float,
    prepared_job_id: str,
    plan: Any,
) -> Job | None:
    """Private long-control admission: publish mode and the plan in the first snapshot."""
    # Copy first, then validate exactly the immutable bytes this slot will retain.
    encoded = json.dumps(plan)
    reading_long_progress.initial(json.loads(encoded))
    return _start_job(
        config,
        session_key,
        provider=provider,
        label=label,
        now=now,
        prepared_job_id=prepared_job_id,
        long_plan=encoded,
    )


def _long_snapshot(job: Job) -> dict[str, Any]:
    if job._long_plan is None:  # noqa: SLF001 - this registry owns Job snapshots
        return {}
    try:
        plan = json.loads(job._long_plan)  # noqa: SLF001 - registry-owned snapshot
        value = json.loads(job._long_progress or "null")  # noqa: SLF001 - registry-owned snapshot
        checked = reading_long_progress.validate(value, plan=plan)
    except (ValueError, TypeError, RecursionError):
        checked = None
    blocked = {"blocked_reason": job._long_blocked} if job._long_blocked else {}  # noqa: SLF001
    if checked is None:
        return {"mode": "long", "plan": None, "progress": None, **blocked}
    return {
        "mode": "long",
        "plan": plan,
        "progress": checked,
        **blocked,
    }


def block_long_job(config: RuntimeConfig, session_key: str, expected_job: Job) -> bool:
    """Publish unresolved cleanup for this exact long owner, even after Cancel/seal.

    This never releases ownership or asserts a stopped process. A stale owner
    cannot block a replacement job, and ordinary snapshots remain unchanged.
    """
    with _FLIGHT_LOCK:
        running = _JOBS.get((str(config.state_dir), session_key))
        if running is not expected_job or running._long_plan is None:  # noqa: SLF001
            return False
        running._long_blocked = "cleanup-unresolved"  # noqa: SLF001
        return True


def update_long_progress(
    config: RuntimeConfig,
    session_key: str,
    expected_job: Job,
    value: Any,
    *,
    job_id: str,
    plan: Any,
) -> bool:
    """Replace only the current unsealed owner's closed snapshot; perform no I/O."""
    with _FLIGHT_LOCK:
        running = _JOBS.get((str(config.state_dir), session_key))
        if (
            running is not expected_job
            or running.id != job_id
            or running.cancelled_at is not None
            or running.sealed
            or running._long_blocked  # noqa: SLF001
        ):
            return False
        before = _long_snapshot(running)
        if before.get("plan") is None or before["plan"] != plan:
            return False
        checked = reading_long_progress.validate(value, plan=before["plan"])
        if checked is None or not reading_long_progress.follows(before["progress"], checked):
            return False
        running._long_progress = json.dumps(checked)  # noqa: SLF001 - registry-owned snapshot
        return True


def job(config: RuntimeConfig, session_key: str) -> Job | None:
    with _FLIGHT_LOCK:
        return _JOBS.get((str(config.state_dir), session_key))


def advance_job(config: RuntimeConfig, session_key: str, phase: str, *, now: float) -> bool:
    """Move a job to a later phase. False, and nothing changed, for any other move.

    Forward only, so a phase is published once and in order whatever calls
    this: a repeated or backward move is a caller's mistake, never a state.
    """
    with _FLIGHT_LOCK:
        running = _JOBS.get((str(config.state_dir), session_key))
        # A cancelled job never lights a later step: "Checking the reply" after
        # Cancel was pressed would say the reply is being used.
        if running is None or phase not in PHASES or running.cancelled_at is not None:
            return False
        if PHASES.index(phase) <= PHASES.index(running.phase):
            return False
        running.phase = phase
        running.phase_at = now
        return True


def cancel_job(
    config: RuntimeConfig, session_key: str, job_id: str, *, now: float
) -> tuple[bool, Any]:
    """Mark the named running job cancelled. Returns (accepted, its group or None).

    Refused for no job, another job's id, or a sealed job, all alike, so the
    answer tells a caller nothing about which. The flag and the group are read
    in one step with `hand_over`'s, so a Cancel that lands between the spawn
    and the handover is seen by the one or the other and never by neither.
    """
    with _FLIGHT_LOCK:
        running = _JOBS.get((str(config.state_dir), session_key))
        if (
            running is None or running.id != job_id or running.sealed or running._long_stop  # noqa: SLF001 - already invalidated long owner retains its cause
        ):
            return False, None
        if running.cancelled_at is None:
            running.cancelled_at = now
            running.cancelled_after_close = supervise.closed()
        return True, running.group


def hand_over(job: Job, group: Any) -> bool:
    """Give the job its CLI's group. True when a Cancel already asked for it."""
    with _FLIGHT_LOCK:
        if job._long_blocked:  # noqa: SLF001 - preserve the original uncertain process owner
            return True
        job.group = group
        return job.cancelled_at is not None or bool(job._long_stop)  # noqa: SLF001


def commit_job(job: Job) -> bool:
    """The job's commit point, just before the reservation. False when a Cancel came first.

    Under the lock `cancel_job` takes, so a Cancel is accepted wholly before
    this answer, and spends nothing, or wholly after it, and is charged.
    """
    with _FLIGHT_LOCK:
        return job.cancelled_at is None and not job._long_stop and not job._long_blocked  # noqa: SLF001


def stop_long_job(
    config: RuntimeConfig, session_key: str, expected_job: Job, *, reason: str
) -> tuple[bool, Any]:
    """Latch an external long-job invalidation before looking up its process.

    The handover and charge guards see the same latch. This is not an accepted
    reader Cancel; the original closed cause survives a later Resume.
    """
    if reason not in ("intent-changed", "permission-changed"):
        raise ValueError("Invalid long stop cause")
    with _FLIGHT_LOCK:
        running = _JOBS.get((str(config.state_dir), session_key))
        if running is not expected_job or running._long_plan is None or running.sealed:  # noqa: SLF001
            return False, None
        if not running._long_stop:  # noqa: SLF001
            running._long_stop = reason  # noqa: SLF001
        return True, running.group


def long_stop_reason(job: Job) -> str:
    """Return only the private, already-latched cause; perform no external work."""
    with _FLIGHT_LOCK:
        return "unstopped" if job._long_blocked else job._long_stop  # noqa: SLF001


def job_cancelled(job: Job) -> bool:
    with _FLIGHT_LOCK:
        return job.cancelled_at is not None


def seal_job(job: Job) -> bool:
    """Refuse every later Cancel, and say whether one came first."""
    with _FLIGHT_LOCK:
        job.sealed = True
        return job.cancelled_at is not None


def end_job(config: RuntimeConfig, session_key: str, *, expected_job: Job | None = None) -> None:
    """Remove the job, then give the slot back, as one step.

    The caller ends a job only after the CLI is reaped and its files removed,
    which `supervise.run` guarantees by returning only then.
    Supplying an expected job leaves any replacement slot untouched.
    """
    key = (str(config.state_dir), session_key)
    with _FLIGHT_LOCK:
        if expected_job is not None and _JOBS.get(key) is not expected_job:
            return
        _JOBS.pop(key, None)
        _IN_FLIGHT.discard(key)


def published_jobs(config: RuntimeConfig) -> dict[str, dict[str, Any]]:
    """This runtime's running jobs, keyed as the page keys a session."""
    root = str(config.state_dir)
    with _FLIGHT_LOCK:
        running = [(key, found) for (where, key), found in _JOBS.items() if where == root]
        return {
            key: {
                "id": found.id,
                **_long_snapshot(found),
                "phase": found.phase,
                "phase_at": found.phase_at,
                "started_at": found.started_at,
                "provider": found.provider,
                **({"notice": dict(found.notice)} if found.notice else {}),
                # A Cancel was accepted and the job is finishing: the page keeps
                # the box and disables its Cancel, and a reload draws the same.
                "cancelling": found.cancelled_at is not None,
                "steps": [
                    {"phase": phase, "text": PHASE_TEXT[phase].format(label=found.label)}
                    for phase in PHASES
                ],
            }
            for key, found in running
        }
