"""The fixed sentences and result words a save, a discard or a refusal shows the reader."""

from __future__ import annotations

from typing import Final

from compass_runtime import reading_wording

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
# `annotation_discard.clear` drops the entry and `http_intent._withdraw_raises` blanks the rows that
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
# more carefully. A discard is one act over two stores: `annotation_discard.clear`
# drops the entry, then `http_intent._withdraw_raises` blanks the rows that quoted it, and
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
