"""The entries of a tool report: their kinds, order, caps, positions and what a press carries."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, NamedTuple

from . import entry_numbers, record_text

if TYPE_CHECKING:
    from collections.abc import Mapping


# How many lost-run times a published fact keeps: the newest, since the claim a reading is asked
# about is recent, and bounded so a long session cannot grow a fact without limit.
MAX_UNRECORDED_TIMES = 16


def _earlier_unrecorded_ats(history: list[dict[str, Any]], index: int) -> list[float]:
    """When each earlier run of this command that has no recorded result was called, oldest first,
    for a published run that does have one.

    The publisher keeps one fact per command and it is the newest run, so a pass after lost runs
    would otherwise hide them. A claim made between two of them is read against the earlier ones,
    so every time is kept and not only the newest (owner, 2026-11-01,
    [DEC-17](docs/design-reading-a-session.md#amended-2026-11-01-owner-a-re-run-an-unrecorded-run-and-the-covering-match)).
    A run that cannot fail never counts, as `reading_rules._ran_unrecorded_before` never counts one.
    """
    if history[index]["result"] not in ("passed", "failed"):
        return []
    times = sorted(
        run["at"]
        for i, run in enumerate(history)
        if i != index
        and run["result"] not in ("passed", "failed")
        and not run.get("cannot_fail")
        and isinstance(run.get("at"), (int, float))
    )
    return times[-MAX_UNRECORDED_TIMES:]


# The checks a Claude Code session ran and the files it wrote, as the
# transcript recorded them. The ruling `claude_tool_reports` cites owns every
# rule below; the closed runner list and the result patterns are its "The
# closed lists" section, written out, with the owner's rulings and the review's
# clarifications of 2026-09-24, and the parser and wrapper amendment of 2026-09-25.
#
# Called from `collect` only, never from `_semantic_history_source_events`, so
# the history store never sees these facts; `semantic_history._FACT_EVENT_TYPES`
# not naming the type is the second wall (item 6).
_TOOL_REPORT_KINDS = frozenset(
    {
        "check_run",
        "path_written",
        "background_launch",
        "pr_created",
        "skill_used",
        "helper_finished",
        "command_run",
    }
)
TOOL_REPORT_MAX_ENTRIES = 12
TOOL_REPORT_PATH_CHARS = 240
# Bounds the set of masked values a press carries. Past it the oldest values go and the newest stay,
# since a value the agent quoted lately is the likelier one in an explanation, and the press says
# the scrub is partial (`PressChecks.masked_values_partial`). The scrub is one compiled alternation,
# so the first scrub of a press compiles it (about 0.09 s at 512 values, 0.7 s at 4,096) and
# later scrubs of the same set reuse it (a few milliseconds); 512 values once cost 0.45 s each time.
# The count alone left the size open, and so did a count of characters: compile time follows the
# spellings a value is searched in, so the newest values are also kept only up to
# `value_scrub.SCRUB_SPELLING_MASS_MAX` of them, the bound the scrub itself refuses past.
MASKED_VALUES_MAX = 4096
_WRITE_TOOLS = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})
# Item 4 as amended on 2026-10-04: failed, passed, written, then no recorded
# result, which carries no verdict and had crowded out every pass (85 in the
# scan, none listed, across the drift replay's 99 cuts). The ruling:
# [DEC-23](docs/design-reading-a-session.md#amended-2026-10-04-no-recorded-result-is-listed-last)
_RESULT_ORDER = {"failed": 0, "passed": 1, "not-recorded": 3}
_WRITE_RANK = 2
# A created pull request ranks with the passes: it is the outcome a goal such as "create a PR" asks
# for, so a cap of twelve may not drop it behind written paths. A skill ranks with the paths.
_PR_RANK = 1
# After the launches and every counted entry: `_folder_share` counts a written path the cap dropped
# as outside the named folders, so a skill ranked with the writes could raise the live level.
_SKILL_RANK = 5
# Tier 3 ranks after every other kind of entry, so a session full of commands never
# crowds a check, a written path, a pull request or a skill out of the listing of twelve.
# A failed command is listed before the rest of its own tier.
_COMMAND_FAILED_RANK = 6
_COMMAND_RANK = 7
COMMAND_SUBJECT = "command"
CI_SUBJECT = "ci_command"
# Closed shapes: the only text of a PR or a skill that reaches a record. The URL is rebuilt from
# the matched parts, so nothing past the number (a line break, an instruction) is ever kept.
_PR_URL_RE = re.compile(
    r"https://github\.com/(?P<repo>[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100})/pull/(?P<number>[1-9][0-9]{0,8})"
)
_SKILL_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}")
# Claude Code moved the call to the background itself: no result is recorded.
_MOVED_TO_BACKGROUND_RE = re.compile(
    r"\A(?:Command running in background with ID: "
    r"|Command did not complete within its \d+s timeout and was moved to the background)"
)


# Why a check's result is withheld by the attribution rules, as the closed token its published
# entry carries. The page words each one in its reason table (`CHECK_NOT_RECORDED_REASONS` in
# frontend/src/drift/workList.ts); `frontend/test/fixtures/vocabulary.json` pins the two together.
CHECK_NOT_RECORDED_REASONS = {
    "several_checks": "several checks in one call",
    "directory_not_placeable": "directory not placeable",
    "piped_beside_other_commands": "output is piped beside other commands",
    "printed_beside_other_commands": "output is printed beside other commands",
    "ci_poll_unbound": "a CI poll of a pull request or repository this session is not bound to",
}
CI_POLL_UNBOUND = "ci_poll_unbound"
# The most runs of one check a published entry lists, newest kept. A reading that finds this many
# inside its window says "at least", because older ones may be cut.
MAX_PUBLISHED_RUNS = 16


class _Edges(NamedTuple):
    """What the shared tally reads differently on each harness whose record lists its commands.

    The tally is harness-shaped only here. Claude Code's trailer lines, its PreToolUse rewrite, its
    structured `gitOperation` record and its background-launch pairing are Claude Code's own and
    are never read on another harness's record, where the same words are the program's.
    """

    harness: str
    # The name a source line gives the harness and its shell tool.
    who: str
    shell: str
    # The tool names whose `file_path` a write is read from.
    write_tools: frozenset[str]
    # Whether Claude Code's trailer lines end a shell result.
    trailers: bool
    # Whether a result's `gitOperation` record is read (a created pull request, a push).
    git_operation: bool
    # Whether a background launch is recorded and paired with its completion.
    launches: bool


_CLAUDE_EDGES = _Edges("claude", "Claude", "Bash call", _WRITE_TOOLS, True, True, True)
# Codex's patch tool, as the Codex adapter names a `FileChange` it yields.
CODEX_PATCH_TOOL = "apply_patch"
# A Codex call whose effect on files Compass does not read: it ages every earlier pass.
CODEX_UNREAD_TOOL = "codex unread call"
_CODEX_EDGES = _Edges(
    "codex", "Codex", "command", frozenset({CODEX_PATCH_TOOL}), False, False, False
)


class ToolReportLimitError(ValueError):
    """A complete canonical listing cannot fit its caller's finite allowance."""

    def __init__(self, eligible: int, limit: int) -> None:
        super().__init__("complete canonical projection exceeds its allowance")
        self.eligible = eligible
        self.limit = limit


class _Listing(NamedTuple):
    """What `_ToolReportTally.listing` chose: the rows a page lists, and every check, file and
    launch's first time, which fixes its position whether or not the listing keeps it."""

    listed: list[dict[str, Any]]
    counted: dict[str, float]
    ambiguous: frozenset[str] = frozenset()


def _assemble_entries(
    harness: str, sid: str, index: Any, listing: _Listing
) -> list[dict[str, Any]]:
    """The published rows of a listing. Apart from `listing` so that a cached read, which holds no
    tally, still takes the page's current message index."""
    positions = (
        entry_numbers.tool_positions(index, listing.counted.items()) if index is not None else {}
    )
    return [
        {
            **{k: v for k, v in row.items() if k not in {"rank", "_key", "_first_at"}},
            "harness": harness,
            "sid": sid,
            # The check's own identity, directory included, hashed as the source does. The page
            # matches a failed run to a later pass by it; the command line alone would let a
            # pass of `pytest -q` in one directory hide a failure of it in another.
            **(
                {"check_id": record_text._semantic_id("check", row["_key"].removeprefix("check:"))}  # noqa: SLF001
                if row["_key"].startswith("check:")
                else {}
            ),
            **(
                {"ordinal": position[0], "ordinal_sub": position[1]}
                if row["_key"] not in listing.ambiguous
                and (position := positions.get(row["_key"])) is not None
                else {}
            ),
        }
        for row in listing.listed
    ]


class PressChecks(NamedTuple):
    """What a press reads of a session's checks beyond the published facts."""

    tails: dict[str, str]
    changed_after: frozenset[tuple[str, str]]
    read_incomplete: frozenset[tuple[str, str]] = frozenset()
    # (record id, title, time) of each latest pass and each write
    # (`_ToolReportTally.passes_and_writes`): the same titles the facts carry.
    passes_and_writes: tuple[tuple[str, str, float], ...] = ()
    # (path, time, "deleted" or "moved") of the latest removal of each path
    # (`_ToolReportTally.removals`), for testing a harness verdict against.
    removals: tuple[tuple[str, float, str], ...] = ()
    # Every value a shell call's command line masked, so a stored explanation
    # that quotes one is scrubbed the way the output tail is.
    masked_values: frozenset[str] = frozenset()
    # True when the session masked more values than the press carries and the oldest were
    # dropped, so a stored explanation is not known to be scrubbed of all of them.
    masked_values_partial: bool = False
    # The calls whose tail belongs to a tier 3 command, which only the session's own vendor may
    # be sent: a tail of another call is a tier 1 or 2 tail.
    tier3_calls: frozenset[str] = frozenset()
    # (call id, check line) to the tail of the one check that call attributes its output to, read
    # to find the text a harness verdict quotes (`_ToolReportTally.quotable`). For the press and
    # the unasked lane.
    quotable: Mapping[tuple[str, str], str] = {}
    # The calls that ever held a run that passed, a check or any other command. A call's tail is the
    # whole call's output, so a call that also holds a failed run carries a passing run's output
    # too, which the unasked lane must not send.
    passing_calls: frozenset[str] = frozenset()
    # The calls whose tail is not one check's own (`_ToolReportTally.shared_calls`): a run that is
    # not attributed to its call, or a call that held several runs. A passing run in such a call
    # is not always recorded as a pass, so the unasked lane withholds these tails as well.
    shared_calls: frozenset[str] = frozenset()


def _launch_record_id(call_id: str, stream: str) -> str:
    """A private launch key: identical raw tool ids in children cannot collide."""
    return f"{stream}/{call_id}" if stream else call_id
