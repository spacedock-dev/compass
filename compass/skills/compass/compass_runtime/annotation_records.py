"""The stored record types, and the rules one stored entry must pass to be read.

Also each provider's recorded abstention check, which decides whether a reading may be offered.
"""

from __future__ import annotations

import json
import math
import re
from typing import TYPE_CHECKING, Any, NotRequired, TypedDict, cast

from compass_runtime import (
    analyze_diagnostics,
    annotation_words,
    ci_read,
    goal_verdict,
    levels,
    reading_evidence,
    reading_ledger,
    reading_long_diagnostics,
    reading_records,
    reading_wording,
    recorded_departures,
    records,
)
from compass_runtime.redaction import patterns, recognition
from compass_runtime.redaction import rows as redaction_rows

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Iterator, Mapping, MutableMapping


# Read but not enforced, for `dismissals.SCHEMA_VERSION`'s reason: every field
# is re-validated on the way in, so refusing a whole file on an unrecognised
# number throws away words a downgrade could still show. 2 stores outcome
# lines where 1 stored one `output`; a version 1 revision reads as one typed
# line and is written back as lines by the next save, never rewritten in place.
SCHEMA_VERSION = 2

# What a stored key may occupy. Wide enough for a full UUID session id, which is
# the identity this store binds on, and far narrower than the read cap.
KEY_CAP_CHARS = 64
GROUP_CAP_CHARS = 40

# The absence sentences, in one place. Three issues render them and the shared
# contract's first rule is that an absent value states its reason rather than
# rendering a blank, a dash or a zero. Wording that lives in three files
# diverges; wording that lives here cannot.
# The captain accepted the twelve marked recorded cases as sufficient to
# enable readings on 2026-09-14. `accepted` records that decision separately
# from a scorer's `passed` verdict. The amendment owns the distinction:
# [DEC-17](docs/design-reading-a-session.md#amended-2026-09-14-the-captain-accepts-the-case-review).
ABSTENTION_CHECK_NOT_RUN = "not-run"
ABSTENTION_CHECK_PASSED = "passed"
ABSTENTION_CHECK_ACCEPTED = "accepted"
ABSTENTION_CHECK = ABSTENTION_CHECK_ACCEPTED


# The Claude Code producer's own check. Every scored run failed, and the owner
# accepted the producer anyway on 2026-10-02, so this is `accepted` and never
# `passed`; docs/abstention/claude-acceptance.json lists each failed run
# ([DEC-21](docs/design-reading-a-session.md#amended-2026-10-02-claude-code-is-accepted)).
# Set back to `not-run`, the producer is never offered, selected or invoked.
CLAUDE_ABSTENTION_CHECK = ABSTENTION_CHECK_ACCEPTED
_OPEN = (ABSTENTION_CHECK_PASSED, ABSTENTION_CHECK_ACCEPTED)


def reading_enabled() -> bool:
    """Either recorded authorization opens the Codex producer and its route."""
    return ABSTENTION_CHECK in _OPEN


def provider_enabled(provider: str) -> bool:
    """Whether this provider's own recorded check lets it be offered at all."""
    if provider == "codex":
        return reading_enabled()
    if provider == "claude":
        return CLAUDE_ABSTENTION_CHECK in _OPEN
    return False


def any_reading_enabled() -> bool:
    """Whether some provider could be offered, which is what opens the route."""
    return provider_enabled("codex") or provider_enabled("claude")


def published_check() -> str:
    """The check the page's build-wide gate reads: Codex's, unless only Claude Code's opens."""
    if not reading_enabled() and provider_enabled("claude"):
        return CLAUDE_ABSTENTION_CHECK
    return ABSTENTION_CHECK


UNREADABLE_REVISION = (
    "Compass found a saved goal record for this session but can't read it. "
    "Open the session in the version of Compass that saved it."
)
DAMAGED_REVISION = (
    "This session's saved goal record is damaged. Back up the file, "
    "then remove this session's entry from compass-annotations.json."
)
NO_GOAL_TYPED = "No goal typed for this session."
NO_LINES_TYPED = "No expected outcome typed."

# Where an outcome line came from, a closed set. `typed` is every line a
# reader saves; `entry` is a line added from an entry in the record, which only
# the server mints (`annotations.add_direction`), because a client that could send it could
# forge the claim. Anything else refuses the revision, and with it the entry,
# for `_entry`'s reason.
LINE_TYPED = "typed"
LINE_ENTRY = "entry"
LINE_SOURCES = (LINE_TYPED, LINE_ENTRY)
# How many reading-job ids an entry remembers. Only the newest few can still
# meet a restart marker, since a marker names one job and is gone once recorded.
RECORDED_JOBS_CAP = 32
# [The last twenty progress checks](docs/design-reading-a-session.md#owner-ruling-2026-12-14-the-last-twenty-progress-checks)  # noqa: E501
_CHECK_CAP = 20
_CHECK_LEVELS = (levels.NONE_OR_LOW, levels.MEDIUM, levels.HIGH, levels.NOT_ENOUGH)
_CHECK_OUTCOMES = (*_CHECK_LEVELS, "failed", "discarded")
LONG_RECEIPTS_CAP = 128  # Matches the maximum number of unretired long-job markers.
_JOB_ID = re.compile(r"[0-9a-f]{1,64}")
BINDING_BY_PREFIX = (
    "Bound by an eight-character identity prefix, which is all this harness "
    "publishes as the session id. Another session sharing it would share these "
    "words."
)


class Provenance(TypedDict, total=False):
    goal_source: str
    goal_source_at: float


class RevisionProvenance(Provenance, total=False):
    goal_source_fact_id: str
    goal_source_digest: str


class Window(TypedDict, total=False):
    window_start: float


class GoalSaved(TypedDict, total=False):
    goal_saved_at: float


class OutcomeLine(TypedDict):
    """One line of the expected outcome: one line of text and where it came from.

    `source_id` is the fact id of the entry an `entry` line came from, never a
    number: the activity list numbers entries afresh, so a stored number would
    point at a different entry later (item 11 of the ruling
    `reading_records.MAX_OUTCOME_LINES` cites).
    """

    text: str
    source: str
    source_id: NotRequired[str]
    request: NotRequired[reading_ledger.LineRequest]


class Revision(TypedDict):
    """One save. Immutable once written.

    An assessment names the revision it read, so editing a revision in place
    would silently re-point every assessment citing revision 1 at text it never
    saw. `n` counts saves rather than surviving entries, so a revision evicted
    by the bound reads as dropped rather than as one that never existed.
    """

    goal_source: NotRequired[str]
    goal_source_at: NotRequired[float]
    goal_source_fact_id: NotRequired[str]
    goal_source_digest: NotRequired[str]
    # Where this revision's evidence window opens, beside the save (item 13 of
    # the ruling `reading_wording.TURN_STOP_HARNESSES` cites). Absent on a revision an
    # older build saved, which then opens at `reading_records.baseline_at`.
    window_start: NotRequired[float]
    # When a typed goal's current words were saved, carried unchanged by a
    # save that leaves them alone: a lines-only save and an added direction
    # mint a revision without moving it. The later-direction floor for
    # typed words reads it (`direction_floor`), so adding one direction cannot
    # hide a later one the reader never answered. Absent on an adopted or empty
    # goal and on a revision an older build saved, which falls back to `at`.
    goal_saved_at: NotRequired[float]
    n: int
    at: float
    goal: str
    lines: tuple[OutcomeLine, ...]


class Settlement(TypedDict):
    """The reader's answer to "does a later direction change what you asked for".

    Not a `Revision` field, because a revision is immutable so that an
    assessment citing revision 1 cannot be re-pointed at text it never saw. A
    settlement is about a revision rather than part of one, so it sits beside
    them and carries the revision it rested on: a settlement that does not
    record its own baseline cannot be understood on return, which is the
    amendment made by
    [DEC-18](docs/design-reading-a-session.md#dec-18-an-unasked-reading-is-permitted-and-gated-on-delivery-first)
    to every raise.

    `through` dates the press for older readers. Only the reviewed identities
    can distinguish an unseen message on the same clock tick.

    Called a settlement rather than a reconciliation deliberately. `reconcile`
    already names two unrelated things in this runtime, `reconcile_interval_sec`
    and the event lane's `reconcile_required`, and a third meaning would send
    a reader grepping into the wrong subsystem.
    """

    at: float
    through: float
    revision: int
    facts: NotRequired[list[list[Any]]]
    before: NotRequired[float]


class PriorDeparture(TypedDict):
    """A departure an earlier reading found on one line that the reading after it did not.

    Beside the reading and never inside it, so `reading_records.ASSESSMENT_KEYS` is unchanged and an
    older build reading the file keeps the reading and drops this. `read_at` and `revision_read` are
    the earlier reading's; the page names it by that time. Kept, dropped and bounded by the
    amendment of
    [2026-10-30](docs/design-reading-a-session.md#amended-2026-10-30-owner-an-earlier-departure-stays-listed).
    """

    key: str
    read_at: float
    revision_read: int
    criterion: reading_records.Criterion


PRIOR_DEPARTURE_KEYS = ("key", "read_at", "revision_read", "criterion")


class CheckAttempt(TypedDict):
    at: float
    outcome: str
    reason: NotRequired[str]


# Preflight refusals also have withheld tokens, but cannot describe a charged failure.
_CHARGED_FAILURES = frozenset(
    (
        *reading_wording.CLAUDE_FAILURES.values(),
        reading_wording.WITHHELD_MODEL_FAILED,
        reading_wording.WITHHELD_CLAUDE_FAILED,
        reading_wording.WITHHELD_CODEX_FAILED,
        reading_wording.WITHHELD_CONTEXT_LIMIT,
        reading_wording.WITHHELD_CONTEXT_LIMIT_SIZED,
        reading_wording.WITHHELD_CONTEXT_CHANGED,
        reading_wording.WITHHELD_INTERRUPTED,
        reading_wording.WITHHELD_UNSTOPPED,
        reading_wording.WITHHELD_OVERSIZED,
        reading_wording.WITHHELD_LONG_INTERRUPTED,
        reading_wording.WITHHELD_LONG_INCOMPLETE,
        reading_wording.WITHHELD_LONG_CONTEXT_CHANGED,
        reading_wording.WITHHELD_LONG_SETTINGS_REFUSED,
        reading_wording.WITHHELD_LONG_FAULT,
    )
)


def _failure_reason(reason: Any) -> bool:
    return isinstance(reason, str) and reason in _CHARGED_FAILURES


def _check_attempts(value: Any) -> list[CheckAttempt]:
    """Only the last twenty slots, with the same closed shape on load and on write."""
    if not isinstance(value, list):
        return []
    attempts: list[CheckAttempt] = []
    for item in value[-_CHECK_CAP:]:
        if not isinstance(item, dict) or item.keys() not in (
            {"at", "outcome"},
            {"at", "outcome", "reason"},
        ):
            continue
        at = reading_records.valid_prompt_time(item["at"])
        if at is None or item["outcome"] not in _CHECK_OUTCOMES:
            continue
        attempt: CheckAttempt = {"at": at, "outcome": item["outcome"]}
        if "reason" in item:
            if item["outcome"] != "failed" or not _failure_reason(item["reason"]):
                continue
            attempt["reason"] = item["reason"]
        attempts.append(attempt)
    return attempts


class Annotation(TypedDict):
    """One session's words, newest revision last.

    A reading lives here rather than in session history. DEC-15b named history
    and gave its reason in the same sentence -- so both reopen after a restart
    and after the live row disappears -- and this store already does both: it
    is bounded by two counts with no time-to-live, and an annotation is keyed
    on `(harness, sid)` and carries no project, so it outlives the row by
    construction. The captain amended the ruling on 2026-09-10 once that was
    measured rather than assumed.

    The price is real and recorded rather than hidden: `--forget` deletes no
    reading and no word a reader typed, so a reader who wants a model-authored
    reading gone uses `clear()` on that session. `--forget` sweeps the text-free
    discard records and progress check attempts on readable annotations.
    A reading has no fourteen-day expiry and goes when its annotation does.
    """

    harness: str
    sid: str
    revisions: tuple[Revision, ...]
    # All revisions, the reading and the discard marker belong to this one transcript.
    claude_id: NotRequired[str]
    group: NotRequired[str]
    # Opt-in long-job identity. Missing means legacy; None means malformed,
    # never permission to remint an identity over an unreadable marker.
    long_incarnation: NotRequired[str | None]
    # Unretired publication acknowledgments, atomically stored with the outcome.
    # Missing is legacy; None is malformed and refuses further long publication.
    long_receipts: NotRequired[list[str] | None]
    # The reading jobs whose outcome this entry already holds, newest last, so
    # an outcome written twice for one job (a restart recovering a marker whose
    # write had landed) counts once. Ids only, bounded by `RECORDED_JOBS_CAP`.
    jobs: NotRequired[list[str]]
    settled: NotRequired[Settlement]
    assessment: NotRequired[reading_records.Assessment]
    reading_completed_at: NotRequired[float]
    reading_generation: NotRequired[str]
    # Latest kept outcome, which can be a refusal beside an older assessment.
    # Absent/None means no measurement, including readings stored by older builds.
    reading_diagnostic: NotRequired[dict[str, Any] | None]
    # The smaller prompt budget a Claude Code overflow set (`analyze_diagnostics.prompt_sizing`),
    # kept across every later outcome until the reader changes the Prompt size limit. Apart from
    # `reading_diagnostic` because each outcome replaces that one. The board projects the three
    # numbers only when the current setting matches.
    prompt_sizing: NotRequired[dict[str, Any] | None]
    # What the stored reading read (`reading_evidence`), written with it and removed with it.
    # Missing is a reading stored without one, by an older build or a producer that could not
    # capture it; None is a record this build cannot read. Either withholds the level.
    reading_evidence: NotRequired[reading_evidence.Record | None]
    # Latest long outcome, independent of the legacy one-invocation measurement.
    long_diagnostic: NotRequired[dict[str, Any] | None]
    # Set on read-back when a stored reading was refused whole, never written
    # to disk and never carried across a save. It is a fact about THIS build
    # reading THAT file, so a build that can read the reading publishes no
    # refusal without anything having to clear the flag.
    refused: NotRequired[bool]
    # The reading this build could not read, held verbatim so `save` can put it
    # back. Never published and never read for meaning: it is bytes in transit
    # between two builds.
    refused_raw: NotRequired[Any]
    readings: NotRequired[int]
    check_attempts: NotRequired[list[CheckAttempt]]
    withheld: NotRequired[str]
    withheld_spent: NotRequired[bool]
    # When `withheld` was written, so a reload can say how long ago a press
    # was withheld (DRC-4758 slice A3). Read only beside a non-empty
    # `withheld`; an entry written before it existed has none, which
    # publishes as an unknown time rather than a guessed one.
    withheld_at: NotRequired[float]
    # The reader's Not accurate mark on the reading above (`mark_not_accurate`):
    # the token and nothing else, so no reason, text or time rides with it. A
    # new reading clears it, because it was about the one it replaces.
    not_accurate: NotRequired[bool]
    # Departures earlier readings found that the readings after them no longer find, one per Goal
    # or outcome line, goal first. Model prose that outlives the reading that wrote it, so it goes
    # with the reading's own forget path and with the words it was about (`_prior_departures`).
    prior_departures: NotRequired[tuple[PriorDeparture, ...]]
    # A discard record, and the only entry shape with no revisions at all
    # (DRC-4565). `discarded` is when the act happened; `discarded_revision` is
    # the last revision number that went, kept so the next save mints n+1
    # rather than reusing a number a withdrawn departure row still records
    # having read. Neither is text and nothing else survives beside them: the
    # reasoning `clear` gives is unchanged, because a record carrying no words
    # leaves nothing citable.
    discarded: NotRequired[float]
    discarded_revision: NotRequired[int]
    # When a mutator last wrote this entry, which is what `_kept` trims by: a
    # settle or a reading writes without minting a revision.
    written: NotRequired[float]


def _line(value: Any, cap: int) -> OutcomeLine | None:
    """One untrusted stored line, or nothing if it is not one."""
    if not isinstance(value, dict) or not isinstance(value.get("text"), str):
        return None
    source = value.get("source")
    if source not in LINE_SOURCES:
        return None
    line: OutcomeLine = {
        "text": redaction_rows.safe_text(value["text"], cap),
        "source": str(source),
    }
    if source == LINE_ENTRY:
        fact = redaction_rows.safe_text(value.get("source_id"), KEY_CAP_CHARS).strip()
        if not fact:
            return None
        line["source_id"] = fact
        request = reading_ledger.valid_line_request(value.get("request"), line["text"])
        if request is not None:
            line["request"] = request
    return line


def _lines(
    value: Mapping[str, Any], cap: int, *, sources: list[Any] | None = None
) -> tuple[OutcomeLine, ...] | None:
    """A revision's outcome lines, or None when they cannot be trusted.

    A revision written before the checklist carries one `output` and reads as
    that one typed line, or none when it was empty. `lines` wins where both
    are present. More than six, or one with an unknown source, is not a
    revision this build can read, and the caller refuses the entry.
    """
    raw = value.get("lines")
    if raw is None:
        output = value.get("output")
        text = redaction_rows.safe_text(output, cap) if isinstance(output, str) else ""
        return ({"text": text, "source": LINE_TYPED},) if text.strip() else ()
    if not isinstance(raw, list) or len(raw) > reading_records.MAX_OUTCOME_LINES:
        return None
    parsed = [_line(item, cap) for item in raw]
    if any(line is None for line in parsed):
        return None
    kept = []
    for index, line in enumerate(parsed):
        if line is not None and line["text"].strip():
            kept.append(line)
            if sources is not None:
                sources.append(raw[index])
    return tuple(kept)


def _revision_number(value: Any) -> int | None:
    if not isinstance(value, dict):
        return None
    number = value.get("n")
    # `isinstance(True, int)` is True, and a bool here would publish as a JSON
    # boolean where the shape declares a number.
    if isinstance(number, bool) or not isinstance(number, int) or number < 1:
        return None
    return number


def _revision(value: Any, cap: int, goal_cap: int | None = None) -> Revision | None:
    """One untrusted revision, or nothing.

    Through `rows.safe_text`, which redacts before it clips. The order is
    load-bearing and `rows.redact_clip` records why: clipping first can cut a
    key's tail off, leaving a head the shape list no longer matches.
    """
    number = _revision_number(value)
    if number is None:
        return None
    raw_goal = value.get("goal")
    provenance = _revision_provenance(value)
    lines = _lines(value, cap)
    window = _window(value)
    saved = _goal_saved(value)
    if provenance is None or lines is None or window is None or saved is None:
        return None
    return {
        **provenance,
        **window,
        **saved,
        "n": number,
        "at": records.norm_epoch(value.get("at")),
        # Type-checked here as well as on the way in. Any local process can
        # rewrite this file, so a dict here would publish its repr exactly as one
        # arriving over the endpoint would.
        "goal": redaction_rows.safe_text(raw_goal, cap if goal_cap is None else goal_cap)
        if isinstance(raw_goal, str)
        else "",
        "lines": lines,
    }


def _criterion(
    value: Any, cap: int, clause_cap: int | None = None
) -> reading_records.Criterion | None:
    """One untrusted criterion of a stored reading, or nothing.

    `result` absent and `result` present are both legal and they mean
    different things -- the reading could not be read, versus the evidence
    does not settle it -- so absence is preserved rather than defaulted.

    `why` absent is a reading stored before the field existed and reads back
    as `WHY_STANDS`: a missing key is a reading with less in it, not a
    diverged one. `why` present and outside `WHY_TOKENS` refuses the reading
    whole, like any other bad value here, because the page maps the token to
    one of its own sentences and a token invented by a rewrite of the file
    would otherwise render as the board's own words.

    `lean` absent is a row with no lean. Present, it must be one of `reading_records.LEAN_TOKENS`
    beside a `not verifiable` result standing as the model gave it and citing at least one entry, or
    the reading is refused whole: a lean anywhere else would read as a verdict the producer never
    kept (owner rulings, 2026-12-01 and 2026-12-02):
    docs/design-reading-a-session.md#owner-ruling-2026-12-01-a-tentative-lean-beside-cant-tell
    `_criteria` refuses one on any row but the goal or an outcome line.
    """
    if not isinstance(value, dict) or set(value) - set(reading_records.CRITERION_KEYS):
        return None
    result = value.get("result")
    if result is not None and result not in reading_wording.RESULTS:
        return None
    cites = value.get("cites")
    if not isinstance(cites, (list, tuple)) or not all(isinstance(c, str) for c in cites):
        return None
    why = value.get("why", reading_wording.WHY_STANDS)
    if not isinstance(why, str) or why not in reading_wording.WHY_TOKENS:
        return None
    lean = value.get("lean")
    if "lean" in value and (
        lean not in reading_records.LEAN_TOKENS
        or result != reading_wording.RESULT_UNVERIFIABLE
        or why != reading_wording.WHY_STANDS
        or not cites
    ):
        return None
    criterion: reading_records.Criterion = {
        "cites": tuple(redaction_rows.safe_text(c, KEY_CAP_CHARS) for c in cites),
        # One over the cap: the producer marks a cut detail by appending "…" to `cap` characters,
        # and loading at `cap` dropped that mark, so a cut sentence reloaded as a whole one.
        "detail": redaction_rows.safe_text(value.get("detail"), cap + 1),
        "clause": redaction_rows.safe_text(
            value.get("clause"), cap if clause_cap is None else clause_cap
        ),
        "why": why,
    }
    if result is not None:
        criterion["result"] = result
    if isinstance(lean, str) and lean in reading_records.LEAN_TOKENS:
        criterion["lean"] = lean
    return criterion


class _VerdictKey(TypedDict, total=False):
    """Optional fields of a stored reading outside its provenance."""

    snapshot_through: float
    goal_verdict: reading_records.GoalVerdictCheck
    ci: dict[str, Any]


def _verdict_extras_whole(value: dict[str, Any]) -> bool:
    """Whether the keys a stored test carries beyond its four always-present ones are a whole set.

    The file and the moment a removal dispute names come together, and only with a removal token.
    The count of quoted spans comes alone, and only with its own token, which never lacks it.
    """
    extra = set(value) - set(goal_verdict.GOAL_VERDICT_KEYS)
    removal = extra & set(goal_verdict.GOAL_VERDICT_REMOVAL_KEYS)
    quoted = extra & set(goal_verdict.GOAL_VERDICT_QUOTED_KEYS)
    if set(goal_verdict.GOAL_VERDICT_KEYS) - set(value) or extra - removal - quoted:
        return False
    if removal and quoted:
        return False
    if removal:
        return (
            removal == set(goal_verdict.GOAL_VERDICT_REMOVAL_KEYS)
            and value["why"] in goal_verdict.GOAL_VERDICT_REMOVAL_WHYS
            and isinstance(value["path"], str)
            and bool(value["path"].strip())
            and not isinstance(value["changed_at"], bool)
            and isinstance(value["changed_at"], (int, float))
            and value["changed_at"] > 0
        )
    if quoted:
        return (
            value["why"] == goal_verdict.GOAL_VERDICT_QUOTED
            and type(value["quoted"]) is int
            and 0 < value["quoted"] <= goal_verdict.MAX_QUOTED_SPANS
        )
    return bool(value["why"] != goal_verdict.GOAL_VERDICT_QUOTED)


def _goal_verdict(value: Any) -> reading_records.GoalVerdictCheck | None:
    """One stored test of the harness's goal verdict, or nothing.

    Closed tokens only, as a criterion's `why` is: the page maps a token to its own sentence. The
    pair has to be one the producer emits (`goal_verdict.GOAL_VERDICT_PAIRS`) with the cites it
    always gives, so a sidecar rewritten to say something else is dropped and the reading renders
    without a verdict, which the card already says is unchecked, rather than speaking for Compass.
    """
    if not isinstance(value, dict):
        return None
    removal = set(value) & set(goal_verdict.GOAL_VERDICT_REMOVAL_KEYS)
    quoted = set(value) & set(goal_verdict.GOAL_VERDICT_QUOTED_KEYS)
    if not _verdict_extras_whole(value):
        return None
    at, cites = value["at"], value["cites"]
    if (
        not isinstance(value["why"], str)
        or isinstance(at, bool)
        or not isinstance(at, (int, float))
        or at <= 0
        or value["why"] not in goal_verdict.GOAL_VERDICT_PAIRS
        or not isinstance(cites, (list, tuple))
        or len(cites) > recorded_departures.MAX_RECORDED_CITES
        or not all(isinstance(cite, str) for cite in cites)
    ):
        return None
    check, cited = goal_verdict.GOAL_VERDICT_PAIRS[value["why"]]
    if value["check"] != check or cited != bool(cites):
        return None
    checked: reading_records.GoalVerdictCheck = {
        "at": float(at),
        "check": value["check"],
        "why": value["why"],
        "cites": tuple(redaction_rows.safe_text(cite, KEY_CAP_CHARS) for cite in cites),
    }
    if removal:
        checked["path"] = redaction_rows.safe_text(
            value["path"], goal_verdict.VERDICT_PATH_CAP_CHARS
        )
        checked["changed_at"] = float(value["changed_at"])
    if quoted:
        checked["quoted"] = value["quoted"]
    return checked


def _assessment(
    value: Any, cap: int, goal_cap: int | None = None, line_cap: int | None = None
) -> reading_records.Assessment | None:
    """One untrusted reading, or nothing at all.

    Dropped WHOLE on any failure, except that a malformed `goal_verdict` is
    not a failure of the reading: `_goal_verdict` drops that one block and the
    rest of the reading stands. A half-parsed reading is the worst of the
    three outcomes: the page renders whatever survived, and what survives is
    whichever half happened to be well-formed rather than whichever half is
    true. Nothing else here repairs a field.

    Type-checked on the way out as well as on the way in, for `_revision`'s
    reason: any local process can rewrite this file, and a dict arriving here
    would publish its repr exactly as one arriving over the endpoint would.
    """
    if not isinstance(value, dict) or set(value) - set(reading_records.ASSESSMENT_KEYS):
        return None
    revision = value.get("revision_read")
    scope = value.get("scope")
    if (
        isinstance(revision, bool)
        or not isinstance(revision, int)
        or revision < 1
        or scope not in reading_wording.SCOPE_TEXT
    ):
        return None
    criteria = _criteria(value.get("criteria"), cap, goal_cap, line_cap)
    coverage = reading_records.validate_coverage(value["coverage"]) if "coverage" in value else None
    verdict = _goal_verdict(value["goal_verdict"]) if "goal_verdict" in value else None
    ci = ci_read.validate(value["ci"]) if "ci" in value else None
    if (
        criteria is None
        or ("ci" in value and ci is None)
        or (value.get("coverage") is not None and coverage is None)
        or any(
            not reading_records.result_in_scope(row.get("result"), scope)
            for row in criteria.values()
        )
    ):
        return None
    ended = value.get("ended_at_read")
    provenance = _provenance({**value, "at": value.get("revision_read_at")})
    if provenance is None:
        return None
    # A null is a reading with no window to state, as `produce` writes one for
    # a revision with no usable time. Anything else present must be a moment
    # at or before the revision it read, or the page would apply a window the
    # producer never did.
    window: float | None = None
    if value.get("window_start") is not None:
        window_fields = _window(
            {"window_start": value["window_start"], "at": value.get("revision_read_at")}
        )
        if not window_fields:
            return None
        window = window_fields["window_start"]
    extra = _VerdictKey(goal_verdict=verdict) if verdict is not None else _VerdictKey()
    if ci is not None:
        extra["ci"] = ci
    snapshot = records.norm_epoch(value.get("snapshot_through"))
    if (
        snapshot
        and snapshot <= records.norm_epoch(value.get("read_at"))
        and snapshot > records.norm_epoch(value.get("evidence_through"))
    ):
        extra["snapshot_through"] = snapshot
    assessment: reading_records.Assessment = {
        **provenance,
        "revision_read": revision,
        "read_at": records.norm_epoch(value.get("read_at")) or None,
        "stamp": redaction_rows.safe_text(value.get("stamp"), cap),
        "cutoff": redaction_rows.safe_text(
            value.get("cutoff"), max(cap, reading_records.CUTOFF_CAP_CHARS)
        ),
        "scope": scope,
        # The stored sentence only when it is one this scope may carry, so a
        # tampered sidecar cannot put words of its own here.
        "scope_text": (
            value["scope_text"]
            if value.get("scope_text") in reading_wording.scope_texts(scope)
            else reading_wording.SCOPE_TEXT[scope]
        ),
        "ended_at_read": records.norm_epoch(ended) or None,
        # `.get`, so a reading stored before this field reads back as None and
        # the disclosure states the absence rather than blanking.
        "revision_read_at": records.norm_epoch(value.get("revision_read_at")) or None,
        "window_start": window,
        # `.get`, for the reason above: a reading stored before item 6 of the
        # ruling `reading_records.MAX_OUTCOME_LINES` cites reads back as None, which
        # says how far it read is unknown rather than claiming a time.
        "evidence_through": records.norm_epoch(value.get("evidence_through")) or None,
        "coverage": coverage,
        "criteria": criteria,
        **extra,
    }
    return assessment


def _goal_unclear_elsewhere(
    parsed: Mapping[str, reading_records.Criterion], claims: reading_records.Criterion | None
) -> bool:
    """Whether `goal_unclear` sits anywhere but the Goal, as `unsupported` sits only on claims."""
    rows = [row for name, row in parsed.items() if name != reading_records.CONSTRAINT_GOAL]
    if claims is not None:
        rows.append(claims)
    return any(row.get("result") == reading_wording.RESULT_GOAL_UNCLEAR for row in rows)


def _criteria(
    value: Any, cap: int, goal_cap: int | None = None, line_cap: int | None = None
) -> dict[str, reading_records.Criterion] | None:
    """A reading's criteria, keyed goal, each line in order, then any claims, or nothing.

    The keys are the goal and `line_1` to `line_N` with no gap, N at most six:
    a gap would caption one line's verdict with another's words. A reading
    stored before the checklist carries `goal` and `output`, and `output`
    reads back as `line_1`, so the old reading renders rather than being
    refused. An `output` with no words and no verdict is dropped instead: it
    is a field nobody typed, which a reading from before `why` existed stored
    as `not verifiable` with no reason.
    """
    if not isinstance(value, dict):
        return None
    parsed: dict[str, reading_records.Criterion] = {}
    for name, raw in value.items():
        criterion = _criterion(
            raw,
            cap,
            goal_cap
            if name == reading_records.CONSTRAINT_GOAL
            else line_cap
            if reading_records.is_outcome_line(str(name))
            or name == reading_records.CONSTRAINT_OUTPUT
            else None,
        )
        # A lean on the claims row or the legacy `output` (which reads back as `line_1`) is one the
        # producer never kept (`reading_verdict._lean_kept`).
        if criterion is None or (
            "lean" in criterion
            and name != reading_records.CONSTRAINT_GOAL
            and (
                name == reading_records.CONSTRAINT_OUTPUT
                or not reading_records.is_outcome_line(str(name))
            )
        ):
            return None
        parsed[str(name)] = criterion
    # The claims question is optional and comes last; `unsupported` is its
    # result alone, so a Goal or a line carrying it is refused whole
    # (owner, 2026-10-04).
    claims = parsed.pop(reading_records.CONSTRAINT_CLAIMS, None)
    if claims is not None and claims.get("result") == reading_wording.RESULT_NOT_REACHED:
        return None
    if any(
        row.get("result") == reading_wording.RESULT_UNSUPPORTED for row in parsed.values()
    ) or _goal_unclear_elsewhere(parsed, claims):
        return None
    if set(parsed) == {reading_records.CONSTRAINT_GOAL, reading_records.CONSTRAINT_OUTPUT}:
        output = parsed.pop(reading_records.CONSTRAINT_OUTPUT)
        verdict = output.get("result") in (
            reading_wording.RESULT_DEPARTURE,
            reading_wording.RESULT_CONSISTENT,
        )
        if output["clause"].strip() or output["cites"] or verdict:
            parsed[reading_records.outcome_line(1)] = output
    names = reading_records.constraints_for(["line"] * (len(parsed) - 1))
    if len(parsed) - 1 > reading_records.MAX_OUTCOME_LINES or set(parsed) != set(names):
        return None
    ordered = {name: parsed[name] for name in names}
    if claims is not None:
        ordered[reading_records.CONSTRAINT_CLAIMS] = claims
    return ordered


_PRIOR_ORDER = (
    reading_records.CONSTRAINT_GOAL,
    *(reading_records.outcome_line(k) for k in range(1, reading_records.MAX_OUTCOME_LINES + 1)),
)


def _words_by_key(revision: Revision | None) -> dict[str, str]:
    """The reader's words in this revision under each Goal and line key, stripped."""
    if revision is None:
        return {}
    words = {reading_records.CONSTRAINT_GOAL: revision["goal"].strip()}
    for key, line in zip(_PRIOR_ORDER[1:], revision["lines"], strict=False):
        words[key] = line["text"].strip()
    return words


def _prior_departures(
    items: Iterable[PriorDeparture], revision: Revision | None
) -> tuple[PriorDeparture, ...]:
    """The newest departure per line whose words this revision still holds, goal first.

    Compared by text rather than by revision number, so a direction appended with Keep, which
    mints a revision with the same line, keeps it, and an edit to that line drops it. Matched to
    a line by its words rather than its number, so removing or adding an earlier line moves the
    item with the words it was about: the same place when it still holds them, otherwise the
    first line holding them that no newer item has taken.
    """
    words = _words_by_key(revision)
    newest: dict[tuple[str, str], PriorDeparture] = {}
    for item in items:
        clause = item["criterion"]["clause"].strip()
        held = newest.get((item["key"], clause))
        if held is None or item["read_at"] > held["read_at"]:
            newest[item["key"], clause] = item
    ordered = sorted(newest.values(), key=lambda item: -item["read_at"])
    placed: dict[str, PriorDeparture] = {}
    moved: list[PriorDeparture] = []
    for item in ordered:
        if (
            item["key"] not in placed
            and words.get(item["key"]) == item["criterion"]["clause"].strip()
        ):
            placed[item["key"]] = item
        elif item["key"] != reading_records.CONSTRAINT_GOAL:
            moved.append(item)
    for item in moved:
        clause = item["criterion"]["clause"].strip()
        line = next(
            (
                key
                for key in _PRIOR_ORDER[1:]
                if key not in placed and key in words and words[key] == clause
            ),
            None,
        )
        if line is not None:
            placed[line] = {**item, "key": line}
    return tuple(placed[key] for key in _PRIOR_ORDER if key in placed)


def _prior_departure(
    value: Any, cap: int, goal_cap: int | None, line_cap: int | None = None
) -> PriorDeparture | None:
    """One untrusted stored earlier departure, or nothing.

    Through the reading's own `_criterion`, so the redaction, the caps and the closed `why` set
    are the ones a reading has. Dropped item by item rather than whole: each stands alone, and a
    bad one hides nothing the others say.
    """
    if not isinstance(value, dict) or set(value) != set(PRIOR_DEPARTURE_KEYS):
        return None
    key, revision = value["key"], value["revision_read"]
    read_at = value["read_at"]
    if (
        key not in _PRIOR_ORDER
        or isinstance(revision, bool)
        or not isinstance(revision, int)
        or revision < 1
        or isinstance(read_at, bool)
        or not isinstance(read_at, (int, float))
        or not math.isfinite(read_at)
        or read_at <= 0
    ):
        return None
    criterion = _criterion(
        value["criterion"], cap, goal_cap if key == reading_records.CONSTRAINT_GOAL else line_cap
    )
    if criterion is None or criterion.get("result") != reading_wording.RESULT_DEPARTURE:
        return None
    return {
        "key": key,
        "read_at": float(read_at),
        "revision_read": revision,
        "criterion": criterion,
    }


def _departs(rows: Mapping[str, reading_records.Criterion], key: str) -> bool:
    row = rows.get(key)
    return row is not None and row.get("result") == reading_wording.RESULT_DEPARTURE


def _departures_cleared(
    existing: Annotation,
    assessment: reading_records.Assessment,
    revision: Revision,
    on_a_check: Collection[str] = frozenset(),
) -> tuple[PriorDeparture, ...]:
    """What a new reading leaves earlier: carried ones it does not depart on, plus the replaced
    reading's departures it no longer finds. Not the claims row, which carries no clause, nothing
    from a reading the reader marked Not accurate, and nothing on a line the new reading answers
    on a check that passed, which clears it for good (owner, 2026-10-30)."""
    kept = list(existing.get("prior_departures", ()))
    replaced = existing.get("assessment")
    read_at = replaced.get("read_at") if replaced else None
    if replaced and read_at and not existing.get("not_accurate"):
        kept.extend(
            {
                "key": key,
                "read_at": float(read_at),
                "revision_read": replaced["revision_read"],
                "criterion": row,
            }
            for key, row in replaced["criteria"].items()
            if key in _PRIOR_ORDER and _departs(replaced["criteria"], key)
        )
    # Placed on this revision's lines first, so a line the reader moved is checked against the
    # row the new reading gives it there, not the row of the number it used to have.
    rows = assessment["criteria"]
    return tuple(
        item
        for item in _prior_departures(kept, revision)
        if not _departs(rows, item["key"]) and item["key"] not in on_a_check
    )


def _reviewed(value: Any, through: float) -> bool:
    if not isinstance(value, list) or len(value) > 1024:
        return False
    seen: set[str] = set()
    for pair in value:
        if not isinstance(pair, list) or len(pair) != 2:
            return False
        key, at = pair
        if (
            not isinstance(key, str)
            or not key
            or key != redaction_rows.safe_text(key, 160).strip()
            or key in seen
            or reading_records.valid_prompt_time(at) is None
            or at > through
        ):
            return False
        seen.add(key)
    return True


def _settlement(value: Any) -> Settlement | None:
    """One untrusted settlement, or nothing.

    Bools are refused before the numbers are read, for `_revision`'s reason:
    `isinstance(True, int)` is true, so a `true` in the file would otherwise
    become revision 1 settled at the epoch.
    """
    if not isinstance(value, dict):
        return None
    at = value.get("at")
    through = value.get("through")
    revision = value.get("revision")
    if not isinstance(at, (int, float)) or not isinstance(through, (int, float)):
        return None
    if (
        isinstance(revision, bool)
        or not isinstance(revision, int)
        or revision < 1
        or not _settle_moment_ok(at)
        or not _settle_moment_ok(through)
    ):
        return None
    result: Settlement = {"at": float(at), "through": float(through), "revision": revision}
    if "facts" in value:
        if not _reviewed(value["facts"], through):
            return None
        result["facts"] = value["facts"]
        if "before" in value:
            before = reading_records.valid_prompt_time(value["before"])
            if not before or before > through:
                return None
            result["before"] = before
    return result


def _discard_record(value: dict[str, Any], harness: str, sid: str) -> Annotation | None:
    """One untrusted record with no revisions as a discard record, or nothing.

    A record and nothing else: every optional field beside it is dropped
    unread, which is what makes "carries no text" a property of the parser
    rather than a promise about the writer. A file rewritten by any local
    process to hang a reading off a discard record reads back as a discard
    record with no reading.
    """
    at = reading_records.valid_prompt_time(value.get("discarded"))
    if at is None:
        return None
    entry: Annotation = {"harness": harness, "sid": sid, "revisions": (), "discarded": at}
    revision = value.get("discarded_revision")
    if not isinstance(revision, bool) and isinstance(revision, int) and revision > 0:
        entry["discarded_revision"] = revision
    return entry


def _entry(
    value: Any,
    *,
    text_cap: int,
    revision_cap: int,
    goal_cap: int | None = None,
    detail_cap: int,
) -> Annotation | None:
    """One untrusted record as an annotation, or nothing.

    A record whose revisions all fail validation is dropped whole unless it
    carries a discard stamp: an annotation with no words and no stamp is
    indistinguishable from no annotation, and publishing it would put an empty
    row on the board with nothing to say. A discard record has something to
    say, which is the whole of DRC-4565.
    """
    if not isinstance(value, dict):
        return None
    harness, sid = _key(value.get("harness"), value.get("sid"))
    if not harness or not sid:
        return None
    raw = value.get("revisions")
    if not isinstance(raw, list) or any(
        isinstance(item, dict)
        and (
            _revision_provenance(item) is None
            or _lines(item, text_cap) is None
            or _window(item) is None
            or _goal_saved(item) is None
        )
        for item in raw
    ):
        # Dropping just this revision could restore older typed words and
        # authorize the unasked lane against a baseline we no longer know.
        return None
    parsed = [
        rev for rev in (_revision(item, text_cap, goal_cap) for item in raw) if rev is not None
    ]
    _drop_unbound_request_ages(parsed, harness, sid)
    kept = tuple(sorted(parsed, key=lambda rev: rev["n"])[-revision_cap:]) if revision_cap else ()
    group = group_text(value.get("group"))
    if not kept:
        return _group_record(value, harness, sid, group)
    entry: Annotation = {"harness": harness, "sid": sid, "revisions": kept}
    _group_on(entry, group)
    settled = _settlement(value.get("settled"))
    if settled is not None:
        entry["settled"] = settled
    assessment = _assessment(value.get("assessment"), detail_cap, goal_cap, text_cap)
    if assessment is not None:
        entry["assessment"] = assessment
    elif value.get("assessment") is not None:
        # A reading was stored and this build refuses it whole, which is right:
        # a half-read reading is worse than none. But `readings` survives just
        # below, so without this the row published a press with nothing to show
        # and the page read it as a session nobody had pressed on.
        #
        # The raw value is kept beside the flag and written back verbatim by
        # `save`, which is what makes "a later build reads it fine" true rather
        # than a hope. Measured otherwise: `load` drops the unreadable reading,
        # so the next save to ANY session rewrote the file without it and the
        # reading was gone for good, leaving the row back at a press with
        # nothing to show.
        entry["refused"] = True
        entry["refused_raw"] = value["assessment"]
    # Only the token itself, and only beside a reading it can be about: any
    # other value a local process writes here reads back as no mark.
    if value.get("not_accurate") is True and ("assessment" in entry or entry.get("refused")):
        entry["not_accurate"] = True
    if "assessment" in entry or entry.get("refused"):
        _read_priors(entry, value.get("prior_departures"), detail_cap, goal_cap, text_cap)
        _read_assessment_metadata(entry, value)
    return _counters(entry, value)


def _read_assessment_metadata(entry: Annotation, value: dict[str, Any]) -> None:
    if "assessment" in entry:
        completed = reading_records.valid_prompt_time(value.get("reading_completed_at"))
        if completed is not None:
            entry["reading_completed_at"] = completed
            generation = value.get("reading_generation")
            if isinstance(generation, str) and re.fullmatch(r"[0-9a-f]{32}", generation):
                entry["reading_generation"] = generation
    if "reading_evidence" in value:
        entry["reading_evidence"] = reading_evidence.validate(value["reading_evidence"])


def _read_priors(
    entry: Annotation, stored: Any, cap: int, goal_cap: int | None, line_cap: int | None = None
) -> None:
    """Stored earlier departures onto the entry: beside a reading only, as the Not accurate mark
    is, and only where the words each was about still stand."""
    if not isinstance(stored, list):
        return
    parsed = (_prior_departure(item, cap, goal_cap, line_cap) for item in stored)
    priors = _prior_departures((p for p in parsed if p is not None), entry["revisions"][-1])
    if priors:
        entry["prior_departures"] = priors


def _drop_unbound_request_ages(revisions: list[Revision], harness: str, sid: str) -> None:
    for revision in revisions:
        for line in revision["lines"]:
            if (
                reading_ledger.valid_line_request(
                    line.get("request"),
                    line["text"],
                    session=(harness, sid),
                    saved_at=revision["at"],
                )
                is None
            ):
                line.pop("request", None)


def _counters(entry: Annotation, value: dict[str, Any]) -> Annotation:
    """The entry's press count, withheld reason and write time, each read on its own."""
    if "long_incarnation" in value:
        entry["long_incarnation"] = _long_incarnation(value["long_incarnation"])
    if "long_receipts" in value:
        entry["long_receipts"] = _long_receipts(value["long_receipts"])
    jobs = value.get("jobs")
    if isinstance(jobs, list):
        kept = [job for job in jobs if isinstance(job, str) and _JOB_ID.fullmatch(job)]
        if kept:
            entry["jobs"] = kept[-RECORDED_JOBS_CAP:]
    if attempts := _check_attempts(value.get("check_attempts")):
        entry["check_attempts"] = attempts
    readings = value.get("readings")
    if isinstance(readings, int) and not isinstance(readings, bool) and readings > 0:
        entry["readings"] = readings
    _read_withheld(entry, value)
    written = records.norm_epoch(value.get("written"))
    if written:
        entry["written"] = float(written)
    _read_diagnostics(entry, value)
    return entry


def _read_diagnostics(entry: Annotation, value: dict[str, Any]) -> None:
    diagnostic = analyze_diagnostics.validate(value.get("reading_diagnostic"))
    if diagnostic is not None:
        entry["reading_diagnostic"] = diagnostic
    sizing = analyze_diagnostics.prompt_sizing(value.get("prompt_sizing"))
    if sizing is not None:
        entry["prompt_sizing"] = sizing
    long_diagnostic = reading_long_diagnostics.validate(value.get("long_diagnostic"))
    if long_diagnostic is not None:
        entry["long_diagnostic"] = long_diagnostic


def _read_withheld(entry: Annotation, value: dict[str, Any]) -> None:
    withheld = _withheld(value.get("withheld"))
    if withheld:
        entry["withheld"] = withheld
        if value.get("withheld_spent") is True and _failure_reason(_WITHHELD_REASON.get(withheld)):
            entry["withheld_spent"] = True
        withheld_at = records.norm_epoch(value.get("withheld_at"))
        if withheld_at:
            entry["withheld_at"] = float(withheld_at)


def _withheld(value: Any) -> str:
    """A stored reason for no reading, in today's words, or nothing.

    A sentence this build no longer writes is mapped through
    `reading_wording.LEGACY_WITHHELD` rather than dropped, for that table's reason.
    """
    if isinstance(value, str) and value in reading_wording.LEGACY_WITHHELD:
        return reading_wording.WITHHELD[reading_wording.LEGACY_WITHHELD[value]]
    return value if isinstance(value, str) and value in reading_wording.WITHHELD.values() else ""


# The store validates and migrates its sentences on load. Publish the closed token of every
# reason separately so clients can render a long outcome, and choose the one plain next step
# for a withheld check, without interpreting display copy. Every sentence is one token's
# alone (a test holds it), so the inverse is exact.
_WITHHELD_REASON = {sentence: reason for reason, sentence in reading_wording.WITHHELD.items()}


def _finite_float(token: str) -> float:
    value = float(token)
    if not math.isfinite(value):
        raise ValueError
    return value


def is_discarded(entry: Annotation | None) -> bool:
    """Whether this entry is a discard record rather than words.

    A predicate rather than a `.get("discarded")` at each of the five places
    that ask, because the three states this store now has are told apart from
    each other and not from one field: absent is `entry is None`, present is
    `has_typed_words`, and discarded is this. A caller that inferred one from
    the negation of another is the defect DRC-4565 exists to stop shipping.
    """
    return entry is not None and not entry["revisions"] and bool(entry.get("discarded"))


def discarded_revision(entry: Annotation | None) -> int:
    """The last revision number a discard took, or 0.

    Read by `annotate` so a save over a record mints n+1. Restarting at 1
    would re-point a withdrawn departure row that recorded "read revision 2"
    at text that revision never held, which is the re-pointing `Revision`'s
    own immutability exists to refuse.
    """
    if entry is None or not is_discarded(entry):
        return 0
    return int(entry.get("discarded_revision") or 0)


def _key_part(value: Any) -> str:
    return redaction_rows.safe_text(value, KEY_CAP_CHARS).strip()


def session_id_refusal(harness: Any, sid: Any) -> str:
    """At the cap even an intact id could be a longer session's legacy key."""
    if (
        not isinstance(sid, str)
        or len(sid) >= KEY_CAP_CHARS
        or _key_part(sid) != sid
        or patterns.SECRET_MARKER in sid
    ):
        return (
            annotation_words.CODEX_ID_UNPROVEN
            if _key_part(harness) == "codex"
            else annotation_words.SESSION_ID_UNPROVEN
        )
    return ""


def _key(harness: Any, sid: Any) -> tuple[str, str]:
    """Every writer rejects an empty key."""
    if session_id_refusal(harness, sid):
        return "", ""
    return _key_part(harness), sid


def _long_incarnation(value: Any) -> str | None:
    return value if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value) else None


def _long_receipts(value: Any) -> list[str] | None:
    if (
        not isinstance(value, list)
        or len(value) > LONG_RECEIPTS_CAP
        or any(_long_incarnation(item) is None for item in value)
        or len(set(value)) != len(value)
    ):
        return None
    return list(value)


def group_text(value: Any) -> str | None:
    """Same masking as intent, with a short input cap and no silent truncation."""
    if not isinstance(value, str) or len(value) > GROUP_CAP_CHARS:
        return None
    # A cut inside a redaction marker keeps the whole marker. Look one
    # character past the limit so expansion cannot silently clip a suffix.
    masked = redaction_rows.safe_text(value, GROUP_CAP_CHARS + 1)
    return masked.strip() if len(masked) <= GROUP_CAP_CHARS else None


def _group_record(
    value: dict[str, Any], harness: str, sid: str, group: str | None
) -> Annotation | None:
    discarded = _discard_record(value, harness, sid)
    if not group:
        return discarded
    entry: Annotation = discarded or {"harness": harness, "sid": sid, "revisions": ()}
    entry["group"] = group
    if at := reading_records.valid_prompt_time(value.get("written")):
        entry["written"] = at
    return entry


def _group_on(entry: Annotation, group: str | None) -> None:
    entry.pop("group", None)
    if group:
        entry["group"] = group


def _typed_lines(
    value: Any,
    cap: int,
    *,
    results: recognition.Redactions | None = None,
    reason: MutableMapping[str, str | int] | None = None,
) -> list[str] | None:
    """A posted list as the lines to save, or None when it must be refused.

    Each line goes through `rows.safe_text`, so a pasted line break becomes
    one space and the line stays one line. A line the cap would clip is
    refused rather than saved clipped: a reader must never find a line saved
    that is not the line they wrote. The goal still clips, as it always has.
    Blank lines are dropped regardless of length, and more than six refuses the save whole.
    `reason` receives `line_too_long` (the first offending posted position,
    1-based, its character length and the cap) or `too_many_lines` (the
    non-blank count and maximum). Length counts the submitted string or,
    when redaction lengthens it, the sanitized text used for the clipping decision.
    """
    if not isinstance(value, (list, tuple)) or not all(isinstance(item, str) for item in value):
        return None
    texts: list[str] = []
    for position, item in enumerate(value, start=1):
        inputs = results or recognition.Redactions()
        whole = redaction_rows.safe_text(item, max(cap, len(item)) * 16, results=inputs)
        if not whole.strip():
            continue
        text = redaction_rows.safe_text(item, cap, results=inputs)
        if text != whole:
            if reason is not None:
                reason.update(
                    code="line_too_long", line=position, length=max(len(item), len(whole)), cap=cap
                )
            return None
        texts.append(text)
    if len(texts) > reading_records.MAX_OUTCOME_LINES:
        if reason is not None:
            reason.update(
                code="too_many_lines", count=len(texts), max=reading_records.MAX_OUTCOME_LINES
            )
        return None
    return texts


def _json_members(source: str, start: int) -> Iterator[tuple[str, int, int, int, Any]]:
    """Spans of one already validated object or array, including the original spelling.

    Re-encoding even a refused record can change its numbers or escapes. Let
    the JSON decoder find value boundaries so nested keys never count here.
    """
    decode = json.JSONDecoder().raw_decode
    is_object = source[start] == "{"
    pos = start + 1
    while True:
        while source[pos] in " \r\n\t,":
            pos += 1
        if source[pos] in "]}":
            return
        begin = pos
        key = ""
        if is_object:
            key, pos = decode(source, pos)
            while source[pos] in " \r\n\t:":
                pos += 1
        value, end = decode(source, pos)
        yield key, begin, pos, end, value
        pos = end


def _provenance(value: Mapping[str, Any]) -> Provenance | None:
    source = value.get("goal_source", "typed")
    if source == "typed":
        return {}
    at = reading_records.valid_prompt_time(value.get("goal_source_at"))
    saved = reading_records.valid_prompt_time(value.get("at"))
    if source not in reading_records.PROMPT_SOURCES or at is None or saved is None or at > saved:
        return None
    return {"goal_source": source, "goal_source_at": at}


def _revision_provenance(value: Mapping[str, Any]) -> RevisionProvenance | None:
    base = _provenance(value)
    if base is None:
        return None
    provenance = cast("RevisionProvenance", base)
    if "goal_source_digest" in value:
        identity, digest = value.get("goal_source_fact_id"), value.get("goal_source_digest")
        if (
            base.get("goal_source") != "latest-prompt"
            or not isinstance(identity, str)
            or re.fullmatch(r"fact:[0-9a-f]{16}", identity) is None
            or not isinstance(digest, str)
            or re.fullmatch(r"[0-9a-f]{64}", digest) is None
        ):
            return None
        provenance["goal_source_fact_id"] = identity
        provenance["goal_source_digest"] = digest
    return provenance


def _window(value: Mapping[str, Any]) -> Window | None:
    """A stored window start, `{}` when there is none, or None when it must be refused.

    Refused rather than dropped, for `_entry`'s reason: a start that is not a
    moment at or before its own save is a rewritten file, and reading around it
    would open the window somewhere nobody chose.
    """
    if "window_start" not in value:
        return {}
    at = reading_records.valid_prompt_time(value.get("window_start"))
    saved = reading_records.valid_prompt_time(value.get("at"))
    if at is None or saved is None or at > saved:
        return None
    return {"window_start": at}


def _goal_saved(value: Mapping[str, Any]) -> GoalSaved | None:
    """A stored typed-goal save time, `{}` when there is none, or None to refuse.

    Refused rather than dropped, for `_window`'s reason: a save time later
    than its own revision is a rewritten file.
    """
    if "goal_saved_at" not in value:
        return {}
    at = reading_records.valid_prompt_time(value.get("goal_saved_at"))
    saved = reading_records.valid_prompt_time(value.get("at"))
    if at is None or saved is None or at > saved:
        return None
    return {"goal_saved_at": at}


def _settle_moment_ok(value: Any) -> bool:
    """Absent, or a finite moment; a bool is refused for `_settlement`'s reason.

    An integer too large for a float is refused, as `reading_records.valid_prompt_time`
    refuses it, rather than raising out of the request.
    """
    if value is None:
        return True
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False
