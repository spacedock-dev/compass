"""What the board is given about one session's typed words and stored check."""

from __future__ import annotations

from typing import Any

from compass_runtime import (
    analyze_diagnostics,
    annotation_file,
    annotation_records,
    annotation_words,
    reading_long_diagnostics,
    reading_records,
)
from compass_runtime.annotation_records import _WITHHELD_REASON


def has_typed_words(entry: annotation_records.Annotation | None) -> bool:
    """Whether there is anything here for a check to have read.

    The latest revision rather than the entry's existence, and that is the
    whole of it (DRC-4560): the board's `clear` empties a box and the save
    after it mints a revision holding two empty strings, so an entry can stand
    with nothing in it while checks recorded against the earlier revisions stay
    standing. An entry-existence test would call that state annotated and let a
    session with nothing typed keep the sentence saying it was checked against
    what the reader asked for.

    The same test `reading._readable` applies before it spends anything, so the
    asked and the unasked path mean one thing by "nothing to read against".
    """
    latest: annotation_records.Revision | None = (
        entry["revisions"][-1] if entry and entry["revisions"] else None
    )
    if latest is None:
        return False
    return bool(str(latest.get("goal") or "").strip() or reading_records.outcome_lines(latest))


def has_typed_goal(entry: annotation_records.Annotation | None) -> bool:
    """Whether the latest revision holds a goal, the only words the unasked lane reads.

    The lane's own candidate test (`unasked.Lane.consider`), for the sentence
    that says what the lane checked: counting outcome lines here claimed a
    check of words it never reads (item 12 of the ruling
    `reading_records.MAX_OUTCOME_LINES` cites).
    """
    latest: annotation_records.Revision | None = (
        entry["revisions"][-1] if entry and entry["revisions"] else None
    )
    return bool(latest and str(latest.get("goal") or "").strip())


def published(
    entry: annotation_records.Annotation | None,
    *,
    binding_why: str = annotation_words.BINDING_EXACT,
    held: bool = False,
    damaged: bool = False,
    configured_prompt_bytes: int | None = None,
) -> dict[str, Any]:
    """The latest revision as the board renders it, absences named.

    One helper rather than three renderers, because the shared contract's first
    rule is that an absent value states its reason and three copies of that
    wording diverge. `None` is a session nobody annotated, which is an absence
    with a reason and not an error.

    `revision` and `at` are None rather than 0 when there is nothing typed. A
    zero is the thing the first rule forbids: a render printing `annotation.at`
    would show 1 January 1970 for every unannotated session, and `revision 0`
    reads as a revision rather than as none.
    """
    latest: annotation_records.Revision | None = (
        entry["revisions"][-1] if entry and entry["revisions"] else None
    )
    settled = entry.get("settled") if entry else None
    goal = latest["goal"] if latest else ""
    lines = latest["lines"] if latest else ()
    # The third answer (DRC-4565). Absent, present and discarded render in the
    # same slots, and the sentence that says "nobody typed here" over a
    # session whose words a reader deleted is the false one this replaces.
    discarded = annotation_records.is_discarded(entry)
    goal_why = (
        ""
        if goal
        else annotation_words.DISCARDED_GOAL
        if discarded
        else annotation_records.NO_GOAL_TYPED
    )
    if held:
        # A withheld identity does not prove this session owns a record.
        goal_why = (
            annotation_records.DAMAGED_REVISION
            if damaged
            else annotation_records.UNREADABLE_REVISION
        )
        if binding_why in (
            annotation_words.CLAUDE_ID_UNPROVEN,
            annotation_words.CODEX_ID_UNPROVEN,
            annotation_words.CODEX_ID_COLLISION,
            annotation_words.CODEX_SCAN_INCOMPLETE,
            annotation_words.CODEX_UNDECLARED,
            annotation_words.SESSION_ID_UNPROVEN,
        ):
            goal_why = ""
    return {
        "goal": goal,
        "goal_why": goal_why,
        "goal_unreadable": held,
        "lines_why": (
            annotation_words.DISCARDED_LINES if discarded else annotation_records.NO_LINES_TYPED
        )
        if not lines and not held
        else "",
        **_published_lines(lines),
        # When the act happened, and the record's own sentence. Two keys, for
        # the reason `annotation_at` is not folded into the revision line: the
        # moment is a number a surface renders in its own register, and the
        # sentence is the store's and never composed on a page.
        "discarded_at": float(entry["discarded"]) if discarded and entry else None,
        "discarded_why": annotation_words.DISCARD_RECORD if discarded else "",
        "revision": latest["n"] if latest else None,
        "revision_count": len(entry["revisions"]) if entry else 0,
        "at": latest["at"] if latest else None,
        "goal_source": latest.get("goal_source", "typed") if latest else None,
        "goal_source_at": latest.get("goal_source_at") if latest else None,
        # When a typed goal's words were saved, which a lines-only save and an
        # added direction do not move; None for an adopted or empty goal. The
        # later-direction floor for typed words (`direction_floor`).
        "goal_saved_at": (
            (latest.get("goal_saved_at") or latest["at"])
            if latest and goal and not latest.get("goal_source")
            else None
        ),
        # Where the evidence opens for these words, as the producer reads it:
        # the page labels the last turn by it and the live estimate reads from it.
        "window_start": (reading_records.window_start(latest) or None) if latest else None,
        "binding_why": binding_why,
        "reading_refused": bool(entry.get("refused")) if entry else False,
        # Times and identities only. This stays outside DEC-15b's
        # admission path: `history.OBSERVATION_FIELDS` is a closed tuple and a
        # new published field does not enter the store by being published.
        "settled_at": settled["at"] if settled else None,
        "settled_through": settled["through"] if settled else None,
        "settled_before": settled.get("before") if settled else None,
        "settled_facts": settled.get("facts") if settled else None,
        "settled_revision": settled["revision"] if settled else None,
        # A reading, the count of presses that reached the model, and the
        # reason there is no reading. Three keys and not one, because a reader
        # who pressed and got nothing must be able to tell that from a reader
        # who has not pressed: the count and the reason say different things
        # and an absent reading says neither.
        "assessment": entry.get("assessment") if entry else None,
        **(
            {
                "prompt_sizing": analyze_diagnostics.next_prompt_bytes(
                    entry.get("prompt_sizing"), configured_prompt_bytes, "claude"
                )[1]
            }
            if entry and configured_prompt_bytes is not None
            else {}
        ),
        **(
            {"reading_diagnostic": diagnostic}
            if entry
            and (diagnostic := analyze_diagnostics.validate(entry.get("reading_diagnostic")))
            is not None
            else {}
        ),
        "reading_count": entry.get("readings", 0) if entry else 0,
        **(
            {"long_diagnostic": long_diagnostic}
            if entry
            and (long_diagnostic := reading_long_diagnostics.validate(entry.get("long_diagnostic")))
            is not None
            else {}
        ),
        "reading_withheld": annotation_file._published_withheld(entry),  # noqa: SLF001
        "reading_withheld_reason": _WITHHELD_REASON.get(entry.get("withheld", ""), "")
        if entry
        else "",
        # When that reason was written, or None: no reason, or one stored
        # before the time was kept. A number and no prose.
        "reading_withheld_at": (
            entry.get("withheld_at") if entry and entry.get("withheld") else None
        ),
        # The reader's mark on that reading, a bool and nothing more: never
        # sent, never counted, and not in `history.OBSERVATION_FIELDS`.
        "not_accurate": bool(entry and entry.get("not_accurate") and entry.get("assessment")),
        # Earlier departures the readings since no longer find, beside a reading only. Model
        # prose, so named in `history.PROMPT_DERIVED_CARRIERS` and never in session history; the
        # page lists only those the standing reading answers with the agent's word alone.
        "prior_departures": (
            [dict(item) for item in entry.get("prior_departures", ())]
            if entry and entry.get("assessment")
            else []
        ),
    }


def _published_lines(lines: tuple[annotation_records.OutcomeLine, ...]) -> dict[str, Any]:
    """Each outcome line as three flat fields, all six slots declared.

    Flat, for the reason `sessions.base_session` gives for every annotation
    field: the history allowlist admits a field by name, and a name cannot
    reach inside a list. An empty slot is `""` and `None`, never absent.
    """
    fields: dict[str, Any] = {}
    for k in range(1, reading_records.MAX_OUTCOME_LINES + 1):
        line = lines[k - 1] if k <= len(lines) else None
        fields[f"line_{k}"] = line["text"] if line else ""
        fields[f"line_{k}_source"] = line["source"] if line else None
        fields[f"line_{k}_source_id"] = line.get("source_id", "") if line else ""
    return fields


def published_group(entry: annotation_records.Annotation | None) -> dict[str, Any]:
    label = entry.get("group") if entry else None
    return {"group": label or None, "group_source": "set" if label else None}
