"""The records a reading is made of, their closed vocabularies, and the shared time rules."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, NotRequired, TypedDict

from . import ci_read, command_reads, message_records, reading_wording, records
from .redaction import rows as redaction_rows

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    # Given the selected agent rows' identities, names the newest recorded final reply.
    FinalLookup = Callable[[Sequence[Mapping[str, Any]]], Mapping[str, Any]]
    MessageLookup = Callable[[Sequence[Mapping[str, Any]], int], Sequence[Mapping[str, Any]]]


# What the model may say, and what each token becomes. A token outside this
# mapping produces no result at all rather than a default: rule 2 makes absence
# the fallback, and a default would make the most reassuring value the one an
# unparseable reply lands on.
RESULT_BY_TOKEN = {
    "departure": reading_wording.RESULT_DEPARTURE,
    "consistent": reading_wording.RESULT_CONSISTENT,
    "unverifiable": reading_wording.RESULT_UNVERIFIABLE,
    "not_reached": reading_wording.RESULT_NOT_REACHED,
}
# The claims question's tokens: the three above and `unsupported`. A mapping of
# its own, so a Goal or an outcome line answered `unsupported` holds a token
# outside its set and leaves no result, as any other does (rule 2).
CLAIMS_RESULT_BY_TOKEN = {
    **{key: result for key, result in RESULT_BY_TOKEN.items() if key != "not_reached"},
    "unsupported": reading_wording.RESULT_UNSUPPORTED,
}
# The Goal's: the shared set and `goal_unclear`, a token no outcome line or claims answer holds.
GOAL_RESULT_BY_TOKEN = {**RESULT_BY_TOKEN, "goal_unclear": reading_wording.RESULT_GOAL_UNCLEAR}

# Rule 6: the goal and each outcome line, each naming itself, never blended.
# The reply schema is keyed on these, so there is no field a blended judgement
# could arrive in. Up to six lines, per item 3 of the checklist ruling in
# `docs/design-reading-a-session.md` ("your intent is a drafted goal and a
# checklist").
CONSTRAINT_GOAL = "goal"
# The single expected output a reading asked before the checklist. No reading
# is asked it now; it is the key a reading stored then still carries, which
# `annotation_records._assessment` reads back as `line_1`.
CONSTRAINT_OUTPUT = "output"
# What the agent claims about the state of the work, asked beside the intent
# and independent of it, on a reader's press that carries the agent's messages
# (owner, 2026-10-04; `_claims_rule` cites the ruling).
CONSTRAINT_CLAIMS = "claims"
MAX_OUTCOME_LINES = 6
_OUTCOME_LINE = re.compile(r"line_([1-9][0-9]*)")

# The intent share keeps its 12,800-byte floor for Analyze's smallest prompt
# (`settings.ANALYZE_PROMPT_MIN_BYTES`, 16 KiB), where a quarter of the budget
# would leave the goal and lines 4,096 bytes; the unasked lane never sends
# outcome lines. With a 1,000-character goal and six 800-character lines, the widest UTF-8
# header measures 26,081 bytes non-final and 25,900 final with the claims question.
# It exceeds that floor; an Analyze press gives it a quarter of its prompt
# budget (131,072 at the 524,288 default). Lines that do not fit go unasked with
# WHY_LINES_NO_ROOM; they are never clipped to squeeze into the header.
# The reply cap: eight answers with twelve four-digit citations and a
# 240-character detail each measure 4,751 bytes compact and 5,664 indented in
# raw two-byte UTF-8, and a
# cut reply keeps every complete answer (`_members`), so the headroom is not
# the only guard.
INTENT_SHARE_BYTES = 12_800
REPLY_CAP_BYTES = 8_192
# How far under the cap a reply may come back and still count as cut: the
# exec layer strips trailing whitespace, and an indented reply cut inside its
# indentation loses that run.
REPLY_CUT_SLACK_BYTES = 64


def outcome_line(k: int) -> str:
    """The constraint name of the k-th outcome line, counting from 1."""
    return f"line_{k}"


def is_outcome_line(name: str) -> bool:
    """Whether this constraint is about the deliverable, which rule 7 keys on."""
    match = _OUTCOME_LINE.fullmatch(name)
    return name == CONSTRAINT_OUTPUT or bool(
        match and 1 <= int(match.group(1)) <= MAX_OUTCOME_LINES
    )


def constraints_for(lines: Sequence[str], *, claims: bool = False) -> tuple[str, ...]:
    """Every constraint a reading of these lines names: the goal first, the claims last."""
    return (
        CONSTRAINT_GOAL,
        *(outcome_line(k) for k in range(1, len(lines) + 1)),
        *((CONSTRAINT_CLAIMS,) if claims else ()),
    )


# A published agent message title's own bound (`message_events` cuts the first
# sentence at 112), held again where a claim is quoted, so a fact from
# elsewhere cannot widen the line it is quoted in.
CLAIM_TITLE_CAP_CHARS = 112


def claim_title(fact: Mapping[str, Any]) -> str:
    """An agent message as a claim is quoted: its published title, never its words."""
    return redaction_rows.safe_text(fact.get("summary"), CLAIM_TITLE_CAP_CHARS).strip()


def result_for(name: str, token: str) -> str | None:
    """The result a reply's token names on this constraint, or None outside its set."""
    table = (
        CLAIMS_RESULT_BY_TOKEN
        if name == CONSTRAINT_CLAIMS
        else GOAL_RESULT_BY_TOKEN
        if name == CONSTRAINT_GOAL
        else RESULT_BY_TOKEN
    )
    return table.get(token.strip().casefold())


def token_for(result: Any) -> str:
    """The reply token a stored result reads back as, or "" for none."""
    return next(
        (t for t, r in {**GOAL_RESULT_BY_TOKEN, **CLAIMS_RESULT_BY_TOKEN}.items() if r == result),
        "",
    )


def outcome_lines(revision: Mapping[str, Any]) -> tuple[str, ...]:
    """A revision's outcome lines as text, reading a single legacy output as line 1.

    A revision stored before the checklist, and the scorer's yardstick, carry
    `output`; `lines` wins where both are present, as it does in the store.
    """
    raw = revision.get("lines")
    if isinstance(raw, (list, tuple)):
        texts = [item.get("text") if isinstance(item, dict) else item for item in raw]
    else:
        texts = [revision.get("output")]
    return tuple(text for text in texts if isinstance(text, str) and text.strip())[
        :MAX_OUTCOME_LINES
    ]


# The `next*` names in these comments are the previous page's functions. Its script parts were
# removed with the retired study; the React page carries the rules under `frontend/src/`.
#
# The published shape, spelt once. The React page carries the same two tuples, and
# the vocabulary fixture (`frontend/test/fixtures/vocabulary.json`, generated by
# `scripts/regen_client_fixtures.py`) pins them on both sides, because the measured
# failure here is a producer and a renderer disagreeing about a key name and
# neither one noticing.
# `chosen-prompt` is one of the reader's own prompts picked from the observed
# record (`annotation_prompts.prompt_choices`, owner ruling Q7, 2026-10-01): adopted
# words like the other two, keyed on their own time. The page spells the same
# three, held equal to this tuple by the same vocabulary fixture.
PROMPT_CHOSEN = records.PROMPT_CHOSEN
# `session-goal` is the goal a Claude Code session states itself with `/goal`
# (`session_goals.session_goal`). The reader typed that command, so it is adopted words like the
# others, keyed on the moment the command ran; it is not a person's message in the observed
# record, so `adopted_prompt` finds no source fact and the reading falls back to the clip it
# already reads for any prompt it cannot find (`GOAL_SOURCE_GONE`).
SESSION_GOAL = records.SESSION_GOAL
# Spelt once in `records`, which `history` and `frozen_facts` already import, because
# neither may import this module (the reviewed import allowlist). A literal copy of this tuple
# in each is how a new source would stay missing from a window baseline.
PROMPT_SOURCES = records.PROMPT_SOURCES

ASSESSMENT_KEYS = (
    "goal_source",
    "goal_source_at",
    "revision_read",
    "revision_read_at",
    "window_start",
    "read_at",
    "stamp",
    "cutoff",
    "scope",
    "scope_text",
    "ended_at_read",
    "evidence_through",
    "snapshot_through",
    "coverage",
    "goal_verdict",
    "ci",
    "criteria",
)
CRITERION_KEYS = ("result", "cites", "detail", "clause", "why", "lean")

# Which way an unsettled goal or outcome line leans, when the model said so beside its own
# `unverifiable`: the reply's two tokens, kept as given. A lean is never a verdict. It sets no
# level, pill, footer, Steer back, earlier departure, notification or unasked check, and it is
# kept only on a goal or outcome line the model itself left unverifiable and no guard demoted
# (`_lean_kept`). Absent, never empty, where there is none, so a reading stored before it reads
# back unchanged. The owner ruling of 2026-12-01:
# docs/design-reading-a-session.md#owner-ruling-2026-12-01-a-tentative-lean-beside-cant-tell
LEAN_DEPARTURE = "departure"
LEAN_CONSISTENT = "consistent"
LEAN_TOKENS = (LEAN_DEPARTURE, LEAN_CONSISTENT)

# Rule 7 turns on who wrote an evidence entry, so the answer is a closed
# set rather than a truthy check. `derived` is the third value and it is the
# one the page did not have: an observer snapshot is Compass's own paraphrase
# of the session, and counting it as the agent's account overstates it while
# counting it as a person's words overstates it much further.
AUTHOR_PERSON = "person"
AUTHOR_AGENT = "agent"
AUTHOR_DERIVED = "derived"

# A user message whose raw text matches a correction the reader copied from Compass
# (`copied_corrections`, DRC-4678) carries this flag, and its session row lists it under
# `COPIED_PROMPTS`. It is Compass's words, so it is `derived` here, and adoption and the
# later-direction floor read the same mark: item 9 of the ruling `copied_corrections` cites
# makes the three one rule.
COPIED_FLAG = "copied"
COPIED_PROMPTS = "copied_prompts"
# What the agent ran and said inside a turn the reader's typed Compass command opened
# (`compass_turns`) carries this flag: Full activity lists it, and no reader of evidence takes it.
COMPASS_TURN_FLAG = "compass_turn"
# Which of the row's prompt fields quote a recognised message, on that message's entry:
# `"instruction"`, `"first_prompt"`, or both. `copied_corrections.attach` decides it by fact id, so
# a message the reader typed in the same second as a paste stays theirs.
QUOTED_AS = "quoted_as"

# Which cited entries may carry a verdict about a deliverable. rule 7
# keyed this on WHO wrote an entry, and the captain amended it on 2026-09-10
# after seven adversaries showed the coded rule inverted its own reason: the
# reason is "self-report is not evidence of a deliverable", and a request is
# not evidence of one either. Keyed on authorship, citing the reader's OWN
# words licensed `consistent with the evidence read` about their deliverable,
# while citing the actual work result demoted. The test is now whether an
# entry DEMONSTRATES work, not who typed it.
#
# This only ever narrows what may be said, so it cannot create a reassurance
# that was not already reachable.
#
# Per harness, because a type means different things on different harnesses:
# `result` is Pi's and OMP's demonstrated work result, and on Codex it is the agent's own
# final answer (`semantic_history._final_output_events`), which is self-report:
# never the agent's own final answer on Claude Code or Codex; on Pi and OMP the
# harness publishes its result as work.
# Keyed on the type alone, removing the harness gate let that final answer pose
# Expected Output and carry a `consistent` (review, 2026-09-24). Held equal to
# the React page's copy, pinned by the vocabulary fixture.
#
# Since the owner's ruling of 2026-10-03 the agent's own account is evidence
# too, so one of its messages may carry an outcome-line verdict
# (`_rests_on_nothing`) without being work; `bears_on_output` cites the ruling.
# This table still says what is work, which the drift floor and a check-backed
# verdict read.
WORK_EVIDENCE_BY_HARNESS = {
    "pi": frozenset({"work_result", "result"}),
    "omp": frozenset({"work_result", "result"}),
    "claude": frozenset({"tool_report"}),
    "codex": frozenset({"tool_report"}),
}

# The checks a Claude Code session ran and the files it wrote, as
# `claude_checks` publishes them into the observed record. The reading counts
# them as work on Claude Code (`WORK_EVIDENCE_BY_HARNESS`), and
# `build_ledger` admits them only when the press carries a tool-output grant
# for a named destination (item 7 of the ruling `build_ledger` cites).
TOOL_REPORT_TYPE = "tool_report"
CHECK_SUBJECT = "check"
RESULT_FAILED = "failed"
RESULT_PASSED = "passed"
# What the model reads beside a check, from the fact's own result and where it
# came from. The same words as the React page's check-result table, pinned by the
# vocabulary fixture, so the row a reader sees and the row the model read say the
# same thing.
CHECK_RESULT_WORDS = {
    "failed flag": "failed, as the tool reported",
    "passed flag": "passed, as the tool reported",
    "failed summary": "failed, per its summary line",
    "passed summary": "passed, per its summary line",
    "failed marker": "failed, per a failure line in its output",
    # `shell_calls._chain_passes`: a later check in its `&&` chain is shown to have run.
    "passed chain": "passed, since a later check in its && chain ran",
}
CHECK_NOT_RECORDED = "ran, result not recorded"
CHECK_EARLIER_FAILED = "an earlier run failed"
# The tool's own result words, as the row the model read carries them. Owner
# ruling, 2026-09-24: under a consistent that rests on a check passing item 8
# they are the tool's report, not the model stating that the work landed.
CHECK_REPORT_WORDS = frozenset({"passed", "passes", "passing"})
CHECK_BEFORE_LAST_CHANGE = "before the last change"
# Said of a check that counted only because the reader listed its command for the project.
CHECK_LISTED_BY_READER = "counted because you listed it"
PATH_WRITTEN = "file written"
# Two more subjects of a tool report, read from Claude Code's structured records only (owner,
# 2026-10-23):
# [DEC-23](docs/design-reading-a-session.md#amended-2026-10-23-owner-pr-and-skill-facts)
PR_SUBJECT = "pr"
SKILL_SUBJECT = "skill"
# [DEC-26](docs/design-reading-a-session.md#amended-2026-12-16-owner-helper-run-counts)
HELPER_SUBJECT = "helper"
DONE_SUBJECTS = (PR_SUBJECT, SKILL_SUBJECT)
PR_CREATED = "pull request created"
# A pull request's CI check, read from GitHub on the press and not recorded in the session, so it is
# no tool report: its own fact type, which `build_ledger` lists whatever the tool-output grant says.
# [DEC-30](docs/design-reading-a-session.md#dec-30-compass-may-read-a-pull-requests-ci-state-when-the-reader-presses-analyze)  # noqa: E501
CI_CHECK_TYPE = ci_read.FACT_TYPE
# Not `CI_SUBJECT`: that is the command tiers' `ci_command`, a CI poll the session itself ran. A
# check GitHub reported on the press is a different subject with different rights (see
# CONSUMER_SUBJECTS).
CI_CHECK_SUBJECT = ci_read.FACT_SUBJECT
CI_RESULT_PASSED = "passed"
CI_RESULT_FAILED = "failed"
SKILL_USED = "skill used"
# Priority inside the byte bound, after the reader's own messages: the tool
# report ruling's item 4 order as amended on 2026-10-04, so a pass is never
# chosen over a failure, and a run with no recorded result, which carries no
# verdict, never over a pass or a write.
WRITE_SUBJECT = "write"
_WRITE_PRIORITY = 3
_CHECK_PRIORITY = {RESULT_FAILED: 1, RESULT_PASSED: 2, "not-recorded": 4}
# Tier 3 reserves room after everything else a record holds but the agent's messages: it never
# displaces the reader's words, a check, a write, a pull request, a skill or a tier 2 CI read.
# A command that failed and could fail ranks ahead of the commands that passed, so a bound full of
# commands keeps the failures a departure rests on.
_COMMAND_FAILED_PRIORITY = 5
_COMMAND_PRIORITY = 6
_AGENT_MESSAGE_PRIORITY = 7
# Two more subjects, apart from `check` (never reusing it): a CI read that carries an exit status
# (tier 2) and any other command (tier 3):
# [DEC-29](docs/design-reading-a-session.md#dec-29-a-commands-result-is-evidence-by-tier-and-a-command-that-cannot-fail-never-passes)  # noqa: E501
COMMAND_SUBJECT = "command"
CI_SUBJECT = "ci_command"
# The subjects whose fact carries a recorded exit status.
RESULT_SUBJECTS = frozenset({CHECK_SUBJECT, COMMAND_SUBJECT, CI_SUBJECT})
COMMAND_RESULT_WORDS = {
    "passed flag": "exited 0; Compass does not know what it checks",
    "failed flag": "exited non-zero; Compass does not know what it checks",
}
COMMAND_NOT_RECORDED = "ran, exit status not recorded"
# Each consumer admits a subject from this table and from nowhere else, so a subject added later
# reaches none of them until someone names it here. `test_subject_consumers` runs every subject
# through every consumer and holds each consumer to its row. A check GitHub reported on the press
# (`CI_CHECK_TYPE`, subject `CI_CHECK_SUBJECT`) is no tool report and is read by its type in
# `build_ledger`, `check_supports`, `levels` and the goal-verdict test, so it has no row here.
CONSUMER_SUBJECTS: dict[str, frozenset[str]] = {
    # The `work` stamp on a ledger row, which the drift floor and a check-backed verdict read.
    "work_floor": frozenset({CHECK_SUBJECT, "write", *DONE_SUBJECTS, COMMAND_SUBJECT, CI_SUBJECT}),
    # Which cited entry may carry a verdict.
    "check_supports": frozenset(
        {CHECK_SUBJECT, "write", *DONE_SUBJECTS, COMMAND_SUBJECT, CI_SUBJECT}
    ),
    # The model-free level: a tier 3 command only blocks the floor, since its own call is a
    # changing command and so can never show a later pass unchanged.
    "live_level": frozenset({CHECK_SUBJECT, "write", COMMAND_SUBJECT, CI_SUBJECT}),
    # The stored reading's level: a failed CI read counts as a failed check does. A tier 3 command
    # is the live level's blocker alone, since nothing there judges whether it mattered.
    "analysis_level": frozenset({CHECK_SUBJECT, CI_SUBJECT}),
    "monitor_turn": frozenset({CHECK_SUBJECT, "write", COMMAND_SUBJECT, CI_SUBJECT}),
    # Keyword overlap decides what a command covers there, and the command tiers ruling rejects
    # that for a command whose purpose Compass does not know.
    "goal_verdict": frozenset({CHECK_SUBJECT, "write", "pr"}),
    # The history store keeps no tool report at all. The unasked lane reads a failed result of
    # these three subjects and nothing else; `_listed` holds it to failures.
    "history": frozenset(),
    "unasked_ledger": RESULT_SUBJECTS,
}


def admits(consumer: str, subject: object) -> bool:
    """Whether this consumer reads facts of this subject."""
    return subject in CONSUMER_SUBJECTS.get(consumer, frozenset())


_STATUS_FORCED = re.compile(r"(?:\|\||;)\s*(?:true|:|exit\s+0)\s*$")


_PROMPT_SUCCESS = "exited 0; assess effect, checks unknown"


def _command_summary(entry: Mapping[str, Any]) -> str:
    # Only ledger rows have an appended result. A source argument can itself contain " (".
    line = str(entry.get("summary") or "").strip()
    if "id" in entry and line.endswith(")"):
        command, separator, status = line[:-1].rpartition(" (")
        if separator and any(
            status == label or status.startswith(label + "; ")
            for label in (*COMMAND_RESULT_WORDS.values(), COMMAND_NOT_RECORDED, _PROMPT_SUCCESS)
        ):
            return command
    return line


def read_only_report(entry: Mapping[str, Any]) -> bool:
    return command_reads.read_only_report(entry, _command_summary(entry))


def cannot_fail(entry: Mapping[str, Any]) -> bool:
    """A bound CI result keeps its own rules. An old read never proves an outcome."""
    if entry.get("subject") == CHECK_SUBJECT:
        return entry.get("cannot_fail") is True or read_only_report(entry)
    if entry.get("subject") not in (COMMAND_SUBJECT, CI_SUBJECT):
        return False
    flag = entry.get("cannot_fail")
    if flag is True or read_only_report(entry):
        return True
    if flag is False or entry.get("subject") == CI_SUBJECT:
        return False
    line = _command_summary(entry)
    return bool(
        _STATUS_FORCED.search(line) or command_reads.always_zero(command_reads.summary_words(line))
    )


@dataclass(frozen=True)
class ToolOutput:
    """What one press may carry of a Claude Code session's checks.

    Built only by the reading route, after it re-read a grant for exactly this
    destination. `destination` empty means the build could not name where the
    provider sends it, so nothing of it is sent and the reading says so.
    `tails` maps a check's record id to its redacted output tail, carried at
    press time and into the prompt only: never onto the published fact, a row
    or history.
    """

    destination: str
    label: str
    tails: Mapping[str, str] = field(default_factory=dict)
    # (record id, check line) for each check whose latest run a later command
    # may have changed files after: in the same call after it, or in a later
    # call. Read at the press with the tails.
    changed_after: frozenset[tuple[str, str]] = frozenset()
    read_incomplete: frozenset[tuple[str, str]] = frozenset()
    # False when a destination was named and the grant was gone by the time
    # the reading ran, so the cutoff says which of the two kept checks back.
    allowed: bool = True
    # (record id, title, time) of each latest passing check and written path,
    # read at the press and never sent or stored; `produce` keeps those its
    # prompt did not carry.
    passes_and_writes: tuple[tuple[str, str, float], ...] = ()
    # (path, time, "deleted" or "moved") of the latest removal of each path the
    # shell took away, read at the press for testing a harness verdict. Never
    # sent to a model and never stored except as the one file a dispute names.
    removals: tuple[tuple[str, float, str], ...] = ()
    # Every value a shell call's command line masked, read at the press. It
    # scrubs the explanation a reading stores and goes no further.
    masked_values: frozenset[str] = frozenset()
    # True when the press dropped the oldest masked values past its bound: the scrub of a stored
    # explanation is then partial, and the explanation is not stored (fail closed).
    masked_values_partial: bool = False
    # (record id, check line) to the output tail the one check that call ran owns, read at the
    # press to find the text a harness verdict quotes. Searched and dropped: it is never sent to a
    # model, stored or published, so a missing grant does not blind that test either.
    quotable: Mapping[tuple[str, str], str] = field(default_factory=dict)


def result_in_scope(result: Any, scope: Any) -> bool:
    """Unfinished work can be assessed only at a recorded non-final scope."""
    return result != reading_wording.RESULT_NOT_REACHED or scope in (
        reading_wording.SCOPE_LAST_TURN,
        reading_wording.SCOPE_MID_FLIGHT,
    )


def _scoped_result(name: str, token: str, scope: str) -> str | None:
    result = result_for(name, token)
    return result if result_in_scope(result, scope) else None


# How much of one ledger entry's summary the prompt carries. A menu row is a
# handle for the model to cite, not the evidence itself, and a long summary
# crowds out entries that would otherwise fit.
LEDGER_SUMMARY_CAP_CHARS = 180
# A person's message is the request itself rather than a handle, so it is read whole up to
# `record_text.READER_WORDS_CAP_CHARS`: its first sentence dropped the point of a measured
# correction. Its amendment, in the reading design doc:
# docs/design-reading-a-session.md#amended-2026-10-01-a-reading-sees-the-readers-whole-message
LEDGER_WORDS_CAP_CHARS = 1_000
# The fact field holding those words, which the message readers write on a user message only.
WORDS_FIELD = "reader_words"
# The prompt bytes the words may take, as a divisor of the budget: half. Entries are chosen by
# their summaries first, exactly as before the words existed, and the words replace summaries
# only in what is left and inside this share. Review measured the alternative, words chosen
# first: fourteen long messages pushed a failed check out with budget unused, and five CJK ones
# every check, because the cap counts characters and the budget bytes.
WORDS_SHARE_DIVISOR = 2
# The agent's messages whole (owner ruling, 2026-10-03), under the same cap as the reader's and
# a share of their own, a quarter, spent only after the reader's words: never in place of an
# entry, and never in place of a reader's message read whole. The fact field
# `message_events` writes them in, on an agent message only.
AGENT_WORDS_FIELD = "agent_words"
AGENT_WORDS_SHARE_DIVISOR = 4
# The part of the prompt the agent messages that closed a turn may take before the newest ones do.
ANCHOR_SHARE_DIVISOR = 8
# An agent message's type: what the agent said, as `message_events` publishes it on Claude Code.
AGENT_MESSAGE_TYPE = "agent_message"
# How much of the cutoff sentence the store keeps. It was the annotation text
# cap, 240, and the counted sentence alone runs to about 180, so the clauses
# saying the checks were not sent, or had no room, were cut off in the store
# (review, 2026-09-24). Composed by the code from counts, never model prose.
# The newest-final fallback clause and the largest accepted command counts, said as
# floors ("at least" twice), raised the measured worst case to 843 characters. The helper
# clause at its largest counts, and the wording of a stage's unshown result (#1411), raise it
# to 1,066. With work results, the outcome note and unsent checks the large-count fixture
# reaches 1,483 bytes. Leave room for the other entry kinds in the mix.
CUTOFF_CAP_CHARS = records.CUTOFF_CAP_CHARS


class LedgerEntry(TypedDict):
    """One citable entry, as both the prompt and the resolver see it.

    `id` is the fact id the page also holds, so a citation resolves against the
    same list the reader is looking at. The model never sees this field --
    it cites an index -- and that is what stops it inventing one.
    """

    id: str
    type: str
    by: str
    summary: str
    at: float
    author: str
    source: str
    # A `tool_report` row's own fields, which the resolver needs and the model
    # reads only through the composed summary. Absent on every other row.
    subject: NotRequired[str]
    result: NotRequired[str]
    stale: NotRequired[bool]
    written_after: NotRequired[bool]
    earlier_failed: NotRequired[bool]
    # When each earlier run of this command with no recorded result was called, oldest first, on a
    # run that has one: what `_ran_unrecorded_before` reads for a claim made after any of them.
    earlier_unrecorded_ats: NotRequired[list[float]]
    changed_after: NotRequired[bool]
    created_artifact: NotRequired[bool]
    creation_reversal: NotRequired[str]
    read_incomplete: NotRequired[bool]
    # When a check's result arrived, where one did (DRC-4702).
    result_at: NotRequired[float]
    # A command whose exit status says nothing about it, set by `build_ledger`.
    cannot_fail: NotRequired[bool]
    output_redirected: NotRequired[bool]
    multiline_sed_write: NotRequired[bool]
    tail: NotRequired[str]
    # A person's message whole, which the prompt sends in place of the summary
    # only inside `WORDS_SHARE_DIVISOR`'s share. Absent on every other row.
    words: NotRequired[str]
    # An agent message whole, sent in place of its summary only inside
    # `AGENT_WORDS_SHARE_DIVISOR`'s share. Absent on every other row.
    agent_words: NotRequired[str]
    agent_excerpt: NotRequired[str]
    words_excerpt: NotRequired[str]
    text_read: NotRequired[int]
    text_total: NotRequired[int]
    # Whether this entry demonstrates work on its session's harness, stamped by
    # `build_ledger` from `WORK_EVIDENCE_BY_HARNESS`.
    work: NotRequired[bool]
    # A CI check's own field: whether this check may carry a verdict (the pull request's head is
    # the session folder's HEAD, and a pass needs every check that counts to be in and green).
    ci_counts: NotRequired[bool]


@dataclass(frozen=True)
class Selection:
    """Exactly the entries one prompt carried, in the order it numbered them.

    A handle rather than a bare tuple, on purpose. `resolve` numbers whatever it
    is given from 1, and the ledger and the selected slice are the same tuple
    type, so a caller confusing the two produced citations that resolved to the
    wrong entries -- fully rule-3 compliant, and a departure against an entry
    the model never saw (DRC-4544 item 1). The prompt renderers (`build_prompt`
    and `reading_passes`) construct it from their actual numbered rows.
    """

    entries: tuple[LedgerEntry, ...]
    # Failed checks the budget left out. The model never saw them, so a
    # `consistent` on an outcome line cannot rest on its silence about them.
    unread_failures: tuple[LedgerEntry, ...] = ()
    # Every check the budget left out, failed or not.
    unread_checks: tuple[LedgerEntry, ...] = ()
    # Whether the prompt this selection came from posed the outcome lines, set by
    # `build_prompt` from the header it actually used, so `resolve` never
    # re-derives it. A hand-built selection (tests) takes it from its entries.
    asked_output: bool | None = None
    # The outcome lines as `build_prompt` numbered them, posed or not, so the
    # answers are read and resolved against the same numbering the prompt used.
    lines: tuple[str, ...] = ()
    lines_no_room: bool = False
    # Whether the session's record holds a check failing inside the window
    # that the ledger never carried: no grant sent it. `produce` sets it from
    # the facts; the checks the ledger did carry are read from the fields above.
    record_failed: bool = False
    # Whether the prompt posed the claims question: only where it carried one
    # of the agent's messages. A hand-built selection leaves it unasked.
    asked_claims: bool = False
    # Whether the Goal went to the model as the adopted prompt's whole words
    # rather than the goal box's clip (`build_prompt`'s `goal_words`).
    goal_whole: bool = False
    # Whether the session's record holds checks the prompt did not carry for
    # want of a grant or a named destination: `produce` sets it, as it sets
    # `record_failed`. With `unread_checks`, what keeps a claim from reading as
    # not shown by a record that was never read whole.
    checks_unsent: bool = False
    # When each pass or write inside the window that the prompt did not carry
    # arrived (`_left_out`): a part of the record never read, as an entry with
    # no room is.
    unlisted: tuple[float, ...] = ()
    # What became of the newest recorded final reply, set by `build_prompt` only where its
    # lookup named a selected row: "whole" (read whole in place of its excerpt), "unfit" (the
    # row could not hold it, so the excerpt stayed) or "unavailable" (the source could not
    # prove one). Never the words, which the prompt alone carries.
    newest_final: str | None = None
    # Whether the prompt carried every agent message in the ledger whole, none as an excerpt and
    # none left out: only then can "it did not tell you" rest on what the agent said. Set by
    # `build_prompt` from what it printed, never from the ledger alone:
    # [DEC-23](docs/design-reading-a-session.md#amended-2026-11-01-owner-a-line-about-what-the-agent-tells-you-rests-on-its-message)  # noqa: E501
    agent_words_whole: bool = False
    # Requested measurement only, from the actual rendering step, never source text.
    diagnostic: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        if self.asked_output is None:
            object.__setattr__(
                self, "asked_output", any(bears_on_output(entry) for entry in self.entries)
            )

    def by_index(self) -> dict[int, LedgerEntry]:
        """Menu number to entry, exactly as the prompt printed them."""
        return dict(enumerate(self.entries, start=1))


class Criterion(TypedDict):
    """One constraint's result, as published.

    `result` is absent, not empty, when the model said nothing usable. That is
    rule 2's fallback made structural, and it is a different fact from
    `not verifiable from available evidence`: one says the reading could not be
    read, the other says the evidence does not support a verdict.

    `why` is one of `WHY_TOKENS` and names which rule left the row without a
    verdict, so the stored reading means the same thing when it is re-read
    under a build whose harness table has moved. `WHY_STANDS` when the result
    is the model's own.

    `lean` is one of `LEAN_TOKENS`, present only beside a `not verifiable` result the model gave
    itself on the goal or an outcome line and no rule demoted (`_lean_kept`).
    """

    result: NotRequired[str]
    cites: tuple[str, ...]
    detail: str
    clause: str
    why: str
    lean: NotRequired[str]


class GoalVerdictCheck(TypedDict):
    """What the record said to the harness's claim that a `/goal` is met.

    `at` is the verdict's own time, so the page can tell a check of the verdict it shows from one
    of an earlier verdict. `check` and `why` are closed tokens the page maps to its own sentences,
    as `Criterion.why` is: no producer prose reaches the card through this field.
    """

    at: float
    check: str
    why: str
    cites: tuple[str, ...]
    path: NotRequired[str]
    changed_at: NotRequired[float]
    quoted: NotRequired[int]


class Assessment(TypedDict):
    """A whole reading, as published.

    `total=True` on purpose: a producer writing `revisionRead` is then a
    `mypy --strict` error at the construction site rather than a silent absence
    at render time. The measured failure this closes is that the renderer reads
    snake_case `source.revision_read` and derives its stale-revision warning
    from it, so a camelCase key yields no warning plus every criterion
    captioned with today's typed words under a reading of an older revision.
    """

    goal_source: NotRequired[str]
    goal_source_at: NotRequired[float]
    revision_read: int
    # When that revision was typed, carried on the reading rather than derived
    # from the store. Past the revision cap the read revision is evicted and
    # `revisions` has no `at` left to find, so a disclosure that searched the
    # store would go blank exactly where a historical reading needs it. The
    # reading already carries its own clause text through that eviction; the
    # time travels the same way. `None` on a reading written before this field.
    revision_read_at: float | None
    # Where the evidence window opened, carried for `revision_read_at`'s reason,
    # so the page applies the window the producer applied. `None` on a reading
    # written before this field, and the page then derives it as it used to.
    window_start: float | None
    # Missing on legacy records: a clock-only display stamp cannot establish age.
    read_at: float | None
    stamp: str
    cutoff: str
    scope: str
    scope_text: str
    ended_at_read: float | None
    # The newest time on any fact naming the session when it was read,
    # including entries the prompt had no room for or was not allowed to send,
    # so a later entry is new work rather than one the budget left out. None
    # on a reading stored before the field, and where no entry carried a
    # usable time (item 6 of the ruling `MAX_OUTCOME_LINES` cites).
    evidence_through: float | None
    snapshot_through: NotRequired[float]
    coverage: NotRequired[dict[str, Any] | None]
    # Compass's test of the harness's own "goal met" verdict, present only where the session holds
    # one. Beside the criteria and never among them, so it cannot move a level.
    goal_verdict: NotRequired[GoalVerdictCheck]
    # What the press read of the bound pull request's CI checks from GitHub, as `ci_read.read`
    # stores it, and absent where no pull request was bound or the reader turned the read off.
    ci: NotRequired[dict[str, Any]]
    criteria: dict[str, Criterion]


def _number(value: Any) -> float | None:
    """A finite number, or nothing. The previous page's `nextNumber`, spelt in Python.

    Truthiness is not the same test and the difference is reachable: a string,
    a list, a bool and a NaN are all truthy, and one of them reaching
    `end_kind` published a session as ended on a stamp that was not one.
    `isinstance(True, int)` is true in Python, so bools are refused first.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def author_of(fact: Mapping[str, Any]) -> str:
    """Who wrote this evidence entry: a person, the agent, or Compass itself.

    The person side is a closed set, because a truthy check would count every
    unfamiliar type as a person's words. The derived side is keyed on the fact
    type rather than on the `model-derived` prefix: all three observer actor
    claims are Compass's paraphrase, and matching the prefix alone counts the
    deterministic and unrecorded ones as the agent's own account.

    Since the rule 7 amendment of 2026-09-10 it does not decide alone what may
    be said about a deliverable: `demonstrates_work` does, and since the owner's
    ruling of 2026-10-03 one of the agent's messages may carry that verdict too. It
    still decides whether a verdict rests on nothing but this board quoting
    itself, and it is what the cutoff sentence counts.
    """
    fact_type = str(fact.get("type") or "")
    if fact_type == "user_message":
        return AUTHOR_DERIVED if fact.get(COPIED_FLAG) is True else AUTHOR_PERSON
    if fact_type == "gate_decision" and str(fact.get("by") or "").startswith("person:"):
        return AUTHOR_PERSON
    if fact_type == "observer_snapshot":
        return AUTHOR_DERIVED
    return AUTHOR_AGENT


def answers_agent_question(fact: Mapping[str, Any]) -> bool:
    """Whether this entry is the reader's answer to the agent's own question.

    Read from the structured `evidence.source` the collector stamps, never from a display string.
    """
    evidence = fact.get("evidence")
    return isinstance(evidence, Mapping) and evidence.get("source") == message_records.ANSWER_SOURCE


def replayed_helper(row: Mapping[str, Any], key: str, returned: Any) -> bool:
    """The saved line and evidence window must still describe this return."""
    saved = row.get("annotation_assessment")
    if (
        not key
        or not isinstance(saved, dict)
        or saved.get("revision_read") != row.get("annotation_revision")
    ):
        return False
    criterion = records.as_dict(records.as_dict(saved.get("criteria")).get(key))
    end = valid_prompt_time(saved.get("read_at"))
    through = valid_prompt_time(saved.get("evidence_through"))
    at = valid_prompt_time(returned)
    return bool(
        at
        and end
        and at <= end
        and (through is None or at <= through)
        and criterion.get("clause") == row.get("annotation_" + key)
    )


def saved_citations(row: dict[str, Any]) -> set[str]:
    assessment = records.as_dict(row.get("annotation_assessment"))
    criteria = records.as_dict(assessment.get("criteria"))
    priors = row.get("annotation_prior_departures") or ()
    return {
        key
        for criterion in (*criteria.values(), *(item["criterion"] for item in priors))
        # A recorded-write departure cites only writes. Polling it must not
        # reopen a transcript to search for a reader message.
        if criterion.get("why") != reading_wording.WHY_RECORDED_WRITE
        for key in criterion.get("cites", ())
    }


def resolve_citations(row: dict[str, Any], aliases: dict[str, dict[str, Any] | None]) -> None:
    """Translate only the published copies. The next append can invalidate an old citation."""

    def resolved(criterion: dict[str, Any]) -> dict[str, Any]:
        cites = []
        for key in criterion.get("cites", ()):
            if key not in aliases:
                cites.append(key)
            elif fact := aliases[key]:
                cites.append(fact["fact_id"])
        return {**criterion, "cites": cites}

    assessment = row.get("annotation_assessment")
    if assessment:
        row["annotation_assessment"] = {
            **assessment,
            "criteria": {key: resolved(value) for key, value in assessment["criteria"].items()},
        }
    if priors := row.get("annotation_prior_departures"):
        row["annotation_prior_departures"] = [
            {**item, "criterion": resolved(item["criterion"])} for item in priors
        ]


def resolved_direction(
    key: str, at: float, aliases: Mapping[str, dict[str, Any] | None]
) -> str | None:
    """A stored review or copy must agree on time as well as identity."""
    if key not in aliases:
        return key
    fact = aliases[key]
    return str(fact["fact_id"]) if fact and fact["at"] == at else None


def resolve_reviews(row: dict[str, Any], aliases: Mapping[str, dict[str, Any] | None]) -> None:
    reviewed = row.get("annotation_settled_facts")
    if not reviewed:
        return
    # Press evidence captured alongside an old receipt still names its old key.
    # Keep that spelling only when the same source proved it unambiguous.
    pairs = []
    for key, at in reviewed:
        current = resolved_direction(key, at, aliases)
        if current:
            pairs.append([key, at])
            if current != key:
                pairs.append([current, at])
    row["annotation_settled_facts"] = pairs


def settlement(row: Mapping[str, Any], through: Any = None, *, prefix: str = "annotation_") -> Any:
    """Resolve the receipt once. A revision change invalidates its membership."""
    revision = row.get(prefix + "settled_revision")
    if revision is not None and revision != row.get(prefix + "revision"):
        return None
    reviewed = row.get(prefix + "settled_facts")
    cutoff = valid_prompt_time(row.get(prefix + "settled_through"))
    if reviewed is None:
        return max(cutoff or 0, valid_prompt_time(through) or 0) or None
    if not revision or not isinstance(reviewed, list) or not cutoff:
        return None
    # Fact ids are strings. Reserve None for the older receipt's exclusive boundary.
    receipt: dict[str | None, float] = {
        pair[0]: pair[1]
        for pair in reviewed
        if isinstance(pair, list)
        and len(pair) == 2
        and isinstance(pair[0], str)
        and valid_prompt_time(pair[1])
        and pair[1] <= cutoff
    }
    before = valid_prompt_time(row.get(prefix + "settled_before"))
    if before and before <= cutoff:
        receipt[None] = before
    return receipt


def direction_kept(key: Any, at: float, settled: Any) -> bool:
    if not isinstance(key, str) or not key.strip():
        return False
    if isinstance(settled, dict):
        return settled.get(key) == at or at < settled.get(None, 0)
    # A legacy time cannot disambiguate the last tick.
    return at < (valid_prompt_time(settled) or 0)


def unsettled_direction(
    fact: Mapping[str, Any], *, floor: Any, settled: Any = None, until: Any = None
) -> bool:
    """A person's direction after the baseline, still open at the reading's cutoff.

    Both the correction and the Drift card use this rule, including person-authored gate
    decisions and the exclusion of a correction copied from Compass. Keep covers only reviewed
    identities. A reading includes directions at its timestamp. An answer to the agent's own
    question is the reader's words and no direction to settle; the page's `laterDirections`
    excludes it too.
    """
    # [an answer is not a later direction](docs/design-reading-a-session.md#amended-2026-12-14-owner-an-answer-to-the-agents-question-is-not-a-later-direction)  # noqa: E501
    start = _number(floor)
    at = _number(fact.get("at"))
    stopped = _number(until)
    return (
        author_of(fact) == AUTHOR_PERSON
        and not answers_agent_question(fact)
        and start is not None
        and at is not None
        and at > start
        and not direction_kept(fact.get("fact_id"), at, settled)
        and (stopped is None or at <= stopped)
    )


def demonstrates_work(entry: Mapping[str, Any]) -> bool:
    """Whether this entry is evidence that work happened, not that it was asked for.

    Read from the `work` stamp `build_ledger` puts on each row from its
    session's harness, never from the type alone.
    """
    return entry.get("work") is True


def asks_goal(goal: str) -> bool:
    """Whether there is a Goal to put to the model at all."""
    return bool(goal.strip())


def asks_output(output: str, entries: Iterable[Mapping[str, Any]]) -> bool:
    """Whether the outcome lines are put to the model, all of them or none.

    `output` is the lines' text, or the scorer's single yardstick sentence.

    One predicate with one caller each side. It was spelt twice -- `build_prompt`
    guarding on the typed text and `resolve` guarding only on the harness -- and
    the two disagreed on a work-evidence harness with nothing typed: the question
    was never asked and a volunteered answer was published as
    `consistent with the evidence read` against an empty clause.

    Keyed on the entries the prompt carried, not on the harness name: a prompt
    with nothing that demonstrates work and no message of the agent's cannot
    support a deliverable verdict, whichever harness it came from.
    """
    return bool(output.strip()) and any(bears_on_output(entry) for entry in entries)


def bears_on_output(entry: Mapping[str, Any]) -> bool:
    """Whether this entry can carry a verdict on an outcome line: work, or the agent's message.

    The agent's messages are evidence of what it said, claimed and reported
    (owner ruling, 2026-10-03), so the lines are asked whenever the agent spoke.
    Only `message_events` writes `AGENT_MESSAGE_TYPE`, on Claude Code. See
    [DEC-17](docs/design-reading-a-session.md#amended-2026-10-03-owner-the-agents-own-words-are-evidence).
    """
    return demonstrates_work(entry) or str(entry.get("type") or "") == AGENT_MESSAGE_TYPE


def evidence_at(entry: Mapping[str, Any]) -> float | None:
    """When an entry's evidence arrived: a check's result time where one was
    recorded, and its call time otherwise.

    One helper for every window test, on the ledger, the levels and a
    published fact alike, since each carries `at` and `result_at` under the
    same names. The previous page's `nextReadingEvidenceAt` is its copy. Owner,
    2026-09-27 (DRC-4702): this decides the window and which run is latest;
    every change comparison, and the page's numbering, keep the call time.
    """
    result_at = _number(entry.get("result_at"))
    return result_at if result_at is not None and result_at > 0 else _number(entry.get("at"))


def _command_counts(measured: Mapping[str, Any], pair: tuple[str, str]) -> tuple[int, int] | None:
    total, subset = (measured.get(key) for key in pair)
    if type(total) is not int or type(subset) is not int:
        return None
    return (total, subset) if 0 <= subset <= total < 2**53 else None


COVERAGE_KEYS = ("tail_truncated", "tail_start", "unlisted", "unread_checks", "goal_source")
# The scan's helper counts the cutoff names: records read, and records named and not read. Said in
# the cutoff only, after the model call, so no prompt and no stored coverage changes.
HELPER_COUNT_KEYS = ("subagent_transcripts", "subagent_transcripts_unread")
COVERAGE_GOAL_SOURCES = ("typed", "whole", "excerpt", "unroomed", "unknown")


COVERAGE_COMMAND_KEYS = ("other_commands", "read_only_commands")
COVERAGE_WORK_KEYS = ("work_commands", "work_results")
COVERAGE_PAIRS = (COVERAGE_COMMAND_KEYS, COVERAGE_WORK_KEYS)
COMMANDS_FLOOR_KEY = records.COMMANDS_FLOOR_KEY


def validate_coverage(value: Any) -> dict[str, Any] | None:
    """Older readings may lack either pair. A floor requires measured counts."""
    if not isinstance(value, dict):
        return None
    expected = set(COVERAGE_KEYS)
    for pair in COVERAGE_PAIRS:
        if any(key in value for key in pair):
            if _command_counts(value, pair) is None:
                return None
            expected.update(pair)
    if len(expected) > len(COVERAGE_KEYS) and value.get(COMMANDS_FLOOR_KEY) is True:
        expected.add(COMMANDS_FLOOR_KEY)
    return dict(value) if value.keys() == expected and _coverage_fields_valid(value) else None


def _coverage_fields_valid(value: Mapping[str, Any]) -> bool:
    at = value["tail_start"]
    # The same representable range as the page: dates through year 9999 and
    # exact integer counts. Check the range before converting an arbitrary int.
    return (
        (value["tail_truncated"] is None or type(value["tail_truncated"]) is bool)
        and (
            at is None
            or (
                isinstance(at, (int, float)) and not isinstance(at, bool) and 0 < at <= 253402300799
            )
        )
        and all(
            type(value[k]) is int and 0 <= value[k] < 2**53 for k in ("unlisted", "unread_checks")
        )
        and value["goal_source"] in COVERAGE_GOAL_SOURCES
    )


# How many citations one criterion may carry. A reply returning a hundred
# thousand indices produced a megabyte of duplicated ids, and the page draws
# one row per citation.
MAX_CITES = 12
# The lost-run times a fact keeps; the publisher bounds them the same way.
MAX_UNRECORDED_TIMES = 16


def valid_prompt_time(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        at = float(value)
    except OverflowError:
        return None
    return at if math.isfinite(at) and at > 0 else None


def baseline_at(revision: Mapping[str, Any]) -> float:
    # Adoption happens later than the instruction it preserves. Save time would
    # silently settle later directions and refuse an already-ended session.
    field = "goal_source_at" if revision.get("goal_source") in PROMPT_SOURCES else "at"
    return valid_prompt_time(revision.get(field)) or 0.0


def window_start(revision: Mapping[str, Any]) -> float:
    """Where the evidence window opens for this revision: the words' own time.

    The stored start when it is a moment at or before the save, else
    `baseline_at`, which is what a build that did not store one used: the
    source time for adopted words, the save time for typed ones (item 13 of the
    ruling `TURN_STOP_HARNESSES` cites). `baseline_at` stays the floor for
    `revision-after-end` and later directions; only the evidence moves.
    """
    stored = valid_prompt_time(revision.get("window_start"))
    saved = valid_prompt_time(revision.get("at"))
    if stored is not None and saved is not None and stored <= saved:
        return stored
    return baseline_at(revision)


def typed_window_start(
    facts: Iterable[Mapping[str, Any]], harness: str, sid: str, saved_at: float
) -> float:
    """The time of your latest message in this session at or before the save, else the save.

    A `user_message` only. `author_of` also counts a person's gate decision,
    and approving a permission mid-turn is not new words: counting it would
    move the window past the prompt that started the run. A copied correction
    is not your words either (`COPIED_FLAG`).
    """
    latest = saved_at
    found = False
    for fact in facts:
        if not isinstance(fact, dict) or fact.get("type") != "user_message":
            continue
        if fact.get(COPIED_FLAG) is True:
            continue
        session = fact.get("source_session")
        if not isinstance(session, dict):
            continue
        if (session.get("harness"), session.get("sid")) != (harness, sid):
            continue
        at = valid_prompt_time(fact.get("at"))
        if at is None or at > saved_at:
            continue
        latest = at if not found else max(latest, at)
        found = True
    return latest
