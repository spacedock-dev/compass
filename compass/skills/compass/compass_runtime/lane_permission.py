"""The summary and Live monitor budgets, and the notices and forgetting that span lanes."""

from __future__ import annotations

import contextlib
import math
import os
import time
from typing import TYPE_CHECKING, Any

from . import io as runtime_io
from . import reading_policy, supervise
from .reading_policy import _SQL_ERROR

if TYPE_CHECKING:
    from collections.abc import Callable

    from .config import RuntimeConfig


def note(
    config: RuntimeConfig,
    *,
    kind: str,
    provider: str,
    destination: str,
    content: int,
    tool_output: str,
    now: float,
    cancelled: Callable[[], bool] | None = None,
) -> reading_policy.Notice | None:
    """Record a due notice atomically, refusing the call if the store cannot record it."""
    if config.model_calls_disabled:
        return None
    if kind not in reading_policy.NOTICE_KINDS or provider not in reading_policy.PROVIDERS:
        raise ValueError("Unknown notice kind or provider")
    notice = reading_policy.Notice(
        kind=kind,
        provider=provider,
        destination=destination,
        content=content,
        tool_output=tool_output,
        at=now,
    )
    try:
        if kind == "summary":
            answer, recorded = _summary_transaction(config, now, notice)
        else:
            answer, recorded, _ = reading_policy._transaction(  # noqa: SLF001
                config, now, notice, provider, cancelled=cancelled
            )
    except (OSError, ValueError, RuntimeError, _SQL_ERROR):
        raise reading_policy.RefusedError(
            reading_policy._answer(reason="store-unavailable")  # noqa: SLF001
        ) from None
    if answer["reason"] == "store-unavailable":
        raise reading_policy.RefusedError(answer)
    return recorded


def retract(config: RuntimeConfig, notice: reading_policy.Notice) -> None:
    """Delete a recorded notice whose call never launched, so the next press shows it.

    Only that exact row, so a record a later press made is kept. Best effort:
    a store that cannot be written here shows nothing again, which is the
    failure the reader would have had anyway.
    """
    with (
        contextlib.suppress(OSError, ValueError, RuntimeError, _SQL_ERROR),
        contextlib.closing(reading_policy._connect(config, reading_policy.WRITE_WAIT_SEC)) as db,  # noqa: SLF001
    ):
        db.execute(
            "DELETE FROM notice WHERE kind = ? AND provider = ? AND destination = ? "
            "AND content = ? AND tool_output = ? AND at = ?",
            (
                notice["kind"],
                notice["provider"],
                notice["destination"],
                notice["content"],
                notice["tool_output"],
                notice["at"],
            ),
        )


def forget(config: RuntimeConfig, *, now: float | None = None) -> bool:
    # Forgetting the answer cannot refill a rolling budget. No session content
    # is retained here, only the timestamps protecting the spend bound.
    when = time.time() if now is None else now
    reading = reading_policy.set_consent(config, False, now=when)
    summary = _summary_run(config, when, "forget")
    return reading["reason"] != "store-unavailable" and summary["reason"] != "store-unavailable"


def _summary_answer(
    config: RuntimeConfig,
    dates: tuple[float, ...] = (),
    *,
    off: bool = False,
    readings_off: bool = False,
    reason: str = "",
    generation: int = 0,
    notices: dict[str, dict[str, reading_policy.Notice]] | None = None,
) -> reading_policy.Status:
    answer = reading_policy._answer(off=off, reason=reason, notices=notices)  # noqa: SLF001
    full = len(dates) >= config.session_summary_rolling_cap
    answer["used"] = len(dates)
    answer["limit"] = config.session_summary_rolling_cap
    answer["retry_at"] = min(dates) + reading_policy.DAY_SEC if full and dates else None
    answer["reason"] = reason or (
        "model-calls-paused"
        if readings_off
        else "daily-cap"
        if full
        else "summaries-off"
        if off
        else ""
    )
    answer["consent"] = answer["consent"] and not readings_off
    answer["generation"] = generation
    return answer


def _summary_transaction(
    config: RuntimeConfig,
    now: float,
    operation: str | reading_policy.Notice,
    receipt: str = "",
    pause_id: str | None = None,
) -> tuple[reading_policy.Status, reading_policy.Notice | None]:
    if not math.isfinite(now) or now <= 0:
        raise ValueError("Invalid summary timestamp")
    with contextlib.closing(
        reading_policy._connect(  # noqa: SLF001
            config,
            reading_policy.READ_WAIT_SEC if operation == "read" else reading_policy.WRITE_WAIT_SEC,
        )
    ) as db:
        db.execute("BEGIN IMMEDIATE")
        # Independent rows preserve an explicit summary off through upgrades without changing
        # Analyze or goal answers: docs/design-session-summary.md#the-ruling.
        db.execute(
            "CREATE TABLE IF NOT EXISTS summary_permission (id INTEGER PRIMARY KEY CHECK(id=1), "
            "allowed INTEGER NOT NULL CHECK(allowed IN (0,1)), generation INTEGER NOT NULL)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS summary_spends (receipt TEXT PRIMARY KEY, at REAL NOT NULL)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS notice (kind TEXT NOT NULL, provider TEXT NOT NULL, "
            "destination TEXT NOT NULL, content INTEGER NOT NULL, tool_output TEXT NOT NULL, "
            "at REAL NOT NULL, PRIMARY KEY (kind, provider))"
        )
        db.execute(
            "DELETE FROM summary_spends WHERE at <= ?", (now - reading_policy.JOB_LEDGER_SEC,)
        )
        row = db.execute("SELECT allowed, generation FROM summary_permission WHERE id=1").fetchone()
        # A press is refused while paused, but `--forget` is not a press: it
        # stores summaries off whatever the pause says.
        if operation == "forget" or (operation in ("on", "off") and not _readings_off(db)):
            was_off = row is not None and row[0] == 0
            off = operation != "on"
            generation = (row[1] if row else 0) + int(was_off != off)
            db.execute(
                "INSERT OR REPLACE INTO summary_permission VALUES (1, ?, ?)",
                (int(not off), generation),
            )
            if off:
                db.execute("DELETE FROM notice WHERE kind = 'summary'")
            row = (int(not off), generation)
        dates = tuple(
            float(at)
            for (at,) in db.execute(
                "SELECT at FROM summary_spends WHERE at > ? ORDER BY at",
                (now - reading_policy.DAY_SEC,),
            )
        )
        if any(not math.isfinite(at) or at <= 0 for at in dates):
            raise ValueError("Invalid summary spend")
        answer = _summary_answer(
            config,
            dates,
            off=row is not None and row[0] == 0,
            readings_off=_readings_off(db),
            generation=row[1] if row else 0,
            notices=reading_policy._notices(db),  # noqa: SLF001
        )
        recorded = reading_policy._store_notice(db, answer, operation)  # noqa: SLF001
        if operation == "admit":
            # A summary can be the first action in a new store. Its private identity
            # must distinguish that store even before the board exposes a pause ID.
            reading_policy._permission_schema(db)  # noqa: SLF001
            reading_policy._long_permission_schema(db)  # noqa: SLF001
            answer["pause_id"] = reading_policy._pause_id(db, private=True)  # noqa: SLF001
        if operation == "reserve":
            _charge_summary(db, answer, now, receipt, pause_id)
        db.execute("COMMIT")
        return answer, recorded


def summary_permission_change(admitted: str, current: str) -> str:
    """Only an epoch change in the admitting store establishes a Pause."""
    if admitted == current:
        return ""
    if admitted.partition(".")[0] != current.partition(".")[0]:
        return "permission-unconfirmed"
    return "stopped-by-pause"


def _charge_summary(
    db: Any, answer: reading_policy.Status, now: float, receipt: str, pause_id: str | None
) -> None:
    """Decide a new charge under the same writer lock as Pause."""
    if not answer["reason"]:
        with supervise.admitting() as open_:
            if not open_:
                answer["reason"] = "stopping"
            elif db.execute("SELECT 1 FROM summary_spends WHERE receipt=?", (receipt,)).fetchone():
                # A replay acknowledges the original charge even after Resume.
                return
            elif pause_id is not None and (
                reason := summary_permission_change(
                    pause_id,
                    reading_policy._pause_id(db, private=True),  # noqa: SLF001
                )
            ):
                answer["reason"] = reason
            else:
                db.execute("INSERT INTO summary_spends VALUES (?, ?)", (receipt, now))
                answer["used"] += 1
    elif (
        answer["reason"] == "daily-cap"
        and db.execute("SELECT 1 FROM summary_spends WHERE receipt=?", (receipt,)).fetchone()
    ):
        answer["reason"] = "summaries-off" if answer["off"] else ""


def _summary_read(config: RuntimeConfig, now: float, *, private: bool) -> reading_policy.Status:
    """The summary answer without a write lock, for board collection and preflight.

    Every collection asks this, and dashboards on other ports share the store, so the read
    takes no `BEGIN IMMEDIATE` and creates or prunes nothing: the 24-hour window is the
    SELECT's own filter, and schema and pruning stay on the write paths.
    """
    if not math.isfinite(now) or now <= 0:
        raise ValueError("Invalid summary timestamp")
    with contextlib.closing(reading_policy._connect(config, reading_policy.READ_WAIT_SEC)) as db:  # noqa: SLF001
        db.execute("BEGIN")
        tables = {
            name
            for (name,) in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name IN ('summary_permission', 'summary_spends', 'notice')"
            )
        }
        row = (
            db.execute("SELECT allowed, generation FROM summary_permission WHERE id=1").fetchone()
            if "summary_permission" in tables
            else None
        )
        dates = (
            tuple(
                float(at)
                for (at,) in db.execute(
                    "SELECT at FROM summary_spends WHERE at > ? ORDER BY at",
                    (now - reading_policy.DAY_SEC,),
                )
            )
            if "summary_spends" in tables
            else ()
        )
        if any(not math.isfinite(at) or at <= 0 for at in dates):
            raise ValueError("Invalid summary spend")
        answer = _summary_answer(
            config,
            dates,
            off=row is not None and row[0] == 0,
            readings_off=_readings_off(db),
            generation=row[1] if row else 0,
            notices=reading_policy._notices(db) if "notice" in tables else {},  # noqa: SLF001
        )
        if (
            answer["reason"] != "model-calls-paused"
            and (seen := reading_policy._pause_id(db, private=private)) != "0"  # noqa: SLF001
        ):
            answer["pause_id"] = seen
        db.execute("COMMIT")
        return answer


def _readings_off(db: Any) -> bool:
    # After Pause model calls no session summary call is made either
    # (docs/design-session-summary.md#job-and-grant-contract). The summary answer stays
    # its own, so `off` still reports only that.
    tables = reading_policy._permission_tables(db)  # noqa: SLF001
    return bool(tables) and reading_policy._off(db, tables)  # noqa: SLF001


def _summary_off(config: RuntimeConfig) -> bool:
    """The stored summary off, read without writing; false when it cannot be read."""
    if runtime_io.sqlite_module is None or not os.path.lexists(reading_policy.store_path(config)):
        return False
    try:
        with contextlib.closing(
            reading_policy._connect(config, reading_policy.READ_WAIT_SEC)  # noqa: SLF001
        ) as db:
            row = db.execute("SELECT allowed FROM summary_permission WHERE id=1").fetchone()
    except (OSError, ValueError, RuntimeError, _SQL_ERROR):
        return False
    return row is not None and row[0] == 0


def _summary_run(
    config: RuntimeConfig,
    now: float,
    operation: str,
    receipt: str = "",
    pause_id: str | None = None,
) -> reading_policy.Status:
    if config.model_calls_disabled and operation not in {"off", "on", "forget"}:
        return _summary_answer(config, off=_summary_off(config), reason="run-disabled")
    try:
        if operation in ("read", "job"):
            return _summary_read(config, now, private=operation == "job")
        return _summary_transaction(config, now, operation, receipt, pause_id)[0]
    except (OSError, ValueError, RuntimeError, _SQL_ERROR):
        return _summary_answer(config, reason="store-unavailable")


def summary_job_status(
    config: RuntimeConfig, *, now: float, admit: bool = False
) -> reading_policy.Status:
    """Private job identity and grant from the same snapshot, independent of Analyze spend."""
    return _summary_run(config, now, "admit" if admit else "job")


def summary_status(
    config: RuntimeConfig, *, now: float, include_pause: bool = False
) -> reading_policy.Status:
    """Read the independent summary grant, optionally with the board pause seen beside it."""
    if not os.path.lexists(reading_policy.store_path(config)) and not config.model_calls_disabled:
        return _summary_answer(config)
    answer = _summary_run(config, now, "read")
    if not include_pause:
        answer.pop("pause_id", None)
    elif answer["reason"] == "model-calls-paused":
        reading_policy._attach_pending(config, answer)  # noqa: SLF001
    return answer


def set_summary_consent(
    config: RuntimeConfig, allowed: bool, *, now: float
) -> reading_policy.Status:
    return _summary_run(config, now, "on" if allowed else "off")


def reserve_summary(
    config: RuntimeConfig, *, now: float, receipt: str, pause_id: str | None = None
) -> reading_policy.Status:
    """Charge an attempted part exactly once, before the model seam."""
    if not receipt:
        raise ValueError("Summary attempts require an idempotent receipt")
    return _summary_run(config, now, "reserve", receipt, pause_id)


def summary_receipts(config: RuntimeConfig, job_id: str) -> int | None:
    """Recover the charges committed even if the process died before its marker rewrite."""
    try:
        with contextlib.closing(
            reading_policy._connect(config, reading_policy.READ_WAIT_SEC)  # noqa: SLF001
        ) as db:
            return int(
                db.execute(
                    "SELECT count(*) FROM summary_spends WHERE receipt GLOB ?", (job_id + ":*",)
                ).fetchone()[0]
            )
    except (OSError, ValueError, RuntimeError, _SQL_ERROR):
        return None


# The Live monitor's ledger: its own table in this store and its own cap, so a tick never spends
# Analyze's `DAILY_CAP` and Analyze never spends a tick's. Charged before launch and never
# refunded, as every spend here is. Timestamps only: no session identity or content enters it.
# [DEC-26](docs/design-reading-a-session.md#amended-2026-10-23-owner-the-live-level-comes-from-a-haiku-check)  # noqa: E501


def _monitor_answer(
    config: RuntimeConfig,
    dates: tuple[float, ...] = (),
    *,
    paused: bool = False,
    reason: str = "",
) -> reading_policy.Status:
    answer = reading_policy._answer(off=paused, reason=reason)  # noqa: SLF001
    full = len(dates) >= config.live_monitor_daily_cap
    answer["used"] = len(dates)
    answer["limit"] = config.live_monitor_daily_cap
    answer["retry_at"] = min(dates) + reading_policy.DAY_SEC if full and dates else None
    answer["reason"] = reason or ("model-calls-paused" if paused else "cap" if full else "")
    return answer


def _monitor_dates(db: Any, now: float) -> tuple[float, ...]:
    dates = tuple(
        float(at)
        for (at,) in db.execute(
            "SELECT at FROM monitor_spends WHERE at > ? ORDER BY at",
            (now - reading_policy.DAY_SEC,),
        )
    )
    if any(not math.isfinite(at) or at <= 0 for at in dates):
        raise ValueError("Invalid monitor spend")
    return dates


def _monitor_transaction(
    config: RuntimeConfig, now: float, operation: str
) -> reading_policy.Status:
    with contextlib.closing(
        reading_policy._connect(  # noqa: SLF001
            config,
            reading_policy.READ_WAIT_SEC if operation == "read" else reading_policy.WRITE_WAIT_SEC,
        )
    ) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS monitor_spends (at REAL NOT NULL)")
        db.execute("DELETE FROM monitor_spends WHERE at <= ?", (now - reading_policy.DAY_SEC,))
        dates = _monitor_dates(db, now)
        answer = _monitor_answer(config, dates, paused=_readings_off(db))
        if operation == "reserve" and not answer["reason"]:
            with supervise.admitting() as open_:
                if not open_:
                    db.execute("ROLLBACK")
                    return {**answer, "reason": "stopping"}
                db.execute("INSERT INTO monitor_spends VALUES (?)", (now,))
                db.execute("COMMIT")
            return {**answer, "used": answer["used"] + 1}
        db.execute("COMMIT")
        return answer


def _monitor_run(config: RuntimeConfig, now: float, operation: str) -> reading_policy.Status:
    refusal = (
        "run-disabled"
        if config.model_calls_disabled
        else ""
        if math.isfinite(now) and now > 0
        else "store-unavailable"
    )
    if refusal:
        return _monitor_answer(config, reason=refusal)
    if operation == "read" and not os.path.lexists(reading_policy.store_path(config)):
        return _monitor_answer(config)
    try:
        return _monitor_transaction(config, now, operation)
    except (OSError, ValueError, RuntimeError, _SQL_ERROR):
        return _monitor_answer(config, reason="store-unavailable")


def monitor_status(config: RuntimeConfig, *, now: float) -> reading_policy.Status:
    """The monitor's own rolling answer: used and limit count ticks, never Analyze's readings."""
    return _monitor_run(config, now, "read")


def reserve_monitor(config: RuntimeConfig, *, now: float) -> reading_policy.Status:
    """Charge one tick before launch; a refusal, a pause or a shutdown charges nothing.

    The reason is `cap` at the board-wide rolling limit, `model-calls-paused` while paused,
    `run-disabled` under `--no-observer-model` and `stopping` once the runner has shut. An
    uncertain spend is never refunded by the caller, as `reserve` never refunds one.
    """
    return _monitor_run(config, now, "reserve")
