"""Server-owned summary jobs, independent grants, durable markers and incremental saves.

The publication lock also guards revoke/delete/discard, so a reply returning after one of
those actions cannot recreate a summary. No source words enter a marker or the spend ledger.
See docs/design-session-summary.md#job-and-grant-contract.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from . import io as runtime_io
from . import (
    lane_permission,
    model_runners,
    reading_jobs,
    reading_policy,
    reading_route,
    records,
    rooted_path,
    session_source,
    session_summary,
    summary_source,
    summary_store,
    supervise,
)
from . import state as runtime_state
from .config import SESSION_SUMMARY_WINDOW_BYTES

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from .config import RuntimeConfig

MARKER_DIR = "summary-jobs"
_LOCK = threading.RLock()
ACTIVE = {"running", "stopping"}
# Stops the producer reports about itself. Its final result is still offered for saving after
# one of these; every other reason bars publication
# (docs/design-session-summary.md#job-and-grant-contract).
PRODUCER_STOPS = {"daily-cap", "model-unavailable", "stopping", model_runners.SETTINGS_REFUSED}
# A summary disclosure must not renew Analyze's notice when its content changes.
CONTENT_VERSION = 2
# Looked up at each job start, so a test can run the whole-job ceiling on a fake clock.
_monotonic = time.monotonic


@dataclass
class Job:
    id: str
    harness: str
    sid: str
    started_at: float
    destination: str
    generation: int
    parts: int
    pause_id: str = "0"
    launch: supervise.Launch = field(default_factory=lambda: supervise.Launch("summary"))
    state: str = "running"
    part: int = 0
    reason: str = ""
    finished_parts: list[int] = field(default_factory=list)
    attempts: int = 0
    notice: reading_policy.Notice | None = None
    group: Any = None
    thread: threading.Thread | None = None
    source: dict[str, Any] | None = None
    largest_read: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "state": self.state,
            "part": self.part,
            "parts": self.parts,
            "reason": self.reason,
            "finished_parts": list(self.finished_parts),
            "attempts": self.attempts,
            "started_at": self.started_at,
            "notice": self.notice,
            "source": self.source,
            "largest_read": self.largest_read,
        }


def _key(harness: str, sid: str) -> str:
    return f"{harness}:{sid}"


def _marker(config: RuntimeConfig, harness: str, sid: str) -> Path:
    name = hashlib.sha256(_key(harness, sid).encode()).hexdigest()
    return config.state_dir / MARKER_DIR / f"{name}.json"


@contextlib.contextmanager
def _locked(application: reading_jobs.Application) -> Iterator[None]:
    with (
        _LOCK,
        runtime_io.held_file_lock(
            application.config.state_dir / "summary-jobs.lock",
            wait=application.config.summary_store_lock_wait_sec,
        ) as held,
    ):
        if held != runtime_io.LOCK_HELD:
            raise OSError("Summary publication lock unavailable")
        yield


def _write(application: reading_jobs.Application, job: Job) -> None:
    marker = {
        **job.as_dict(),
        "harness": job.harness,
        "sid": job.sid,
        "pid": os.getpid(),
        "destination": job.destination,
        "generation": job.generation,
    }
    runtime_io.atomic_write_owner_only(
        str(_marker(application.config, job.harness, job.sid)),
        json.dumps(marker),
        root=str(application.config.state_dir),
    )


def _remember(application: reading_jobs.Application, job: Job) -> None:
    runtime_state.bounded_put(
        application.state.summary_jobs,
        _key(job.harness, job.sid),
        job,
        limit=application.config.max_cache_entries,
    )


def published(
    application: reading_jobs.Application, harness: str, sid: str
) -> dict[str, Any] | None:
    # Unlocked on purpose: board collection calls this once per row, and `_locked` holds
    # `_LOCK` across a file-lock wait of up to ten seconds. A snapshot one transition stale
    # is corrected by the publish that follows every transition.
    job = application.state.summary_jobs.get(_key(harness, sid))
    return job.as_dict() if isinstance(job, Job) else None


def disclosure(destination: str) -> str:
    # Plain words for every fact the earlier wording gave ("lede", "the source admits none"
    # read as jargon in the 2026-10-20 usability review). The destination now leads, as the
    # sentence a reader decides on; the no-output fact names every tool kind, because "No
    # command output" left room to read that file reads or fetched pages are sent.
    return (
        f"Sends to {destination or 'a destination Compass cannot name'} through your "
        f"Claude Code, at most {records.size_in_kb(SESSION_SUMMARY_WINDOW_BYTES)} at a time: "
        "your messages, text relayed in your turn, "
        "the agent's replies, test and build names with their result (failed, passed or not "
        "recorded), and the paths of files written. Titles of earlier parts go along as "
        "context, and the entries a summary cites are sent again for its opening line. "
        "Long messages can continue across parts within the job limits. "
        "Everything is redacted first. No command, file or other tool output is sent. "
        "Turn off summaries stops these calls; Turn summaries on restores them."
    )


def board(config: RuntimeConfig, *, now: float) -> dict[str, Any]:
    answer = lane_permission.summary_status(config, now=now, include_pause=True)
    destination = reading_route.destination("claude")
    return {
        name: answer[name] for name in ("consent", "off", "used", "limit", "retry_at", "reason")
    } | {
        **({"pause_pending": answer["pause_pending"]} if "pause_pending" in answer else {}),
        **({"pause_id": answer["pause_id"]} if "pause_id" in answer else {}),
        "notice_due": reading_policy.notice_due(
            answer,
            kind="summary",
            provider="claude",
            destination=destination,
            content=CONTENT_VERSION,
            tool_output="",
        ),
        "provider": "claude",
        "destination": destination,
        "disclosure": disclosure(destination),
        "notices": answer["notices"].get("summary", {}),
    }


def _refusal(reason: str, **extra: Any) -> tuple[int, dict[str, Any]]:
    code = (
        429
        if reason == "daily-cap"
        else 503
        if reason in {"run-disabled", "store-unavailable", "job-unrecorded", "no-thread"}
        else 403
        if reason in {"summaries-off", "model-calls-paused"}
        else 409
        if reason in {"summary-changed", "summary-exists"}
        else 422
    )
    return code, {"ok": False, "reason": reason, **extra}


def start(
    application: reading_jobs.Application,
    page: session_source.SourcePage,
    *,
    action: str,
    origin: str = "press",  # noqa: ARG001 - retained for page callers; action guards absence
    model: session_summary.Model | None = None,
    destination: str | None = None,
) -> tuple[int, dict[str, Any]]:
    config = application.config
    answer = lane_permission.summary_status(config, now=application.clock())
    if answer["reason"]:
        return _refusal(answer["reason"])
    if page.state != "ok" or page.coverage is None or page.snapshot is None:
        return _refusal("source-unavailable")
    prior = summary_store.get(config, page.harness, page.sid)
    if action == "update" and prior is None:
        return _refusal("no-summary")
    change = session_source.compare(prior.snapshot, page) if prior and action == "update" else None
    plan = session_summary.plan(
        page.entries,
        page.harness,
        config=config,
        prior=prior.summary if prior and change else None,
        change=change,
    )
    if plan.get("reason"):
        return _refusal(str(plan["reason"]), plan=plan, largest_read=plan.get("largest_read"))
    where = reading_route.destination("claude") if destination is None else destination
    try:
        return _admit(
            application,
            page,
            plan,
            where,
            prior if action == "update" else None,
            change,
            model,
            (action, None),
        )
    except (OSError, ValueError):
        return _refusal("job-unrecorded")


def start_source(
    application: reading_jobs.Application,
    path: str,
    harness: str,
    sid: str,
    *,
    action: str,
    origin: str = "press",  # noqa: ARG001 - retained for page callers; action guards absence
) -> tuple[int, dict[str, Any]]:
    """Admit before reading: collection and planning share the cancellable job's lifetime."""
    config = application.config
    answer = lane_permission.summary_status(config, now=application.clock())
    if answer["reason"]:
        return _refusal(answer["reason"])
    if harness != "claude":
        return _refusal("harness_not_supported")
    prior = summary_store.get(config, harness, sid) if action == "update" else None
    if action == "update" and prior is None:
        return _refusal("no-summary")
    try:
        return _admit(
            application,
            session_source.SourcePage("ok", harness, sid),
            {"parts": 0},
            reading_route.destination("claude"),
            prior,
            None,
            None,
            (action, path),
        )
    except (OSError, ValueError):
        return _refusal("job-unrecorded")


def _store_moved(
    config: RuntimeConfig,
    page: session_source.SourcePage,
    prior: summary_store.StoredSummary | None,
    action: str,
) -> str:
    # `start` read the store outside the publication lock. A Delete summary that ran since left
    # no marker to stop, so an update merging that prior would bring deleted text back.
    current = summary_store.get(config, page.harness, page.sid)
    if action == "start" and current:
        return "summary-exists"
    if prior is None:
        return ""
    if current is None:
        return "no-summary"
    if current.snapshot != prior.snapshot or current.summary != prior.summary:
        return "summary-changed"
    return ""


def _admit(
    application: reading_jobs.Application,
    page: session_source.SourcePage,
    plan: dict[str, Any],
    where: str,
    prior: summary_store.StoredSummary | None,
    change: session_source.SourceChange | None,
    model: session_summary.Model | None,
    request: tuple[str, str | None],
) -> tuple[int, dict[str, Any]]:
    action, path = request
    config = application.config
    with _locked(application):
        moved = _store_moved(config, page, prior, action)
        if moved:
            return _refusal(moved)
        old = application.state.summary_jobs.get(_key(page.harness, page.sid))
        marker = _marker(config, page.harness, page.sid)
        if (isinstance(old, Job) and old.state in ACTIVE) or marker.exists():
            return 409, {
                "ok": False,
                "reason": "in-flight",
                "job": published(application, page.harness, page.sid),
            }
        answer = lane_permission.summary_job_status(config, now=application.clock(), admit=True)
        if answer["reason"]:
            return _refusal(answer["reason"])
        job = Job(
            secrets.token_hex(16),
            page.harness,
            page.sid,
            application.clock(),
            where,
            answer.get("generation", 0),
            int(plan["parts"]),
            pause_id=answer["pause_id"],
        )
        try:
            job.notice = lane_permission.note(
                config,
                kind="summary",
                provider="claude",
                destination=where,
                content=CONTENT_VERSION,
                tool_output="",
                now=application.clock(),
            )
        except reading_policy.RefusedError as exc:
            return _refusal(exc.answer["reason"])
        try:
            _write(application, job)
        except OSError:
            if job.notice is not None:
                lane_permission.retract(config, job.notice)
            raise
        _remember(application, job)
        started = job.as_dict()
    thread = threading.Thread(
        target=_run,
        args=(application, job, page, prior, change, model, path),
        name=f"compass-summary-{job.id}",
        daemon=True,
    )
    job.thread = thread
    try:
        thread.start()
    except RuntimeError:
        with _locked(application):
            job.state, job.reason = "refused", "no-thread"
            marker.unlink(missing_ok=True)
            if job.notice is not None:
                lane_permission.retract(config, job.notice)
        return _refusal("no-thread")
    # The notice is recorded before launch, so even a job that finishes before the response
    # leaves its first disclosure in this reply and in the published job.
    started["notice"] = job.notice
    return 202, {"ok": True, "job": started, **({"notice": job.notice} if job.notice else {})}


def _eligible(application: reading_jobs.Application, job: Job) -> str:
    with os.fdopen(
        runtime_io.open_regular(
            _marker(application.config, job.harness, job.sid),
            root=str(application.config.state_dir),
        ),
        "r",
        encoding="utf-8",
    ) as handle:
        marker = json.load(handle)
    if marker.get("reason"):
        return str(marker["reason"])
    answer = lane_permission.summary_job_status(application.config, now=application.clock())
    if answer["reason"] and answer["reason"] != "daily-cap":
        return answer["reason"]
    if reason := lane_permission.summary_permission_change(
        job.pause_id, answer.get("pause_id", "0")
    ):
        return reason
    if answer.get("generation", 0) != job.generation:
        return "grant-changed"
    if reading_route.destination("claude") != job.destination:
        return "destination-changed"
    return job.reason


class GuardedSummaryModel:
    """Each actual attempt rechecks the grant and records one summary-only receipt."""

    def __init__(
        self,
        application: reading_jobs.Application,
        job: Job,
        model: session_summary.Model,
        *,
        deadline: float = float("inf"),
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.application, self.job, self.model = application, job, model
        self.deadline, self.clock = deadline, clock

    def __call__(self, prompt: str, *, output_cap_bytes: int) -> tuple[str, str]:
        app, job = self.application, self.job
        with _locked(app):
            reason = _eligible(app, job)
            if reason:
                job.reason = reason
                raise reading_policy.RefusedError(
                    {
                        **lane_permission.summary_status(app.config, now=app.clock()),
                        "reason": reason,
                    }
                )
            if supervise.closed():
                job.reason = "stopping"
                return "", "closed"
            refused = getattr(self.model, "settings_refusal", None)
            if callable(refused) and refused() == model_runners.SETTINGS_REFUSED:
                job.reason = model_runners.SETTINGS_REFUSED
                return "", "unavailable"
            available = getattr(self.model, "available", None)
            if available is not None and not available():
                job.reason = "model-unavailable"
                return "", "unavailable"
            # The marker is durable before the atomic charge; a crash between them keeps a
            # job with zero attempts rather than losing a charged attempt.
            job.part = min(job.parts, len(job.finished_parts) + 1)
            _write(app, job)
            answer = lane_permission.reserve_summary(
                app.config,
                now=app.clock(),
                receipt=f"{job.id}:{job.attempts + 1}",
                pause_id=job.pause_id,
            )
            if answer["reason"]:
                job.reason = answer["reason"]
                raise reading_policy.RefusedError(answer)
            job.attempts += 1
            _write(app, job)
        _publish(app)
        with _locked(app):
            # The board collection above runs unlocked and can take long enough for an off,
            # cancel or delete to land. The charge stays; the model is not called.
            reason = _eligible(app, job)
            if reason:
                job.reason = reason
                return "", "failed"
        # The producer admitted this call against the job's seconds before the two lock waits
        # and the board collection above, which can each take seconds of their own.
        if self.deadline - self.clock() <= 0:
            return "", "failed"
        text, status = self.model(prompt, output_cap_bytes=output_cap_bytes)
        # Admission already charged this attempt. A later local refusal cannot refund it in
        # the producer's spend while leaving the durable receipt charged.
        return text, "failed" if status in {"unavailable", "closed", "cancelled"} else status


class ClaudeSummaryModel:
    def __init__(
        self,
        application: reading_jobs.Application,
        job: Job,
        *,
        deadline: float = float("inf"),
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.application, self.job = application, job
        self.deadline, self.clock = deadline, clock

    def __call__(self, prompt: str, *, output_cap_bytes: int) -> tuple[str, str]:
        # A call never outlives the job's seconds ceiling, whatever its own timeout allows.
        timeout = min(
            self.application.config.session_summary_call_timeout, self.deadline - self.clock()
        )
        if timeout <= 0:
            return "", "failed"
        return model_runners.claude_exec(
            self.application.config,
            prompt,
            output_cap_bytes=output_cap_bytes,
            system_prompt=session_summary.SYSTEM_PROMPT,
            timeout=timeout,
            runner=model_runners.CheckedRunner.for_launch(supervise.run, self.job.launch),
            on_spawn=self.spawned,
        )

    def settings_refusal(self) -> str:
        """The settings check every Claude lane shares, asked before the summary is charged."""
        refused = model_runners.claude_lane_refusal(self.application.config.claude_reading_model)
        return model_runners.SETTINGS_REFUSED if refused else ""

    @staticmethod
    def available() -> bool:
        # Only asks whether the program is there; the call itself resolves it again.
        return rooted_path.which("claude") is not None

    def spawned(self, group: supervise.Group) -> None:
        with _LOCK:
            self.job.launch.on_spawn(group)
            self.job.group = group
            if self.job.reason:
                group.cancel()


def _save(
    application: reading_jobs.Application,
    job: Job,
    page: session_source.SourcePage,
    summary: session_summary.Summary,
    part: int,
    parts: int,
) -> None:
    with _locked(application):
        reason = _eligible(application, job)
        if reason:
            job.reason = reason
            if reason not in PRODUCER_STOPS:
                return
        job.parts = parts
        if part:
            if page.snapshot is None:
                raise ValueError("Summary has no source snapshot")
            outcome = summary_store.put(
                application.config,
                job.harness,
                job.sid,
                summary,
                page.snapshot,
                made_at=application.clock(),
                model_stamp=f"claude:{application.config.claude_reading_model}:"
                + hashlib.sha256(session_summary.SYSTEM_PROMPT.encode()).hexdigest(),
            )
            if outcome != "stored":
                job.reason = "store-" + outcome
            else:
                job.finished_parts.append(part)
        _write(application, job)
    _publish(application)


def _collect_source(
    application: reading_jobs.Application,
    job: Job,
    path: str,
    prior: summary_store.StoredSummary | None,
    deadline: float,
    clock: Callable[[], float],
) -> tuple[session_source.SourcePage, session_source.SourceChange | None, str]:
    def check() -> str:
        with _locked(application):
            return _eligible(application, job) or ("stopping" if supervise.closed() else "")

    def progress(current: session_source.SourcePage, consumed: int) -> None:
        with _locked(application):
            # Another dashboard can stop the durable marker after the collector's check.
            # Read that decision under the same lock as this write, before replacing it.
            reason = _eligible(application, job)
            if reason:
                job.reason, job.state = reason, "stopping"
                return
            job.source = {
                "entries": len(current.entries),
                "bytes_read": consumed,
                "coverage": session_summary._coverage(current.coverage),  # noqa: SLF001
            }
            _write(application, job)
        _publish(application)

    page, reason = summary_source.collect(
        application.config,
        path,
        job.harness,
        job.sid,
        deadline=deadline,
        check=check,
        progress=progress,
        clock=clock,
    )
    change = None
    with _locked(application):
        job.source = {
            **(job.source or {}),
            "entries": len(page.entries),
            "bytes_read": page.bytes_read,
            "coverage": session_summary._coverage(page.coverage),  # noqa: SLF001
        }
        barred = _eligible(application, job)
        if (
            barred
            or reason in {"source_changed", "source-unavailable", "stopping"}
            or page.snapshot is None
        ):
            job.reason = barred or reason or "source-unavailable"
            job.state = (
                "cancelled" if job.reason in {"cancelled", "deleted", "discarded"} else "refused"
            )
            return page, change, reason
    if prior is not None:
        # An incomplete reread cannot establish that the saved full source is unchanged.
        if page.coverage is None or not page.coverage.complete:
            job.reason, job.state = reason or "source_incomplete", "refused"
            return page, change, reason
        change = session_source.compare(prior.snapshot, page)
    plan = session_summary.plan(
        page.entries,
        page.harness,
        config=replace(
            application.config, session_summary_max_seconds=max(0.0, deadline - clock())
        ),
        prior=prior.summary if prior else None,
        change=change,
    )
    if plan.get("reason"):
        job.largest_read = plan.get("largest_read")
        job.reason, job.state = str(plan["reason"]), "refused"
    else:
        job.parts = int(plan["parts"])
    return page, change, reason


def _run(
    application: reading_jobs.Application,
    job: Job,
    page: session_source.SourcePage,
    prior: summary_store.StoredSummary | None,
    change: session_source.SourceChange | None,
    model: session_summary.Model | None,
    path: str | None = None,
) -> None:
    clock = _monotonic
    # Taken before the producer reads its own start, so this deadline is never the later one.
    deadline = clock() + application.config.session_summary_max_seconds
    try:
        source_reason = ""
        if path is not None:
            page, change, source_reason = _collect_source(
                application,
                job,
                path,
                prior,
                deadline,
                clock,
            )
            if job.state != "running":
                return
        if page.coverage is None:
            job.reason, job.state = "source-unavailable", "refused"
            return
        arguments: dict[str, Any] = {
            "config": replace(
                application.config, session_summary_max_seconds=max(0.0, deadline - clock())
            ),
            "model": GuardedSummaryModel(
                application,
                job,
                model or ClaudeSummaryModel(application, job, deadline=deadline, clock=clock),
                deadline=deadline,
                clock=clock,
            ),
            "clock": clock,
            "on_part": lambda summary, part, parts: _save(
                application, job, page, summary, part, parts
            ),
        }
        if prior is not None and change is not None:
            result = session_summary.update(
                prior.summary, page.entries, page.coverage, change, **arguments
            )
        else:
            result = session_summary.summarize(
                page.entries, page.coverage, page.harness, **arguments
            )
        if result.reason in {"planned_calls", "planned_bytes", "planned_seconds"}:
            # Planning itself can consume the last seconds that made the earlier plan fit.
            job.largest_read = session_summary.plan(
                page.entries,
                page.harness,
                config=arguments["config"],
                prior=prior.summary if prior else None,
                change=change,
            ).get("largest_read")
        with _locked(application):
            job.reason = _eligible(application, job) or source_reason or result.reason or ""
            job.state = (
                "cancelled"
                if job.reason in {"cancelled", "deleted", "discarded"}
                else "refused"
                if job.reason and not job.finished_parts
                else "partial"
                if job.reason or result.state != "ok"
                else "complete"
            )
    except Exception:  # noqa: BLE001 (the marker and completed parts survive any seam failure)
        job.state, job.reason = "interrupted", job.reason or "job-failed"
    finally:
        marker = _marker(application.config, job.harness, job.sid)
        try:
            with _locked(application):
                marker.unlink(missing_ok=True)
        except OSError:
            # The slot is this thread's; leaving the marker would refuse every later start on
            # the session as in-flight until a restart.
            with contextlib.suppress(OSError):
                marker.unlink(missing_ok=True)
        _publish(application)


def _publish(application: reading_jobs.Application) -> None:
    reading_jobs._publish(application)  # noqa: SLF001 (same snapshot/revision ordering as Analyze)


def _stop_torn_marker(
    application: reading_jobs.Application, path: Path, job: Any, reason: str
) -> bool:
    # A torn marker must not keep Delete summary from deleting or leave the session in
    # flight forever. A live job here rewrites it whole; otherwise nothing can read it.
    if not isinstance(job, Job) or job.state not in ACTIVE:
        path.unlink(missing_ok=True)
        return False
    job.reason, job.state = reason, "stopping"
    if job.group is not None:
        job.group.cancel()
    _write(application, job)
    return True


def _stop(
    application: reading_jobs.Application,
    harness: str,
    sid: str,
    reason: str,
    *,
    expected: str = "",
) -> bool:
    job = application.state.summary_jobs.get(_key(harness, sid))
    path = _marker(application.config, harness, sid)
    if not path.exists():
        return False
    try:
        with os.fdopen(
            runtime_io.open_regular(path, root=str(application.config.state_dir)),
            "r",
            encoding="utf-8",
        ) as handle:
            marker = json.load(handle)
        if not isinstance(marker, dict):
            raise TypeError("Summary job marker is not an object")  # noqa: TRY301
    except (ValueError, TypeError):
        if expected:
            return False
        return _stop_torn_marker(application, path, job, reason)
    if expected and marker.get("id") != expected:
        return False
    if isinstance(job, Job) and marker.get("id") == job.id:
        if job.state not in ACTIVE:
            # `_run` has written this job's terminal state and is about to unlink its marker.
            # Marking it stopping would leave it in ACTIVE, refusing every later start as in
            # flight until a restart.
            path.unlink(missing_ok=True)
            return False
        job.reason, job.state = reason, "stopping"
        if job.group is not None:
            job.group.cancel()
    marker["reason"] = reason
    marker["state"] = "stopping"
    runtime_io.atomic_write_owner_only(
        str(path), json.dumps(marker), root=str(application.config.state_dir)
    )
    return True


def cancel(
    application: reading_jobs.Application,
    harness: str,
    sid: str,
    *,
    reason: str = "cancelled",
    expected_job: str | None = None,
) -> bool:
    with _locked(application):
        if expected_job is not None:
            # A sibling dashboard may own the marker even while this registry remembers ours.
            try:
                with os.fdopen(
                    runtime_io.open_regular(
                        _marker(application.config, harness, sid),
                        root=str(application.config.state_dir),
                    ),
                    "r",
                    encoding="utf-8",
                ) as handle:
                    marker = json.load(handle)
            except (OSError, ValueError):
                return False
            if not isinstance(marker, dict) or marker.get("id") != expected_job:
                return False
            current = published(application, harness, sid)
            if current is None or current["id"] != expected_job:
                return False
        accepted = _stop(application, harness, sid, reason)
    _publish(application)
    return accepted


def _running(
    application: reading_jobs.Application, revoked: reading_policy.LongPermission | None = None
) -> list[Job]:
    jobs = []
    for job in application.state.summary_jobs.values():
        if not isinstance(job, Job) or job.state not in ACTIVE:
            continue
        if revoked is not None and not revoked.covers(job.pause_id):
            continue
        jobs.append(job)
    return jobs


def active_jobs(application: reading_jobs.Application) -> tuple[Job, ...]:
    """Keep the exact local launches even if the permission store has been replaced."""
    with _LOCK:
        return tuple(_running(application))


def stop_running(
    application: reading_jobs.Application,
    reason: str,
    revoked: reading_policy.LongPermission | None = None,
    *,
    active: tuple[Job, ...] = (),
) -> list[supervise.Launch]:
    """A busy marker lock cannot let a local CLI start after Pause confirms."""
    with _LOCK:
        jobs = {job.launch: job for job in (*active, *_running(application, revoked))}
        for launch in jobs:
            launch.stop()
        with contextlib.suppress(OSError, ValueError), _locked(application):
            for job in jobs.values():
                _stop(application, job.harness, job.sid, reason, expected=job.id)
    _publish(application)
    return list(jobs)


def set_consent(application: reading_jobs.Application, allowed: bool) -> reading_policy.Status:
    with _locked(application):
        answer = lane_permission.set_summary_consent(
            application.config, allowed, now=application.clock()
        )
        if not allowed and answer["reason"] != "model-calls-paused":
            for job in _running(application):
                _stop(application, job.harness, job.sid, "summaries-off")
    _publish(application)
    return answer


def _delete(
    application: reading_jobs.Application, harness: str, sid: str, reason: str
) -> tuple[str, bool]:
    stopped = False
    with _locked(application):
        # A stop that fails still deletes: `_stop` bars the in-memory job before it writes.
        with contextlib.suppress(OSError):
            stopped = _stop(application, harness, sid, reason)
        outcome = summary_store.delete(application.config, harness, sid)
    _publish(application)
    return outcome, stopped


def delete(
    application: reading_jobs.Application, harness: str, sid: str, *, reason: str = "deleted"
) -> str:
    return _delete(application, harness, sid, reason)[0]


def discard(application: reading_jobs.Application, harness: str, sid: str) -> str:
    """Discard everything's half of the act: stop a job in flight, then delete the summary.

    The same act as Delete summary under its own reason, so a job's reply returning after it
    cannot recreate the text and the job reads as cancelled by the discard. Where nothing was stored
    and a job was stopped the answer is `stopped` rather than `absent`, so the page can say the job
    was stopped instead of leaving the armed sentence's "one being written" unconfirmed.
    The ruling is the 2026-10-21 amendment in docs/design-session-summary.md.
    """
    outcome, stopped = _delete(application, harness, sid, "discarded")
    return "stopped" if stopped and outcome == "absent" else outcome


def recover(application: reading_jobs.Application, *, alive: Callable[[int], bool]) -> int:
    # Without markers there is nothing to recover, and taking the lock would
    # create `summary-jobs.lock` in a state directory nothing else has written.
    markers = application.config.state_dir / MARKER_DIR
    if not any(markers.glob("*.json")):
        return 0
    count = 0
    with _locked(application):
        for path in markers.glob("*.json"):
            try:
                with os.fdopen(
                    runtime_io.open_regular(path, root=str(application.config.state_dir)),
                    "r",
                    encoding="utf-8",
                ) as handle:
                    marker = json.load(handle)
                current = application.state.summary_jobs.get(_key(marker["harness"], marker["sid"]))
                if (isinstance(current, Job) and current.state in ACTIVE) or (
                    marker["pid"] != os.getpid() and alive(marker["pid"])
                ):
                    continue
                job = Job(
                    marker["id"],
                    marker["harness"],
                    marker["sid"],
                    marker["started_at"],
                    marker["destination"],
                    marker["generation"],
                    marker["parts"],
                    state="interrupted",
                    part=marker["part"],
                    reason=marker["reason"] or "interrupted",
                    finished_parts=marker["finished_parts"],
                    attempts=max(
                        marker["attempts"],
                        lane_permission.summary_receipts(application.config, marker["id"]) or 0,
                    ),
                    notice=marker["notice"],
                    source=marker.get("source"),
                    largest_read=marker.get("largest_read"),
                )
                _remember(application, job)
                path.unlink()
                count += 1
            except OSError:
                continue
            except (ValueError, KeyError, TypeError):
                # Unparsable: no job can be reported from it, and keeping it would refuse every
                # later start on its session as in-flight across restarts.
                with contextlib.suppress(OSError):
                    path.unlink()
    return count
