"""Annotations: what the reader typed a session should achieve and produce.

DRC-4508. The third thing Compass writes on the reader's behalf, after the
dismissal store and the history store, and the only one holding text the reader
composed rather than text a harness published.

Shaped on `dismissals` deliberately, and it departs from it in exactly one
place, which is the whole design decision here. A dismissal lapses when the
session moves again, because "I have handled this" is answered by later
activity. An annotation does not lapse, because "this is what I asked for" is
not answered by later activity — that is the thing it exists to be compared
against. There is no watermark in this store, and nothing in it takes an
activity argument, which is the shape that says so. A predicate asserting it
used to stand here and was deleted: it ignored the very argument the rule is
about and nothing called it, so mutating the binding left its test green. The
rule is held where it is observable instead, on the published row.

Bounded by two counts and no time-to-live, for `dismissals._bounded`'s reason:
a TTL would delete the reader's own words while the session they describe is
still on the board.

This file holds what a reader saves. The store's other files sit beside it:
`annotation_records` has the stored types and their validation, `annotation_file`
the reads and writes (and the two counts above), `annotation_locks` who may write,
`annotation_readings` a finished check, `annotation_discard` the discard and
`--forget`, `annotation_prompts` the offered prompts, `annotation_view` the
published shape and `annotation_words` the sentences.

Two acceptance criteria of DRC-4508 are not met by this store and are not
quietly skipped. Binding across a *live* harness resume needs real captures
under `docs/captures/`, which desk research cannot produce. And the
later-conflicting-instruction rule needs a detector that does not exist. The
resolution shape is buildable; nothing in this store carries it yet.

The module map and dependency rules are in docs/design-runtime-architecture.md.
"""

from __future__ import annotations

import math
import time
from copy import deepcopy
from typing import TYPE_CHECKING, Any

from compass_runtime import (
    annotation_file,
    annotation_prompts,
    annotation_records,
    annotation_view,
    annotation_words,
    codex_holds,
    reading_ledger,
    reading_records,
    records,
)
from compass_runtime.redaction import rows as redaction_rows

if TYPE_CHECKING:
    from collections.abc import (
        Callable,
        Mapping,
        MutableMapping,
        Sequence,
    )

    from compass_runtime.config import RuntimeConfig
    from compass_runtime.state import CodexOwner, RuntimeState


def _carry_group(
    existing: annotation_records.Annotation | None,
    updated: annotation_records.Annotation,
    group: Any,
) -> None:
    annotation_records._group_on(  # noqa: SLF001
        updated,
        annotation_records.group_text(group)
        if group is not None
        else existing.get("group")
        if existing
        else None,
    )


def set_group(  # noqa: PLR0913 - independent write guards and receipts
    config: RuntimeConfig,
    state: RuntimeState,
    harness: Any,
    sid: Any,
    *,
    reason: MutableMapping[str, str | int] | None = None,
    group: Any,
    expected_resume_id: str | None = None,
    expected_revision: int | None = None,
    now: float | None = None,
    diagnostic_sink: Callable[[str], None] = print,
) -> str:
    """Save local display metadata without minting or changing any intent revision."""
    key = annotation_records._key(harness, sid)  # noqa: SLF001
    label = annotation_records.group_text(group)
    if not config.annotations_enabled or not all(key) or label is None:
        return annotation_words.OUTCOME_REFUSED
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
            unmatched_message=annotation_words.CLAUDE_GROUP_UNPROVEN,
        )
        if store is None or refused:
            return refused
        existing = annotation_file.find(store.entries, *key)
        if (existing.get("group", "") if existing else "") == label:
            annotation_file._cache(  # noqa: SLF001
                state,
                annotation_file._bounded(store.entries, config.annotation_max_sessions),  # noqa: SLF001
            )
            return annotation_words.OUTCOME_UNCHANGED
        updated: annotation_records.Annotation = (
            deepcopy(existing) if existing else {"harness": key[0], "sid": key[1], "revisions": ()}
        )
        updated.pop("group", None)
        if label:
            updated["group"] = label
        updated["written"] = time.time() if now is None else now
        others = [entry for entry in store.entries if (entry["harness"], entry["sid"]) != key]
        if label or updated["revisions"] or annotation_records.is_discarded(updated):
            others.append(updated)
        return annotation_file._commit(  # noqa: SLF001
            config,
            state,
            store,
            key,
            others,
            reason=reason,
            diagnostic_sink=diagnostic_sink,
            expected_resume_id=expected_resume_id or None,
            preserve_intent=True,
            unmatched_message=annotation_words.CLAUDE_GROUP_UNPROVEN,
        )


# One keyword per field a save may carry, each independent; bundling them would
# hide which one a caller left alone.
def annotate(  # noqa: PLR0913
    config: RuntimeConfig,
    state: RuntimeState,
    harness: Any,
    sid: Any,
    *,
    expected_resume_id: str | None = None,
    group: Any = None,
    goal: Any = None,
    output: Any = None,
    lines: Any = None,
    expected_revision: Any = None,
    origins: Any = None,
    now: float | None = None,
    window_start: Any = None,
    read_from_now: bool = False,
    receipt: MutableMapping[str, int] | None = None,
    reason: MutableMapping[str, str | int] | None = None,
    found_sources: Sequence[codex_holds.NativeReference] | None = None,
    direction_source: codex_holds.NativeReference | None = None,
    native_source_lookup: Callable[[], Sequence[Mapping[str, Any]]] | None = None,
    diagnostic_sink: Callable[[str], None] = print,
) -> str:
    """Save what the reader typed. Returns an `OUTCOMES` token.

    An optional `reason` mapping receives line validation or transcript ownership refusals.

    `lines` replaces the whole outcome list, `[]` clears it, and None leaves it
    alone. Replacing a stored list needs `expected_revision`, the revision the
    list was drafted against, so a second tab or a page older than the
    checklist cannot silently undo the first one's edits. `output` is the
    one-line form such an older page posts: it saves as a list of that one
    line only where no list is stored yet, and it is refused over any stored
    list, because that page sends no revision and never showed the lines.
    `origins`, beside `lines`, names the stored line each posted line came
    from (or None for a new one), so a line keeps its own entry when two
    share text; the store checks the text, so it can only keep a source,
    never claim one.

    `window_start` is the server's `reading_records.typed_window_start` for this save,
    computed from the session's record at `now`; None, or anything that is not
    a moment at or before the save, opens the window at the save. It opens a
    window only for a first save, or when `read_from_now` asks for one: a later
    save keeps the start the reading already had (docs/design-reading-a-session.md,
    "Amended 2026-10-21 (owner): editing the goal keeps the reading's start").
    """
    if group is not None and annotation_records.group_text(group) is None:
        return annotation_words.OUTCOME_REFUSED
    if group is not None and goal is None and output is None and lines is None:
        return set_group(
            config,
            state,
            harness,
            sid,
            group=group,
            expected_revision=expected_revision,
            expected_resume_id=expected_resume_id,
            now=now,
            reason=reason,
            diagnostic_sink=diagnostic_sink,
        )
    if reason is not None:
        reason.clear()
    legacy = lines is None and isinstance(output, str)
    if legacy:
        lines = [output]
    guarded_sources = found_sources if direction_source is None else [direction_source]
    if (expected_revision is not None or guarded_sources is not None) and (
        isinstance(expected_revision, bool) or not isinstance(expected_revision, int)
    ):
        return annotation_words.OUTCOME_REFUSED
    aligned = _aligned_origins(origins, lines, config.annotation_line_cap_chars)
    if aligned is False or (
        guarded_sources is not None
        and (harness != "codex" or not guarded_sources or native_source_lookup is None)
    ):
        return annotation_words.OUTCOME_REFUSED
    options: dict[str, Any] = {
        "legacy_output": legacy,
        "origins": aligned,
        "read_from_now": read_from_now,
    }
    if guarded_sources is not None:
        options.update(
            native_sources=guarded_sources,
            native_source_lookup=native_source_lookup,
            empty_goal_only=found_sources is not None,
        )
    if expected_revision is not None:
        options["expected_revision"] = expected_revision
    return _annotate(
        config,
        state,
        (harness, sid),
        goal=goal,
        group=group,
        lines=lines,
        now=now,
        adoption=options,
        expected_resume_id=expected_resume_id,
        receipt=receipt,
        reason=reason,
        window_start=window_start,
        diagnostic_sink=diagnostic_sink,
    )


def _aligned_origins(origins: Any, lines: Any, cap: int) -> list[int | None] | bool | None:
    """`origins` kept beside the lines `_typed_lines` keeps; None if none sent, False if bad."""
    if origins is None:
        return None
    if (
        not isinstance(origins, list)
        or not isinstance(lines, (list, tuple))
        or len(origins) != len(lines)
        or not all(
            item is None or (isinstance(item, int) and not isinstance(item, bool) and item >= 0)
            for item in origins
        )
    ):
        return False
    return [
        origin
        for origin, line in zip(origins, lines, strict=True)
        if isinstance(line, str) and redaction_rows.safe_text(line, cap).strip()
    ]


def _sourced(
    texts: list[str],
    previous: tuple[annotation_records.OutcomeLine, ...],
    origins: Sequence[int | None] | None = None,
) -> tuple[annotation_records.OutcomeLine, ...]:
    """The lines to store, each with the source the server gives it.

    The client never names a source. Each `entry` line of the revision before
    lends its source to one new line with the same text, and only one, so a
    newly typed duplicate of it is typed; any other line, an edited one
    included, is typed, as an edited adopted goal is. Which line it lends to
    is decided by the page's `origins` first, then by position, then by the
    first line with that text: two lines sharing text each keep their own.
    """
    unused = [
        i for i, line in enumerate(previous) if line["source"] == annotation_records.LINE_ENTRY
    ]
    out: list[annotation_records.OutcomeLine | None] = [None] * len(texts)

    def take(i: int, j: int | None) -> None:
        if out[i] is None and j in unused and previous[j]["text"] == texts[i]:
            out[i] = previous[j]
            unused.remove(j)

    for i in range(len(texts)):
        take(i, origins[i] if origins and i < len(origins) else None)
    for i in range(len(texts)):
        take(i, i)
    for i, text in enumerate(texts):
        take(i, next((j for j in unused if previous[j]["text"] == text), None))
    return tuple(line or _typed(texts[i]) for i, line in enumerate(out))


def _unguarded_replacement(
    existing: annotation_records.Annotation | None,
    new_texts: list[str] | None,
    options: Mapping[str, Any],
) -> bool:
    """Whether this save would replace a stored list from a view that cannot name its revision.

    Refused rather than taken: the lines it would write away are the reader's
    own, and the page that sent it may never have shown them. A page older
    than the checklist posts one `output` and no revision, so it may type the
    first line of an empty list and nothing more.
    """
    if new_texts is None or existing is None or not existing["revisions"]:
        return False
    stored = [line["text"] for line in existing["revisions"][-1]["lines"]]
    if not stored or new_texts == stored:
        return False
    legacy = bool(options.get("legacy_output"))
    return options.get("expected_revision") is None or (legacy and len(stored) > 1)


def _save_refused(
    existing: annotation_records.Annotation | None,
    new_texts: list[str] | None,
    options: Mapping[str, Any],
) -> bool:
    """Whether the store refuses this save before building it.

    A stale revision; an adoption onto a goal already saved; a list replaced
    from a view that cannot name its revision; Keep adopting over a saved goal
    that holds other words; an entry line that is not later
    than the words it would join.
    """
    actual_revision = existing["revisions"][-1]["n"] if existing and existing["revisions"] else 0
    expected_revision = options.get("expected_revision")
    return bool(
        (expected_revision is not None and expected_revision != actual_revision)
        or (
            options.get("empty_intent_only")
            and (
                annotation_view.has_typed_words(existing)
                or annotation_records.is_discarded(existing)
            )
        )
        or (options.get("reject_discarded") and annotation_records.is_discarded(existing))
        or (
            options.get("empty_goal_only")
            and existing
            and existing["revisions"]
            and existing["revisions"][-1]["goal"]
        )
        or _unguarded_replacement(existing, new_texts, options)
        or (
            "goal_empty_or" in options
            and existing
            and existing["revisions"]
            and existing["revisions"][-1]["goal"] not in ("", options["goal_empty_or"])
        )
        or (
            options.get("entry_line") is not None
            and not annotation_prompts._direction_later(existing, options)  # noqa: SLF001
        )
    )


def _repeats_latest(
    existing: annotation_records.Annotation | None,
    new_goal: str | None,
    new_texts: list[str] | None,
    source_fields: Mapping[str, Any],
    options: Mapping[str, Any],
) -> bool:
    """Whether a plain typed save carries exactly the latest live revision's words.

    Only a typed save: an entry line, a settlement, Keep's goal guard and an
    adoption onto an empty goal each mean more than their words, so each still
    meets `_save_refused`.
    """
    if (
        existing is None
        or annotation_records.is_discarded(existing)
        or not existing["revisions"]
        or options.get("entry_line") is not None
        or options.get("settle_through") is not None
        or options.get("empty_goal_only")
        or "goal_empty_or" in options
    ):
        return False
    last = existing["revisions"][-1]
    text_goal = last["goal"] if new_goal is None else new_goal
    text_lines = (
        last["lines"]
        if new_texts is None
        else _sourced(new_texts, last["lines"], options.get("origins"))
    )
    fields = (
        (annotation_records._revision_provenance(last) or {}) if new_goal is None else source_fields  # noqa: SLF001
    )
    return (last["goal"], last["lines"]) == (text_goal, text_lines) and (
        annotation_records._revision_provenance(last) or {}  # noqa: SLF001
    ) == fields


def _typed(text: str) -> annotation_records.OutcomeLine:
    return {"text": text, "source": annotation_records.LINE_TYPED}


def _with_entry(
    lines: tuple[annotation_records.OutcomeLine, ...],
    line: annotation_records.OutcomeLine | None,
    replace: Any,
) -> tuple[annotation_records.OutcomeLine, ...] | None:
    """The lines with an entry line appended, or put in place of line `replace`.

    A full list is refused rather than trimmed, and a line is replaced only
    when the page names it: the lines written away are the reader's own
    (item 4 of the ruling `direction_floor` cites). `replace` is a position
    counted from 0, as `origins` is. An entry already saved as another line is
    refused too, through the same refusal: a second copy of it would write a
    line of the reader's away for words the list already holds (page F1).
    """
    if line is None:
        return lines
    if replace is None:
        added = (*lines, line) if len(lines) < reading_records.MAX_OUTCOME_LINES else None
    elif isinstance(replace, bool) or not isinstance(replace, int) or not 0 <= replace < len(lines):
        return None
    else:
        added = (*lines[:replace], line, *lines[replace + 1 :])
    source = line.get("source_id")
    if added is None or (
        source and sum(1 for kept in added if kept.get("source_id") == source) > 1
    ):
        return None
    return added


def with_settlement(row: Mapping[str, Any], entry: annotation_records.Annotation) -> dict[str, Any]:
    """Use the receipt captured with this press, even if Keep followed collection."""
    settled = entry.get("settled")
    revisions = entry["revisions"]
    return {
        **row,
        "annotation_revision": revisions[-1]["n"] if revisions else None,
        "annotation_settled_through": settled["through"] if settled else None,
        "annotation_settled_revision": settled["revision"] if settled else None,
        "annotation_settled_before": settled.get("before") if settled else None,
        "annotation_settled_facts": settled.get("facts") if settled else None,
    }


def _settlement_at(
    existing: annotation_records.Annotation | None,
    through: float,
    stamp: float,
    revision: int,
    reviewed: Any,
) -> annotation_records.Settlement:
    """A settlement written beside a revision, never earlier than one already given.

    Clamped to now for `settle`'s reason. Kept at the old moment when that is
    later, because an older direction added as a line must not reopen the
    directions a reader had already answered for.
    """
    moment = min(float(through), stamp)
    prior = existing.get("settled") if existing else None
    if prior:
        moment = max(moment, prior["through"])
    facts: dict[str, Any] = {}
    before = None
    if prior and existing and prior["revision"] == existing["revisions"][-1]["n"]:
        before = prior.get("before") if "facts" in prior else prior["through"]
        facts.update((key, at) for key, at in prior.get("facts", []))
    if reviewed:
        facts.update((key, at) for key, at in reviewed if at <= stamp)
    # Eviction can only reopen an old question.
    result: annotation_records.Settlement = {
        "at": stamp,
        "through": moment,
        "revision": revision,
        "facts": [[key, facts[key]] for key in list(facts)[-1024:]],
    }
    if before:
        result["before"] = before
    return result


def _set_adoption_receipt(receipt: MutableMapping[str, int] | None, revision: int | None) -> None:
    """Replace an optional server-owned receipt; no failed attempt retains one."""
    if receipt is not None:
        receipt.clear()
        if revision is not None:
            receipt["saved_revision"] = revision


def _checked_adoption(
    options: dict[str, Any],
    provenance: annotation_records.RevisionProvenance,
    sid: str,
    stamp: float,
) -> annotation_records.RevisionProvenance | None:
    lookup = options.get("latest_source_lookup")
    if lookup is None:
        return provenance
    fact = lookup()
    reference = codex_holds.fact_reference(fact, sid)
    if (
        reference is None
        or fact is None
        or provenance.get("goal_source_at") not in (reference["at"], options["displayed_prompt_at"])
    ):
        return None
    options["native_sources"] = [reference]
    if (displayed := reading_records.valid_prompt_time(options["displayed_prompt_at"])) is not None:
        options["displayed_prompt_source"] = {**reference, "at": displayed}
    if "direction_at" not in options:
        options.pop("native_source_lookup", None)
    return annotation_records._revision_provenance(  # noqa: SLF001
        {
            **provenance,
            "goal_source_at": reference["at"],
            "goal_source_fact_id": reference["fact_id"],
            "goal_source_digest": fact.get("request_source_digest"),
            "at": stamp,
        }
    )


def _annotate(  # noqa: PLR0913
    config: RuntimeConfig,
    state: RuntimeState,
    identity: tuple[Any, Any],
    *,
    expected_resume_id: str | None = None,
    group: Any = None,
    goal: Any = None,
    lines: Any = None,
    now: float | None = None,
    adoption: dict[str, Any] | None = None,
    receipt: MutableMapping[str, int] | None = None,
    reason: MutableMapping[str, str | int] | None = None,
    window_start: Any = None,
    diagnostic_sink: Callable[[str], None] = print,
) -> str:
    """Append a revision to one session's annotation. Returns an `OUTCOMES` token.

    The goal and the lines are optional and independent, and a save that
    repeats the last revision verbatim appends nothing: opening the field and closing it is not a
    change of intent, and burning a revision number on it would let an
    assessment cite one. That save answers `OUTCOME_UNCHANGED`, not
    `OUTCOME_STORED`: the words are on disk either way, and only the second
    minted anything, which is the difference the page's cue states.
    """
    _set_adoption_receipt(receipt, None)
    key = annotation_records._key(*identity)  # noqa: SLF001
    if not config.annotations_enabled or not key[0] or not key[1]:
        return annotation_words.OUTCOME_REFUSED
    cap = config.annotation_line_cap_chars
    # Type-checked before redaction, not after. `rows.safe_text` does
    # `str(value or "")`, so a dict arriving here would publish its Python repr
    # — with whatever is inside it — rather than being refused. `/api/ask`
    # checks for the same reason, and the endpoint above answers 400; this is
    # the store's own floor under that.
    #
    # None means "not sent" and carries the previous revision's value forward.
    # The empty string, or an empty list, means "clear this one". Collapsing
    # the two would make a client that posts only the goal silently destroy
    # the outcome lines beside it, which is the opposite of the independence
    # the two are documented to have.
    new_goal = (
        redaction_rows.safe_text(goal, config.annotation_goal_cap_chars)
        if isinstance(goal, str)
        else None
    )
    new_texts = (
        None if lines is None else annotation_records._typed_lines(lines, cap, reason=reason)  # noqa: SLF001
    )
    stamp = time.time() if now is None else now
    options = dict(adoption or {})
    source_fields = annotation_records._revision_provenance({**options, "at": stamp})  # noqa: SLF001
    entry_line: annotation_records.OutcomeLine | None = options.get("entry_line")
    # A list the store will not take refuses the whole save, goal included:
    # saving half of what the reader pressed save on is not what they asked.
    if source_fields is None or (
        new_texts is None and (lines is not None or (new_goal is None and entry_line is None))
    ):
        return annotation_words.OUTCOME_REFUSED

    # From disk under the lock rather than from the cached copy, so a save
    # made by a second dashboard since this one's last collection is carried
    # forward instead of being written away.
    with annotation_file._locked_store(config, state, diagnostic_sink, target=key) as store:  # noqa: SLF001
        # A session held raw is refused like an unreadable store: its words
        # are on disk, this build cannot read them, and a save here would
        # renumber from 1 over them.
        refused = annotation_file._unwritten(  # noqa: SLF001
            config,
            state,
            store,
            key,
            reason,
            expected_resume_id,
            options.get("expected_revision"),
            require_current_revision=group is not None,
            unmatched_message=annotation_words.CLAUDE_GROUP_UNPROVEN
            if group is not None
            else annotation_words.CLAUDE_ID_UNPROVEN,
        )
        if store is None or refused:
            return refused
        current = store.entries
        existing = annotation_file.find(current, *key)
        source_fields = _checked_adoption(options, source_fields, key[1], stamp)
        base_lines = (
            existing["revisions"][-1]["lines"]
            if existing is not None
            and existing["revisions"]
            and not annotation_records.is_discarded(existing)
            else ()
        )
        added = _with_entry(base_lines, entry_line, options.get("replace"))
        # A save repeating the stored words skips the stale guard and meets the
        # unchanged answer below: a double press, a retry after a lost answer
        # or a second tab is told they are stored, never "Not saved". Nothing
        # is written, so the guard (DRC-4732) loses nothing it protects.
        if (
            source_fields is None
            or added is None
            or (
                key[0] == "codex"
                and annotation_prompts._held_save_source(config, key[1], existing, options)  # noqa: SLF001
            )
            or (
                not _repeats_latest(existing, new_goal, new_texts, source_fields, options)
                and _save_refused(existing, new_texts, options)
            )
        ):
            return annotation_words.OUTCOME_REFUSED
        through = options.get("settle_through")
        if (
            existing is not None
            and existing["revisions"]
            and not annotation_records.is_discarded(existing)
        ):
            last = existing["revisions"][-1]
            if new_goal is None:
                source_fields = annotation_records._revision_provenance(last) or {}  # noqa: SLF001
            text_goal = last["goal"] if new_goal is None else new_goal
            text_lines = (
                added
                if entry_line is not None
                else last["lines"]
                if new_texts is None
                else _sourced(new_texts, last["lines"], options.get("origins"))
            )
            restart = options.get("read_from_now") is True
            # Read from now asks for a new window, so words that repeat the last
            # revision still mint one: the window is what the reader changed.
            unchanged = (
                (last["goal"], last["lines"]) == (text_goal, text_lines)
                and (annotation_records._revision_provenance(last) or {}) == source_fields  # noqa: SLF001
                and not restart
            )
            if (
                unchanged
                and through is None
                and (
                    group is None
                    or annotation_records.group_text(group) == existing.get("group", "")
                )
            ):
                # Unchanged text is not a new request, so it mints no revision.
                # The cache is still refreshed from the load above: two
                # dashboards share this file, and returning early with a stale
                # cache is how this process went on reporting "no goal typed"
                # for words the other one had already saved.
                annotation_file._cache(  # noqa: SLF001
                    state,
                    annotation_file._bounded(current, config.annotation_max_sessions),  # noqa: SLF001
                )
                _set_adoption_receipt(receipt, last["n"])
                return annotation_words.OUTCOME_UNCHANGED
            revision: annotation_records.Revision = {
                **source_fields,
                **annotation_prompts._window_after(  # noqa: SLF001
                    last,
                    source_fields if new_goal is not None else {},
                    window_start,
                    stamp,
                    restart=restart or (not last["goal"].strip() and bool(text_goal.strip())),
                ),
                **annotation_prompts._goal_saved_at(last, source_fields, text_goal, stamp),  # noqa: SLF001
                "n": last["n"] + 1,
                "at": stamp,
                "goal": text_goal,
                "lines": text_lines,
            }
            # Unchanged words with a settlement beside them are Keep over words
            # already saved: the answer is written and nothing is minted.
            kept_revisions = (
                existing["revisions"]
                if unchanged
                else (*existing["revisions"], revision)[-config.annotation_max_revisions :]
            )
            updated: annotation_records.Annotation = {
                "harness": key[0],
                "sid": key[1],
                "revisions": tuple(kept_revisions),
            }
            # Carried, not cleared. A settlement records what the reader had
            # already answered, and retyping the baseline clears the block by
            # its own stamp rather than by discarding that history: the new
            # revision's `at` is later than the directions that raised it.
            updated = annotation_file._carried(existing, updated)  # noqa: SLF001
        else:
            # A save over a discard record makes the entry live again and the
            # record yields to it: nothing here carries `discarded` forward,
            # so the row stops saying a discard stands the moment there are
            # words again. The number does carry, through
            # `discarded_revision`, so the reborn entry does not reuse a
            # revision number a withdrawn raise still records having read.
            updated = {
                "harness": key[0],
                "sid": key[1],
                "revisions": (
                    {
                        **source_fields,
                        **annotation_prompts._opened(source_fields, window_start, stamp),  # noqa: SLF001
                        **annotation_prompts._goal_saved_at(  # noqa: SLF001
                            None, source_fields, new_goal or "", stamp
                        ),
                        "n": annotation_records.discarded_revision(existing) + 1,
                        "at": stamp,
                        "goal": new_goal or "",
                        "lines": added if entry_line is not None else _sourced(new_texts or [], ()),
                    },
                ),
            }
        _carry_group(existing, updated, group)
        if through is not None:
            # In the same write as the revision it rests on (DRC-4682): two
            # requests could interleave with another tab, and `settle` alone
            # refuses a session with nothing saved.
            updated["settled"] = _settlement_at(
                existing, through, stamp, updated["revisions"][-1]["n"], options.get("reviewed")
            )
        updated["written"] = stamp
        others = [e for e in current if (e["harness"], e["sid"]) != key]
        # Inside the lock, not after it. The server is threaded and a second
        # dashboard may share the home, so two saves on one session would both
        # read the pre-write store, both mint revision n+1, and the later write
        # would erase the earlier one. Holding the lock across the write costs
        # one file write and closes the window in and across processes.
        outcome = annotation_file._commit(  # noqa: SLF001
            config,
            state,
            store,
            key,
            [*others, updated],
            rollout=options.get("rollout"),
            expected_resume_id=expected_resume_id or None,
            unmatched_message=annotation_words.CLAUDE_GROUP_UNPROVEN
            if group is not None
            else annotation_words.CLAUDE_ID_UNPROVEN,
            reason=reason,
            diagnostic_sink=diagnostic_sink,
        )
        # The receipt belongs to this write under the lock. A route's later
        # reread may already show another tab's revision, and a discarded
        # entry can resume above 1 despite having no published baseline.
        _set_adoption_receipt(
            receipt,
            updated["revisions"][-1]["n"] if outcome == annotation_words.OUTCOME_STORED else None,
        )
        return outcome


def settle(  # noqa: PLR0913 - independent write guards and receipts
    config: RuntimeConfig,
    state: RuntimeState,
    harness: Any,
    sid: Any,
    *,
    reason: MutableMapping[str, str | int] | None = None,
    through: Any,
    reviewed: Any = None,
    now: float | None = None,
    expected_revision: Any = None,
    still_current: Callable[[annotation_records.Annotation], bool] | None = None,
    diagnostic_sink: Callable[[str], None] = print,
) -> str:
    """Record that the reader has answered a later direction. Returns an `OUTCOMES` token.

    The client supplies the identities and times it displayed. The latest
    time is clamped to now. A time alone cannot settle a new direction.

    Settling a session with nothing typed is refused. The mark is an answer
    about a baseline, and there is no baseline to answer about.

    A settlement never moves back over one already given (`_settlement_at`):
    a stale tab answering through an older moment reopens nothing.
    `expected_revision`, when sent, is checked under the lock, so Keep from a
    page drafted against other words settles nothing.
    """
    key = annotation_records._key(harness, sid)  # noqa: SLF001
    if (
        not config.annotations_enabled
        or not key[0]
        or not key[1]
        or through is None
        # Finite, or one stored NaN makes every later payload invalid JSON.
        or not annotation_records._settle_moment_ok(through)  # noqa: SLF001
        or (
            expected_revision is not None
            and (isinstance(expected_revision, bool) or not isinstance(expected_revision, int))
        )
    ):
        return annotation_words.OUTCOME_REFUSED
    stamp = time.time() if now is None else now

    # From disk under the lock, for `annotate`'s reason: a save made by a
    # second dashboard since this one's last collection is carried forward
    # rather than written away.
    with annotation_file._locked_store(config, state, diagnostic_sink) as store:  # noqa: SLF001
        refused = annotation_file._unwritten(config, state, store, key, reason)  # noqa: SLF001
        if store is None or refused:
            # Settlement has always refused a baseline this build cannot read.
            return (
                annotation_words.OUTCOME_REFUSED
                if refused == annotation_words.OUTCOME_UNREADABLE
                else refused
            )
        # Report an unreadable revision even to an older page that sent only a time.
        invalid = reviewed is not None and (
            expected_revision is None
            or not reviewed
            or not annotation_records._reviewed(reviewed, through)  # noqa: SLF001
        )
        current = store.entries
        existing = annotation_file.find(current, *key)
        # A discard record, or a group label saved before any goal, has no
        # baseline to answer about, which is the rule the docstring already
        # states. A discard record has no revisions either, so one test covers
        # both.
        if invalid or existing is None or not existing["revisions"]:
            return annotation_words.OUTCOME_REFUSED
        revision = existing["revisions"][-1]["n"]
        if expected_revision is not None and expected_revision != revision:
            return annotation_words.OUTCOME_REFUSED
        if still_current is not None and not still_current(existing):
            return annotation_words.OUTCOME_REFUSED
        updated: annotation_records.Annotation = {
            "harness": existing["harness"],
            "sid": existing["sid"],
            "revisions": existing["revisions"],
            "settled": _settlement_at(existing, through, stamp, revision, reviewed),
        }
        updated = annotation_file._carried(existing, updated)  # noqa: SLF001
        updated["written"] = stamp
        others = [e for e in current if (e["harness"], e["sid"]) != key]
        # `_commit` sets the cache before the write and inside the lock, as
        # `annotate` and `clear` do. `active()` serves the cached copy when it
        # is not None, and the endpoint reads back through it on the same
        # request, so a settle that skipped this would answer with the mark it
        # had just written missing.
        return annotation_file._commit(  # noqa: SLF001
            config,
            state,
            store,
            key,
            [*others, updated],
            reason=reason,
            diagnostic_sink=diagnostic_sink,
        )


def mark_not_accurate(
    config: RuntimeConfig,
    state: RuntimeState,
    harness: Any,
    sid: Any,
    *,
    reason: MutableMapping[str, str | int] | None = None,
    read_at: Any,
    on: Any,
    diagnostic_sink: Callable[[str], None] = print,
) -> str:
    """Set or remove the reader's Not accurate mark on a reading. Returns an `OUTCOMES` token.

    Item 10 of
    [DEC-24](docs/design-reading-a-session.md#dec-24-your-intent-is-a-drafted-goal-and-a-checklist-and-a-correction-is-yours-to-copy):
    a token stored with the annotation entry and removed with it. `read_at`
    names the reading the reader was shown, checked under the lock, so a tab
    drawn before a newer reading landed marks nothing rather than the newer
    one. The token is all the mark adds: no reason and no text. Like any
    store write it updates the entry's `written` time, which eviction at
    the cap reads.
    """
    key = annotation_records._key(harness, sid)  # noqa: SLF001
    if (
        not config.annotations_enabled
        or not key[0]
        or not key[1]
        or not isinstance(on, bool)
        or isinstance(read_at, bool)
        or not isinstance(read_at, (int, float))
        or not math.isfinite(read_at)
    ):
        return annotation_words.OUTCOME_REFUSED
    with annotation_file._locked_store(config, state, diagnostic_sink) as store:  # noqa: SLF001
        refused = annotation_file._unwritten(config, state, store, key, reason)  # noqa: SLF001
        if store is None or refused:
            return refused
        current = store.entries
        existing = annotation_file.find(current, *key)
        assessment = existing.get("assessment") if existing else None
        if existing is None or not assessment or assessment.get("read_at") != float(read_at):
            return annotation_words.OUTCOME_REFUSED
        if bool(existing.get("not_accurate")) == on:
            return annotation_words.OUTCOME_UNCHANGED
        updated: annotation_records.Annotation = {
            "harness": existing["harness"],
            "sid": existing["sid"],
            "revisions": existing["revisions"],
        }
        updated = annotation_file._carried(existing, updated)  # noqa: SLF001
        if on:
            updated["not_accurate"] = True
        else:
            updated.pop("not_accurate", None)
        updated["written"] = time.time()
        others = [e for e in current if (e["harness"], e["sid"]) != key]
        return annotation_file._commit(  # noqa: SLF001
            config,
            state,
            store,
            key,
            [*others, updated],
            reason=reason,
            diagnostic_sink=diagnostic_sink,
        )


# One keyword per field an adoption carries, for `annotate`'s reason.
def adopt(  # noqa: PLR0913
    config: RuntimeConfig,
    state: RuntimeState,
    row: dict[str, Any],
    *,
    expected_resume_id: str | None = None,
    reason: MutableMapping[str, str | int] | None = None,
    source: str,
    expected_text: Any,
    expected_at: Any,
    now: float,
    expected_revision: int | None = None,
    settle_through: Any = None,
    reviewed: Any = None,
    chosen: annotation_prompts.PromptChoice | None = None,
    native_source_lookup: Callable[[], Sequence[Mapping[str, Any]]] | None = None,
    rollout: tuple[str, CodexOwner] | None = None,
    latest_source_lookup: Callable[[], Mapping[str, Any] | None] | None = None,
    whole_first_prompt: Callable[[], annotation_prompts.PromptChoice | None] | None = None,
    expected_fact: Any = None,
    receipt: MutableMapping[str, int] | None = None,
    read_from_now: bool = False,
    empty_intent_only: bool = False,
    reject_discarded: bool = False,
) -> str:
    """Adopt a prompt as the goal. Returns an `OUTCOMES` token.

    `chosen` is the server's own `prompt_choices` entry for a `chosen-prompt`
    adoption, found by the fact id the page sent; it is the only source that
    resolves that token, so a page cannot name its own words.

    `whole_first_prompt` is the server's own read of the first prompt's whole words, up to the
    goal's cap (`paseo.first_prompt_choice`). A first-prompt adoption naming those words instead
    of the row's 140-character preview stores them; the preview is still accepted. A first-prompt
    adoption that names a fact (`expected_fact`, the page's `prompt_fact`) must name the row's
    own; one that names none is the older page's preview request and is read as before.

    `reject_discarded` keeps Analyze from reviving words discarded meanwhile,
    checked under the writer lock without forbidding saved outcome lines.
    Explicit board adoption leaves it off to allow deliberate re-adoption.

    `settle_through` is Keep over an unsaved draft: the adoption and the
    later-direction settlement in one write, because `settle` refuses a
    session with nothing saved and two requests could interleave with another
    tab. Keep needs `expected_revision`, checked under the lock, and never
    adopts over a saved goal holding other words: a press labelled "Keep my
    intent" must not replace the reader's own.
    """
    _set_adoption_receipt(receipt, None)
    options = _adoption(
        row,
        source,
        expected_text,
        expected_at,
        now,
        chosen=chosen,
        latest_source_lookup=latest_source_lookup,
        whole_first_prompt=whole_first_prompt,
        expected_fact=expected_fact,
    )
    keep = settle_through is not None
    if (
        options is None
        or not annotation_records._settle_moment_ok(settle_through)  # noqa: SLF001
        or (
            reviewed is not None
            and (
                not keep
                or not reviewed
                or not annotation_records._reviewed(reviewed, settle_through)  # noqa: SLF001
            )
        )
        or (
            keep and (isinstance(expected_revision, bool) or not isinstance(expected_revision, int))
        )
    ):
        return annotation_words.OUTCOME_REFUSED
    text = options.pop("goal")
    return _annotate(
        config,
        state,
        (row.get("harness"), row.get("sid")),
        goal=text,
        reason=reason,
        expected_resume_id=expected_resume_id,
        now=now,
        receipt=receipt,
        adoption={
            **options,
            "native_source_lookup": native_source_lookup,
            "rollout": rollout,
            "empty_goal_only": expected_revision is None,
            "empty_intent_only": empty_intent_only,
            "reject_discarded": reject_discarded,
            "expected_revision": expected_revision,
            "read_from_now": read_from_now,
            **(
                {
                    "settle_through": float(settle_through),
                    "goal_empty_or": text,
                    "reviewed": reviewed,
                }
                if keep
                else {}
            ),
        },
    )


def _adoption(  # noqa: PLR0913 - one keyword per source an adoption may resolve through
    row: Mapping[str, Any],
    source: str,
    expected_text: Any,
    expected_at: Any,
    now: float,
    *,
    chosen: annotation_prompts.PromptChoice | None = None,
    latest_source_lookup: Callable[[], Mapping[str, Any] | None] | None = None,
    whole_first_prompt: Callable[[], annotation_prompts.PromptChoice | None] | None = None,
    expected_fact: Any = None,
) -> dict[str, Any] | None:
    """The source this adoption resolves to from the server's own row, or None to refuse."""
    verify_latest = (
        source == "latest-prompt" and row.get("harness") == "codex" and latest_source_lookup
    )
    if verify_latest:
        states_work = row.get("prompt_states_work") is True
        text = annotation_prompts.latest_codex_words(row) if states_work else ""
        at = reading_records.valid_prompt_time(expected_at)
    elif source == reading_records.PROMPT_CHOSEN:
        text, at = (chosen["text"], chosen["at"]) if chosen else ("", None)
    else:
        if expected_fact is not None and source == records.first_prompt_source(row):
            native = (
                codex_holds.prompt_reference(row, source) if row.get("harness") == "codex" else None
            )
            # The words a page drafted belong to the fact it names, so another fact refuses.
            if native is None or expected_fact != native["fact_id"]:
                return None
        text, at = annotation_prompts.prompt_candidate(dict(row), source)
        whole = (
            whole_first_prompt()
            if whole_first_prompt is not None
            and text
            and expected_text != text
            and source == records.first_prompt_source(row)
            else None
        )
        if whole is not None and whole["at"] == at:
            text = whole["text"]
    if (
        not text
        or at is None
        or at > now
        or expected_text != text
        or reading_records.valid_prompt_time(expected_at) != at
    ):
        return None
    options: dict[str, Any] = {"goal": text, "goal_source": source, "goal_source_at": at}
    if verify_latest:
        return {
            **options,
            "latest_source_lookup": verify_latest,
            "displayed_prompt_at": row.get("prompt_at"),
        }
    if row.get("harness") == "codex" and source in {
        *codex_holds.SOURCE_FIELDS,
        reading_records.PROMPT_CHOSEN,
    }:
        reference = (
            codex_holds.native_reference(chosen)
            if source == reading_records.PROMPT_CHOSEN
            else codex_holds.prompt_reference(row, source)
        )
        options["native_sources"] = [reference]
    return options


# One keyword per field the add carries, for `annotate`'s reason.
def add_direction(  # noqa: PLR0913
    config: RuntimeConfig,
    state: RuntimeState,
    row: Mapping[str, Any],
    *,
    source_id: Any,
    text: Any,
    entry_at: Any,
    expected_revision: Any,
    now: float,
    replace: Any = None,
    adopt: Any = None,
    expected_prompt: Any = None,
    expected_prompt_at: Any = None,
    window_start: Any = None,
    diagnostic_sink: Callable[[str], None] = print,
    native_source_lookup: Callable[[], Sequence[Mapping[str, Any]]] | None = None,
    latest_source_lookup: Callable[[], Mapping[str, Any] | None] | None = None,
    source_facts: Sequence[Mapping[str, Any]] = (),
) -> str:
    """Add a later direction as an outcome line. Returns an `OUTCOMES` token.

    Item 4 of the ruling `direction_floor` cites. The only writer of an
    `entry` line: the caller has already
    found `source_id` among this session's person-authored facts and re-read
    it from the record, so the claim minted is "added from that entry", on a
    fact the server verified. `text` is the reader's own review of it and goes
    through `_typed_lines`, so a line over 800 characters is refused, never
    clipped. The goal is kept; over an unsaved draft, `adopt` adopts the draft
    in the same write. The settlement through the entry's own time rides in
    that write too, so the direction the reader just answered does not ask
    again.

    `expected_revision` is required, 0 when nothing is saved, because this
    save replaces the stored list with one line more.
    """
    fact = (
        redaction_rows.safe_text(source_id, annotation_records.KEY_CAP_CHARS).strip()
        if isinstance(source_id, str)
        else ""
    )
    texts = (
        annotation_records._typed_lines([text], config.annotation_line_cap_chars)  # noqa: SLF001
        if isinstance(text, str)
        else None
    )
    if (
        not fact
        or not texts
        or isinstance(expected_revision, bool)
        or not isinstance(expected_revision, int)
    ):
        return annotation_words.OUTCOME_REFUSED
    options: dict[str, Any] = {}
    goal: str | None = None
    if adopt is not None:
        adopted = _adoption(
            row,
            str(adopt),
            expected_prompt,
            expected_prompt_at,
            now,
            latest_source_lookup=latest_source_lookup,
        )
        if adopted is None:
            return annotation_words.OUTCOME_REFUSED
        goal = adopted.pop("goal")
        # A draft exists only over an empty goal, so an adoption here never
        # writes over saved words, whatever revision the page names.
        options = {**adopted, "empty_goal_only": True}
    at = reading_records.valid_prompt_time(entry_at)
    if at is None or at > now:
        return annotation_words.OUTCOME_REFUSED
    line: annotation_records.OutcomeLine = {
        "text": texts[0],
        "source": annotation_records.LINE_ENTRY,
        "source_id": fact,
    }
    request = reading_ledger.line_request_binding(
        codex_holds.eligible_facts(source_facts),
        source_id=fact,
        text=texts[0],
        harness=str(row.get("harness") or ""),
        sid=str(row.get("sid") or ""),
        now=now,
    )
    if request is not None and request["at"] == at:
        line["request"] = request
    return _annotate(
        config,
        state,
        (row.get("harness"), row.get("sid")),
        goal=goal,
        now=now,
        window_start=window_start,
        diagnostic_sink=diagnostic_sink,
        adoption={
            **options,
            "expected_revision": expected_revision,
            "entry_line": line,
            "replace": replace,
            "row": row,
            "direction_at": at,
            "native_source_lookup": native_source_lookup,
            "direction_source": {"fact_id": fact, "at": at},
            "settle_through": at,
            "reviewed": [[fact, at]],
        },
    )
