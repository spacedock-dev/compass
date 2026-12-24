"""Discard one session's typed words, and sweep the store for `--forget`.

`--forget` drops discard records and check attempts. It does not reach the words a reader typed.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from compass_runtime import (
    annotation_file,
    annotation_locks,
    annotation_records,
    annotation_words,
    dismissals,
    reading_records,
)

if TYPE_CHECKING:
    from collections.abc import Callable, MutableMapping

    from compass_runtime.config import RuntimeConfig
    from compass_runtime.state import RuntimeState


def unmatchable_key(key: tuple[str, str], reason: MutableMapping[str, str | int] | None) -> str:
    if key[0] and key[1]:
        return annotation_file._unmatched(reason, annotation_words.CLAUDE_SHORT_ID)  # noqa: SLF001
    if reason is not None:
        reason["code"] = "unmatchable_session"
    return annotation_words.OUTCOME_REFUSED


def _discard_absent(
    key: tuple[str, str],
    reason: MutableMapping[str, str | int] | None,
    receipt: dict[str, int] | None,
) -> str:
    # An older, overlong Claude key can still have words to withdraw.
    # Without an entry the same matchability rule as a first save applies.
    if not dismissals.is_matchable(*key):
        return unmatchable_key(key, reason)
    if receipt is not None:
        receipt["removed_revisions"] = 0
    return annotation_words.OUTCOME_STORED


def clear(  # noqa: PLR0913 - independent write guards and receipts
    config: RuntimeConfig,
    state: RuntimeState,
    harness: Any,
    sid: Any,
    *,
    reason: MutableMapping[str, str | int] | None = None,
    now: float | None = None,
    diagnostic_sink: Callable[[str], None] = print,
    receipt: dict[str, int] | None = None,
    expected_revision: Any = None,
    expected_resume_id: str | None = None,
) -> str:
    """Forget one session's words entirely. Returns an `OUTCOMES` token.

    Every revision goes, not just the latest. A reader clearing the field is
    withdrawing the request, and leaving the history behind would keep it
    citable by an assessment. That reasoning is unchanged by the record this
    now leaves in the entry's place (DRC-4565): the record holds no text of
    any kind, so there is nothing in it for an assessment to cite, and the
    assessment itself goes with the revisions.

    What the record does hold is the moment, so the act outlives the thirty
    second cue that announced it, and the last revision number, so a later
    save does not reuse one. A session that had no entry gets no record:
    discarding nothing is not a discard, and inventing one here would put a
    deletion on the board that never happened.

    The outcome for that case stays `STORED` rather than becoming `UNCHANGED`,
    which the test pinning it gives the reason for: the caller withdraws
    departure rows only on `STORED`, and an annotation evicted out from under
    its rows would otherwise leave them quoting forever.

    `receipt["removed_revisions"]` is how many revisions this call took, counted from the
    file under the lock and set only once the write landed (DRC-4939). The caller decides what
    else to take with the words from it, never from `active`, whose cached copy a save in
    another tab can outrun: a discard decided on that copy left the summary standing under
    words that had gone. A save that lands after is a new revision over the record.

    `expected_revision`, when sent, names the latest revision the page drew and is checked
    under the lock, as `settle` checks it: a save another tab or dashboard made since is newer
    words this reader never saw, so the discard is refused and takes nothing. Sent as anything
    but an int it is refused. Not sent, a save that lands first is a revision this call takes too,
    which is what an older page that names none always did. A session with no live revisions
    has nothing newer to protect, so the check does not apply to it.
    """
    if not config.annotations_enabled:
        return annotation_words.OUTCOME_REFUSED
    key = annotation_records._key(harness, sid)  # noqa: SLF001
    if (
        not key[0]
        or not key[1]
        or (
            expected_revision is not None
            and (isinstance(expected_revision, bool) or not isinstance(expected_revision, int))
        )
    ):
        return annotation_words.OUTCOME_REFUSED
    stamp = time.time() if now is None else now
    with annotation_file._locked_store(config, state, diagnostic_sink, target=key) as store:  # noqa: SLF001
        refused = annotation_file._unwritten(  # noqa: SLF001
            config,
            state,
            store,
            key,
            reason,
            expected_resume_id,
            expected_revision,
            require_current_revision=True,
            unmatched_message=annotation_words.CLAUDE_DISCARD_UNPROVEN,
        )
        if store is None or refused:
            return refused
        current = store.entries
        existing = annotation_file.find(current, *key)
        if existing is None:
            annotation_file._cache(state, current)  # noqa: SLF001
            return _discard_absent(key, reason, receipt)
        others = tuple(e for e in current if (e["harness"], e["sid"]) != key)
        removed = 0
        if not existing["revisions"] and not annotation_records.is_discarded(existing):
            kept: list[annotation_records.Annotation] = list(others)
        elif annotation_records.is_discarded(existing):
            # Already recorded, and the stamp does not move: the record says
            # when the words went, and a second press deleted nothing.
            annotation_records._group_on(existing, None)  # noqa: SLF001
            kept = [*others, existing]
        elif expected_revision is not None and expected_revision != existing["revisions"][-1]["n"]:
            # The newer words go into this process's copy, so the reply's
            # revision is the one that refused this press and not the one it drew.
            annotation_file._cache(state, current)  # noqa: SLF001
            return annotation_words.OUTCOME_REFUSED
        else:
            removed = len(existing["revisions"])
            record: annotation_records.Annotation = {
                "harness": existing["harness"],
                "sid": existing["sid"],
                "revisions": (),
                "discarded": stamp,
                "discarded_revision": existing["revisions"][-1]["n"],
            }
            kept = [*others, record]
        # Inside the lock, for `annotate`'s reason.
        outcome = annotation_file._commit(  # noqa: SLF001
            config,
            state,
            store,
            key,
            kept,
            reason=reason,
            diagnostic_sink=diagnostic_sink,
            expected_resume_id=expected_resume_id or None,
            unmatched_message=annotation_words.CLAUDE_DISCARD_UNPROVEN,
        )
        if receipt is not None and outcome == annotation_words.OUTCOME_STORED:
            receipt["removed_revisions"] = removed
        return outcome


@dataclass
class ForgetReceipt:
    unmatched: bool = False
    repeated_fields: bool = False
    damaged_numbers: bool = False
    retained_markers: bool = False
    removed_markers: bool = False
    removed_checks: bool = False


def _sweep_fields(source: str, begin: int, row: dict[str, Any], receipt: ForgetReceipt) -> set[str]:
    revisions = row.get("revisions")
    if isinstance(revisions, list) and any(
        annotation_records._revision_number(r) is None  # noqa: SLF001
        for r in revisions
    ):
        receipt.damaged_numbers = True
    if "discarded" not in row and "check_attempts" not in row:
        return set()
    # The decoder keeps the last value for a repeated key. An empty second
    # revisions list can hide the reader's words in the first.
    count = 0
    has_history = False
    for key, _, _, _, value in annotation_records._json_members(source, begin):  # noqa: SLF001
        count += 1
        if key == "check_attempts" and value:
            has_history = True
    if count != len(row):
        if has_history or "discarded" in row:
            receipt.repeated_fields = True
        return set()
    if revisions == [] and reading_records.valid_prompt_time(row.get("discarded")) is not None:
        return {"check_attempts", "discarded", "discarded_revision"}
    if "discarded" in row:
        receipt.retained_markers = True
    return {"check_attempts"} if row.get("check_attempts") else set()


def _sweep(config: RuntimeConfig, source: str, receipt: ForgetReceipt) -> str | None:
    # The display cap, revision parser and history validator can each hide
    # records. Only the locked original can account for every owner.
    (bounds,) = [
        (pos, end)
        for key, _, pos, end, _ in annotation_records._json_members(source, source.index("{"))  # noqa: SLF001
        if key == "entries"
    ]
    start, stop = bounds
    paths = None
    kept: list[str] = []
    changed = False
    for _, begin, _, end, row in annotation_records._json_members(source, start):  # noqa: SLF001
        kept.append(source[begin:end])
        if not isinstance(row, dict):
            continue
        remove = _sweep_fields(source, begin, row, receipt)
        if not remove:
            continue
        owner = row.get("harness"), row.get("sid")
        harness, sid = annotation_records._key(*owner)  # noqa: SLF001
        if not harness or not sid or (harness, sid) != owner:
            receipt.unmatched = True
            continue
        marker_fields = {"harness", "sid", "revisions"}
        if annotation_file.claude_prefix(harness, sid):
            if paths is None:
                paths = annotation_file._claude_paths(config)  # noqa: SLF001
            native = annotation_file._native_id(paths.get(sid))  # noqa: SLF001
            if not native or row.get("claude_id") != native:
                receipt.unmatched = True
                continue
            marker_fields.add("claude_id")
        changed = True
        receipt.removed_markers |= "discarded" in remove
        receipt.removed_checks |= bool(row.get("check_attempts"))
        if "discarded" in remove and row.keys() - remove <= marker_fields:
            kept.pop()
            continue
        kept[-1] = (
            "{"
            + ",".join(
                source[first:last]
                for key, first, _, last, _ in annotation_records._json_members(source, begin)  # noqa: SLF001
                if key not in remove
            )
            + "}"
        )
    if not changed:
        return None
    return source[: start + 1] + ",".join(kept) + source[stop - 1 :]


def forget(config: RuntimeConfig, *, receipt: ForgetReceipt | None = None) -> str:
    """Drop check attempts and discard records, keeping words and unbound records intact.

    A sweep and not a delete, which is the whole of the distinction `--forget`
    rests on: that command removes the machine's memory of what it OBSERVED,
    and a record that Compass deleted something is squarely that class, while
    the words a reader typed are not. The module docstring's price -- that
    `--forget` does not reach this store -- still holds for those words.

    Reads and writes the file itself rather than going through `load` and
    `save`, so `annotations_enabled` cannot change the answer. `history.forget`
    is deliberately independent of its own flag for the reason its docstring
    gives -- someone turning the feature off and then asking for the file to go
    must not be told there was nothing to delete -- and a store still holding
    records is exactly that state: measured under `--no-annotations`, the sweep
    reported nothing to remove over a file that still held one.

    A bool folded "there was nothing to remove" together with "the store could
    not be written", in the one command whose whole product is telling the
    reader what went. `_write`'s own failure line is silenced here because it
    says what a reader typed will be gone, which is the opposite of what this
    failure means: nothing was written, so every record and every word stands.
    """
    if not os.path.lexists(annotation_locks.store_path(config)):
        # Nothing to sweep, and no reason to make a state home and a lock file
        # on a machine that never saved anything. A save racing this adds
        # words, and this writes nothing, so nothing is lost.
        return annotation_words.FORGET_NOTHING
    silent: Callable[[str], None] = lambda _line: None  # noqa: E731
    # Under the dashboards' lock with no state of its own: `--forget` refuses a
    # running dashboard on its port, and a second dashboard on another port
    # shares this file (DRC-4661).
    with annotation_file._locked_store(config, None, silent) as store:  # noqa: SLF001
        if store is None or not store.trusted:
            # A store this build cannot read is never written over: the sweep
            # would keep only what it could parse, which is nothing.
            return (
                annotation_words.FORGET_UNWRITABLE
                if store is None
                else annotation_words.FORGET_UNTRUSTED
            )
        receipt = receipt or ForgetReceipt()
        try:
            swept = _sweep(config, store.source.decode("utf-8"), receipt) if store.source else None
        except (ValueError, RecursionError):
            return annotation_words.FORGET_UNTRUSTED
        kept_unbound = receipt.unmatched or receipt.repeated_fields or receipt.retained_markers
        if swept is None:
            return (
                annotation_words.FORGET_KEPT_UNBOUND
                if kept_unbound
                else annotation_words.FORGET_NOTHING
            )
        if store.writable and annotation_file._write(  # noqa: SLF001
            config, (), diagnostic_sink=silent, swept=swept
        ):
            return (
                annotation_words.FORGET_SWEPT_EXCEPT_UNBOUND
                if kept_unbound
                else annotation_words.FORGET_SWEPT
            )
        return annotation_words.FORGET_UNWRITABLE
