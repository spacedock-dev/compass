"""The fixed sentences a reading may say: results, reasons, withheld causes and scopes."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from . import model_runners

if TYPE_CHECKING:
    from collections.abc import Mapping


# Rule 1: three results per constraint, and the set is closed. These are
# the rendered sentences, not tokens -- the model never emits one.
RESULT_DEPARTURE = "departure"
RESULT_CONSISTENT = "consistent with the evidence read"
RESULT_UNVERIFIABLE = "not verifiable from available evidence"
# The fourth result, and only ever on `CONSTRAINT_CLAIMS`: the agent claimed a
# state of the work and nothing in the record read shows it. Not a departure,
# because absence of evidence never produces one (rule 3); a caution the page
# and the level say as their own (owner, 2026-10-04).
RESULT_UNSUPPORTED = "not shown by the record"
# [Non-final readings](docs/design-reading-a-session.md#amended-2026-10-04-unfinished-work)
# carry unfinished work separately from uncertainty and from departures.
RESULT_NOT_REACHED = "not reached at this stop"
# The fifth, and only ever on `CONSTRAINT_GOAL`: the model read the goal (and the outcome lines, if
# any) before the session and found no end state to read the work against. It stands in place of
# a level, so it takes no citation and carries no prose, and no word or length rule makes it (owner,
# 2026-10-22):
# [DEC-26](docs/design-reading-a-session.md#amended-2026-10-22-a-goal-alone-is-read-or-refused)
RESULT_GOAL_UNCLEAR = "goal too vague to analyze against"
RESULTS = (
    RESULT_DEPARTURE,
    RESULT_CONSISTENT,
    RESULT_UNVERIFIABLE,
    RESULT_UNSUPPORTED,
    RESULT_NOT_REACHED,
    RESULT_GOAL_UNCLEAR,
)

# Why a row is `not verifiable`, as a closed token set. Six demotions stored
# byte-identically before this to a model that had said `unverifiable` itself:
# a constraint never put to the model (rule 5), a departure citing nothing
# (rule 3), rule 4's backstop, and rule 7's three. Rule 2 is the one that did
# not, and it was measured rather than assumed: an unreadable reply leaves
# `result` absent, so `WHY_UNREADABLE` only ever accompanies an absent result
# and the page answers that row from its own rule 2 before this field is
# consulted. The page was right on screen, because it re-derives the limit
# from today's harness, and
# wrong in the store, because a reading re-read later could not say which --
# and the store is the half DEC-15b exists for. Tokens rather than sentences,
# per decisions.md (DRC-4544 item 3): the page keeps its own derivation
# authoritative and maps a token to a sentence it already owns, so no producer
# prose reaches the page through this field either. The empty token means the
# result stands as the model gave it.
WHY_STANDS = ""
WHY_NOT_ASKED = "not-asked"
WHY_LINES_NO_ROOM = "lines-no-room"
WHY_UNREADABLE = "unreadable"
WHY_UNCITED = "uncited"
WHY_NO_WORK_SHOWN = "no-work-shown"
WHY_BOARD_QUOTING_ITSELF = "board-quoting-itself"
WHY_UNCORROBORATED = "uncorroborated"
WHY_VERDICT_STATED = "verdict-stated"
# Item 8 of the ruling `reading_ledger.build_ledger` cites:
# the cited check does not show what the verdict says (a pass
# under a departure, a failure or an aged pass under a consistent, a run before
# the words were saved, or a written path, which shows a write and no result).
WHY_CHECK_DOES_NOT_SHOW_IT = "check-does-not-show-it"
# A failed check in the window that the prompt had no room for: the model never
# saw it, so it could not judge whether it bears on the output.
WHY_FAILED_CHECK_UNREAD = "failed-check-unread"
# The cited pass was followed by a command that may have changed files, in the
# same call after it or in a later call, which the record does not show as a
# write (the blocker item 3 of the ruling `build_ledger` cites, applied to a reading).
WHY_CHANGED_AFTER_CHECK = "changed-after-check"
WHY_CHECK_READ_INCOMPLETE = "check-read-incomplete"
# The reader typed an expected output and allowed tool output, and no check had
# room in the prompt, so Expected Output was not posed for want of room rather
# than for want of work.
WHY_CHECKS_NOT_READ = "checks-not-read"
# An outcome line about what the agent tells the reader, resting on no message
# of the agent's (owner ruling 2026-10-01, DRC-4742; narrowed 2026-10-03 once
# the agent's messages became evidence a line may rest on).
WHY_TELLS_THE_PERSON = "tells-the-person"
# An outcome line's `consistent` resting on no work while the session's record
# holds a check failing inside the window, read or not (review, 2026-10-03).
WHY_FAILED_CHECK_ON_RECORD = "failed-check-on-record"
# A claims verdict without the citations its result needs: the agent's message
# making the claim and, under a departure or a consistent, the entry it was
# compared with (owner, 2026-10-04).
WHY_CLAIM_UNCITED = "claim-uncited"
# An `unsupported` withdrawn because the session's checks were not all read:
# no grant or destination sent them, or the prompt had no room (review, PR C).
WHY_CLAIM_RECORD_UNREAD = "claim-record-unread"
# The one token on a verdict that stands rather than one withdrawn: an outcome line settled as a
# departure by a file write the record holds, in or out of a folder the line names. It is a token
# because the written paths it cites carry no result, so `check_supports` drops them from a
# departure unless the row says the code, not the model, settled it.
# [DEC-17](docs/design-reading-a-session.md#amended-2026-10-21-the-record-settles-a-line)
WHY_RECORDED_WRITE = "recorded-write"
# The same for a "don't push" line the model departed on while citing a push that exited 0: item 8
# drops a passing command from a departure, so the row needs its own token to keep it.
# [DEC-17](docs/design-reading-a-session.md#amended-2026-11-01-owner-a-forbidden-push-that-ran-carries-its-departure)  # noqa: E501
WHY_RECORDED_COMMAND = "recorded-command"
# The long final packet omitted already-mapped agent context: only guarded local
# structural departures can stand; other clauses cannot establish reassurance/absence.
WHY_LONG_RECONCILIATION_COVERAGE = "long-reconciliation-coverage"
WHY_TOKENS = (
    WHY_STANDS,
    WHY_NOT_ASKED,
    WHY_LINES_NO_ROOM,
    WHY_UNREADABLE,
    WHY_UNCITED,
    WHY_NO_WORK_SHOWN,
    WHY_BOARD_QUOTING_ITSELF,
    WHY_UNCORROBORATED,
    WHY_VERDICT_STATED,
    WHY_CHECK_DOES_NOT_SHOW_IT,
    WHY_FAILED_CHECK_UNREAD,
    WHY_CHANGED_AFTER_CHECK,
    WHY_CHECK_READ_INCOMPLETE,
    WHY_CHECKS_NOT_READ,
    WHY_TELLS_THE_PERSON,
    WHY_FAILED_CHECK_ON_RECORD,
    WHY_CLAIM_UNCITED,
    WHY_CLAIM_RECORD_UNREAD,
    WHY_RECORDED_WRITE,
    WHY_RECORDED_COMMAND,
    WHY_LONG_RECONCILIATION_COVERAGE,
)


SCOPE_MID_FLIGHT = "mid-flight"
SCOPE_FINAL = "final"
SCOPE_WITHDRAWN = "withdrawn"
SCOPE_LAST_TURN = "last-turn"


SCOPE_TEXT = {
    # Past tense, deliberately. A reading is stored and describes the moment
    # it was taken, so a present-tense claim about the session expires the
    # instant it stops -- and the block then contradicts the HOW IT LANDED
    # cards on the same tab. Its `final` sibling was already past tense.
    SCOPE_MID_FLIGHT: (
        "This covers only the work so far. The session was still running when it was "
        "read, so nothing here is a reading of how it ended."
    ),
    SCOPE_FINAL: (
        "A session end was observed before this was read, so this covers the work through that end."
    ),
    SCOPE_WITHDRAWN: (
        "The session end this reading rested on is no longer published, so its claim "
        "to be final is withdrawn."
    ),
    SCOPE_LAST_TURN: (
        "A turn stop was observed and no session end was, so this covers the work through "
        "the last turn. It is not a reading of how the session ended."
    ),
}

# The last-turn sentence when the stop it rested on was the transcript's own
# record rather than a hook's (owner, 2026-10-02). Chosen when the reading is
# produced, because `scope_text` is stored, and admitted on read-back only
# beside `SCOPE_LAST_TURN` (`scope_texts`).
SCOPE_TEXT_LAST_TURN_TRANSCRIPT = (
    "Claude Code's transcript recorded the last turn ending and no session end was observed, "
    "so this covers the work through that turn. It is not a reading of how the session ended."
)

# Its Codex twin (owner, 2026-11-02): the stop is the rollout's own `task_complete`, so the
# sentence names the rollout rather than a Claude Code transcript it did not read.
SCOPE_TEXT_LAST_TURN_TRANSCRIPT_CODEX = (
    "Codex's rollout recorded the last turn finishing and no session end was observed, "
    "so this covers the work through that turn. It is not a reading of how the session ended."
)


# The mid-flight sentence for a reader's press on an idle Claude Code or Codex session whose last
# turn has no recorded finish (owner, 2026-10-20, ruling 3 on the usability review): read up to its
# last recorded entry as a running one is, and never called running, finished or final. Chosen at
# production, as the transcript sentence above is, and admitted on read-back only beside
# `SCOPE_MID_FLIGHT`. The page adds the local time of the last entry read beside it.
SCOPE_TEXT_MID_FLIGHT_IDLE = (
    "The session was idle and its last turn was not recorded as finished, so this covers the "
    "work up to the last recorded entry. It is not a reading of how the turn or the session ended."
)


def scope_texts(scope: str) -> tuple[str, ...]:
    """Every sentence a stored reading of `scope` may carry, the default first."""
    if scope == SCOPE_LAST_TURN:
        return (
            SCOPE_TEXT[scope],
            SCOPE_TEXT_LAST_TURN_TRANSCRIPT,
            SCOPE_TEXT_LAST_TURN_TRANSCRIPT_CODEX,
        )
    if scope == SCOPE_MID_FLIGHT:
        return (SCOPE_TEXT[scope], SCOPE_TEXT_MID_FLIGHT_IDLE)
    return (SCOPE_TEXT[scope],)


# The harnesses a reader may have read at a turn stop: Claude Code, and Codex since the owner's
# 2026-11-02 amendment in `docs/design-reading-a-session.md`, which also has Compass read
# Codex's recorded turn finish as a transcript stop. One list, not two: `observed_stop` reads a
# harness's recorded stop under the same names the press admits, so the two cannot disagree.
# Item 13 of the checklist ruling in that record made it Claude Code only. The React page's
# turn-stop list is the same, pinned by the vocabulary fixture.
TURN_STOP_HARNESSES = ("claude", "codex")

# Why there is no reading. One sentence per cause and never a shared one: the
# same collapse the previous page's `nextCockpitWorkAbsence` already refused, where folding three
# causes into one sentence made the least true of them read as the most
# reassuring.
WITHHELD_TURN_STOP = "turn-stop"
WITHHELD_IDLE_UNKNOWN = "idle-unknown"
WITHHELD_UNOBSERVABLE = "unobservable"
WITHHELD_SETTLING = "settling"
WITHHELD_STOP_SETTLING = "stop-settling"
WITHHELD_REVISION_AFTER_END = "revision-after-end"
WITHHELD_LEDGER_EMPTY = "ledger-empty"
WITHHELD_WINDOW_EMPTY = "window-empty"
WITHHELD_AFTER_STOP = "after-stop"
WITHHELD_RECORD_UNREAD = "record-unread"
WITHHELD_RECORD_ERROR = "record-error"
WITHHELD_NO_RECORD_READER = "no-record-reader"
WITHHELD_MODEL_UNAVAILABLE = "model-unavailable"
WITHHELD_CLAUDE_UNAVAILABLE = "claude-unavailable"
WITHHELD_MODEL_FAILED = "model-failed"
# A failed call that names its cause (owner's guiding rule, 2026-10-20: the reader must be able to
# act on it). One token per closed label `model_runners._claude_failure_reason` gives, never the
# CLI's own words: SECURITY.md keeps raw stderr off every surface, so each sentence is Compass's
# account of a label. `WITHHELD_CLAUDE_FAILED` is a Claude Code call with no label; Codex has no
# diagnostic, so its failure has one unlabelled sentence of its own.
WITHHELD_CLAUDE_FAILED = "claude-failed"
WITHHELD_CODEX_FAILED = "codex-failed"
WITHHELD_CLAUDE_TIMED_OUT = "claude-timed-out"
WITHHELD_CLAUDE_LOGIN = "claude-not-logged-in"
WITHHELD_CLAUDE_AUTH = "claude-auth-rejected"
WITHHELD_CLAUDE_LIMIT = "claude-rate-limited"
WITHHELD_CLAUDE_MODEL = "claude-model-unavailable"
WITHHELD_CLAUDE_NETWORK = "claude-network-error"
WITHHELD_CLAUDE_OPTION = "claude-option-refused"
WITHHELD_NOTHING_TYPED = "nothing-typed"
WITHHELD_DISCARDED = "discarded"
WITHHELD_INTERRUPTED = "interrupted"
WITHHELD_LONG_INTERRUPTED = "long-interrupted"
WITHHELD_LONG_INCOMPLETE = "long-incomplete"
LONG_WITHHELD_REASONS = (WITHHELD_LONG_INTERRUPTED, WITHHELD_LONG_INCOMPLETE)
WITHHELD_LONG_CONTEXT_CHANGED = "long-context-changed"
WITHHELD_LONG_INTENT_CHANGED = "long-intent-changed"
WITHHELD_LONG_PERMISSION_CHANGED = "long-permission-changed"
WITHHELD_LONG_SETTINGS_REFUSED = "long-settings-refused"
WITHHELD_LONG_FAULT = "long-fault"
WITHHELD_UNSTOPPED = "unstopped"
WITHHELD_JOB_UNRECORDED = "job-unrecorded"
WITHHELD_STOPPING = "stopping"
WITHHELD_UNSTORED = "unstored"
WITHHELD_CANCELLED = "cancelled"
WITHHELD_CANCELLED_UNSENT = "cancelled-unsent"
WITHHELD_OVERSIZED = "oversized"
WITHHELD_CONTEXT_ADMISSION = "context-admission"
WITHHELD_CONTEXT_SMALL_WINDOW = "context-small-window"
WITHHELD_CONTEXT_CONFIG = "context-config"
WITHHELD_CONTEXT_NO_ROOM = "context-no-room"
WITHHELD_CONTEXT_DYNAMIC = "context-dynamic"
WITHHELD_CONTEXT_COMPACTION = "context-compaction"
WITHHELD_CONTEXT_FALLBACK = "context-fallback"
WITHHELD_CONTEXT_CHANGED = "context-config-after-reserve"
WITHHELD_CONTEXT_LIMIT = "context-limit"
# The same refusal when Claude Code reported its count and limit and later presses will be sized
# from them until the reader changes the Prompt size limit
# (`analyze_diagnostics.prompt_sizing_after`). Promised only when the next press can read less than
# this one did; the job checks the record it stores before keeping this sentence.
WITHHELD_CONTEXT_LIMIT_SIZED = "context-limit-sized"
WITHHELD_SETTINGS_REFUSED = "settings-refused"
WITHHELD = {
    WITHHELD_CONTEXT_LIMIT: (
        "This session is too large for Claude Code to read in one check. The check was counted "
        "and no new reading was saved. Lower the Prompt size limit in Settings, then press Check "
        "progress again."
    ),
    WITHHELD_CONTEXT_LIMIT_SIZED: (
        "This session is too large for Claude Code to read in one check. The check was counted "
        "and no new reading was saved. Until you change the Prompt size limit, checks will read "
        "less of the session."
    ),
    WITHHELD_CONTEXT_SMALL_WINDOW: (
        "Nothing was sent to the model, and no progress check was counted. "
        "This route's available context is below the smallest Prompt size limit "
        "setting. A smaller actual reading may fit; choose a larger context window or change "
        "its context configuration for this reading."
    ),
    WITHHELD_CONTEXT_ADMISSION: (
        "Nothing was sent to the model, and no progress check was counted. "
        "The assembled prompt exceeds this route's estimated "
        "context limit. Lower the Prompt size limit or choose a route with a larger context window."
    ),
    WITHHELD_CONTEXT_CONFIG: (
        "Nothing was sent to the model, and no progress check was counted. "
        "Compass could not read this route's context controls. "
        "Review the Claude managed settings and context configuration before trying again."
    ),
    WITHHELD_CONTEXT_NO_ROOM: (
        "Nothing was sent to the model, and no progress check was counted. "
        "This route's configured context window leaves no room "
        "after reserved space. Choose a larger window or change its context configuration."
    ),
    WITHHELD_CONTEXT_DYNAMIC: (
        "Nothing was sent to the model, and no progress check was counted. "
        "This route uses managed policy that can change at launch. "
        "Use a route whose context and model-switching controls Compass can check locally."
    ),
    WITHHELD_CONTEXT_COMPACTION: (
        "Nothing was sent to the model, and no progress check was counted. "
        "Managed settings conflict with the progress check's compaction "
        "control. Ask your administrator to allow compaction to remain disabled for a "
        "progress check."
    ),
    WITHHELD_CONTEXT_FALLBACK: (
        "Nothing was sent to the model, and no progress check was counted. "
        "Managed settings permit automatic model fallback. "
        "Ask your administrator to disable fallback before checking progress on this route."
    ),
    WITHHELD_SETTINGS_REFUSED: (
        "Nothing was sent to the model, and no reading was counted. The CLI's settings could "
        "send the call somewhere Compass cannot name or run a helper command, or its sign-in "
        "or working folder could not be verified, so Compass did not start it. "
        "The managed-mcp.json file also prevents Claude Code from starting a reading."
    ),
    WITHHELD_CONTEXT_CHANGED: (
        "The attempt was counted, but the model did not start because its configuration "
        "could not pass the final check. Check the CLI's managed settings before trying again."
    ),
    WITHHELD_TURN_STOP: (
        "A turn stop was observed and no session end was, so there is no end for a "
        "reading to rest on. Nothing partial is offered instead."
    ),
    # True of every harness, and it says what opens a reading rather than
    # promising one "once this session finishes a turn", which was false of a
    # turn that had finished where Compass could not see it (owner,
    # 2026-10-02). `withheld_sentence` gives each harness its own at the press.
    WITHHELD_IDLE_UNKNOWN: (
        "This session is quiet, and no completed turn or session end was observed for it, so "
        "there is no end for a reading to rest on. A reading can run while the session works."
    ),
    WITHHELD_UNOBSERVABLE: (
        "No event from this harness can reach this row, so no end can be observed and "
        "no reading can rest on one."
    ),
    WITHHELD_SETTLING: (
        "This session ended moments ago and its record is still settling. Ask again in "
        "a few seconds."
    ),
    # Its own sentence, because the one above says the session ended and a
    # turn stop is exactly the case where it has not.
    WITHHELD_STOP_SETTLING: (
        "This session stopped its turn moments ago and its record is still settling. Ask "
        "again in a few seconds."
    ),
    WITHHELD_REVISION_AFTER_END: (
        "You saved these words after this session ended, so there is no work after them "
        "to read them against."
    ),
    WITHHELD_LEDGER_EMPTY: (
        "No entry in the observed record names this session, so there is nothing to "
        "read your words against. Absence of evidence is not a reading."
    ),
    # Its own sentence, because the one above says no entry names the session,
    # and here entries do: every one is from before the words or untimed
    # (DRC-4715).
    WITHHELD_WINDOW_EMPTY: (
        "Every entry in the observed record for this session is from before your words or "
        "has no time, so there is no work after them to read them against."
    ),
    # Its own sentence (owner, 2026-09-27): entries after the words exist, so
    # neither sentence above is true; they are in a turn not yet stopped.
    WITHHELD_AFTER_STOP: (
        "Everything after your words came after the session's last observed stop, so there is "
        "nothing finished to read yet."
    ),
    WITHHELD_RECORD_UNREAD: (
        "The observed record for this session has not been read, so it is unread rather "
        "than empty and nothing can be read against it."
    ),
    WITHHELD_RECORD_ERROR: (
        "The observed record could not be read, so nothing here says what this session "
        "has been doing and no reading can rest on it."
    ),
    # Its own sentence (DRC-4689): the record is not empty and not unread by
    # accident. Compass has no observed-record reader for this harness, and
    # saying "no entry names this session" claimed a read that never happened.
    # Its collector does read prompts and titles for the board, so the sentence
    # says so rather than that nothing is read (owner, 2026-09-27).
    WITHHELD_NO_RECORD_READER: (
        "Compass reads only this harness's prompts and titles, not the session's work, so "
        "there is nothing to read your words against. No reading was made and nothing was "
        "spent."
    ),
    # One per provider, because the page named that provider before the
    # press and a missing-CLI sentence naming the other would contradict it.
    # Neither offers the other provider instead: a fallback is chosen and
    # disclosed before the press, never after a launch found nothing.
    WITHHELD_MODEL_UNAVAILABLE: (
        "The Codex CLI was not found on this machine when the check started, so no reading "
        "was made and nothing was spent."
    ),
    WITHHELD_CLAUDE_UNAVAILABLE: (
        "The Claude Code CLI was not found on this machine when the check started, so no "
        "reading was made and nothing was spent."
    ),
    # The job's own failure, with no model answer to name: an exception inside the job. A call
    # that returned an error says whose it was, below.
    WITHHELD_MODEL_FAILED: (
        "The progress check failed before it returned a result. No new reading was saved; press "
        "Check progress to "
        "try again."
    ),
    WITHHELD_CLAUDE_FAILED: (
        "The progress check failed: Claude Code returned an error. No new reading was saved; press "
        "Check progress to "
        "try again."
    ),
    WITHHELD_CODEX_FAILED: (
        "The progress check failed: Codex returned an error. No new reading was saved; press Check "
        "progress to try "
        "again."
    ),
    WITHHELD_CLAUDE_TIMED_OUT: (
        "The progress check failed: Claude Code did not answer within "
        f"{model_runners.OBSERVER_READING_TIMEOUT_SEC} seconds. No new reading was saved; press "
        "Check progress to try again."
    ),
    WITHHELD_CLAUDE_LOGIN: (
        "The progress check failed: Claude Code said it is not logged in. "
        "No new reading was saved. Fix that, then press Check progress."
    ),
    WITHHELD_CLAUDE_AUTH: (
        "The progress check failed: Claude Code said its authentication was rejected. "
        "No new reading was saved. Fix "
        "that, then press Check progress."
    ),
    WITHHELD_CLAUDE_LIMIT: (
        "The progress check failed: Claude Code said a usage or rate limit was reached. "
        "No new reading was saved. "
        "Press Check progress once the limit lifts."
    ),
    WITHHELD_CLAUDE_MODEL: (
        "The progress check failed: Claude Code said the model Compass asked for is not "
        "available. No new reading was saved. Fix that, then press Check progress."
    ),
    WITHHELD_CLAUDE_NETWORK: (
        "The progress check failed: Claude Code said it could not reach the network. "
        "No new reading was saved. Fix that, then press Check progress."
    ),
    WITHHELD_CLAUDE_OPTION: (
        "The progress check failed: Claude Code did not accept an option Compass passed it, "
        "which usually "
        "means Claude Code needs updating. No new reading was saved. Fix that, then press "
        "Check progress."
    ),
    # Recorded at the next start for a job whose spend was committed when the
    # dashboard stopped (DRC-4686, Q2). The attempt counts because it was
    # charged, and a silent loss would leave the count short of the budget.
    WITHHELD_LONG_INTERRUPTED: (
        "Compass stopped before this progress check outcome was saved. No new result is shown. "
        "Any recorded calls remain counted, and a fresh press is the only retry."
    ),
    # Spend-neutral on purpose: a pass that never started may follow charged
    # ones, and an uncharged late pass must not describe those as unspent.
    WITHHELD_LONG_CONTEXT_CHANGED: (
        "The long progress check stopped because the context it started with changed, or "
        "could no longer "
        "be confirmed, while it ran, so it did not produce a new result. Any recorded calls "
        "remain counted, and a fresh press is the only retry."
    ),
    # The three below are spend-neutral for the same reason as the one above. A long
    # reading names the stop it was given, and its other sentences either say nothing
    # was spent (true only before the first charge) or say nothing about the cause.
    WITHHELD_LONG_INTENT_CHANGED: (
        "The long progress check stopped because the goal or outcome lines it was reading "
        "against were "
        "edited or cleared, or could no longer be confirmed, while it ran, so it did not "
        "produce a new result. Any recorded calls remain counted, and a fresh press is the "
        "only retry."
    ),
    WITHHELD_LONG_PERMISSION_CHANGED: (
        "The long progress check stopped because model calls were paused or turned off, or their "
        "permission changed, while it ran, so it did not produce a new result. Any recorded "
        "calls remain counted, and a fresh press is the only retry."
    ),
    # Used only once earlier passes were charged; before that, the sentence that says
    # nothing was sent is the true one (`reading_long_coordinator._transport_reason`).
    WITHHELD_LONG_SETTINGS_REFUSED: (
        "The long progress check stopped because the model CLI's settings were refused or "
        "could not be "
        "verified before a pass started, so it did not produce a new result. Any recorded "
        "calls remain counted, and a fresh press is the only retry."
    ),
    # An internal fault, not a change the reader made and not a coverage gap.
    WITHHELD_LONG_FAULT: (
        "The long progress check stopped because Compass could not confirm its own progress "
        "while it "
        "ran, so it did not produce a new result. Any recorded calls remain counted, and a "
        "fresh press is the only retry."
    ),
    WITHHELD_LONG_INCOMPLETE: (
        "The long progress check could not cover the saved work well enough to produce a new "
        "result. "
        "Any recorded calls remain counted, and a fresh press is the only retry."
    ),
    WITHHELD_INTERRUPTED: (
        "The progress check stopped because Compass stopped before it finished. Nothing was "
        "produced, the attempt still counts, and a fresh press is the only retry."
    ),
    # Nothing was spent: the job stops before the reservation when it cannot
    # write the marker that keeps a spent attempt counted across a restart.
    WITHHELD_JOB_UNRECORDED: (
        "The progress check did not start, because Compass could not write the record that keeps "
        "a spent attempt counted. Nothing was sent or spent."
    ),
    # The kill that ended the call could not be confirmed within its bound, so
    # the one thing a reader must hear is that the CLI may outlive the attempt.
    WITHHELD_UNSTOPPED: (
        "The reading was stopped, but Compass could not confirm its process ended, so it may "
        "still be running. Nothing was produced, the attempt counts, and a fresh press is the "
        "only retry."
    ),
    WITHHELD_STOPPING: (
        "The progress check did not run, because Compass was stopping. Nothing was sent or spent."
    ),
    # The CLI wrote past `model_runners.OUTPUT_FILE_LIMIT_BYTES` and was killed as a
    # Cancel kills it (DRC-4667). The call ran, so the attempt counts.
    WITHHELD_OVERSIZED: (
        "The reading was stopped because its CLI wrote far more output than a reading can "
        "use. Nothing was produced, the attempt still counts, and a fresh press is the only "
        "retry."
    ),
    # Recorded at the next start for a spent attempt whose outcome the store
    # refused when it ran: the analysis finished, so it is not called a stop.
    WITHHELD_UNSTORED: (
        "The progress check ran, but Compass could not store its outcome at the time. Nothing is "
        "shown from it, the attempt still counts, and a fresh press is the only retry."
    ),
    # A Cancel from the reservation on: the charge was committed before the
    # spawn and whether the provider billed a killed call is unknowable, so it
    # is never refunded. "Nothing is shown from it" rather than "nothing was
    # produced", because a reply may have arrived and been discarded; and no
    # "you cancelled", because a forged local cancel reads the same (SECURITY.md).
    WITHHELD_CANCELLED: (
        "The progress check was cancelled before it finished. Nothing is shown from it, the "
        "attempt still counts, and a fresh press is the only retry."
    ),
    # A Cancel that landed before anything was reserved: counting it would be a
    # charge the budget never made (owner, 2026-09-24, recorded under
    # "What the Cancel build decided" in docs/design-reading-a-session.md).
    WITHHELD_CANCELLED_UNSENT: (
        "The progress check was cancelled before anything was sent. Nothing was sent or spent."
    ),
    WITHHELD_NOTHING_TYPED: (
        "Nothing is typed against this session, so there is nothing to read it against."
    ),
    # Not a rewording of the line above it, and the pair is why this vocabulary
    # is a closed set rather than a bool (DRC-4565). A session nobody typed
    # against and one whose words a reader deleted are two states, and the
    # first sentence read as the second was the false account the discard left
    # behind on every surface it reached.
    WITHHELD_DISCARDED: (
        "What you asked of this session was discarded, so there is nothing left to read it against."
    ),
}

# What a stored reason read as before DRC-4650, and the token it means now.
# The old Codex sentence was true when stored, but its second half ("whatever
# harness the session runs on") is not true of this build, so it is mapped to
# the current sentence on read rather than kept or dropped: kept, it renders a
# false claim; dropped, the row reads as a press with nothing to show.
# A failed check can still have adopted a draft. Keep the earlier sentences
# readable while limiting the claim to the result of this check.
LEGACY_WITHHELD = {
    **{
        sentence.replace("No new reading was saved", "Nothing was saved").replace(
            "no new reading was saved", "nothing was saved"
        ): reason
        for reason, sentence in WITHHELD.items()
        if "no new reading was saved" in sentence.lower()
    },
    # The sentence before the plain-words rewrite of the context-limit refusal.
    "The Claude CLI reported a context limit: the prompt was too long. This progress check "
    "was counted, and no new reading was saved. Reduce the Prompt size limit if it is "
    "above 16 KB, or choose a route with a larger context window, before trying again. "
    "Compass did not retry, shrink the prompt or switch "
    "providers.": WITHHELD_CONTEXT_LIMIT,
    # Reader copy written by earlier builds, before the Check progress control.
    "The Claude CLI reported a context limit: the prompt was too long. This Analyze attempt "
    "was counted, and no new analysis was saved. Reduce Prompt size in Settings if it is "
    "above 16 KiB, or choose a route with a larger context window, before trying again. "
    "Compass did not retry, shrink the prompt or switch "
    "providers.": WITHHELD_CONTEXT_LIMIT,
    "Nothing was sent to the model, and no Analyze attempt was counted. "
    "This route's allowance is below the smallest Prompt size "
    "setting. A smaller actual reading may fit; choose a larger context window or change "
    "its context configuration for this reading.": WITHHELD_CONTEXT_SMALL_WINDOW,
    "Nothing was sent to the model, and no Analyze attempt was counted. "
    "The assembled prompt exceeds this route's estimated "
    "allowance. Lower Prompt size in Settings or choose a "
    "route with a larger context window.": WITHHELD_CONTEXT_ADMISSION,
    "Nothing was sent to the model, and no Analyze attempt was counted. "
    "Compass could not read this route's context controls. "
    "Check the Claude managed settings and context "
    "configuration before trying again.": WITHHELD_CONTEXT_CONFIG,
    "Nothing was sent to the model, and no Analyze attempt was counted. "
    "This route's configured context window leaves no room "
    "after reserved space. Choose a larger window or change "
    "its context configuration.": WITHHELD_CONTEXT_NO_ROOM,
    "Nothing was sent to the model, and no Analyze attempt was counted. "
    "This route uses managed policy that can change at launch. "
    "Use a route whose context and model-switching controls "
    "Compass can check locally.": WITHHELD_CONTEXT_DYNAMIC,
    "Nothing was sent to the model, and no Analyze attempt was counted. "
    "Managed settings conflict with Analyze's compaction "
    "control. Ask your administrator to allow compaction to "
    "remain disabled for Analyze.": WITHHELD_CONTEXT_COMPACTION,
    "Nothing was sent to the model, and no Analyze attempt was counted. "
    "Managed settings permit automatic model fallback. "
    "Ask your administrator to disable fallback before "
    "running Analyze on this route.": WITHHELD_CONTEXT_FALLBACK,
    "This session is idle, and no finished turn or session end was observed for it, so "
    "there is no end for a reading to rest on. A reading "
    "can run while the session works.": WITHHELD_IDLE_UNKNOWN,
    "Compass reads only this harness's prompts and titles, not the session's work, so "
    "there is nothing to read your words against. No reading was made and nothing was "
    "spent.": WITHHELD_NO_RECORD_READER,
    "Analyze failed before it returned a result. Nothing was saved; press Analyze drift to "
    "try again.": WITHHELD_MODEL_FAILED,
    "Analyze failed: Claude Code returned an error. Nothing was saved; press Analyze drift to "
    "try again.": WITHHELD_CLAUDE_FAILED,
    "Analyze failed: Codex returned an error. Nothing was saved; press Analyze drift to try "
    "again.": WITHHELD_CODEX_FAILED,
    "Analyze failed: Claude Code did not answer within "
    f"{model_runners.OBSERVER_READING_TIMEOUT_SEC} seconds. Nothing was saved; press Analyze drift "
    "to try again.": WITHHELD_CLAUDE_TIMED_OUT,
    "Analyze failed: Claude Code said it is not logged in. Nothing was saved. Fix that, then "
    "press Analyze drift again.": WITHHELD_CLAUDE_LOGIN,
    "Analyze failed: Claude Code said its authentication was rejected. Nothing was saved. Fix "
    "that, then press Analyze drift again.": WITHHELD_CLAUDE_AUTH,
    "Analyze failed: Claude Code said a usage or rate limit was reached. Nothing was saved. "
    "Press Analyze drift again once the limit lifts.": WITHHELD_CLAUDE_LIMIT,
    "Analyze failed: Claude Code said the model Compass asked for is not available. Nothing "
    "was saved. Fix that, then press Analyze drift again.": WITHHELD_CLAUDE_MODEL,
    "Analyze failed: Claude Code said it could not reach the network. Nothing was saved. Fix "
    "that, then press Analyze drift again.": WITHHELD_CLAUDE_NETWORK,
    "Analyze failed: Claude Code did not accept an option Compass passed it, which usually "
    "means Claude Code needs updating. Nothing was saved. Fix that, then press Analyze drift "
    "again.": WITHHELD_CLAUDE_OPTION,
    "Compass stopped before this analysis outcome was saved. No new result is shown. "
    "Any recorded calls remain counted, and a fresh press "
    "is the only retry.": WITHHELD_LONG_INTERRUPTED,
    "Long analysis stopped because the context it started with changed, or could no longer "
    "be confirmed, while it ran, so it did not produce a new result. Any recorded calls "
    "remain counted, and a fresh press is the only retry.": WITHHELD_LONG_CONTEXT_CHANGED,
    "Long analysis stopped because the goal or outcome lines it was reading against were "
    "edited or cleared, or could no longer be confirmed, while it ran, so it did not "
    "produce a new result. Any recorded calls remain counted, and a fresh press is the "
    "only retry.": WITHHELD_LONG_INTENT_CHANGED,
    "Long analysis stopped because model calls were paused or turned off, or their "
    "permission changed, while it ran, so it did not produce a new result. Any recorded "
    "calls remain counted, and a fresh press is the only retry.": WITHHELD_LONG_PERMISSION_CHANGED,
    "Long analysis stopped because the model CLI's settings were refused or could not be "
    "verified before a pass started, so it did not produce a new result. Any recorded "
    "calls remain counted, and a fresh press is the only retry.": WITHHELD_LONG_SETTINGS_REFUSED,
    "Long analysis stopped because Compass could not confirm its own progress while it "
    "ran, so it did not produce a new result. Any recorded calls remain counted, and a "
    "fresh press is the only retry.": WITHHELD_LONG_FAULT,
    "Long analysis could not cover the saved work well enough to produce a new result. "
    "Any recorded calls remain counted, and a fresh press "
    "is the only retry.": WITHHELD_LONG_INCOMPLETE,
    "The analysis stopped because Compass stopped before it finished. Nothing was "
    "produced, the attempt still counts, and a fresh press "
    "is the only retry.": WITHHELD_INTERRUPTED,
    "The analysis did not start, because Compass could not write the record that keeps "
    "a spent attempt counted. Nothing was sent or spent.": WITHHELD_JOB_UNRECORDED,
    "The analysis did not run, because Compass was "
    "stopping. Nothing was sent or spent.": WITHHELD_STOPPING,
    "The analysis ran, but Compass could not store its outcome at the time. Nothing is "
    "shown from it, the attempt still counts, and a fresh "
    "press is the only retry.": WITHHELD_UNSTORED,
    "The analysis was cancelled before it finished. Nothing is shown from it, the "
    "attempt still counts, and a fresh press is the only retry.": WITHHELD_CANCELLED,
    "The analysis was cancelled before anything was sent. "
    "Nothing was sent or spent.": WITHHELD_CANCELLED_UNSENT,
    (
        "The Codex CLI was not found on this machine, so no reading was made. A reading "
        "is produced by a codex subprocess whatever harness the session runs on."
    ): WITHHELD_MODEL_UNAVAILABLE,
    # Before 2026-10-20 every failed call stored this one sentence, which hid its cause. The cause
    # was not recorded, so it reads as the job's own failure.
    (
        "The reading did not complete. Nothing was produced, and a fresh press is the only retry."
    ): WITHHELD_MODEL_FAILED,
}

# `model_runners._claude_failure_reason`'s labels, and its timeout category, to the sentence each
# names. An unknown label, or none, is `WITHHELD_CLAUDE_FAILED`; no diagnostic at all is
# `WITHHELD_MODEL_FAILED`, because every call that started the CLI records one, so its absence is a
# failure inside Compass before the CLI ran (the design record's 2026-10-20 amendment keeps
# `model-failed` for that).
CLAUDE_FAILURES = {
    "login-required": WITHHELD_CLAUDE_LOGIN,
    "authentication-rejected": WITHHELD_CLAUDE_AUTH,
    "rate-limited": WITHHELD_CLAUDE_LIMIT,
    "model-unavailable": WITHHELD_CLAUDE_MODEL,
    "network-error": WITHHELD_CLAUDE_NETWORK,
    "cli-option-error": WITHHELD_CLAUDE_OPTION,
    "timeout": WITHHELD_CLAUDE_TIMED_OUT,
}


def claude_failure(diagnostic: Mapping[str, Any] | None) -> str:
    """The withheld token a failed Claude Code call's diagnostic names."""
    if not isinstance(diagnostic, dict):
        return WITHHELD_MODEL_FAILED
    for key in ("reason", "exception_kind"):
        token = CLAUDE_FAILURES.get(str(diagnostic.get(key) or ""))
        if token:
            return token
    return WITHHELD_CLAUDE_FAILED


# Two sentences that must never read alike, and the reason they are constants
# rather than inline strings is that the assertion comparing them needs
# something to name. "Nothing was checked" is not "nothing departed".
NO_READING_YET = "No reading has been made, so nothing has been raised."
# The store is bounded by two counts and evicts oldest-first, so a reading is
# kept with the words that produced it and no longer -- "until you clear them"
# promised a permanence the bound does not give.
HISTORY_OFF_NOTE = (
    "History is off for this run, so nothing about this reading enters the history "
    "record. The reading is kept beside the words that produced it, for as long as "
    "those words stay in the annotation store."
)

# What the reader is told before the first press lives in `reading_route`,
# composed per provider, because the receiver it names depends on the
# session's harness and on this machine (DRC-4650). One board-wide sentence
# naming Codex was true only while Codex read every harness.
