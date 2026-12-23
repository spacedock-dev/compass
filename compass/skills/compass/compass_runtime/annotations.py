"""Annotations: what the reader typed a session should achieve and produce.

DRC-4508. The third thing Compass writes on the reader's behalf, after the
dismissal store and the history store, and the only one holding text the reader
composed rather than text a harness published.

Shaped on `dismissals` deliberately, and it departs from it in exactly one
place, which is the whole design decision here. A dismissal lapses when the
session moves again, because "I have handled this" is answered by later
activity. An annotation does not lapse, because "this is what I asked for" is
not answered by later activity — that is the thing it exists to be compared
against. There is no watermark in this module, and nothing here takes an
activity argument, which is the shape that says so. A predicate asserting it
used to stand here and was deleted: it ignored the very argument the rule is
about and nothing called it, so mutating the binding left its test green. The
rule is held where it is observable instead, on the published row.

Bounded by two counts and no time-to-live, for `dismissals._bounded`'s reason:
a TTL would delete the reader's own words while the session they describe is
still on the board.

Two acceptance criteria of DRC-4508 are not met by this module and are not
quietly skipped. Binding across a *live* harness resume needs real captures
under `docs/captures/`, which desk research cannot produce. And the
later-conflicting-instruction rule needs a detector that does not exist. The
resolution shape is buildable; nothing in this module carries it yet.

The module map and dependency rules are in docs/design-runtime-architecture.md.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import re
import threading
import time
import uuid
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, NamedTuple, NotRequired, TypedDict, cast

from compass_runtime import (
    analyze_diagnostics,
    ci_read,
    codex_holds,
    dismissals,
    goal_verdict,
    harness_prompts,
    levels,
    reading,
    reading_evidence,
    reading_ledger,
    reading_long_diagnostics,
    reading_records,
    reading_wording,
    recorded_departures,
    records,
    sessions,
)
from compass_runtime import io as runtime_io
from compass_runtime.collectors import codex
from compass_runtime.redaction import headers, patterns, prose, recognition
from compass_runtime.redaction import rows as redaction_rows

if TYPE_CHECKING:
    from collections.abc import (
        Callable,
        Collection,
        Iterable,
        Iterator,
        Mapping,
        MutableMapping,
        Sequence,
    )

    from compass_runtime.config import RuntimeConfig
    from compass_runtime.state import CodexOwner, RuntimeState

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
# the server mints (`add_direction`), because a client that could send it could
# forge the claim. Anything else refuses the revision, and with it the entry,
# for `_entry`'s reason.
LINE_TYPED = "typed"
LINE_ENTRY = "entry"
LINE_SOURCES = (LINE_TYPED, LINE_ENTRY)

# How much of a later direction's text `POST /api/direction` hands back for
# review. Not the 800 a line holds: the reader edits a long direction down to
# one line, so the page must see more than fits, and a direction that is a
# pasted log need not cross the wire whole. A clipped answer says so and can
# never be saved as it is, because the store refuses a line over 800.
DIRECTION_TEXT_CAP_CHARS = 2000
# One sentence for every direction the route will not open: an unknown session
# or fact, another session's entry, one that is not a person's message, one
# not later than the words, and one older than the record read. One body, so
# the route says nothing about which sessions exist (`http_api._focus`).
DIRECTION_UNAVAILABLE = (
    "Compass could not open that direction from the session's record, so nothing was added. "
    "The part of the record it reads may no longer reach back to it, or it may not be later "
    "than your goal. Type the line yourself instead."
)

# What discarding a whole annotation is, and what it is not (DRC-4561).
#
# Here rather than in the page's own cue table, which every other control on
# this block reads, because these claim something about the DEPARTURE store:
# `clear` drops the entry and `http_intent._withdraw_raises` blanks the rows that
# quoted it, and the page never reads that store. A sentence about it cannot be
# checked where it is written, so it is written where it can be. The precedent
# is the reading route's disclosure, published for the same reason.
#
# The first is the disclosure the walk measured the need for: a reader presses
# the `clear` beside the box, saves, and believes the words are gone while a
# departure still quotes them verbatim on the wire. Naming both acts where the
# reader meets them is what closes that belief, and SECURITY.md already says
# the shorter name is the one printed on the button.
#
# It leads with what goes and what stays, because the walk found it explaining `Clear` and
# saying nothing of the reading or the summary (DRC-4928). `Clear` is named last and only to
# separate the two acts.
DISCARD_WHY = (
    "Discarding everything deletes all you asked of this session, any reading "
    "of it, and this session's summary, and nothing raised against those words quotes them any "
    "more. It keeps the record that a check ran, which bounds how often one may run. Session "
    "history, where it is recording, keeps its own fourteen-day copy, and --forget deletes that "
    "store. The clear beside the goal is the weaker act: the save after it keeps your earlier "
    "saves."
)
# The page keeps a cue for the same number of seconds (`CUE_TTL_MS` in `controls/keyedState.ts`),
# and `scripts/regen_client_fixtures.py` writes this one into the vocabulary fixture so a test on
# that side fails when they part (DRC-4939). The armed discard and Delete summary lapse with it.
CUE_WINDOW_SECONDS = 30
# The confirmation, and it carries the whole scope rather than the fact that
# there is one. It is the only sentence a reader sees before the act, so
# naming the four effects here is what makes the two presses a decision
# instead of a speed bump; the shipped one said only that a second press would
# discard, and the four names arrived after the write. Future tense against
# DISCARD_STORED's past, same four names in the same order, so a reader who
# read one recognises the other.
DISCARD_ARMED = (
    "Press it again to discard. Everything you asked of this session will go, along "
    "with any reading of it and this session's summary, including one being written, and nothing "
    "raised against those words will quote them any more; the record that a check ran stays. "
    f"Nothing has been deleted yet, and this offer lapses in {CUE_WINDOW_SECONDS} seconds."
)
# A discard does not stop the session being summarized again: a finished session is summarized when
# it is opened (docs/design-session-summary.md, rule 5). Said wherever the old summary is gone, so a
# reader who sees one reappear was told it could.
DISCARD_REOPEN = (
    "Opening a finished session again writes a new summary unless summaries are turned off."
)
# Categorical and with no count. Nothing measures how many raises were
# withdrawn: `departures.withdraw` answers True whether it blanked five rows or
# none, and a figure derived from the row's own `departures` list would be the
# first Measured Invariant's defect again.
#
# One sentence per thing that happened to the summary store, because the summary is the third
# store and what it did is one of four things the route reports (DRC-4939): it deleted one, it had
# none, it could not be written, or it could not be read. A sentence that named the summary in every
# case said "its summary" over a session that never had one.
DISCARD_STORED = (
    "Discarded. Everything you asked of this session is gone, along with any "
    "reading of it and its summary, and nothing raised against those words quotes them any "
    "more. The record that a check ran stays, because it is what bounds how often one may run. "
    + DISCARD_REOPEN
)
# A job was writing a summary when the discard came and nothing was stored yet: it was stopped,
# which `absent` alone would leave unsaid under an armed sentence promising "one being written".
DISCARD_STORED_STOPPED = (
    "Discarded. Everything you asked of this session is gone, along with any "
    "reading of it, and nothing raised against those words quotes them any more. This session "
    "had no stored summary, and the one being written was stopped. The record that a check ran "
    "stays, because it is what bounds how often one may run. " + DISCARD_REOPEN
)
DISCARD_STORED_NO_SUMMARY = (
    "Discarded. Everything you asked of this session is gone, along with any "
    "reading of it, and nothing raised against those words quotes them any more. This session "
    "had no stored summary. The record that a check ran stays, because it is what bounds how "
    "often one may run. " + DISCARD_REOPEN
)
# The summary store can fail alone: the words and the readings are gone by then and cannot be put
# back, so these say what is left and, where it is true, the control that removes it. Nothing here
# claims the departure store, which `DISCARD_UNWITHDRAWN` speaks for.
DISCARD_SUMMARY_KEPT = (
    "Discarded here, but this session's summary could not be deleted, so any summary stored for "
    "it is still stored. Delete summary removes it."
)
# Unreadable is not unwritable: Compass does not know whether a summary exists, and Delete summary
# reads the same store, so it names no remedy it cannot promise.
DISCARD_SUMMARY_UNAVAILABLE = (
    "Discarded here. The summary store could not be read, so Compass cannot say whether a summary "
    "of this session is stored, and none was deleted."
)
# The summary store answered with a token this build does not know. It cannot be read as gone or
# as kept, so this says neither and offers no remedy it cannot promise.
DISCARD_SUMMARY_UNKNOWN = (
    "Discarded here. Everything you asked of this session is gone, along with any reading of it, "
    "and nothing raised against those words quotes them any more. Compass could not tell what "
    "happened to this session's summary, so any summary stored for it may still be stored."
)
DISCARD_REFUSED = (
    "Not discarded. The server refused, so what you asked of this session is still stored and "
    "nothing raised against it was withdrawn."
)
DISCARD_UNWRITABLE = (
    "Not discarded. The store could not be written, so the next collection reads what you "
    "asked of this session back and nothing raised against it was withdrawn."
)
# The store exists and this build cannot read it, so nothing was written. It
# names the file and the step, as every refusal here names one.
DISCARD_UNTRUSTED = (
    "Not discarded. Compass could not read compass-annotations.json, so nothing was saved "
    "and nothing was overwritten. Move or repair that file to save again."
)
# This session's own entry is one this build cannot read.
DISCARD_HELD = (
    "Not discarded. This session's words were saved by a build of Compass that can read more "
    "than this one, so nothing was changed. Discard them from that build, or remove this "
    "session's entry from compass-annotations.json."
)
# What the board says at rest while the store cannot be read, in place of
# every session reading as one nobody typed against.
STORE_UNREADABLE = (
    "Compass could not read compass-annotations.json, so what you typed against sessions "
    "cannot be shown and nothing will be saved over it. Move or repair that file to save again."
)
# The half-landed case, and the reason DISCARD_STORED cannot simply be worded
# more carefully. A discard is one act over two stores: `clear` drops the
# entry, then `http_intent._withdraw_raises` blanks the rows that quoted it, and
# the second half can fail on its own -- `departures.withdraw` answers False on
# a store it could not write. The annotation is gone by then and cannot be put
# back, so this is not a failure of the act; it is the act with one effect
# missing, and the reader is about to be redrawn the quotations it was told
# were withdrawn.
#
# It stops at what happened and offers no remedy, because there is none on
# this board: the control is gated on a stored revision and there is no longer
# one, so a second press is not available to the reader who needs it.
DISCARD_UNWITHDRAWN = (
    "Discarded here. Everything you asked of this session is gone, along with any "
    "reading of it. The departure store could not be written, so anything raised against those "
    "words goes on quoting them."
)
# The departure store failing alone no longer hides the summary's half: the same sentence, then what
# became of the summary in the words that case uses.
DISCARD_UNWITHDRAWN_SUMMARY: Final[dict[str, str]] = {
    "deleted": "Its summary was deleted.",
    "absent": "This session had no stored summary.",
    "stopped": "This session had no stored summary, and the one being written was stopped.",
    "kept": (
        "Its summary could not be deleted, so any summary stored for it is still stored. "
        "Delete summary removes it."
    ),
    "unavailable": (
        "The summary store could not be read, so Compass cannot say whether a summary of this "
        "session is stored, and none was deleted."
    ),
    "unknown": (
        "Compass could not tell what happened to its summary, so any summary stored for it may "
        "still be stored."
    ),
}
# What a discard leaves behind once its cue has lapsed (DRC-4565).
#
# The cue above is transient by construction and right to be: a thirty second
# lifetime is what a cue is for. The record is the half that was missing, and
# what it may say is bounded from two directions. It may not restate the words,
# because deleting them was the act. And it may not claim anything about the
# departure store, because a discard is one act over two stores and the second
# half fails on its own -- so this sentence speaks only about the annotation
# store, and the standing sentence below is added beside it by whichever
# surface can see that a raise still quotes.
#
# "kept here" and not "kept", and the qualifier is the whole of what stops this
# sentence being false. Session history keeps its own copy of `annotation_goal`
# and each `annotation_line_<k>` for fourteen days, it is on by default, and nothing in
# the discard path touches it: measured, the discarded words were still in the
# store on disk and in every `/api/data` payload's `history` array after the
# act. The Intent log prints that fourteen-day copy in its own closing note, so
# an unqualified claim contradicted a sentence rendered in the same view. The
# other copy is named here rather than left to that note, because this sentence
# also renders on the Held to tab and the session page, where the note does not.
DISCARD_RECORD = (
    "What you asked of this session was discarded, along with any reading of it. "
    "None of it is kept here: this record says only that the act happened and when. Where "
    "session history is recording, it holds its own fourteen-day copy of the goal and each "
    "outcome line, and --forget deletes that store."
)
DISCARD_RECORD_STANDING = (
    "The departure store could not be written when they went, so anything raised against "
    "those words goes on quoting them."
)
# The absences on a session whose words were discarded, which must never be
# the absences on a session nobody ever typed against. Both states render in
# the same slot, and rendering one sentence for both is the false answer this
# issue exists to remove.
#
# One sentence for both fields, and it names neither (DRC-4668). A discard
# record keeps no per-field facts, so it cannot say which field held words or
# how they got there: a goal may have been adopted from the reader's prompt,
# and either field may never have been filled. "The goal you typed" was false
# of an adopted goal, and any per-field "was discarded" is false of an empty
# field. The two names stay so each slot reads as its own.
DISCARDED_GOAL = "Discarded with everything else you asked of this session."
DISCARDED_LINES = DISCARDED_GOAL
# A discard of a session that had nothing to discard. The control is gated on
# a stored revision so a reader cannot reach it, but the route can be reached
# by hand and answered as though an act had landed.
DISCARD_NOTHING = (
    "Nothing to discard. Nothing was typed against this session, so nothing was deleted "
    "and no record of a deletion was made."
)
# A discard over a session whose words an earlier discard already took. It is not
# DISCARD_NOTHING: words were typed and a record of their discard exists, so "nothing
# was typed" and "no record" would both be false. The reply tells the two zero-removed
# cases apart by its `discarded` stamp, which is null only for the first.
DISCARD_ALREADY = (
    "Already discarded. What you asked of this session was discarded earlier, so this press "
    "deleted nothing and the earlier record stands."
)
DISCARD_SENTENCES: Final[dict[str, str]] = {
    "why": DISCARD_WHY,
    "armed": DISCARD_ARMED,
    "stored": DISCARD_STORED,
    "stored_no_summary": DISCARD_STORED_NO_SUMMARY,
    "summary_stopped": DISCARD_STORED_STOPPED,
    "summary_unknown": DISCARD_SUMMARY_UNKNOWN,
    "unwithdrawn": DISCARD_UNWITHDRAWN,
    **{
        f"unwithdrawn_{outcome}": f"{DISCARD_UNWITHDRAWN} {clause}"
        for outcome, clause in DISCARD_UNWITHDRAWN_SUMMARY.items()
    },
    "summary_kept": DISCARD_SUMMARY_KEPT,
    "summary_unavailable": DISCARD_SUMMARY_UNAVAILABLE,
    "refused": DISCARD_REFUSED,
    "unwritable": DISCARD_UNWRITABLE,
    "untrusted": DISCARD_UNTRUSTED,
    "held": DISCARD_HELD,
    "record": DISCARD_RECORD,
    "record_standing": DISCARD_RECORD_STANDING,
    "nothing": DISCARD_NOTHING,
    "already": DISCARD_ALREADY,
    # The reading route's own refusal, so the block on the tab and the route
    # behind its button cannot word one state two ways.
    "unreadable": reading_wording.WITHHELD[reading_wording.WITHHELD_DISCARDED],
}

# What one call to a mutator did, as a closed vocabulary rather than a bool
# (decisions.md, DRC-4543). The reader is shown a sentence per outcome and a
# bool cannot carry four: `False` covered both a request the store refused,
# which will never work as sent, and a write it could not complete, which
# might next time; `True` covered a minted revision and a repeat of the last
# one, which mints nothing. `save()` itself stays a bool, because it has one
# job and two answers. The tokens go over the wire as `/api/annotate`'s
# `outcome`, so they are spelled for a reader of the reply.
OUTCOME_STORED = "stored"
# How many reading-job ids an entry remembers. Only the newest few can still
# meet a restart marker, since a marker names one job and is gone once recorded.
RECORDED_JOBS_CAP = 32
# [The last twenty progress checks](docs/design-reading-a-session.md#owner-ruling-2026-12-14-the-last-twenty-progress-checks)  # noqa: E501
_CHECK_CAP = 20
_CHECK_LEVELS = (levels.NONE_OR_LOW, levels.MEDIUM, levels.HIGH, levels.NOT_ENOUGH)
_CHECK_OUTCOMES = (*_CHECK_LEVELS, "failed", "discarded")
LONG_RECEIPTS_CAP = 128  # Matches the maximum number of unretired long-job markers.
_JOB_ID = re.compile(r"[0-9a-f]{1,64}")
OUTCOME_UNCHANGED = "unchanged"
OUTCOME_REFUSED = "refused"
OUTCOME_UNWRITABLE = "unwritable"
# The store on disk exists and this build cannot read it whole, so nothing is
# written: a save would keep only what this process holds and write every
# other session's words away (owner ruling, 2026-09-24). Its own token, because
# the reader's remedy differs from a failed write's: the file needs looking at.
OUTCOME_UNTRUSTED = "untrusted"
# The store is readable and this session's own entry is not: a later build
# wrote it with more lines or a source this one does not know. Kept raw and
# never written over, renumbered or dropped from this build.
OUTCOME_UNREADABLE = "unreadable"
OUTCOMES = (
    OUTCOME_STORED,
    OUTCOME_UNCHANGED,
    OUTCOME_REFUSED,
    OUTCOME_UNWRITABLE,
    OUTCOME_UNTRUSTED,
    OUTCOME_UNREADABLE,
)

# What one `--forget` sweep of this store did (DRC-4565). A closed vocabulary
# for `OUTCOMES`' reason and not the wire's: these never leave the process, and
# `cli` picks a receipt from them.
FORGET_SWEPT = "swept"
FORGET_NOTHING = "nothing"
FORGET_KEPT_UNBOUND = "kept_unbound"
FORGET_SWEPT_EXCEPT_UNBOUND = "swept_except_unbound"
FORGET_UNWRITABLE = "unwritable"
# The store exists and could not be read, so the sweep wrote nothing.
FORGET_UNTRUSTED = "untrusted"

# Claude Code uses the first eight characters of the transcript stem as its board key.
DISPLAY_ID_FLOOR = 8

BINDING_EXACT = ""
SESSION_ID_UNPROVEN = (
    "Compass cannot match these notes to one session. Keep a copy of your notes outside Compass."
)
CODEX_ID_COLLISION = (
    "Two Codex sessions have IDs that differ only by surrounding spaces. "
    "Open Show all again when only one spelling remains."
)
CODEX_SCAN_INCOMPLETE = (
    "Compass cannot match this goal to one Codex session yet. "
    "The session check was incomplete. Try again."
)
CODEX_UNDECLARED = (
    "Compass couldn't verify this session from the first record of its Codex file. "
    "Restore the original Codex session file and refresh Compass."
)
CODEX_ID_UNPROVEN = (
    "Compass cannot match this goal to one Codex session. Keep a copy of your goal outside Compass."
)
CLAUDE_SHORT_ID = (
    "Use the short ID shown on the board and the original resume ID for this Claude Code session."
)
CLAUDE_ID_UNPROVEN = (
    "Compass cannot match this goal to one Claude Code session. "
    "Keep a copy of your goal outside Compass."
)
CLAUDE_DISCARD_UNPROVEN = (
    "Compass cannot match this discard to one Claude Code session. "
    "Select the session again before retrying."
)
CLAUDE_GROUP_UNPROVEN = (
    "Compass cannot match this group change to one Claude Code session. "
    "Select the session again before retrying."
)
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


def store_path(config: RuntimeConfig) -> str:
    """Where annotations live: beside the state file, but not per port.

    The reader's words are the reader's, not the instance's, so they survive a
    restart and a different --port. Same placement and same reason as
    `dismissals.store_path`.
    """
    return os.path.join(config.state_home, "compass-annotations.json")


# How long a write waits for another dashboard's write before answering
# `unwritable`. A write holds the lock for one read, one fsync and one rename,
# so anything near this is a stuck holder rather than a queue.
_STORE_LOCK_WAIT_SECONDS = 10.0
# How long a collection's `refresh` waits for the same locks before keeping the
# copy it has. Long enough to outlast a write in progress, short because the
# board must not stall behind a stuck holder (`_locked_store`'s measured stall);
# giving up costs one collection a copy that is one save old. A dashboard's
# first collection has no copy to keep, so it waits `_STORE_LOCK_WAIT_SECONDS`.
_REFRESH_LOCK_WAIT_SECONDS = 0.25
# What `_store_locks` yields when this process's own writer lock stayed held
# past the wait: a save here was queued behind one that is still waiting.
_QUEUED = "queued"
# What it yields when asked not to create a lock file that does not exist: this
# process's two locks are held and the OS lock is not taken.
_UNLOCKED = "unlocked"

# Why `fresh` has no store to give, spelled for the reading route's reply.
# Busy: another write held the store past the wait, so the words are there and
# unreadable for now. Unavailable: the lock file refuses this user, or the file
# cannot be read whole.
FRESH_BUSY = "annotation-store-busy"
FRESH_UNAVAILABLE = "annotation-store-unavailable"


def lock_path(config: RuntimeConfig) -> str:
    """The file every write locks, beside the store rather than the store itself.

    Not the store: the store is replaced by a rename on every write, so a lock
    on it would be a lock on a file the next writer no longer opens, and
    Windows refuses to replace a file another handle holds locked.
    """
    return f"{store_path(config)}.lock"


# Store paths this process has already said cannot be locked, so a board on a
# filesystem without locks says it once rather than on every save.
_UNLOCKABLE_NAMED: set[str] = set()
_UNLOCKABLE_NAMED_LOCK = threading.Lock()

# One writer per store per process, before the OS lock. Keyed by store path
# rather than held on a state, so two dashboards in one process share it, and
# never `annotation_lock`, so `active` does not wait behind it. A collection's
# `refresh` takes it too, for its own bounded wait.
_WRITERS: dict[str, threading.Lock] = {}
_WRITERS_LOCK = threading.Lock()
# The stores this thread is writing now. A writer that calls another writer
# would wait out its own lock and then blame another dashboard, so it raises.
_WRITING = threading.local()


def _writer_lock(path: str) -> threading.Lock:
    with _WRITERS_LOCK:
        return _WRITERS.setdefault(path, threading.Lock())


def _writing() -> set[str]:
    paths: set[str] | None = getattr(_WRITING, "paths", None)
    if paths is None:
        paths = set()
        _WRITING.paths = paths
    return paths


@contextlib.contextmanager
def _store_locks(
    config: RuntimeConfig,
    state: RuntimeState | None,
    *,
    wait: float,
    make_home: bool,
    create_lock: bool = True,
) -> Iterator[str]:
    """The three locks `_locked_store` describes, in its order, on one `wait` deadline.

    Yields the OS lock's answer from `held_file_lock`, or `_QUEUED` when this
    process's writer lock stayed held, or `_UNLOCKED` when `create_lock` is
    False and there is no lock file to take. `annotation_lock` is held under
    every answer but `_QUEUED` and `LOCK_BUSY`, which hold nothing the caller
    may read under.
    """
    path = store_path(config)
    writing = _writing()
    if path in writing:
        msg = f"already writing the annotation store {path}; a writer called a writer"
        raise RuntimeError(msg)
    deadline = time.monotonic() + wait
    writer = _writer_lock(path)
    if not writer.acquire(timeout=wait):
        yield _QUEUED
        return
    writing.add(path)
    try:
        if make_home:
            # The lock file sits in the state home, which the first save creates.
            with contextlib.suppress(OSError):
                runtime_io.ensure_owner_dir(str(config.state_home), root=str(config.state_home))
        if not create_lock and not os.path.lexists(lock_path(config)):
            with state.annotation_lock if state is not None else contextlib.nullcontext():
                yield _UNLOCKED
            return
        with runtime_io.held_file_lock(
            lock_path(config), wait=max(0.0, deadline - time.monotonic())
        ) as held:
            if held == runtime_io.LOCK_BUSY or state is None:
                yield held
            else:
                with state.annotation_lock:
                    yield held
    finally:
        writing.discard(path)
        writer.release()


@contextlib.contextmanager
def _locked_store(
    config: RuntimeConfig,
    state: RuntimeState | None,
    diagnostic_sink: Callable[[str], None],
    *,
    why: list[str] | None = None,
    target: tuple[str, str] | None = None,
) -> Iterator[_Store | None]:
    """One write's read, check and rename, exclusive across dashboards (DRC-4661).

    `state.annotation_lock` serialises this process's threads and nothing
    else. Two dashboards on one Compass home are two states, usually two
    processes, and each re-read the file under its own lock, so a writer
    paused after its read let the other commit and then renamed its older copy
    over the newer one. The OS lock is `reading_jobs`' recovery lock, the same
    helper and not a third mechanism. Under it every stale writer is decided
    as it already was in one process: a guarded one (`expected_revision`,
    an empty-goal check) is refused as stale, and an unguarded goal save
    appends after the other dashboard's revision.

    Three locks, in this order, on one ten-second deadline. This process's
    writer lock for the store comes first, so only one thread here ever asks
    the OS: local `flock` and `msvcrt.locking` conflict across handles in one
    process, but Linux NFS emulates `flock` with POSIX locks the process owns,
    where a second thread's open "gets" the lock its sibling holds and either
    close releases it to the other dashboard. Modelled with `lockf` (no NFS
    mount was measured), taking the OS lock per thread lost 6 to 23 of 160
    stored saves. The OS lock gets whatever the writer lock left of the wait.
    `annotation_lock` comes last, because the first version held it through
    the wait and stalled `refresh` and `active` behind every queued save:
    measured, three saves answered at 10, 20 and 30 s while the board stalled
    30 s. Now each waiting save costs at most one wait, and a collection's
    `refresh`, which takes the same three locks, at most its own short one.

    Yields the store as read under the lock, so no writer can check a copy
    read outside it, or None, and the caller then writes nothing, when another
    holder kept the lock past the wait or the lock file refuses this user.
    Only a filesystem that reports it cannot lock yields the store without the
    OS lock, under this process's locks alone, and says once what that costs:
    refusing there would refuse every save on that home. A home that cannot
    take the lock file at all yields the store marked unwritable, so the
    mutator keeps the words for this run and answers `unwritable` without
    writing (DRC-4533): the write's own makedirs could otherwise succeed where
    the lock open failed, and write without the lock.

    `why`, when given, gets `FRESH_BUSY` or `FRESH_UNAVAILABLE` for a None.
    """
    path = store_path(config)
    wait = _STORE_LOCK_WAIT_SECONDS
    with _store_locks(config, state, wait=wait, make_home=True) as held:
        if held == _QUEUED:
            said = (
                f"Compass: an earlier save to the annotation store {runtime_io.value(path)} "
                "was still "
                f"waiting after {wait:g}s; nothing was saved"
            )
        elif held == runtime_io.LOCK_BUSY:
            said = (
                f"Compass: another dashboard held the annotation store {runtime_io.value(path)} "
                f"for {wait:g}s; "
                "nothing was saved"
            )
        elif held == runtime_io.LOCK_DENIED:
            said = (
                f"Compass: could not open or lock {runtime_io.value(lock_path(config))}; "
                "nothing was saved to the annotation store"
            )
        else:
            if held == runtime_io.LOCK_UNSUPPORTED:
                _name_unlockable(config, diagnostic_sink)
            store = _read_store(config)
            # Forget (state=None) has its own exact-source deletion contract.
            if state is not None and held == runtime_io.LOCK_HELD and config.annotations_enabled:
                store = _repair_locked(config, store, diagnostic_sink)
            if state is not None:
                withheld = _check_codex(config, state, store, target)
                if withheld and store.source:
                    store = _parse_entries(
                        config,
                        _envelope(store.source, config.annotation_read_cap_bytes) or [],
                        withheld,
                        raw=store.source,
                    )
            # Kept from every whole read, not only a collection's: a save sees entries another
            # dashboard wrote since, and the next row published must say which of them are held.
            if state is not None:
                _remember_held(state, store)
            yield store._replace(writable=False) if held == runtime_io.LOCK_UNCREATABLE else store
            return
        runtime_io.diag(said, diagnostic_sink)
        if why is not None:
            why.append(FRESH_UNAVAILABLE if held == runtime_io.LOCK_DENIED else FRESH_BUSY)
        yield None


def _hold_completion(entry: Annotation | None) -> codex_holds.Completion:
    if entry is None:
        return "", 0.0
    return entry.get("reading_generation", ""), entry.get("reading_completed_at", 0.0)


@contextlib.contextmanager
def hold_completions(
    config: RuntimeConfig, sids: set[str], *, wait: float, make_home: bool
) -> Iterator[dict[str, codex_holds.Completion] | None]:
    """Share the publication lock with Copy and lazy closure."""
    with _store_locks(config, None, wait=wait, make_home=make_home) as held:
        store = _read_store(config) if held == runtime_io.LOCK_HELD else None
        if store is None or not store.trusted:
            yield None
        else:
            yield {
                entry["sid"]: _hold_completion(entry)
                for entry in store.entries
                if entry["harness"] == "codex" and entry["sid"] in sids
            }


def _name_unlockable(config: RuntimeConfig, diagnostic_sink: Callable[[str], None]) -> None:
    """Say once per process that this store's saves are exclusive only within it."""
    path = store_path(config)
    with _UNLOCKABLE_NAMED_LOCK:
        if path in _UNLOCKABLE_NAMED:
            return
        _UNLOCKABLE_NAMED.add(path)
    # Owner approval needed: the wording of this line.
    runtime_io.diag(
        f"Compass: the annotation store {runtime_io.value(path)} "
        "cannot be locked on this filesystem; "
        "saves from another dashboard sharing this home may overwrite each other",
        diagnostic_sink,
    )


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


def _published_withheld(entry: Annotation | None) -> str:
    if not entry:
        return ""
    sentence = entry.get("withheld", "")
    # Keep the stored sentences stable for the inverse lookup. Recovery can know
    # a call stopped without knowing whether a reservation ever succeeded.
    if _failure_reason(_WITHHELD_REASON.get(sentence)):
        sentence = sentence.replace(", the attempt still counts, and", " and").replace(
            ", the attempt counts, and", " and"
        )
        if entry.get("withheld_spent") is True:
            sentence = (
                sentence.replace(
                    "The check was counted and no new reading was saved.",
                    "No new reading was saved.",
                )
                .replace("The attempt was counted, but the model", "The model")
                .replace("Any recorded calls remain counted, and a", "A")
            )
            sentence += " This check counted against your daily limit."
    if not entry.get("assessment") or "Check progress again" in sentence:
        return sentence
    if "Check progress to try again" in sentence:
        return sentence.replace("Check progress to try again", "Check progress again")
    return sentence.replace("Check progress", "Check progress again")


# The store validates and migrates its sentences on load. Publish the closed token of every
# reason separately so clients can render a long outcome, and choose the one plain next step
# for a withheld check, without interpreting display copy. Every sentence is one token's
# alone (a test holds it), so the inverse is exact.
_WITHHELD_REASON = {sentence: reason for reason, sentence in reading_wording.WITHHELD.items()}
_ENDED_BY_COMPASS = frozenset(
    {
        reading_wording.WITHHELD_CANCELLED,
        reading_wording.WITHHELD_CANCELLED_UNSENT,
        reading_wording.WITHHELD_INTERRUPTED,
        reading_wording.WITHHELD_STOPPING,
        reading_wording.WITHHELD_UNSTOPPED,
        reading_wording.WITHHELD_OVERSIZED,
    }
)


def _last_written(entry: Annotation) -> float:
    """When anything was last written to this entry, as far as the entry can say.

    Not its newest revision alone. A settle, a reading and a withheld reason
    enlarge an entry without minting a revision, and ranking by revision time
    made the entry being written the first one `_kept` dropped at the cap: the
    save answered `stored` over words it had just deleted. `written` is set by
    every mutator; an entry stored before it existed falls back to the newest
    time it carries.
    """
    stamps = [float(entry.get("written") or 0.0), float(entry.get("discarded") or 0.0)]
    if entry["revisions"]:
        stamps.append(entry["revisions"][-1]["at"])
    settled = entry.get("settled")
    if settled:
        stamps.append(settled["at"])
    assessment = entry.get("assessment")
    if assessment:
        stamps.append(assessment.get("read_at") or 0.0)
    return max(stamps)


def _eviction_rank(entry: Annotation) -> tuple[int, float]:
    """Where this entry stands in the queue to be dropped. Lowest goes first.

    Two keys and not one, because age alone gets it backwards (DRC-4565). A
    discard record is stamped at the moment of the act, which is later than
    every entry typed before it, so oldest-first would keep a record of a
    deletion and evict words the reader still has. Intent outranks a display-only
    label, which outranks a record of absence;
    within each group the least recently written goes first.
    """
    return (2 if entry["revisions"] else 1 if entry.get("group") else 0, _last_written(entry))


def _bounded(entries: Iterable[Annotation], limit: int) -> tuple[Annotation, ...]:
    """The `limit` entries worth keeping, by `_eviction_rank`."""
    ordered = sorted(entries, key=_eviction_rank)
    return tuple(ordered[-limit:]) if limit > 0 else ()


def _on_disk(entry: Annotation) -> dict[str, Any]:
    """One entry as the file holds it.

    `refused` is a fact about the build that just read the file rather than
    about the annotation, so it is dropped. The reading it refused is restored
    under its own name, or a save here would destroy a reading this build
    merely could not parse.
    """
    return {
        **{
            name: field
            for name, field in entry.items()
            if name
            not in {
                "refused",
                "refused_raw",
                "check_attempts",
                "withheld_spent",
                "reading_diagnostic",
                "prompt_sizing",
                "long_diagnostic",
                "reading_evidence",
            }
        },
        **(
            {"withheld_spent": True}
            if entry.get("withheld_spent") is True
            and _failure_reason(_WITHHELD_REASON.get(entry.get("withheld", "")))
            else {}
        ),
        **(
            {"check_attempts": attempts}
            if (attempts := _check_attempts(entry.get("check_attempts")))
            else {}
        ),
        **(
            {"prompt_sizing": sizing}
            if (sizing := analyze_diagnostics.prompt_sizing(entry.get("prompt_sizing"))) is not None
            else {}
        ),
        **(
            {"reading_evidence": evidence}
            if (evidence := reading_evidence.validate(entry.get("reading_evidence"))) is not None
            and ("assessment" in entry or "refused_raw" in entry)
            else {}
        ),
        **(
            {"reading_diagnostic": diagnostic}
            if (diagnostic := analyze_diagnostics.validate(entry.get("reading_diagnostic")))
            is not None
            else {}
        ),
        **({"assessment": entry["refused_raw"]} if "refused_raw" in entry else {}),
        **(
            {"long_diagnostic": long_diagnostic}
            if (long_diagnostic := reading_long_diagnostics.validate(entry.get("long_diagnostic")))
            is not None
            else {}
        ),
        "revisions": [
            {**rev, "lines": [dict(line) for line in rev["lines"]]} for rev in entry["revisions"]
        ],
    }


class _RawRecord(dict[str, Any]):
    """Keep the original JSON spelling, including numbers and escapes, across saves."""

    def __init__(self, row: dict[str, Any], source: str) -> None:
        super().__init__(row)
        self.source = source


class _RejectedDiscard(_RawRecord):
    """A held record with its own repair advice."""


def _raw_json(value: Any) -> str:
    return value.source if isinstance(value, _RawRecord) else json.dumps(value)


def _kept(
    config: RuntimeConfig,
    entries: Iterable[Annotation],
    *,
    keep: tuple[str, str] | None = None,
    store: _Store | None = None,
    raw: Sequence[Any] = (),
) -> tuple[Annotation, ...] | None:
    """The entries a write keeps: the count bound, then the read limit.

    Owner ruling, 2026-09-24. `_read` refuses a file over
    `annotation_read_cap_bytes`, and the next save then wrote only what this
    process held, so a store over the limit lost every reader's words at once.
    The count bounds alone allow more than any fixed limit, because
    `ensure_ascii` writes an astral character as twelve bytes. So the write
    drops entries by `_eviction_rank` until the file fits, and the next read
    reads exactly what this write kept.

    `keep` is the entry the caller is writing, and it is never the one
    dropped: None comes back instead when it cannot fit even alone, and the
    caller answers `unwritable` and writes nothing. `raw` is what this build
    could not read (`_Store.kept_raw`), carried verbatim and never dropped.

    Sized from each entry's own serialisation, for `history._store_bytes`'
    reason: `json.dump` uses the default separators and `ensure_ascii`, so the
    file is the empty envelope plus each entry plus two bytes between entries,
    exactly. A rejected discard retains its original UTF-8 bytes.
    """
    ordered = sorted(entries, key=_eviction_rank)
    written = [entry for entry in ordered if (entry["harness"], entry["sid"]) == keep]
    others = [entry for entry in ordered if (entry["harness"], entry["sid"]) != keep]
    # A colliding note counts as a parsed row on the very next refresh.
    limit = config.annotation_max_sessions - (store.collision_count if store else 0) - len(written)
    if limit < 0:
        return None
    omitted = others[:-limit] if limit else others[:]
    others = others[-limit:] if limit else []
    sizes = [len(json.dumps(_on_disk(_with_extensions(entry, store)))) for entry in others]
    fixed = [len(json.dumps(_on_disk(_with_extensions(entry, store)))) for entry in written]
    fixed += [len(_raw_json(value).encode("utf-8")) for value in raw]
    count = len(sizes) + len(fixed)
    total = len(json.dumps({"v": SCHEMA_VERSION, "entries": []})) + sum(sizes) + sum(fixed)
    total += 2 * max(0, count - 1)
    dropped = 0
    while dropped < len(others) and total > config.annotation_read_cap_bytes:
        count -= 1
        total -= sizes[dropped] + (2 if count > 0 else 0)
        dropped += 1
    if keep is not None:
        # A pinned display-only write must not buy space with another session's intent.
        removed = [*omitted, *others[:dropped]]
        if total > config.annotation_read_cap_bytes or any(
            _eviction_rank(entry)[0] > _eviction_rank(target)[0]
            for entry in removed
            for target in written
        ):
            return None
    return tuple(sorted([*others[dropped:], *written], key=_eviction_rank))


class _Store(NamedTuple):
    """The file as this build read it.

    `trusted` is False when a file exists and this build could not read it
    whole: unreadable, over the read limit, not JSON or not a store. That is
    not a missing file, and it must never be written over, because the next
    save would keep only what this process holds (owner ruling, 2026-09-24).
    `kept_raw` holds each entry this build refused, verbatim, so a save puts
    it back as `refused_raw` does for a reading.
    """

    entries: tuple[Annotation, ...]
    kept_raw: tuple[Any, ...]
    trusted: bool
    # False when the lock file could not be made (`_locked_store`): nothing
    # may be written, because the write would go ahead without the lock.
    writable: bool = True
    unproven: frozenset[str] = frozenset()
    source: bytes = b""
    collision_count: int = 0
    originals: dict[tuple[str, str], dict[str, Any]] | None = None


# Descend only into known prose. IDs, source references and extensions may
# look like credentials but changing them could reassign a note or citation.
_PROSE = {
    "root": {"entries": "rows"},
    "rows": {"": "row"},
    "row": {
        "group": "text",
        "revisions": "revisions",
        "assessment": "assessment",
        "prior_departures": "priors",
    },
    "revisions": {"": "revision"},
    "revision": {"goal": "text", "output": "text", "lines": "lines"},
    "lines": {"": "line"},
    "line": {"text": "text"},
    "assessment": {
        "stamp": "text",
        "cutoff": "text",
        "criteria": "criteria",
        "goal_verdict": "verdict",
    },
    "verdict": {"path": "text"},
    "priors": {"": "prior"},
    "prior": {"criterion": "criterion"},
    "criterion": {"clause": "text", "detail": "text"},
}


def _prose_spans(source: str, start: int, kind: str) -> Iterator[tuple[int, int, str]]:
    fields = _PROSE.get(kind, {})
    if source[start] != ("[" if "" in fields else "{"):
        return
    for key, _, pos, end, value in _json_members(source, start):
        child = "criterion" if kind == "criteria" else fields.get(key)
        if child == "text":
            if isinstance(value, str):
                masked = redaction_rows.redact_secrets(value)
                if masked != value:
                    # Escaping ordinary UTF-8 can force eviction on the next
                    # save. Only lone surrogates need JSON escapes here.
                    replacement = json.dumps(masked, ensure_ascii=False)
                    yield pos, end, replacement.encode("utf-8", "backslashreplace").decode()
        elif child is not None:
            yield from _prose_spans(source, pos, child)


def _masked_source(store: _Store) -> str | None:
    if not store.trusted or not store.source:
        return None
    # Preserve spelling, duplicate fields and even records beyond the display cap.
    parts: list[str] = []
    cursor = 0
    try:
        source = store.source.decode("utf-8")
        for start, end, replacement in _prose_spans(source, source.index("{"), "root"):
            parts.extend((source[cursor:start], replacement))
            cursor = end
    except (ValueError, RecursionError):
        return None
    if not parts:
        return None
    parts.append(source[cursor:])
    return "".join(parts)


def _repair_locked(
    config: RuntimeConfig,
    store: _Store,
    sink: Callable[[str], None],
    state: RuntimeState | None = None,
) -> _Store:
    """Only under the OS lock. Never apply an unlocked snapshot or run eviction."""
    source = _masked_source(store)
    if source is None:
        if state is not None:
            state.annotation_repair_warning = None
        return store
    raw = source.encode()
    rows = _envelope(raw, config.annotation_read_cap_bytes)
    if rows is not None:
        repaired = _parse_entries(config, rows, raw=raw)
        # Two conflicting revision numbers could become identical after masking.
        # A repair must never make a refused record readable.
        if (
            len(repaired.kept_raw) == len(store.kept_raw)
            and _repair_shape(store) == _repair_shape(repaired)
            and _write(config, (), swept=source, diagnostic_sink=lambda _: None)
        ):
            if state is not None:
                state.annotation_repair_warning = None
            return repaired
    # Suppress repeated collection notices, never the repair itself. Keep
    # only a digest of the last failure, not another copy of the source.
    if state is not None:
        digest = hashlib.sha256(store.source).digest()
        if state.annotation_repair_warning == digest:
            return store
        state.annotation_repair_warning = digest
    sink("Compass: could not mask stored annotation text. Compass will retry on the next read.")
    return store


def _repair_shape(store: _Store) -> list[tuple[str, str, bool]]:
    return [(row["harness"], row["sid"], bool(row.get("refused"))) for row in store.entries]


def load(config: RuntimeConfig) -> tuple[Annotation, ...]:
    """Only an actual repair warrants making a lock file on this read path."""
    if not config.annotations_enabled:
        return ()
    store = _read_store(config)
    if _masked_source(store) is not None and store_path(config) not in _writing():
        with _store_locks(config, None, wait=_REFRESH_LOCK_WAIT_SECONDS, make_home=False) as held:
            if held == runtime_io.LOCK_HELD:
                store = _repair_locked(config, _read_store(config), print)
    return store.entries


def _read(config: RuntimeConfig) -> tuple[Annotation, ...]:
    """Every annotation on disk, without attempting repair."""
    return _read_store(config).entries


def _refused_entry(value: Any) -> bool:
    """Keep unbound records whole, including groups and discard records.

    Otherwise keep keyed revisions a newer build wrote, such as a seventh
    line or a source this one does not know.
    """
    if not isinstance(value, dict):
        return False
    sid = value.get("sid")
    if type(sid) in (int, float) or (
        isinstance(sid, str) and session_id_refusal(value.get("harness"), sid)
    ):
        return True
    key = _key(value.get("harness"), value.get("sid"))
    raw = value.get("revisions")
    return bool(key[0] and key[1] and isinstance(raw, list) and raw)


def _finite_float(token: str) -> float:
    value = float(token)
    if not math.isfinite(value):
        raise ValueError
    return value


def _envelope(raw: bytes | None, cap: int) -> list[Any] | None:
    """The file's entry list, or None when the file cannot be trusted whole."""
    if raw is None or len(raw) > cap:
        return None
    try:
        data = json.loads(raw, parse_constant=_finite_float, parse_float=_finite_float)
    except (ValueError, RecursionError):
        return None
    entries = data.get("entries") if isinstance(data, dict) else None
    return entries if isinstance(entries, list) else None


def claude_prefix(harness: Any, sid: Any) -> bool:
    return harness == "claude" and isinstance(sid, str) and len(sid) == DISPLAY_ID_FLOOR


def _claude_paths(config: RuntimeConfig) -> dict[str, str | None]:
    """Match the resolver's namespace, including files too old to appear on the board."""
    paths: dict[str, str | None] = {}
    # glob suppresses listing errors. One unseen project can hide a second match.
    try:
        for root in config.store_roots.get("claude.projects", ()):
            try:
                os.lstat(root)
            except FileNotFoundError:
                continue
            if not runtime_io.admit_harness_root(root):
                return {}
            with os.scandir(root) as projects:
                for project in projects:
                    if project.name.startswith(".") or not project.is_dir():
                        continue
                    with os.scandir(project.path) as files:
                        for file in files:
                            if file.name.startswith(".") or not file.name.endswith(".jsonl"):
                                continue
                            prefix = file.name.removesuffix(".jsonl")[:DISPLAY_ID_FLOOR]
                            path = file.path if file.is_file(follow_symlinks=False) else None
                            paths[prefix] = None if prefix in paths else path
    except OSError:
        return {}
    return paths


def _matches_resume(expected: str, native: str) -> bool:
    return expected == native or (
        isinstance(expected, str)
        and re.fullmatch(r"[a-fA-F0-9-]+", native) is not None
        and expected.lower() == native.lower()
    )


def _native_id(path: str | None) -> str | None:
    return sessions.resume_token(os.path.basename(path).removesuffix(".jsonl")) if path else None


def _conflicting_revisions(row: dict[str, Any]) -> bool:
    revisions = row.get("revisions")
    if not isinstance(revisions, list):
        return False
    seen: dict[int, Any] = {}
    for revision in revisions:
        number = _revision_number(revision)
        if number is not None:
            prior = seen.setdefault(number, revision)
            if prior is not revision and json.dumps(prior, sort_keys=True) != json.dumps(
                revision, sort_keys=True
            ):
                return True
    return False


def _held_records(entries: list[Any], raw: bytes) -> dict[int, Any]:
    # Only unique keys and revision numbers can identify the source of a field after an edit.
    keys = {
        i: _key(row.get("harness"), row.get("sid"))
        for i, row in enumerate(entries)
        if isinstance(row, dict)
    }
    counts = Counter(keys.values())
    rejected = {}
    invalid_discards = set()
    for i, key in keys.items():
        row = entries[i]
        if "discarded" in row and _discard_record(row, *key) is None:
            invalid_discards.add(i)
        elif not all(key) or (counts[key] == 1 and not _conflicting_revisions(row)):
            continue
        rejected[i] = row
    if rejected and raw:
        source = raw.decode("utf-8")
        # Match json.loads when the envelope repeats the entries key.
        start = [
            pos
            for key, _, pos, _, _ in _json_members(source, source.index("{"))
            if key == "entries"
        ][-1]
        for i, (_, begin, _, end, row) in enumerate(_json_members(source, start)):
            if i in rejected:
                kind = _RejectedDiscard if i in invalid_discards else _RawRecord
                rejected[i] = kind(row, source[begin:end])
    return rejected


def _original(value: dict[str, Any], cap: int) -> dict[str, Any]:
    """Keep each surviving line's source position when blank lines disappear."""
    revisions = []
    for revision in value["revisions"]:
        if isinstance(revision, dict) and revision.get("lines"):
            sources: list[Any] = []
            _lines(revision, cap, sources=sources)
            revisions.append({**revision, "lines": sources})
        else:
            revisions.append(revision)
    return {**value, "revisions": revisions}


def _parse_entries(
    config: RuntimeConfig,
    entries: list[Any],
    collisions: frozenset[str] = frozenset(),
    *,
    raw: bytes = b"",
) -> _Store:
    rejected = _held_records(entries, raw)
    parsed: list[Annotation] = []
    originals = {}
    refused: list[Any] = []
    collision_count = 0
    paths = None
    unproven: set[str] = set()
    for i, value in enumerate(entries):
        if i in rejected:
            refused.append(rejected[i])
            continue
        entry = _entry(
            value,
            text_cap=config.annotation_line_cap_chars,
            detail_cap=config.annotation_text_cap_chars,
            revision_cap=config.annotation_max_revisions,
            goal_cap=config.annotation_goal_cap_chars,
        )
        if entry is None and not _refused_entry(value):
            continue
        # Recovery advice also claims ownership, even when no words can be parsed.
        harness, sid = _key(value.get("harness"), value.get("sid"))
        # An unrelated save must neither normalize nor evict an older ambiguous note.
        if harness == "codex" and sid in collisions:
            collision_count += 1
            refused.append(value)
            continue
        if claude_prefix(harness, sid):
            if paths is None:
                paths = _claude_paths(config)
            native = _native_id(paths.get(sid))
            if not native or value.get("claude_id") != native:
                refused.append(value)
                unproven.add(sid)
                continue
            if entry is not None:
                entry["claude_id"] = native
        if entry is None:
            refused.append(value)
            continue
        parsed.append(entry)
        originals[harness, sid] = _original(value, config.annotation_line_cap_chars)
    return _Store(
        _bounded(parsed, config.annotation_max_sessions - collision_count),
        tuple(refused),
        trusted=True,
        unproven=frozenset(unproven),
        collision_count=collision_count,
        source=raw,
        originals=originals,
    )


def _read_store(config: RuntimeConfig, collisions: frozenset[str] = frozenset()) -> _Store:
    """The file, told apart from no file and from a file this build cannot trust.

    Read to a cap with RecursionError caught, for `lifecycle.read_state`'s
    reason: deeply nested JSON blows the recursion limit rather than raising
    ValueError, and a corrupt store must degrade to "no annotations" rather than
    take down a collection. A malformed record is dropped on its own, and one
    refused for revisions this build cannot read is kept raw.
    """
    cap = config.annotation_read_cap_bytes
    try:
        with os.fdopen(
            runtime_io.open_regular(store_path(config), root=str(config.state_home)), "rb"
        ) as handle:
            raw = handle.read(cap + 1)
    except (FileNotFoundError, NotADirectoryError):
        # No file, or a state home that cannot hold one: nothing is there to lose.
        raw = b""
    except OSError:
        raw = None
    if raw == b"":
        return _Store((), (), trusted=True)
    entries = _envelope(raw, cap)
    if entries is None or raw is None:
        return _Store((), (), trusted=False)
    try:
        return _parse_entries(config, entries, collisions, raw=raw)
    except UnicodeDecodeError:
        # Re-encoding a foreign store would change the bytes we must preserve.
        return _Store((), (), trusted=False)


def _fsync_directory(path: str) -> None:
    """Flush the directory entry a rename just wrote.

    `os.replace` is atomic against a concurrent reader and says nothing about
    power loss: the new bytes can be durable while the directory still names
    the old file. Opening a directory needs `O_DIRECTORY`, which Windows does
    not have, so there this returns without syncing; anywhere else the caller
    decides what an `OSError` means.
    """
    flag = getattr(os, "O_DIRECTORY", None)
    if flag is None:
        return
    fd = os.open(path, os.O_RDONLY | flag)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save(
    config: RuntimeConfig,
    entries: Iterable[Annotation],
    *,
    diagnostic_sink: Callable[[str], None] = print,
    raw: Sequence[Any] = (),
) -> bool:
    """Write the store, reporting whether it reached disk.

    The flag gate and nothing else. `_write` is the file, for `load`'s reason.
    `raw` is what the read this write follows refused, put back verbatim.
    """
    if not config.annotations_enabled:
        return False
    return _write(config, entries, diagnostic_sink=diagnostic_sink, raw=raw)


def _write(
    config: RuntimeConfig,
    entries: Iterable[Annotation],
    *,
    diagnostic_sink: Callable[[str], None],
    raw: Sequence[Any] = (),
    swept: str | None = None,
) -> bool:
    """Put these entries on disk, reporting whether they reached it.

    Temp file plus `os.replace`, and `0o600` in the `os.open` call rather than a
    chmod afterwards, both copied from `lifecycle.write_state`. The mode matters
    more here than on the state file: this one holds prose the reader composed,
    which `SECURITY.md` treats as the same class as the observer sidecar's goal.
    The mode is advisory and Windows ignores it, which SECURITY.md records.
    """
    target = store_path(config)
    try:
        if swept is None:
            kept = _kept(config, entries, raw=raw) or ()
            rows = [json.dumps(_on_disk(entry)) for entry in kept]
            rows.extend(_raw_json(value) for value in raw)
            swept = f'{{"v": {SCHEMA_VERSION}, "entries": [{", ".join(rows)}]}}'
        runtime_io.atomic_write_owner_only(
            target,
            swept,
            sync=True,
            replace=_replace_over,
            root=str(config.state_home),
        )
        # A failed directory sync cannot undo the already published words.
        with contextlib.suppress(OSError):
            _fsync_directory(config.state_home)
    except (OSError, ValueError, TypeError, RecursionError):
        _say_unwritten(config, diagnostic_sink)
        return False
    return True


# Windows refuses `os.replace` onto a file something else has open, and an indexer or scanner that
# read the previous version holds it for an instant. The hosted Windows runner's thread test lost
# saves to that ("could not write the annotation store" for words one retry from landing), so a
# refusal is tried again a few times over about a third of a second before it is a failed save.
# Only `PermissionError`, which is what Windows raises for it: a full disk or a missing directory
# fails at once.
_REPLACE_ATTEMPTS = 6
_REPLACE_PAUSE_SECONDS = 0.02


def _replace_over(tmp: str, target: str, **options: Any) -> None:
    for attempt in range(1, _REPLACE_ATTEMPTS + 1):
        try:
            os.replace(tmp, target, **options)
        except PermissionError:
            if attempt == _REPLACE_ATTEMPTS:
                raise
            time.sleep(_REPLACE_PAUSE_SECONDS * attempt)
        else:
            return


def _say_unwritten(config: RuntimeConfig, diagnostic_sink: Callable[[str], None]) -> None:
    runtime_io.diag(
        f"Compass: could not write the annotation store {runtime_io.value(store_path(config))}; "
        "what you typed will be gone at the next collection",
        diagnostic_sink,
    )


def _stored(entries: tuple[Annotation, ...]) -> tuple[dict[str, Any], ...]:
    """The same tuple, spelled the way `state` declares it.

    `state` cannot name `Annotation`: this module imports `state` and the arrow
    runs one way only.
    """
    return cast("tuple[dict[str, Any], ...]", entries)


def claude_owner(config: RuntimeConfig, state: RuntimeState, sid: str) -> str | None:
    """Re-resolve even a warm board. A first save has no stored owner to compare."""
    return _board_owner(state, sid, _claude_paths(config).get(sid))


def _board_owner(state: RuntimeState, sid: str, path: str | None) -> str | None:
    owners = state.claude_transcript_owners
    if owners is not None and owners.get(sid) != path:
        return None
    return _native_id(path)


def _unmatched(reason: MutableMapping[str, str | int] | None, message: str) -> str:
    if reason is not None:
        reason.update(code="unmatchable_session", message=message)
    return OUTCOME_REFUSED


def _with_extensions(entry: Annotation, store: _Store | None) -> Annotation:
    """Restore unknown fields only on disk copies, before measuring their size."""
    if not store or not store.originals:
        return entry
    original = store.originals.get((entry["harness"], entry["sid"]))
    if not original or (is_discarded(entry) and "discarded" not in original):
        return entry
    extras = {k: v for k, v in original.items() if k not in Annotation.__annotations__}
    # Revision numbers survive trimming and edits. Never carry old fields to a new revision.
    prior = {n: r for r in original["revisions"] if (n := _revision_number(r)) is not None}
    revisions = []
    for revision in entry["revisions"]:
        old = prior.get(revision["n"], {})
        fields = {
            k: v for k, v in old.items() if k not in Revision.__annotations__ and k != "output"
        }
        lines = revision["lines"]
        old_lines = old.get("lines")
        if isinstance(old_lines, list) and len(old_lines) == len(lines):
            lines = tuple(
                cast(
                    "OutcomeLine",
                    {
                        **{k: v for k, v in raw.items() if k not in OutcomeLine.__annotations__},
                        **line,
                    },
                )
                for raw, line in zip(old_lines, lines, strict=True)
            )
        revisions.append({**fields, **revision, "lines": lines})
    return cast("Annotation", {**extras, **entry, "revisions": tuple(revisions)})


def _commit(  # noqa: PLR0913 - independent write guards and receipts
    config: RuntimeConfig,
    state: RuntimeState,
    store: _Store,
    key: tuple[str, str],
    entries: Iterable[Annotation],
    *,
    expected_resume_id: str | None = None,
    reason: MutableMapping[str, str | int] | None = None,
    diagnostic_sink: Callable[[str], None],
    rollout: tuple[str, CodexOwner] | None = None,
    preserve_intent: bool = False,
    unmatched_message: str = CLAUDE_ID_UNPROVEN,
) -> str:
    """Write one mutator's result: trimmed, the written entry kept, the refused kept raw.

    Inside the caller's `_locked_store`, and the cache set before the write, as
    every mutator did before this was shared. Every raw entry goes back as it was:
    a mutator refuses a session held raw before it reaches here (`_held`).
    """
    if claude_prefix(*key):
        native = claude_owner(config, state, key[1])
        previous = find(store.entries, *key)
        if (
            not native
            or (previous and previous.get("claude_id") != native)
            or (expected_resume_id is not None and not _matches_resume(expected_resume_id, native))
        ):
            return _unmatched(reason, unmatched_message)
        entries = tuple(entries)
        target = find(entries, *key)
        if target is not None:
            target["claude_id"] = native
    if rollout:
        path, owner = rollout
        if state.codex_note_paths.get(key[1]) != path or not codex.same_owner(
            config, state, path, owner
        ):
            return _unmatched(reason, CODEX_SCAN_INCOMPLETE)
    raw = store.kept_raw
    kept = _kept(config, entries, keep=key, raw=raw, store=store)
    if kept is None:
        return OUTCOME_UNWRITABLE
    if preserve_intent:
        kept_keys = {(entry["harness"], entry["sid"]) for entry in kept}
        if any(
            entry["revisions"] and (entry["harness"], entry["sid"]) not in kept_keys
            for entry in store.entries
        ):
            return OUTCOME_UNWRITABLE
    _cache(state, kept)
    if not store.writable:
        _say_unwritten(config, diagnostic_sink)
        return OUTCOME_UNWRITABLE
    return (
        OUTCOME_STORED
        if save(
            config,
            tuple(_with_extensions(entry, store) for entry in kept),
            diagnostic_sink=diagnostic_sink,
            raw=raw,
        )
        else OUTCOME_UNWRITABLE
    )


def _damaged_number(value: dict[str, Any]) -> bool:
    # An unknown revision shape alone does not prove damage.
    revisions = value.get("revisions")
    return isinstance(revisions, list) and any(
        isinstance(r, dict) and "goal" in r and _revision_number(r) is None for r in revisions
    )


def _remember_held(state: RuntimeState, store: _Store) -> None:
    state.annotations_unproven = store.unproven
    state.annotations_held = frozenset(
        _key(value.get("harness"), value.get("sid")) for value in store.kept_raw
    )
    state.annotations_damaged = frozenset(
        _key(value.get("harness"), value.get("sid"))
        for value in store.kept_raw
        if _damaged_number(value)
    )


def _held(store: _Store, key: tuple[str, str]) -> dict[str, Any] | None:
    """The raw entry this build refused on read, if any."""
    return next(
        (value for value in store.kept_raw if _key(value.get("harness"), value.get("sid")) == key),
        None,
    )


def _unwritten(  # noqa: PLR0913 - independent write guards and receipts
    config: RuntimeConfig,
    state: RuntimeState,
    store: _Store | None,
    key: tuple[str, str],
    reason: MutableMapping[str, str | int] | None = None,
    expected_resume_id: str | None = None,
    expected_revision: int | None = None,
    *,
    require_current_revision: bool = False,
    unmatched_message: str = CLAUDE_ID_UNPROVEN,
) -> str:
    """Why a write to this session must not go ahead, or "" when it may.

    Busy (another dashboard held the lock), a file this build cannot trust,
    or this session's own entry held raw, in that order.
    """
    if store is None:
        return OUTCOME_UNWRITABLE
    if not store.trusted:
        return OUTCOME_UNTRUSTED
    if key[0] == "codex" and key[1] in state.codex_collisions | state.codex_unverified:
        return _unmatched(
            reason,
            CODEX_ID_COLLISION
            if key[1] in state.codex_collisions
            else codex_advice(key[1], state.codex_undeclared),
        )
    held = _held(store, key)
    # Even repeats and empty labels acknowledge a save without reaching _commit.
    if claude_prefix(*key):
        native = claude_owner(config, state, key[1])
        previous = find(store.entries, *key)
        # None is a local writer. An empty string is an HTTP draft missing its
        # proof. Group changes and discards require a live matching revision
        # in its place. Plain goal edits keep their existing stale-save rules.
        current = previous["revisions"][-1]["n"] if previous and previous["revisions"] else 0
        if (
            key[1] in store.unproven
            or not native
            or (held and held.get("claude_id") != native)
            or (previous and previous.get("claude_id") != native)
            or (expected_resume_id and not _matches_resume(expected_resume_id, native))
            or (
                not held
                and expected_resume_id == ""
                and (
                    not current
                    or expected_revision == 0
                    or (
                        require_current_revision
                        and (type(expected_revision) is not int or expected_revision != current)
                    )
                )
            )
        ):
            return _unmatched(reason, unmatched_message)
    if held:
        if reason is not None:
            why = DAMAGED_REVISION if _damaged_number(held) else UNREADABLE_REVISION
            if isinstance(held, _RejectedDiscard):
                why = "Back up compass-annotations.json and repair this session's discard time."
            reason.update(
                code="unreadable_revision",
                message=why + " Your changes weren't saved. Keep a copy of what you typed.",
            )
        return OUTCOME_UNREADABLE
    return ""


def _cache(state: RuntimeState, entries: tuple[Annotation, ...]) -> None:
    """Set this process's copy from a read made under the store's lock, the caller holding it.

    Every caller read the file whole, so the board's unreadable-store notice
    comes down with it rather than waiting for the next collection.
    """
    state.annotations = _stored(entries)
    state.annotations_trusted = True


def codex_conflicts(ids: set[str]) -> frozenset[str]:
    spellings = Counter(sid.strip() for sid in ids)
    return frozenset(sid for sid, count in spellings.items() if count > 1)


def remember_codex_paths(
    state: RuntimeState, witnesses: dict[str, str | None], conflicts: frozenset[str]
) -> None:
    # Under annotation_lock. Keep every spelling's paths through unreadable
    # heads and cache eviction until a complete board can retire the conflict.
    for path, raw in witnesses.items():
        if raw is not None and raw.strip() in conflicts:
            state.codex_conflict_paths.setdefault(raw.strip(), {}).setdefault(raw, set()).add(path)


def codex_advice(sid: str, undeclared: frozenset[str]) -> str:
    return CODEX_UNDECLARED if sid in undeclared else CODEX_SCAN_INCOMPLETE


def _remember_note_witnesses(
    state: RuntimeState,
    keys: frozenset[str],
    witnesses: dict[str, str | None],
    occupied: set[str],
    *,
    incomplete: bool,
) -> None:
    # A retired spelling can return without changing either timestamp.
    # Keep its path eligible for rereads, independently of the selected owner.
    state.codex_note_witnesses = frozenset(
        (sid, path)
        for sid, path in state.codex_note_witnesses
        if sid in keys and (incomplete or path in occupied)
    ) | frozenset(
        (raw.strip(), path)
        for path, raw in witnesses.items()
        if raw is not None and raw.strip() in keys
    )


def _pending_codex_paths(state: RuntimeState, sid: str) -> set[str]:
    # A first edit has no stored path. Capture the roots the reader saw
    # before the locked scan replaces the previous inventory.
    with state.cache_lock:
        return {
            path
            for path, (_, meta) in state.codex_heads.items()
            if meta.get("owner") and not meta["subagent"] and meta["session_id"] == sid
        }


def _check_codex(
    config: RuntimeConfig,
    state: RuntimeState,
    store: _Store,
    target: tuple[str, str] | None = None,
    scan: codex.RolloutScan | None = None,
) -> frozenset[str]:
    """Check rollout heads under the note lock. Cached rows cannot authorize a write.

    This also protects a cold reading or unrelated save before the first board
    collection. Only a successful Show all collection can retire known conflicts.
    """
    keys = frozenset(sid for harness, sid in store.originals or {} if harness == "codex")
    pending = ""
    if target and target[0] == "codex" and target[1] not in keys:
        pending = target[1]
        keys |= {pending}
    if not keys:
        state.codex_note_paths.clear()
        state.codex_note_witnesses = frozenset()
        return frozenset()
    previous = state.codex_collisions | state.codex_unverified, state.codex_undeclared
    try:
        scan = scan or codex.RolloutScan()
        # A session request can reuse its scan across two views. Another
        # note check in between takes precedence over that earlier evidence.
        if scan.generation != state.codex_scan_generation:
            scan.result = None
            scan.error = None
        state.codex_scan_generation += 1
        scan.generation = state.codex_scan_generation
        prior = _pending_codex_paths(state, pending) if pending else set()
        found, rollouts, _ = scan.read(config, state, verify=keys)
        ids = {sid for sid in found if isinstance(sid, str)}
        state.codex_collisions |= codex_conflicts(ids)
        witnesses = scan.witnesses()
        remember_codex_paths(state, witnesses, state.codex_collisions)
        # The collector already prefers a declaration to a filename. Only
        # the winning root can say whether the note has an owner.
        undeclared = scan.unverified_roots()
        missing = {sid.strip() for sid in undeclared if isinstance(sid, str)}
        occupied = {path for _, _, path, _ in rollouts}
        _remember_note_witnesses(state, keys, witnesses, occupied, incomplete=scan.incomplete)
        # History includes departed sessions. Only a positive replacement
        # can disprove a first edit based on a previously cached declaration.
        paths = {sid: path for sid, path in state.codex_note_paths.items() if sid in keys}
        paths.update((pending, path) for path in sorted(prior) if witnesses.get(path))
        for sid in keys:
            if sid in found and sid not in missing:
                paths[sid] = found[sid][1]
            elif paths.get(sid) in occupied:
                missing.add(sid)
        undeclared.update(missing - ids)
        state.codex_note_paths = paths
        failed = scan.incomplete
        if scan.verified_sibling:
            missing.update(keys - {scan.verified_sibling})
            failed = False
    except Exception:  # noqa: BLE001 - match the collector's failure boundary
        failed = True
    state.codex_unverified = keys if failed else keys & missing
    state.codex_undeclared = frozenset() if failed else keys & undeclared
    withheld = state.codex_collisions | state.codex_unverified
    if (withheld, state.codex_undeclared) != previous:
        state.snapshot.clear()
    return withheld & keys


def refresh(
    config: RuntimeConfig,
    state: RuntimeState,
    *,
    create_lock: bool = True,
    codex_scan: codex.RolloutScan | None = None,
) -> tuple[Annotation, ...]:
    """Re-read the store into this process's copy, and return it.

    Two dashboards can bind on one machine and the file is the record, so a save
    made in one is picked up by the other on its next collection. Whether the
    file could be read whole is kept beside it, for `store_notice`.

    Read under the writers' locks. Windows refuses a rename onto a file another
    handle has open, so a read made outside them held its handle across the
    other dashboard's write and could fail that save; and a save here could
    commit between the read and the copy, which an older version answered by
    keeping the save's copy and returning early, leaving the store notice one
    collection stale. When the locks stay held past `_REFRESH_LOCK_WAIT_SECONDS`
    a write is in progress or stuck, and the copy this process has is kept
    rather than read under it: the next collection reads again. A first
    collection has no copy, and giving up would show every session as one
    nobody typed against and record the words leaving history and coming back,
    so it waits as long as a save does.

    `create_lock` False never makes a lock file that is not there, and reads
    under this process's locks alone when there is none: `--diagnose` writes
    nothing. A serving collection keeps the default, because only a lock file
    lets it keep out of another dashboard's rename.
    """
    if not config.annotations_enabled:
        with state.annotation_lock:
            state.annotations = ()
            state.annotations_trusted = True
            state.annotations_unproven = frozenset()
            state.annotations_held = frozenset()
            state.annotations_damaged = frozenset()
        return ()
    # No file, so no handle to hold open, and a collection on a home that never
    # saved makes no lock file there (`--diagnose` writes nothing). Checked
    # again under `annotation_lock`, which a save here holds from its read
    # through its rename, so a first save cannot be emptied by this answer.
    with state.annotation_lock:
        if not os.path.lexists(store_path(config)):
            state.annotations = ()
            state.annotations_trusted = True
            state.annotations_unproven = frozenset()
            state.annotations_held = frozenset()
            state.annotations_damaged = frozenset()
            state.codex_note_witnesses = frozenset()
            return ()
        cold = state.annotations is None
    wait = _STORE_LOCK_WAIT_SECONDS if cold else _REFRESH_LOCK_WAIT_SECONDS
    with _store_locks(config, state, wait=wait, make_home=False, create_lock=create_lock) as held:
        if held in (_QUEUED, runtime_io.LOCK_BUSY):
            with state.annotation_lock:
                return cast("tuple[Annotation, ...]", state.annotations or ())
        # Every other answer holds `annotation_lock` and this process's writer
        # lock. Without the OS lock (a filesystem that cannot lock, a lock file
        # that cannot be made or opened, or none made for `--diagnose`) the
        # read is the one it always was: this process's own saves cannot run
        # beside it either.
        store = _read_store(config)
        if create_lock and held == runtime_io.LOCK_HELD:
            store = _repair_locked(config, store, print, state)
        _check_codex(config, state, store, scan=codex_scan)
        state.annotations = _stored(store.entries)
        state.annotations_trusted = store.trusted
        _remember_held(state, store)
        return store.entries


class Fresh(NamedTuple):
    """`fresh`'s answer: the entries, or None and why there are none."""

    entries: tuple[Annotation, ...] | None
    refusal: str = ""


def fresh(
    config: RuntimeConfig,
    state: RuntimeState,
    diagnostic_sink: Callable[[str], None] = print,
) -> Fresh:
    """The store as it is on disk now, read under its lock, or why it cannot be.

    For a press about to hand an entry to the model: this process's copy
    misses a save another dashboard made since the last collection, and the
    file read under the lock cannot be a write half done (wire review F3).
    No entries when the lock stayed busy (`FRESH_BUSY`), or the lock file
    refuses this user or the file cannot be trusted (`FRESH_UNAVAILABLE`), so
    the press can say which rather than that no session has words.
    """
    why: list[str] = []
    with _locked_store(config, state, diagnostic_sink, why=why) as store:
        if store is None:
            return Fresh(None, why[0] if why else FRESH_BUSY)
        if not store.trusted:
            return Fresh(None, FRESH_UNAVAILABLE)
        _cache(state, store.entries)
        return Fresh(_visible(config, state, store.entries))


def store_notice(state: RuntimeState) -> str:
    """The board's sentence while the store cannot be read, or nothing."""
    return "" if state.annotations_trusted else STORE_UNREADABLE


def active(config: RuntimeConfig, state: RuntimeState) -> tuple[Annotation, ...]:
    """This process's copy, loading it once if no collection has run yet."""
    with state.annotation_lock:
        cached = state.annotations
    entries = refresh(config, state) if cached is None else cast("tuple[Annotation, ...]", cached)
    return _visible(config, state, entries)


def without_codex_collisions(
    entries: tuple[Annotation, ...], collisions: frozenset[str]
) -> tuple[Annotation, ...]:
    if not collisions:
        return entries
    return tuple(e for e in entries if e["harness"] != "codex" or e["sid"] not in collisions)


def _visible(
    config: RuntimeConfig, state: RuntimeState, entries: tuple[Annotation, ...]
) -> tuple[Annotation, ...]:
    entries = without_codex_collisions(entries, state.codex_collisions | state.codex_unverified)
    # History and a reading can open before the next collection sees a replacement.
    if not any(claude_prefix(e["harness"], e["sid"]) for e in entries):
        return entries
    paths = _claude_paths(config)
    return tuple(
        entry
        for entry in entries
        if not claude_prefix(entry["harness"], entry["sid"])
        or (
            entry.get("claude_id")
            and entry["claude_id"] == _board_owner(state, entry["sid"], paths.get(entry["sid"]))
        )
    )


def held_key(held: frozenset[tuple[str, str]], harness: Any, sid: Any) -> bool:
    """Whether the last read refused this session's own entry (`RuntimeState.annotations_held`)."""
    return _key(harness, sid) in held


def find(entries: Iterable[Annotation], harness: Any, sid: Any) -> Annotation | None:
    """The annotation bound to this exact session, or nothing.

    Claude prefix entries have already passed the private owner check on load.
    """
    key = _key(harness, sid)
    for entry in entries:
        if (entry["harness"], entry["sid"]) == key:
            return entry
    return None


def has_typed_words(entry: Annotation | None) -> bool:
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
    latest: Revision | None = entry["revisions"][-1] if entry and entry["revisions"] else None
    if latest is None:
        return False
    return bool(str(latest.get("goal") or "").strip() or reading_records.outcome_lines(latest))


def has_typed_goal(entry: Annotation | None) -> bool:
    """Whether the latest revision holds a goal, the only words the unasked lane reads.

    The lane's own candidate test (`unasked.Lane.consider`), for the sentence
    that says what the lane checked: counting outcome lines here claimed a
    check of words it never reads (item 12 of the ruling
    `reading_records.MAX_OUTCOME_LINES` cites).
    """
    latest: Revision | None = entry["revisions"][-1] if entry and entry["revisions"] else None
    return bool(latest and str(latest.get("goal") or "").strip())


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


def published(
    entry: Annotation | None,
    *,
    binding_why: str = BINDING_EXACT,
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
    latest: Revision | None = entry["revisions"][-1] if entry and entry["revisions"] else None
    settled = entry.get("settled") if entry else None
    goal = latest["goal"] if latest else ""
    lines = latest["lines"] if latest else ()
    # The third answer (DRC-4565). Absent, present and discarded render in the
    # same slots, and the sentence that says "nobody typed here" over a
    # session whose words a reader deleted is the false one this replaces.
    discarded = is_discarded(entry)
    goal_why = "" if goal else DISCARDED_GOAL if discarded else NO_GOAL_TYPED
    if held:
        # A withheld identity does not prove this session owns a record.
        goal_why = DAMAGED_REVISION if damaged else UNREADABLE_REVISION
        if binding_why in (
            CLAUDE_ID_UNPROVEN,
            CODEX_ID_UNPROVEN,
            CODEX_ID_COLLISION,
            CODEX_SCAN_INCOMPLETE,
            CODEX_UNDECLARED,
            SESSION_ID_UNPROVEN,
        ):
            goal_why = ""
    return {
        "goal": goal,
        "goal_why": goal_why,
        "goal_unreadable": held,
        "lines_why": (DISCARDED_LINES if discarded else NO_LINES_TYPED)
        if not lines and not held
        else "",
        **_published_lines(lines),
        # When the act happened, and the record's own sentence. Two keys, for
        # the reason `annotation_at` is not folded into the revision line: the
        # moment is a number a surface renders in its own register, and the
        # sentence is the store's and never composed on a page.
        "discarded_at": float(entry["discarded"]) if discarded and entry else None,
        "discarded_why": DISCARD_RECORD if discarded else "",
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
        "reading_withheld": _published_withheld(entry),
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


def _published_lines(lines: tuple[OutcomeLine, ...]) -> dict[str, Any]:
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
        return CODEX_ID_UNPROVEN if _key_part(harness) == "codex" else SESSION_ID_UNPROVEN
    return ""


def _key(harness: Any, sid: Any) -> tuple[str, str]:
    """Every writer rejects an empty key."""
    if session_id_refusal(harness, sid):
        return "", ""
    return _key_part(harness), sid


def _carried(existing: Annotation, updated: Annotation) -> Annotation:
    """Copy every optional field the caller did not set onto the new entry.

    Three mutators rebuild this dict from scratch and each one must carry
    every optional field, so the list lives once. A mutator that forgets one
    silently discards the reader's reading, and nothing about the row would
    look wrong afterwards.
    """
    # The mark was about the reading a new one replaces, so it stays behind. Earlier departures
    # are the new reading's to decide (`_departures_cleared`), so they do too.
    fresh = "assessment" in updated
    for name in (
        "group",
        "long_incarnation",
        "long_receipts",
        "settled",
        "assessment",
        "reading_evidence",
        "reading_completed_at",
        "reading_generation",
        "reading_diagnostic",
        "prompt_sizing",
        "long_diagnostic",
        "readings",
        "check_attempts",
        "withheld",
        "withheld_spent",
        "withheld_at",
        "jobs",
        "not_accurate",
        "prior_departures",
        "claude_id",
    ):
        # The record is the replaced reading's, never the new one's (`_record` sets the new one's).
        if fresh and name in {
            "not_accurate",
            "prior_departures",
            "reading_evidence",
            "reading_completed_at",
            "reading_generation",
        }:
            continue
        if name not in updated and name in existing:
            updated[name] = existing[name]
    updated["long_diagnostic"] = reading_long_diagnostics.validate(updated.get("long_diagnostic"))
    # Validated on every rebuild, and absent rather than None when there is none.
    sizing = analyze_diagnostics.prompt_sizing(updated.pop("prompt_sizing", None))
    if sizing is not None:
        updated["prompt_sizing"] = sizing
    # Words the reader changed are not what an earlier departure was about.
    priors = _prior_departures(
        updated.pop("prior_departures", ()),
        updated["revisions"][-1] if updated["revisions"] else None,
    )
    if priors:
        updated["prior_departures"] = priors
    return updated


class LongTarget(NamedTuple):
    """Private publication identity captured once for a long job, never public payload."""

    incarnation: str
    revision: int


_UNGUARDED_LONG_TARGET = object()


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


def _publication_receipts(
    existing: Annotation, job_id: str, *, long_publication: bool
) -> list[str] | str | None:
    if not long_publication:
        return OUTCOME_UNCHANGED if job_id and job_id in existing.get("jobs", ()) else None
    receipts = existing.get("long_receipts", [])
    if receipts is None:
        return OUTCOME_REFUSED
    if job_id in receipts:
        return OUTCOME_UNCHANGED
    if len(receipts) >= LONG_RECEIPTS_CAP or job_id in existing.get("jobs", ()):
        # A legacy recent-job match is not a durable publication acknowledgment.
        return OUTCOME_REFUSED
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
    key = _key(harness, sid)
    if (
        not config.annotations_enabled
        or not all(key)
        or key != (harness, sid)
        or _long_incarnation(job_id) is None
        or _long_incarnation(incarnation) is None
    ):
        return False
    with _locked_store(config, state, diagnostic_sink) as store:
        if store is None or not store.trusted:
            return False
        entry = find(store.entries, *key)
        return bool(
            entry is not None
            and not is_discarded(entry)
            and not _held(store, key)
            and entry.get("long_incarnation") == incarnation
            and (receipts := _long_receipts(entry.get("long_receipts"))) is not None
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
    key = _key(harness, sid)
    if (
        not config.annotations_enabled
        or not all(key)
        or key != (harness, sid)
        or type(target) is not LongTarget
        or _long_incarnation(target.incarnation) is None
        or type(target.revision) is not int
        or not 0 < target.revision < 2**53
    ):
        yield False
        return
    with _locked_store(config, state, diagnostic_sink) as store:
        if store is None or not store.trusted or _held(store, key):
            yield False
            return
        entry = find(store.entries, *key)
        if entry is None or is_discarded(entry):
            yield False
            return
        incarnation = _long_incarnation(entry.get("long_incarnation"))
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
    key = _key(harness, sid)
    if (
        not config.annotations_enabled
        or not all(key)
        or key != (harness, sid)
        or _long_incarnation(job_id) is None
        or _long_incarnation(incarnation) is None
    ):
        return OUTCOME_REFUSED
    with _locked_store(config, state, diagnostic_sink) as store:
        if store is None or not store.trusted:
            return OUTCOME_UNWRITABLE if store is None else OUTCOME_UNTRUSTED
        existing = find(store.entries, *key)
        if (
            existing is None
            or is_discarded(existing)
            or _held(store, key)
            or existing.get("long_incarnation") != incarnation
            or (receipts := existing.get("long_receipts", [])) is None
        ):
            return OUTCOME_REFUSED
        if job_id not in receipts:
            return OUTCOME_UNCHANGED
        updated: Annotation = {
            **existing,
            "long_receipts": [receipt for receipt in receipts if receipt != job_id],
        }
        return _commit(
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
    key = _key(harness, sid)
    if not config.annotations_enabled or not all(key):
        return None
    with _locked_store(config, state, diagnostic_sink) as store:
        if store is None or not store.trusted or not store.writable or _held(store, key):
            return None
        existing = find(store.entries, *key)
        if existing is None or is_discarded(existing):
            return None
        incarnation = existing.get("long_incarnation")
        if "long_incarnation" not in existing:
            incarnation = uuid.uuid4().hex
            updated: Annotation = {**existing, "long_incarnation": incarnation}
            others = [entry for entry in store.entries if (entry["harness"], entry["sid"]) != key]
            if (
                _commit(
                    config, state, store, key, [*others, updated], diagnostic_sink=diagnostic_sink
                )
                != OUTCOME_STORED
            ):
                return None
        if incarnation is None:
            return None
        return LongTarget(incarnation, existing["revisions"][-1]["n"])


def _long_target_matches(
    value: Any, entry: Annotation, assessment: reading_records.Assessment | None
) -> bool:
    return (
        isinstance(value, LongTarget)
        and _long_incarnation(value.incarnation) is not None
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
    key = _key(harness, sid)
    if not config.annotations_enabled or not all(key) or key != (harness, sid):
        return False
    store = _read_store(config)
    entry = find(store.entries, *key)
    return bool(
        store.trusted
        and entry is not None
        and not is_discarded(entry)
        and not _held(store, key)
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
    long_publish_guard: Callable[[Annotation], bool] | None = None,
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
    long_publish_guard: Callable[[Annotation], bool] | None = None,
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
        return OUTCOME_REFUSED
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
    updated: Annotation, existing: Annotation, job_id: str, receipts: list[str] | None
) -> None:
    """Add this job to the ids the entry remembers, when an outcome names one."""
    if job_id:
        updated["jobs"] = [*existing.get("jobs", ()), job_id][-RECORDED_JOBS_CAP:]
    if receipts is not None:
        updated["long_receipts"] = receipts


def _with_reading(
    updated: Annotation,
    existing: Annotation,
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
    priors = _departures_cleared(existing, assessment, existing["revisions"][-1], on_a_check)
    if priors:
        updated["prior_departures"] = priors
    return True


def _long_publish_allowed(guard: Callable[[Annotation], bool] | None, existing: Annotation) -> bool:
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
    existing: Annotation, entry: Annotation, attempt: CheckAttempt, reason: str | None
) -> None:
    if reason and _failure_reason(reason) and attempt["outcome"] == "failed":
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
    long_publish_guard: Callable[[Annotation], bool] | None = None,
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
            and (_long_incarnation(job_id) is None or long_target is _UNGUARDED_LONG_TARGET)
        )
    ):
        return OUTCOME_REFUSED
    key = _key(harness, sid)
    if not key[0] or not key[1]:
        return OUTCOME_REFUSED
    # From disk under the lock, for `annotate`'s reason: a save made by a
    # second dashboard since this one's last collection is carried forward
    # rather than written away.
    with _locked_store(config, state, diagnostic_sink) as store:
        if store is None or not store.trusted:
            return OUTCOME_UNWRITABLE if store is None else OUTCOME_UNTRUSTED
        current = store.entries
        existing = find(current, *key)
        if (
            existing is None
            or is_discarded(existing)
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
            return OUTCOME_REFUSED
        receipts = _publication_receipts(existing, job_id, long_publication=long_publication)
        if isinstance(receipts, str):
            return receipts
        updated: Annotation = {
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
                spent and not charge_unknown and outcome == "failed" and _failure_reason(reason)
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
            attempt: CheckAttempt = {
                "at": reading_records.valid_prompt_time(completed_at) or written,
                "outcome": outcome,
            }
            _append_check(existing, updated, attempt, reason)
        updated["written"] = written
        others = [e for e in current if (e["harness"], e["sid"]) != key]
        completion = updated.get("reading_completed_at")
        outcome = _commit(
            config,
            state,
            store,
            key,
            [*others, _carried(existing, updated)],
            diagnostic_sink=diagnostic_sink,
        )
        # Close while this is still the latest assessment. If the hold write
        # fails, the separately persisted completion supports lazy closure.
        if outcome == OUTCOME_STORED and completion is not None:
            codex_holds.close_locked(config, {key[1]: _hold_completion(updated)})
        return outcome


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


def _carry_group(existing: Annotation | None, updated: Annotation, group: Any) -> None:
    _group_on(
        updated,
        group_text(group) if group is not None else existing.get("group") if existing else None,
    )


def published_group(entry: Annotation | None) -> dict[str, Any]:
    label = entry.get("group") if entry else None
    return {"group": label or None, "group_source": "set" if label else None}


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
    key = _key(harness, sid)
    label = group_text(group)
    if not config.annotations_enabled or not all(key) or label is None:
        return OUTCOME_REFUSED
    with _locked_store(config, state, diagnostic_sink, target=key) as store:
        refused = _unwritten(
            config,
            state,
            store,
            key,
            reason,
            expected_resume_id,
            expected_revision,
            require_current_revision=True,
            unmatched_message=CLAUDE_GROUP_UNPROVEN,
        )
        if store is None or refused:
            return refused
        existing = find(store.entries, *key)
        if (existing.get("group", "") if existing else "") == label:
            _cache(state, _bounded(store.entries, config.annotation_max_sessions))
            return OUTCOME_UNCHANGED
        updated: Annotation = (
            deepcopy(existing) if existing else {"harness": key[0], "sid": key[1], "revisions": ()}
        )
        updated.pop("group", None)
        if label:
            updated["group"] = label
        updated["written"] = time.time() if now is None else now
        others = [entry for entry in store.entries if (entry["harness"], entry["sid"]) != key]
        if label or updated["revisions"] or is_discarded(updated):
            others.append(updated)
        return _commit(
            config,
            state,
            store,
            key,
            others,
            reason=reason,
            diagnostic_sink=diagnostic_sink,
            expected_resume_id=expected_resume_id or None,
            preserve_intent=True,
            unmatched_message=CLAUDE_GROUP_UNPROVEN,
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
    if group is not None and group_text(group) is None:
        return OUTCOME_REFUSED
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
        return OUTCOME_REFUSED
    aligned = _aligned_origins(origins, lines, config.annotation_line_cap_chars)
    if aligned is False or (
        guarded_sources is not None
        and (harness != "codex" or not guarded_sources or native_source_lookup is None)
    ):
        return OUTCOME_REFUSED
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


def _sourced(
    texts: list[str],
    previous: tuple[OutcomeLine, ...],
    origins: Sequence[int | None] | None = None,
) -> tuple[OutcomeLine, ...]:
    """The lines to store, each with the source the server gives it.

    The client never names a source. Each `entry` line of the revision before
    lends its source to one new line with the same text, and only one, so a
    newly typed duplicate of it is typed; any other line, an edited one
    included, is typed, as an edited adopted goal is. Which line it lends to
    is decided by the page's `origins` first, then by position, then by the
    first line with that text: two lines sharing text each keep their own.
    """
    unused = [i for i, line in enumerate(previous) if line["source"] == LINE_ENTRY]
    out: list[OutcomeLine | None] = [None] * len(texts)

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
    existing: Annotation | None, new_texts: list[str] | None, options: Mapping[str, Any]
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
    existing: Annotation | None, new_texts: list[str] | None, options: Mapping[str, Any]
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
            and (has_typed_words(existing) or is_discarded(existing))
        )
        or (options.get("reject_discarded") and is_discarded(existing))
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
        or (options.get("entry_line") is not None and not _direction_later(existing, options))
    )


def _repeats_latest(
    existing: Annotation | None,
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
        or is_discarded(existing)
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
    fields = (_revision_provenance(last) or {}) if new_goal is None else source_fields
    return (last["goal"], last["lines"]) == (text_goal, text_lines) and (
        _revision_provenance(last) or {}
    ) == fields


def _typed(text: str) -> OutcomeLine:
    return {"text": text, "source": LINE_TYPED}


def _with_entry(
    lines: tuple[OutcomeLine, ...], line: OutcomeLine | None, replace: Any
) -> tuple[OutcomeLine, ...] | None:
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


def with_settlement(row: Mapping[str, Any], entry: Annotation) -> dict[str, Any]:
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
    existing: Annotation | None, through: float, stamp: float, revision: int, reviewed: Any
) -> Settlement:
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
    result: Settlement = {
        "at": stamp,
        "through": moment,
        "revision": revision,
        "facts": [[key, facts[key]] for key in list(facts)[-1024:]],
    }
    if before:
        result["before"] = before
    return result


def direction_floor(
    entry: Annotation | None, row: Mapping[str, Any], adopt_source: str | None = None
) -> float | None:
    """The moment a direction must be after to be a later direction of these words.

    The previous page's rule (`nextCockpitLaterDirections`), made draft-aware as
    item 4 of
    [DEC-24](docs/design-reading-a-session.md#dec-24-your-intent-is-a-drafted-goal-and-a-checklist-and-a-correction-is-yours-to-copy)
    needs: adopted words by their source time, typed words by
    when those words were saved (`goal_saved_at`, which a lines-only save and
    an added direction leave alone), and with no saved goal the draft's time -- the first prompt,
    else the latest, the order the draft itself is chosen in. A lines-only
    revision still counts as no goal, as it does for the draft. `adopt_source`
    is the prompt a write is about to adopt, whose time is then the floor.
    """
    if adopt_source is not None:
        return prompt_candidate(dict(row), adopt_source)[1]
    latest = entry["revisions"][-1] if entry and entry["revisions"] else None
    if latest and str(latest.get("goal") or "").strip():
        return float(latest.get("goal_source_at") or latest.get("goal_saved_at") or latest["at"])
    # The session's own /goal is the draft ahead of the prompts, and ahead of the control check:
    # a session that opened with `/goal` has no first prompt, and still has this goal.
    text, at = prompt_candidate(dict(row), reading_records.SESSION_GOAL)
    if text and at is not None:
        return at
    # A control-first session drafts nothing, so it has no draft time either (DRC-4766).
    if row.get("first_prompt_control") is True:
        return None
    for source in (records.first_prompt_source(row), "latest-prompt"):
        text, at = prompt_candidate(dict(row), source)
        if text and at is not None:
            return at
    return None


def _direction_later(existing: Annotation | None, options: Mapping[str, Any]) -> bool:
    """Whether the entry being added is later than the words it joins, read under the lock."""
    floor = direction_floor(existing, options.get("row") or {}, options.get("goal_source"))
    at = reading_records.valid_prompt_time(options.get("direction_at"))
    return floor is not None and at is not None and at > floor


def direction_review(
    raw: str, cap: int, *, cut: bool = False, results: recognition.Redactions | None = None
) -> tuple[str, bool, bool]:
    """A later direction's text for the reader to review: `(text, clipped, fits)`.

    Masked by named form first, as a check line is (`prose.mask_prose`),
    because the whole message reaches further than any published summary.
    Then the annotation scrub, so what the page shows is what a save would
    store: redacted before it is bounded, control characters and line breaks as
    spaces, and whitespace runs collapsed so a multi-line direction reads as
    the one line it would become. Nothing is summarised. `fits` is the store's
    own test (`_typed_lines`), so the page cannot promise a save it refuses.
    """
    results = results or recognition.Redactions()
    masked = prose.mask_prose(headers.protect_header_sentence(raw), direction=True, results=results)
    whole = " ".join(
        redaction_rows.safe_text(
            masked, 2 * len(masked) + 64, expanded=False, results=results
        ).split()
    )
    text = redaction_rows.safe_text(
        whole, DIRECTION_TEXT_CAP_CHARS, expanded=False, results=results
    )
    # A shorter mask can bring an unseen suffix inside the review limit.
    # Keep the earlier cut when its source positions no longer line up.
    if len(raw) > DIRECTION_TEXT_CAP_CHARS and len(masked) < len(raw):
        old = prose.mask_prose(
            headers.protect_header_sentence(raw), direction=True, results=results.earlier
        )
        if old != masked:
            prior = " ".join(
                redaction_rows.safe_text(
                    old, 2 * len(old) + 64, expanded=False, results=results.earlier
                ).split()
            )
            if len(prior) > DIRECTION_TEXT_CAP_CHARS:
                return patterns.SECRET_MARKER, True, False
    # Raw text at the cap counts as clipped: the record reader already cut the
    # message there (`records.EXTRACT_TEXT_CAP_CHARS`), so `whole` never shows
    # the overflow (wire review F2). A direction of exactly the cap is flagged
    # too, cautiously: saying less was shown than was is the safe error.
    # `cut` is the record reader's own word that less arrived than was typed,
    # for a command that renders shorter than the cap it was cut at.
    clipped = cut or text != whole or len(raw) >= DIRECTION_TEXT_CAP_CHARS
    return text, clipped, not clipped and _typed_lines([text], cap, results=results) == [text]


def _set_adoption_receipt(receipt: MutableMapping[str, int] | None, revision: int | None) -> None:
    """Replace an optional server-owned receipt; no failed attempt retains one."""
    if receipt is not None:
        receipt.clear()
        if revision is not None:
            receipt["saved_revision"] = revision


def _checked_adoption(
    options: dict[str, Any], provenance: RevisionProvenance, sid: str, stamp: float
) -> RevisionProvenance | None:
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
    return _revision_provenance(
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
    key = _key(*identity)
    if not config.annotations_enabled or not key[0] or not key[1]:
        return OUTCOME_REFUSED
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
    new_texts = None if lines is None else _typed_lines(lines, cap, reason=reason)
    stamp = time.time() if now is None else now
    options = dict(adoption or {})
    source_fields = _revision_provenance({**options, "at": stamp})
    entry_line: OutcomeLine | None = options.get("entry_line")
    # A list the store will not take refuses the whole save, goal included:
    # saving half of what the reader pressed save on is not what they asked.
    if source_fields is None or (
        new_texts is None and (lines is not None or (new_goal is None and entry_line is None))
    ):
        return OUTCOME_REFUSED

    # From disk under the lock rather than from the cached copy, so a save
    # made by a second dashboard since this one's last collection is carried
    # forward instead of being written away.
    with _locked_store(config, state, diagnostic_sink, target=key) as store:
        # A session held raw is refused like an unreadable store: its words
        # are on disk, this build cannot read them, and a save here would
        # renumber from 1 over them.
        refused = _unwritten(
            config,
            state,
            store,
            key,
            reason,
            expected_resume_id,
            options.get("expected_revision"),
            require_current_revision=group is not None,
            unmatched_message=CLAUDE_GROUP_UNPROVEN if group is not None else CLAUDE_ID_UNPROVEN,
        )
        if store is None or refused:
            return refused
        current = store.entries
        existing = find(current, *key)
        source_fields = _checked_adoption(options, source_fields, key[1], stamp)
        base_lines = (
            existing["revisions"][-1]["lines"]
            if existing is not None and existing["revisions"] and not is_discarded(existing)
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
            or (key[0] == "codex" and _held_save_source(config, key[1], existing, options))
            or (
                not _repeats_latest(existing, new_goal, new_texts, source_fields, options)
                and _save_refused(existing, new_texts, options)
            )
        ):
            return OUTCOME_REFUSED
        through = options.get("settle_through")
        if existing is not None and existing["revisions"] and not is_discarded(existing):
            last = existing["revisions"][-1]
            if new_goal is None:
                source_fields = _revision_provenance(last) or {}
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
                and (_revision_provenance(last) or {}) == source_fields
                and not restart
            )
            if (
                unchanged
                and through is None
                and (group is None or group_text(group) == existing.get("group", ""))
            ):
                # Unchanged text is not a new request, so it mints no revision.
                # The cache is still refreshed from the load above: two
                # dashboards share this file, and returning early with a stale
                # cache is how this process went on reporting "no goal typed"
                # for words the other one had already saved.
                _cache(state, _bounded(current, config.annotation_max_sessions))
                _set_adoption_receipt(receipt, last["n"])
                return OUTCOME_UNCHANGED
            revision: Revision = {
                **source_fields,
                **_window_after(
                    last,
                    source_fields if new_goal is not None else {},
                    window_start,
                    stamp,
                    restart=restart or (not last["goal"].strip() and bool(text_goal.strip())),
                ),
                **_goal_saved_at(last, source_fields, text_goal, stamp),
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
            updated: Annotation = {
                "harness": key[0],
                "sid": key[1],
                "revisions": tuple(kept_revisions),
            }
            # Carried, not cleared. A settlement records what the reader had
            # already answered, and retyping the baseline clears the block by
            # its own stamp rather than by discarding that history: the new
            # revision's `at` is later than the directions that raised it.
            updated = _carried(existing, updated)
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
                        **_opened(source_fields, window_start, stamp),
                        **_goal_saved_at(None, source_fields, new_goal or "", stamp),
                        "n": discarded_revision(existing) + 1,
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
        outcome = _commit(
            config,
            state,
            store,
            key,
            [*others, updated],
            rollout=options.get("rollout"),
            expected_resume_id=expected_resume_id or None,
            unmatched_message=CLAUDE_GROUP_UNPROVEN if group is not None else CLAUDE_ID_UNPROVEN,
            reason=reason,
            diagnostic_sink=diagnostic_sink,
        )
        # The receipt belongs to this write under the lock. A route's later
        # reread may already show another tab's revision, and a discarded
        # entry can resume above 1 despite having no published baseline.
        _set_adoption_receipt(
            receipt, updated["revisions"][-1]["n"] if outcome == OUTCOME_STORED else None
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
    still_current: Callable[[Annotation], bool] | None = None,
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
    key = _key(harness, sid)
    if (
        not config.annotations_enabled
        or not key[0]
        or not key[1]
        or through is None
        # Finite, or one stored NaN makes every later payload invalid JSON.
        or not _settle_moment_ok(through)
        or (
            expected_revision is not None
            and (isinstance(expected_revision, bool) or not isinstance(expected_revision, int))
        )
    ):
        return OUTCOME_REFUSED
    stamp = time.time() if now is None else now

    # From disk under the lock, for `annotate`'s reason: a save made by a
    # second dashboard since this one's last collection is carried forward
    # rather than written away.
    with _locked_store(config, state, diagnostic_sink) as store:
        refused = _unwritten(config, state, store, key, reason)
        if store is None or refused:
            # Settlement has always refused a baseline this build cannot read.
            return OUTCOME_REFUSED if refused == OUTCOME_UNREADABLE else refused
        # Report an unreadable revision even to an older page that sent only a time.
        invalid = reviewed is not None and (
            expected_revision is None or not reviewed or not _reviewed(reviewed, through)
        )
        current = store.entries
        existing = find(current, *key)
        # A discard record has no baseline to answer about, which is the rule
        # the docstring already states; reading its latest revision would also
        # raise, since it has none.
        if invalid or existing is None or is_discarded(existing):
            return OUTCOME_REFUSED
        revision = existing["revisions"][-1]["n"]
        if expected_revision is not None and expected_revision != revision:
            return OUTCOME_REFUSED
        if still_current is not None and not still_current(existing):
            return OUTCOME_REFUSED
        updated: Annotation = {
            "harness": existing["harness"],
            "sid": existing["sid"],
            "revisions": existing["revisions"],
            "settled": _settlement_at(existing, through, stamp, revision, reviewed),
        }
        updated = _carried(existing, updated)
        updated["written"] = stamp
        others = [e for e in current if (e["harness"], e["sid"]) != key]
        # `_commit` sets the cache before the write and inside the lock, as
        # `annotate` and `clear` do. `active()` serves the cached copy when it
        # is not None, and the endpoint reads back through it on the same
        # request, so a settle that skipped this would answer with the mark it
        # had just written missing.
        return _commit(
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
    key = _key(harness, sid)
    if (
        not config.annotations_enabled
        or not key[0]
        or not key[1]
        or not isinstance(on, bool)
        or isinstance(read_at, bool)
        or not isinstance(read_at, (int, float))
        or not math.isfinite(read_at)
    ):
        return OUTCOME_REFUSED
    with _locked_store(config, state, diagnostic_sink) as store:
        refused = _unwritten(config, state, store, key, reason)
        if store is None or refused:
            return refused
        current = store.entries
        existing = find(current, *key)
        assessment = existing.get("assessment") if existing else None
        if existing is None or not assessment or assessment.get("read_at") != float(read_at):
            return OUTCOME_REFUSED
        if bool(existing.get("not_accurate")) == on:
            return OUTCOME_UNCHANGED
        updated: Annotation = {
            "harness": existing["harness"],
            "sid": existing["sid"],
            "revisions": existing["revisions"],
        }
        updated = _carried(existing, updated)
        if on:
            updated["not_accurate"] = True
        else:
            updated.pop("not_accurate", None)
        updated["written"] = time.time()
        others = [e for e in current if (e["harness"], e["sid"]) != key]
        return _commit(
            config,
            state,
            store,
            key,
            [*others, updated],
            reason=reason,
            diagnostic_sink=diagnostic_sink,
        )


def unmatchable_key(key: tuple[str, str], reason: MutableMapping[str, str | int] | None) -> str:
    if key[0] and key[1]:
        return _unmatched(reason, CLAUDE_SHORT_ID)
    if reason is not None:
        reason["code"] = "unmatchable_session"
    return OUTCOME_REFUSED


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
    return OUTCOME_STORED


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
        return OUTCOME_REFUSED
    key = _key(harness, sid)
    if (
        not key[0]
        or not key[1]
        or (
            expected_revision is not None
            and (isinstance(expected_revision, bool) or not isinstance(expected_revision, int))
        )
    ):
        return OUTCOME_REFUSED
    stamp = time.time() if now is None else now
    with _locked_store(config, state, diagnostic_sink, target=key) as store:
        refused = _unwritten(
            config,
            state,
            store,
            key,
            reason,
            expected_resume_id,
            expected_revision,
            require_current_revision=True,
            unmatched_message=CLAUDE_DISCARD_UNPROVEN,
        )
        if store is None or refused:
            return refused
        current = store.entries
        existing = find(current, *key)
        if existing is None:
            _cache(state, current)
            return _discard_absent(key, reason, receipt)
        others = tuple(e for e in current if (e["harness"], e["sid"]) != key)
        removed = 0
        if not existing["revisions"] and not is_discarded(existing):
            kept: list[Annotation] = list(others)
        elif is_discarded(existing):
            # Already recorded, and the stamp does not move: the record says
            # when the words went, and a second press deleted nothing.
            _group_on(existing, None)
            kept = [*others, existing]
        elif expected_revision is not None and expected_revision != existing["revisions"][-1]["n"]:
            # The newer words go into this process's copy, so the reply's
            # revision is the one that refused this press and not the one it drew.
            _cache(state, current)
            return OUTCOME_REFUSED
        else:
            removed = len(existing["revisions"])
            record: Annotation = {
                "harness": existing["harness"],
                "sid": existing["sid"],
                "revisions": (),
                "discarded": stamp,
                "discarded_revision": existing["revisions"][-1]["n"],
            }
            kept = [*others, record]
        # Inside the lock, for `annotate`'s reason.
        outcome = _commit(
            config,
            state,
            store,
            key,
            kept,
            reason=reason,
            diagnostic_sink=diagnostic_sink,
            expected_resume_id=expected_resume_id or None,
            unmatched_message=CLAUDE_DISCARD_UNPROVEN,
        )
        if receipt is not None and outcome == OUTCOME_STORED:
            receipt["removed_revisions"] = removed
        return outcome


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
    if isinstance(revisions, list) and any(_revision_number(r) is None for r in revisions):
        receipt.damaged_numbers = True
    if "discarded" not in row and "check_attempts" not in row:
        return set()
    # The decoder keeps the last value for a repeated key. An empty second
    # revisions list can hide the reader's words in the first.
    count = 0
    has_history = False
    for key, _, _, _, value in _json_members(source, begin):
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
        for key, _, pos, end, _ in _json_members(source, source.index("{"))
        if key == "entries"
    ]
    start, stop = bounds
    paths = None
    kept: list[str] = []
    changed = False
    for _, begin, _, end, row in _json_members(source, start):
        kept.append(source[begin:end])
        if not isinstance(row, dict):
            continue
        remove = _sweep_fields(source, begin, row, receipt)
        if not remove:
            continue
        owner = row.get("harness"), row.get("sid")
        harness, sid = _key(*owner)
        if not harness or not sid or (harness, sid) != owner:
            receipt.unmatched = True
            continue
        marker_fields = {"harness", "sid", "revisions"}
        if claude_prefix(harness, sid):
            if paths is None:
                paths = _claude_paths(config)
            native = _native_id(paths.get(sid))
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
                for key, first, _, last, _ in _json_members(source, begin)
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
    if not os.path.lexists(store_path(config)):
        # Nothing to sweep, and no reason to make a state home and a lock file
        # on a machine that never saved anything. A save racing this adds
        # words, and this writes nothing, so nothing is lost.
        return FORGET_NOTHING
    silent: Callable[[str], None] = lambda _line: None  # noqa: E731
    # Under the dashboards' lock with no state of its own: `--forget` refuses a
    # running dashboard on its port, and a second dashboard on another port
    # shares this file (DRC-4661).
    with _locked_store(config, None, silent) as store:
        if store is None or not store.trusted:
            # A store this build cannot read is never written over: the sweep
            # would keep only what it could parse, which is nothing.
            return FORGET_UNWRITABLE if store is None else FORGET_UNTRUSTED
        receipt = receipt or ForgetReceipt()
        try:
            swept = _sweep(config, store.source.decode("utf-8"), receipt) if store.source else None
        except (ValueError, RecursionError):
            return FORGET_UNTRUSTED
        kept_unbound = receipt.unmatched or receipt.repeated_fields or receipt.retained_markers
        if swept is None:
            return FORGET_KEPT_UNBOUND if kept_unbound else FORGET_NOTHING
        if store.writable and _write(config, (), diagnostic_sink=silent, swept=swept):
            return FORGET_SWEPT_EXCEPT_UNBOUND if kept_unbound else FORGET_SWEPT
        return FORGET_UNWRITABLE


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


def _goal_saved_at(
    last: Revision | None, provenance: Mapping[str, Any], goal: str, stamp: float
) -> GoalSaved:
    """The typed-goal save time a new revision stores: carried while the words stand."""
    if provenance or not goal.strip():
        return {}
    if last is not None and not _provenance(last) and last["goal"] == goal:
        # Clamped: `time.time()` can step back between two saves, and a save
        # time after its own revision is refused on read (`_goal_saved`),
        # which would make the whole entry unreadable.
        return {"goal_saved_at": min(float(last.get("goal_saved_at") or last["at"]), stamp)}
    return {"goal_saved_at": stamp}


def _window_after(
    last: Revision,
    provenance: Mapping[str, Any],
    typed: Any,
    stamp: float,
    *,
    restart: bool,
) -> Window:
    """The window start a later revision stores: the one before it, unless the reader restarts.

    Editing the goal, adopting a prompt or a direction, and saving a line all
    keep the start the reading already had, so work done toward the earlier
    words stays read. `restart` is the reader's explicit Read from now, and
    opens a window as a first save does, and so does the first save that
    carries a goal over a revision holding lines alone: a line saved before any
    goal is not the start of the work. The carried start is clamped to the
    save, because a clock that stepped back would otherwise store a start
    after its own revision, which is refused on read.
    """
    if restart:
        return _opened(provenance, typed, stamp)
    saved = reading_records.valid_prompt_time(stamp)
    carried = reading_records.valid_prompt_time(last.get("window_start") or last["at"])
    if saved is None or carried is None:
        return {}
    return {"window_start": min(carried, saved)}


def _opened(provenance: Mapping[str, Any], typed: Any, stamp: float) -> Window:
    """The window start a window-opening save stores: the words' own time.

    Adopted words open at their source time, and new typed words at `typed`,
    else at the save. A stamp that is not itself a moment stores nothing, so the
    revision still reads back. Only a first save and Read from now reach this; a
    later save carries the start before it (`_window_after`).
    """
    saved = reading_records.valid_prompt_time(stamp)
    if saved is None:
        return {}
    source_at = provenance.get("goal_source_at")
    at = reading_records.valid_prompt_time(typed if source_at is None else source_at)
    return {"window_start": at if at is not None and at <= saved else saved}


def _first_prompt_words(row: dict[str, Any], source: str) -> tuple[Any, Any]:
    """The first prompt's words and time for `prompt_candidate`, or `("", None)`."""
    # The first prompt resolves under one source only: a message another session sent is never
    # adopted as the reader's own first prompt, nor a typed one as sent (#1354).
    if source != records.first_prompt_source(row):
        return "", None
    # A correction the reader copied from Compass is not their goal (DRC-4678), nor is a
    # harness control the session opened with (DRC-4766).
    if reading.prompt_copied(row, "first_prompt") or row.get("first_prompt_control") is True:
        return "", None
    return row.get("first_prompt"), row.get("first_prompt_at")


def prompt_candidate(row: dict[str, Any], source: str) -> tuple[str, float | None]:
    """Resolve the producer's source, never a client-authored goal or observer text."""
    harness = row.get("harness")
    # Antigravity offers its `/goal` and nothing else: its prompts are not adopted.
    if (
        harness not in {"claude", "codex"}
        and not (
            source == reading_records.SESSION_GOAL and harness in records.SESSION_GOAL_HARNESSES
        )
    ) or codex_holds.prompt_held(row, source):
        return "", None
    if source in {"first-prompt", records.PROMPT_SENT}:
        text, at = _first_prompt_words(row, source)
    elif source == "latest-prompt" and harness == "claude":
        instruction = records.as_dict(row.get("instruction"))
        if instruction.get("label") != "asked" or reading.prompt_copied(row, "instruction"):
            return "", None
        text, at = instruction.get("text"), instruction.get("at")
    elif source == "latest-prompt" and row.get("prompt_states_work") is True:
        text, at = row.get("title"), row.get("prompt_at")
    elif source == reading_records.SESSION_GOAL and harness in records.SESSION_GOAL_HARNESSES:
        goal = records.as_dict(row.get("session_goal"))
        # The excerpt where the goal is longer than the Goal field holds, so the words the page
        # offers, the words an adoption names and the words the store keeps are one string.
        text, at = goal.get("offered") or goal.get("text"), goal.get("at")
    else:
        return "", None
    if (
        harness == "codex"
        and source in codex_holds.SOURCE_FIELDS
        and codex_holds.NATIVE_FIELDS in row
    ):
        reference = codex_holds.prompt_reference(row, source)
        at = reference["at"] if reference is not None else None
    return (text if isinstance(text, str) else "", reading_records.valid_prompt_time(at))


# How many of the reader's own prompts "Use your prompt" may offer (owner, Q7,
# 2026-10-01): the first, then the most recent, deduplicated, up to five.
PROMPT_CHOICES_CAP = 5
# The harnesses whose prompts may be adopted at all, as `prompt_candidate` reads.
ADOPTION_HARNESSES = ("claude", "codex")


class PromptChoice(TypedDict):
    """One prompt the reader may adopt as the goal: its fact, its own time, its words.

    `cut` says the words are longer than the goal may hold, so `text` is an
    excerpt and the page must say so, item 2 of
    [DEC-24](docs/design-reading-a-session.md#dec-24-your-intent-is-a-drafted-goal-and-a-checklist-and-a-correction-is-yours-to-copy).
    """

    fact_id: str
    at: float
    text: str
    cut: bool


def prompt_choice(
    fact_id: str, at: float, words: str, cap: int, *, cut: bool = False
) -> PromptChoice | None:
    """Mask source words before folding and bounding every offered goal choice."""
    reviewed, clipped, _ = direction_review(words, cap, cut=cut)
    text = redaction_rows.safe_text(reviewed, cap).strip()
    if not text or harness_prompts.harness_control(text):
        return None
    return {"fact_id": fact_id, "at": at, "text": text, "cut": clipped or text != reviewed}


def prompt_choices(
    row: Mapping[str, Any], facts: Iterable[Mapping[str, Any]], cap: int
) -> list[PromptChoice]:
    """The reader's own prompts this session may adopt, first then most recent, or [].

    Owner ruling Q7, 2026-10-01, recorded in
    docs/design-reading-a-session.md#amended-2026-10-01-up-to-five-of-your-prompts-may-be-chosen.
    From the observed record's person-authored
    messages for THIS session, each resolved whole for the private goal menu,
    with named forms masked before raw separators are folded. Clipped to the
    goal's cap through `prompt_choice`, so the text offered is the text
    an adoption stores. Refused exactly as the first-prompt draft refuses: a
    correction copied from Compass, a harness control, and a local command
    (which the record already publishes with no words, so it never arrives).
    One function for the page and the adoption, so a choice the server would
    refuse is never offered and one it offers is never refused.

    Not stored and not in history: the list rides on the focused project
    context only, and only an adopted choice's words become `annotation_goal`,
    the path the first and latest prompt already take.
    """
    harness, sid = row.get("harness"), row.get("sid")
    if harness not in ADOPTION_HARNESSES:
        return []
    found: list[PromptChoice] = []
    for fact in facts:
        if (
            not isinstance(fact, dict)
            or fact.get("type") != "user_message"
            or fact.get("source_session") != {"harness": harness, "sid": sid}
            or reading_records.author_of(fact) != reading_records.AUTHOR_PERSON
            or fact.get(codex_holds.HELD_FLAG) is True
        ):
            continue
        at = reading_records.valid_prompt_time(fact.get("at"))
        words = fact.get(reading_records.WORDS_FIELD)
        fact_id = fact.get("fact_id")
        if at is None or not isinstance(words, str) or not isinstance(fact_id, str) or not fact_id:
            continue
        choice = prompt_choice(
            fact_id, at, words, cap, cut=fact.get(records.GOAL_SOURCE_CUT_FIELD) is True
        )
        if choice is not None:
            found.append(choice)
    found.sort(key=lambda choice: choice["at"])
    ordered = found[:1] + sorted(found[1:], key=lambda choice: choice["at"], reverse=True)
    choices: list[PromptChoice] = []
    for choice in ordered:
        if any(kept["text"] == choice["text"] for kept in choices):
            continue
        choices.append(choice)
        if len(choices) == PROMPT_CHOICES_CAP:
            break
    return choices


def _held_save_source(
    config: RuntimeConfig, sid: str, existing: Annotation | None, options: Mapping[str, Any]
) -> bool:
    sources = list(options.get("native_sources", ()))
    if "direction_at" in options:
        sources.append(options.get("direction_source"))
    if not sources:
        return False
    windows = codex_holds.before_save(config, sid, _hold_completion(existing))
    displayed = options.get("displayed_prompt_source")
    if displayed is not None and codex_holds.held(windows, displayed):
        return True
    references = [codex_holds.native_reference(source) for source in sources]
    if any(codex_holds.held(windows, ref) for ref in references):
        return True
    lookup = options.get("native_source_lookup")
    if lookup is None:
        return False
    native = [codex_holds.fact_reference(fact, sid) for fact in lookup()]
    return any(native.count(ref) != 1 for ref in references)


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
    chosen: PromptChoice | None = None,
    native_source_lookup: Callable[[], Sequence[Mapping[str, Any]]] | None = None,
    rollout: tuple[str, CodexOwner] | None = None,
    latest_source_lookup: Callable[[], Mapping[str, Any] | None] | None = None,
    whole_first_prompt: Callable[[], PromptChoice | None] | None = None,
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
        or not _settle_moment_ok(settle_through)
        or (
            reviewed is not None
            and (not keep or not reviewed or not _reviewed(reviewed, settle_through))
        )
        or (
            keep and (isinstance(expected_revision, bool) or not isinstance(expected_revision, int))
        )
    ):
        return OUTCOME_REFUSED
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
    chosen: PromptChoice | None = None,
    latest_source_lookup: Callable[[], Mapping[str, Any] | None] | None = None,
    whole_first_prompt: Callable[[], PromptChoice | None] | None = None,
    expected_fact: Any = None,
) -> dict[str, Any] | None:
    """The source this adoption resolves to from the server's own row, or None to refuse."""
    verify_latest = (
        source == "latest-prompt" and row.get("harness") == "codex" and latest_source_lookup
    )
    if verify_latest:
        text = row.get("title") if row.get("prompt_states_work") is True else ""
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
        text, at = prompt_candidate(dict(row), source)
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
        redaction_rows.safe_text(source_id, KEY_CAP_CHARS).strip()
        if isinstance(source_id, str)
        else ""
    )
    texts = (
        _typed_lines([text], config.annotation_line_cap_chars) if isinstance(text, str) else None
    )
    if (
        not fact
        or not texts
        or isinstance(expected_revision, bool)
        or not isinstance(expected_revision, int)
    ):
        return OUTCOME_REFUSED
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
            return OUTCOME_REFUSED
        goal = adopted.pop("goal")
        # A draft exists only over an empty goal, so an adoption here never
        # writes over saved words, whatever revision the page names.
        options = {**adopted, "empty_goal_only": True}
    at = reading_records.valid_prompt_time(entry_at)
    if at is None or at > now:
        return OUTCOME_REFUSED
    line: OutcomeLine = {"text": texts[0], "source": LINE_ENTRY, "source_id": fact}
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
