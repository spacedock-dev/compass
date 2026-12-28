"""Store a finished model check, and the receipts that guard a long one."""

from __future__ import annotations

import contextlib
import time
import uuid
from copy import deepcopy
from typing import TYPE_CHECKING, Any, NamedTuple

from compass_runtime import (
    analyze_diagnostics,
    annotation_file,
    annotation_records,
    annotation_words,
    codex_holds,
    levels,
    reading_evidence,
    reading_long_diagnostics,
    reading_records,
    reading_wording,
)
from compass_runtime.annotation_file import _ENDED_BY_COMPASS
from compass_runtime.annotation_records import _CHECK_CAP, _CHECK_LEVELS, _WITHHELD_REASON

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterator

    from compass_runtime.config import RuntimeConfig
    from compass_runtime.state import RuntimeState


class LongTarget(NamedTuple):
    """Private publication identity captured once for a long job, never public payload."""

    incarnation: str
    revision: int


_UNGUARDED_LONG_TARGET = object()


def _publication_receipts(
    existing: annotation_records.Annotation, job_id: str, *, long_publication: bool
) -> list[str] | str | None:
    if not long_publication:
        return (
            annotation_words.OUTCOME_UNCHANGED
            if job_id and job_id in existing.get("jobs", ())
            else None
        )
    receipts = existing.get("long_receipts", [])
    if receipts is None:
        return annotation_words.OUTCOME_REFUSED
    if job_id in receipts:
        return annotation_words.OUTCOME_UNCHANGED
    if len(receipts) >= annotation_records.LONG_RECEIPTS_CAP or job_id in existing.get("jobs", ()):
        # A legacy recent-job match is not a durable publication acknowledgment.
        return annotation_words.OUTCOME_REFUSED
    return [*receipts, job_id]


def long_receipt_acknowledged(
    config: RuntimeConfig,
    state: RuntimeState,
    harness: str,
    sid: str,
    *,
    job_id: str,
    incarnation: str,
    diagnostic_sink: Callable[[str], None] = print,
) -> bool:
    """Inspect one durable acknowledgment under the annotation lock; never write.

    The retirement owner holds the marker publication barrier and checks its
    current immutable job identity first. Revision may advance after an outcome
    was acknowledged; clear/recreation or an untrusted store cannot inherit it.
    This is not permission to publish, discard, resume or infer zero spending.
    """
    key = annotation_records._key(harness, sid)  # noqa: SLF001
    if (
        not config.annotations_enabled
        or not all(key)
        or key != (harness, sid)
        or annotation_records._long_incarnation(job_id) is None  # noqa: SLF001
        or annotation_records._long_incarnation(incarnation) is None  # noqa: SLF001
    ):
        return False
    with annotation_file._locked_store(config, state, diagnostic_sink) as store:  # noqa: SLF001
        if store is None or not store.trusted:
            return False
        entry = annotation_file.find(store.entries, *key)
        return bool(
            entry is not None
            and not annotation_records.is_discarded(entry)
            and not annotation_file._held(store, key)  # noqa: SLF001
            and entry.get("long_incarnation") == incarnation
            and (receipts := annotation_records._long_receipts(entry.get("long_receipts")))  # noqa: SLF001
            is not None
            and job_id in receipts
        )


@contextlib.contextmanager
def long_target_invalidated(
    config: RuntimeConfig,
    state: RuntimeState,
    harness: str,
    sid: str,
    *,
    target: LongTarget,
    diagnostic_sink: Callable[[str], None] = print,
) -> Iterator[bool]:
    """Hold positive target-supersession proof through explicit marker retirement.

    Caller holds the marker publication barrier before entering. No entry is
    created, migrated or written. Missing/Clear/malformed identities are unknown;
    only a different valid incarnation or strictly newer same-incarnation revision
    proves supersession. This proof permits neither publication nor execution.
    """
    key = annotation_records._key(harness, sid)  # noqa: SLF001
    if (
        not config.annotations_enabled
        or not all(key)
        or key != (harness, sid)
        or type(target) is not LongTarget
        or annotation_records._long_incarnation(target.incarnation) is None  # noqa: SLF001
        or type(target.revision) is not int
        or not 0 < target.revision < 2**53
    ):
        yield False
        return
    with annotation_file._locked_store(config, state, diagnostic_sink) as store:  # noqa: SLF001
        if store is None or not store.trusted or annotation_file._held(store, key):  # noqa: SLF001
            yield False
            return
        entry = annotation_file.find(store.entries, *key)
        if entry is None or annotation_records.is_discarded(entry):
            yield False
            return
        incarnation = annotation_records._long_incarnation(entry.get("long_incarnation"))  # noqa: SLF001
        yield bool(
            incarnation is not None
            and (incarnation != target.incarnation or entry["revisions"][-1]["n"] > target.revision)
        )


def release_long_receipt(
    config: RuntimeConfig,
    state: RuntimeState,
    harness: str,
    sid: str,
    *,
    job_id: str,
    incarnation: str,
    diagnostic_sink: Callable[[str], None] = print,
) -> str:
    """Remove one retired job's private receipt without changing its public outcome.

    The cleanup owner must hold the marker publication barrier and prove marker
    absence before calling. All long publication must take that barrier before
    this annotation lock and reread the marker; an earlier snapshot is not enough.
    Revision may advance, but a recreated annotation never inherits cleanup.
    """
    key = annotation_records._key(harness, sid)  # noqa: SLF001
    if (
        not config.annotations_enabled
        or not all(key)
        or key != (harness, sid)
        or annotation_records._long_incarnation(job_id) is None  # noqa: SLF001
        or annotation_records._long_incarnation(incarnation) is None  # noqa: SLF001
    ):
        return annotation_words.OUTCOME_REFUSED
    with annotation_file._locked_store(config, state, diagnostic_sink) as store:  # noqa: SLF001
        if store is None or not store.trusted:
            return (
                annotation_words.OUTCOME_UNWRITABLE
                if store is None
                else annotation_words.OUTCOME_UNTRUSTED
            )
        existing = annotation_file.find(store.entries, *key)
        if (
            existing is None
            or annotation_records.is_discarded(existing)
            or annotation_file._held(store, key)  # noqa: SLF001
            or existing.get("long_incarnation") != incarnation
            or (receipts := existing.get("long_receipts", [])) is None
        ):
            return annotation_words.OUTCOME_REFUSED
        if job_id not in receipts:
            return annotation_words.OUTCOME_UNCHANGED
        updated: annotation_records.Annotation = {
            **existing,
            "long_receipts": [receipt for receipt in receipts if receipt != job_id],
        }
        return annotation_file._commit(  # noqa: SLF001
            config,
            state,
            store,
            key,
            [updated if entry is existing else entry for entry in store.entries],
            diagnostic_sink=diagnostic_sink,
        )


def capture_long_target(
    config: RuntimeConfig,
    state: RuntimeState,
    harness: Any,
    sid: Any,
    *,
    diagnostic_sink: Callable[[str], None] = print,
) -> LongTarget | None:
    """Bind the current intent under its publication lock; migrate legacy identity only.

    No revision, words or public fields change. A failed capture cannot be
    replaced with an unguarded publication or recaptured midway through a job.
    """
    key = annotation_records._key(harness, sid)  # noqa: SLF001
    if not config.annotations_enabled or not all(key):
        return None
    with annotation_file._locked_store(config, state, diagnostic_sink) as store:  # noqa: SLF001
        if (
            store is None
            or not store.trusted
            or not store.writable
            or annotation_file._held(store, key)  # noqa: SLF001
        ):
            return None
        existing = annotation_file.find(store.entries, *key)
        # A discard record and a group label with no goal both hold no revision to
        # bind, so refuse before the incarnation below is written.
        if existing is None or not existing["revisions"]:
            return None
        incarnation = existing.get("long_incarnation")
        if "long_incarnation" not in existing:
            incarnation = uuid.uuid4().hex
            updated: annotation_records.Annotation = {**existing, "long_incarnation": incarnation}
            others = [entry for entry in store.entries if (entry["harness"], entry["sid"]) != key]
            if (
                annotation_file._commit(  # noqa: SLF001
                    config, state, store, key, [*others, updated], diagnostic_sink=diagnostic_sink
                )
                != annotation_words.OUTCOME_STORED
            ):
                return None
        if incarnation is None:
            return None
        return LongTarget(incarnation, existing["revisions"][-1]["n"])


def _long_target_matches(
    value: Any, entry: annotation_records.Annotation, assessment: reading_records.Assessment | None
) -> bool:
    return (
        isinstance(value, LongTarget)
        and annotation_records._long_incarnation(value.incarnation) is not None  # noqa: SLF001
        and type(value.revision) is int
        and value.revision > 0
        and value.incarnation == entry.get("long_incarnation")
        and value.revision == entry["revisions"][-1]["n"]
        and (assessment is None or assessment["revision_read"] == value.revision)
    )


def long_target_current(config: RuntimeConfig, harness: str, sid: str, target: LongTarget) -> bool:
    """Compare a captured target with disk without capture, migration, locks or writes.

    Atomic store replacement supplies a complete read, not an execution or
    publication barrier. Publication still checks again under its existing lock.
    """
    key = annotation_records._key(harness, sid)  # noqa: SLF001
    if not config.annotations_enabled or not all(key) or key != (harness, sid):
        return False
    store = annotation_file._read_store(config)  # noqa: SLF001
    entry = annotation_file.find(store.entries, *key)
    return bool(
        store.trusted
        and entry is not None
        and not annotation_records.is_discarded(entry)
        and not annotation_file._held(store, key)  # noqa: SLF001
        and _long_target_matches(target, entry, None)
    )


def record_reading(  # noqa: PLR0913 (independent outcome fields at the shared write seam)
    config: RuntimeConfig,
    state: RuntimeState,
    harness: Any,
    sid: Any,
    *,
    assessment: reading_records.Assessment,
    completed_at: float | None = None,
    check_level: str = levels.NOT_ENOUGH,
    diagnostic_sink: Callable[[str], None] = print,
    job_id: str = "",
    on_a_check: Collection[str] = frozenset(),
    analyze_diagnostic: dict[str, Any] | None = None,
    long_diagnostic: dict[str, Any] | None = None,
    long_target: Any = _UNGUARDED_LONG_TARGET,
    long_publication: bool = False,
    long_publish_guard: Callable[[annotation_records.Annotation], bool] | None = None,
    evidence: reading_evidence.Record | None = None,
    prompt_setting: analyze_diagnostics.PressSetting | None = None,
) -> str:
    """Store one reading beside the words it read. Returns an `OUTCOMES` token.

    The count goes up whether or not the reading is usable, because the
    reader's capacity was spent either way and the control shows what they
    have spent. Any previously withheld reason is cleared: a reading arrived,
    so the sentence saying why one did not is no longer true.

    `on_a_check` names the lines this reading answers on a check that passed
    (`reading_rules.lines_on_a_check`), which the store cannot tell from the fact ids
    it keeps; an earlier departure on one of them goes for good.

    Supplying `long_target` opts into incarnation/revision validation under
    the publication lock. Explicit None or any malformed target refuses.
    `long_publication=True` also requires a 32-hex job ID and atomically keeps
    its unretired receipt; the recent ordinary-job list is not that guarantee.
    Optional `long_diagnostic` requires that receipt path and exact accounting
    matching this attempted job. A kept ordinary outcome clears old long metrics;
    a late assessment that is not kept preserves the standing diagnostics.
    `long_publish_guard`, only with long_publication, receives an independent
    current entry under the annotation lock, before any write or replay answer.
    It must be a short read-only check returning exactly True; no nested writers,
    policy writes, source scans or model work. Exceptions refuse the new outcome.

    `evidence` is the record of what this reading read (`reading_evidence.capture`), stored beside
    it in the same write and only with it: a reading that is not kept leaves the standing one's
    record, and a reading stored without one draws no level.
    """
    return _record(
        config,
        state,
        harness,
        sid,
        assessment=assessment,
        completed_at=completed_at,
        check_level=check_level,
        withheld="",
        spent=True,
        diagnostic_sink=diagnostic_sink,
        job_id=job_id,
        on_a_check=on_a_check,
        analyze_diagnostic=analyze_diagnostic,
        long_diagnostic=long_diagnostic,
        long_target=long_target,
        long_publication=long_publication,
        long_publish_guard=long_publish_guard,
        evidence=evidence,
        prompt_setting=prompt_setting,
    )


def record_withheld(  # noqa: PLR0913 (independent outcome fields at the shared write seam)
    config: RuntimeConfig,
    state: RuntimeState,
    harness: Any,
    sid: Any,
    *,
    reason: str,
    spent: bool,
    charge_unknown: bool = False,
    completed_at: float | None = None,
    diagnostic_sink: Callable[[str], None] = print,
    job_id: str = "",
    analyze_diagnostic: dict[str, Any] | None = None,
    long_diagnostic: dict[str, Any] | None = None,
    long_target: Any = _UNGUARDED_LONG_TARGET,
    long_publication: bool = False,
    long_publish_guard: Callable[[annotation_records.Annotation], bool] | None = None,
    prompt_setting: analyze_diagnostics.PressSetting | None = None,
) -> str:
    """Store why there is no reading. Returns an `OUTCOMES` token.

    `job_id` names the reading job this outcome ends. An entry that already
    holds it answers `unchanged` and counts nothing, so one job is one attempt
    however many times its outcome reaches the store.

    `spent` is the difference between a press that reached the model and one
    that never could. A missing Codex CLI costs nothing and must not count
    against a reader who has spent nothing; a model call that started and then
    failed has already cost them, and the count says so.

    A recovery with charge_unknown counts locally but cannot attest to a daily charge.

    A previous reading is NOT cleared. It was true when it was made and it
    still names the revision it read; a later press that could not produce one
    does not retract it.

    `long_target` has the same opt-in, fail-closed meaning as `record_reading`.
    `long_publication=True` keeps the same durable receipt even when unspent;
    a zero-spent job is acknowledged without incrementing the job count.
    Optional `long_diagnostic` is separate from the one-invocation measurement;
    its exact receipt-derived attempted_job must agree with `spent`. Unknown or
    minimum accounting cannot be acknowledged here. None clears old long metrics.
    `long_publish_guard` has record_reading's post-lock contract. An eventual
    cleanup-only replay owner must inspect a durable receipt separately; a
    refused new-publication guard is not an acknowledgment or discard decision.

    `prompt_setting` is the Prompt size limit and route the press read at; with it, the stored
    smaller size follows `analyze_diagnostics.prompt_sizing_after` under the lock. Without it
    (a recovered marker, a long job) the stored size is kept as it is.
    """
    if reason not in reading_wording.WITHHELD:
        return annotation_words.OUTCOME_REFUSED
    return _record(
        config,
        state,
        harness,
        sid,
        assessment=None,
        completed_at=completed_at,
        withheld=reading_wording.WITHHELD[reason],
        spent=spent,
        charge_unknown=charge_unknown,
        diagnostic_sink=diagnostic_sink,
        job_id=job_id,
        analyze_diagnostic=analyze_diagnostic,
        long_diagnostic=long_diagnostic,
        long_target=long_target,
        long_publication=long_publication,
        long_publish_guard=long_publish_guard,
        prompt_setting=prompt_setting,
    )


def _recorded_job(
    updated: annotation_records.Annotation,
    existing: annotation_records.Annotation,
    job_id: str,
    receipts: list[str] | None,
) -> None:
    """Add this job to the ids the entry remembers, when an outcome names one."""
    if job_id:
        updated["jobs"] = [*existing.get("jobs", ()), job_id][
            -annotation_records.RECORDED_JOBS_CAP :
        ]
    if receipts is not None:
        updated["long_receipts"] = receipts


def _with_reading(
    updated: annotation_records.Annotation,
    existing: annotation_records.Annotation,
    assessment: reading_records.Assessment,
    on_a_check: Collection[str],
    evidence: reading_evidence.Record | None = None,
    completed_at: float | None = None,
) -> bool:
    """Put a new reading on the entry, with what it leaves earlier. False when it was not kept.

    From the reading being replaced, under the caller's lock: the store holds one reading, so
    this is the only moment its departures can be kept (owner, 2026-10-30).

    A reading ordered before the standing one leaves it standing: replacing it would file the
    newer reading's departures as "earlier" than the one beside them, and the late one is the
    only thing refused, so no stored row is lost. The order is the intent revision read, then
    the time: a reading of a newer revision wins though a clock stepped back gave it an older
    time. Equal on both replaces, and a standing reading with no time gives way.
    """
    standing = existing.get("assessment")
    if standing:
        standing_at = standing.get("read_at")
        new_at = assessment.get("read_at")
        standing_revision = standing["revision_read"]
        new_revision = assessment["revision_read"]
        if new_revision < standing_revision or (
            new_revision == standing_revision and standing_at and new_at and new_at < standing_at
        ):
            return False
    updated["assessment"] = assessment
    if existing["harness"] == "codex":
        completion = reading_records.valid_prompt_time(
            assessment.get("read_at") if completed_at is None else completed_at
        )
        if completion is not None:
            updated["reading_completed_at"] = completion
            updated["reading_generation"] = uuid.uuid4().hex
    # Only a record of this very reading; any other leaves it with none, which draws no level.
    checked = reading_evidence.validate(evidence)
    if checked is not None and checked["read_at"] == assessment.get("read_at"):
        updated["reading_evidence"] = checked
    priors = annotation_records._departures_cleared(  # noqa: SLF001
        existing, assessment, existing["revisions"][-1], on_a_check
    )
    if priors:
        updated["prior_departures"] = priors
    return True


def _long_publish_allowed(
    guard: Callable[[annotation_records.Annotation], bool] | None,
    existing: annotation_records.Annotation,
) -> bool:
    if guard is None:
        return True
    try:
        return guard(deepcopy(existing)) is True
    except Exception:  # noqa: BLE001 - unknown eligibility cannot acknowledge a long result
        return False


def _check_outcome(reason: str | None, level: str, *, stored: bool) -> str:
    if not stored or reason in (
        reading_wording.WITHHELD_CANCELLED,
        reading_wording.WITHHELD_DISCARDED,
        reading_wording.WITHHELD_UNSTORED,
        reading_wording.WITHHELD_LONG_INTENT_CHANGED,
        reading_wording.WITHHELD_LONG_PERMISSION_CHANGED,
    ):
        return "discarded"
    if reason:
        return "failed"
    return level if level in _CHECK_LEVELS else levels.NOT_ENOUGH


def _append_check(
    existing: annotation_records.Annotation,
    entry: annotation_records.Annotation,
    attempt: annotation_records.CheckAttempt,
    reason: str | None,
) -> None:
    if reason and annotation_records._failure_reason(reason) and attempt["outcome"] == "failed":  # noqa: SLF001
        attempt["reason"] = reason
    # Recovery can find only a group after the reader discarded the goal
    # and forgot the discard. There is no annotation to own a new attempt.
    if entry["revisions"]:
        entry["check_attempts"] = [*existing.get("check_attempts", ()), attempt][-_CHECK_CAP:]


def _record(  # noqa: C901, PLR0913 (the shared publication guards and the two callers' fields)
    config: RuntimeConfig,
    state: RuntimeState,
    harness: Any,
    sid: Any,
    *,
    assessment: reading_records.Assessment | None,
    completed_at: float | None = None,
    check_level: str = levels.NOT_ENOUGH,
    withheld: str,
    spent: bool,
    charge_unknown: bool = False,
    diagnostic_sink: Callable[[str], None] = print,
    job_id: str = "",
    on_a_check: Collection[str] = frozenset(),
    analyze_diagnostic: dict[str, Any] | None = None,
    long_diagnostic: dict[str, Any] | None = None,
    long_target: Any = _UNGUARDED_LONG_TARGET,
    long_publication: bool = False,
    long_publish_guard: Callable[[annotation_records.Annotation], bool] | None = None,
    evidence: reading_evidence.Record | None = None,
    prompt_setting: analyze_diagnostics.PressSetting | None = None,
) -> str:
    """The shared write behind `record_reading` and `record_withheld`.

    Speaks the mutators' vocabulary: a reading of a session nobody annotated
    is `OUTCOME_REFUSED`, like any other request the store will not take.
    """
    checked_diagnostic = analyze_diagnostics.validate(analyze_diagnostic, spent=spent)
    checked_long = reading_long_diagnostics.validate(long_diagnostic)
    if (
        not config.annotations_enabled
        or (analyze_diagnostic is not None and checked_diagnostic is None)
        or (
            long_diagnostic is not None
            and (
                checked_long is None
                or not long_publication
                or type(spent) is not bool
                or checked_long["accounting"]["state"] != "exact"
                or checked_long["accounting"]["attempted_job"] != int(spent)
            )
        )
        or (
            long_publish_guard is not None
            and (not long_publication or not callable(long_publish_guard))
        )
        or type(long_publication) is not bool
        or (
            long_publication
            and (
                annotation_records._long_incarnation(job_id) is None  # noqa: SLF001
                or long_target is _UNGUARDED_LONG_TARGET
            )
        )
    ):
        return annotation_words.OUTCOME_REFUSED
    key = annotation_records._key(harness, sid)  # noqa: SLF001
    if not key[0] or not key[1]:
        return annotation_words.OUTCOME_REFUSED
    # From disk under the lock, for `annotate`'s reason: a save made by a
    # second dashboard since this one's last collection is carried forward
    # rather than written away.
    with annotation_file._locked_store(config, state, diagnostic_sink) as store:  # noqa: SLF001
        if store is None or not store.trusted:
            return (
                annotation_words.OUTCOME_UNWRITABLE
                if store is None
                else annotation_words.OUTCOME_UNTRUSTED
            )
        current = store.entries
        existing = annotation_file.find(current, *key)
        if (
            existing is None
            or annotation_records.is_discarded(existing)
            # A group label saved before any goal: there are no words to have read.
            or (assessment is not None and not existing["revisions"])
            or (
                long_target is not _UNGUARDED_LONG_TARGET
                and not _long_target_matches(long_target, existing, assessment)
            )
            or not _long_publish_allowed(long_publish_guard, existing)
        ):
            # A reading of nothing is not a reading. There is no baseline to
            # have read, and inventing an entry here would put a row on the
            # board for a session nobody annotated.
            #
            # A discard record is the same answer one state further on, and
            # refusing it is what keeps the record text-free: `withheld` is a
            # sentence and `readings` a count, and hanging either off a record
            # would make it an entry with something in it (DRC-4565).
            return annotation_words.OUTCOME_REFUSED
        receipts = _publication_receipts(existing, job_id, long_publication=long_publication)
        if isinstance(receipts, str):
            return receipts
        updated: annotation_records.Annotation = {
            "harness": existing["harness"],
            "sid": existing["sid"],
            "revisions": existing["revisions"],
        }
        _recorded_job(updated, existing, job_id, receipts)
        stored = True
        if assessment is not None:
            stored = _with_reading(
                updated, existing, assessment, on_a_check, evidence, completed_at
            )
        # A Cancel can win the final seal after the CLI reported a real overflow. Keep its
        # budget, while the cancelled check itself keeps no failure copy.
        reason = _WITHHELD_REASON.get(withheld)
        ended_by_compass = reason in _ENDED_BY_COMPASS
        if prompt_setting is not None:
            updated["prompt_sizing"] = analyze_diagnostics.prompt_sizing_after(
                existing.get("prompt_sizing"),
                None
                if ended_by_compass and reason != reading_wording.WITHHELD_CANCELLED
                else checked_diagnostic,
                *prompt_setting,
            )
        if ended_by_compass and checked_diagnostic is not None:
            checked_diagnostic.pop("cli_failure", None)
        # Explicit None clears a previous attempt's measurement. A late
        # assessment that was not kept cannot replace its diagnostic either.
        updated["reading_diagnostic"] = (
            checked_diagnostic if stored else existing.get("reading_diagnostic")
        )
        updated["long_diagnostic"] = (
            checked_long
            if stored
            else reading_long_diagnostics.validate(existing.get("long_diagnostic"))
        )
        written = time.time()
        outcome = _check_outcome(reason, check_level, stored=stored)
        if withheld:
            # An unspent retry can have the same reason as the last charged attempt.
            updated["withheld_spent"] = (
                spent
                and not charge_unknown
                and outcome == "failed"
                and annotation_records._failure_reason(reason)  # noqa: SLF001
            )
            updated["withheld"] = withheld
            updated["withheld_at"] = written
        elif stored and "withheld" in existing:
            # Cleared rather than carried: a reading arrived and was kept. A late one that was
            # not kept leaves the note that the latest press produced none.
            updated["withheld"] = ""
            updated["withheld_spent"] = False
        if spent:
            updated["readings"] = existing.get("readings", 0) + 1
            attempt: annotation_records.CheckAttempt = {
                "at": reading_records.valid_prompt_time(completed_at) or written,
                "outcome": outcome,
            }
            _append_check(existing, updated, attempt, reason)
        updated["written"] = written
        others = [e for e in current if (e["harness"], e["sid"]) != key]
        completion = updated.get("reading_completed_at")
        outcome = annotation_file._commit(  # noqa: SLF001
            config,
            state,
            store,
            key,
            [*others, annotation_file._carried(existing, updated)],  # noqa: SLF001
            diagnostic_sink=diagnostic_sink,
        )
        # Close while this is still the latest assessment. If the hold write
        # fails, the separately persisted completion supports lazy closure.
        if outcome == annotation_words.OUTCOME_STORED and completion is not None:
            codex_holds.close_locked(config, {key[1]: annotation_file._hold_completion(updated)})  # noqa: SLF001
        return outcome
