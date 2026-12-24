"""A harness's own goal verdict, checked against what the session recorded."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from . import check_scopes, reading_records, recorded_departures, verdict_words
from .redaction import patterns
from .redaction import rows as redaction_rows
from .verdict_words import _LINE_KINDS, _NOT_A_RESULT, _REMOTE_CLAUSE

if TYPE_CHECKING:
    from collections.abc import Sequence


# The harness's "goal met" verdict is a claim, tested the way an agent saying a task is done is
# (owner, 2026-10-22):
# [DEC-26](docs/design-reading-a-session.md#amended-2026-10-22-a-goal-met-verdict-is-a-claim)
# The result of the test, apart from every criterion, so the verdict can neither lower a level nor
# stand in for a passing check. `agrees` and `disputed` are the two answers the record can give;
# `unconfirmed` is what it gives when it holds neither the cited facts nor anything against them,
# because absence never produces a dispute (rule 3).
GOAL_VERDICT_AGREES = "agrees"
GOAL_VERDICT_DISPUTED = "disputed"
GOAL_VERDICT_UNCONFIRMED = "unconfirmed"
GOAL_VERDICT_CHECKS = (GOAL_VERDICT_AGREES, GOAL_VERDICT_DISPUTED, GOAL_VERDICT_UNCONFIRMED)
GOAL_VERDICT_WRITTEN = "written-before"
GOAL_VERDICT_PASSED = "passed-before"
GOAL_VERDICT_WRITTEN_AFTER = "written-after"
GOAL_VERDICT_FAILED = "check-failed"
GOAL_VERDICT_DELETED_AFTER = "deleted-after"
GOAL_VERDICT_MOVED_AFTER = "moved-after"
GOAL_VERDICT_PR = "pr-created-before"
# The pull request or merge request the verdict names had every check that counts pass on the
# session's commit, as the press read them from GitHub or GitLab. Its dispute is
# `GOAL_VERDICT_FAILED`; the page words the request per provider.
GOAL_VERDICT_CI = "ci-passed"
# The same pass, on a session that changed its own CI configuration. A caution and not a block, so
# the pass still agrees and the card says the checks may not be the ones the repository had:
# [DEC-30](docs/design-reading-a-session.md#dec-30-compass-may-read-a-pull-requests-ci-state-when-the-reader-presses-analyze)  # noqa: E501
GOAL_VERDICT_CI_CAUTION = "ci-passed-config-changed"
# The text the reason quotes is in the output of a check the record holds. Said as where the text
# is: the answer stays `unconfirmed`, because output that holds a phrase is no pass.
GOAL_VERDICT_QUOTED = "quoted-in-check"
GOAL_VERDICT_NOT_FOUND = "not-found"
GOAL_VERDICT_NOTHING_CHECKABLE = "nothing-checkable"
# The one table of what the producer can say: each `why` with the `check` it always comes with and
# whether it always carries cites. The producer builds its result from it and the stored-check
# validator reads it, so a stored pair the producer cannot emit (`agrees` with `not-found`) or a
# pass with no fact behind it is refused instead of drawn.
GOAL_VERDICT_PAIRS: dict[str, tuple[str, bool]] = {
    GOAL_VERDICT_WRITTEN: (GOAL_VERDICT_AGREES, True),
    GOAL_VERDICT_PASSED: (GOAL_VERDICT_AGREES, True),
    GOAL_VERDICT_PR: (GOAL_VERDICT_AGREES, True),
    GOAL_VERDICT_CI: (GOAL_VERDICT_AGREES, True),
    GOAL_VERDICT_CI_CAUTION: (GOAL_VERDICT_AGREES, True),
    GOAL_VERDICT_WRITTEN_AFTER: (GOAL_VERDICT_DISPUTED, True),
    GOAL_VERDICT_DELETED_AFTER: (GOAL_VERDICT_DISPUTED, False),
    GOAL_VERDICT_MOVED_AFTER: (GOAL_VERDICT_DISPUTED, False),
    GOAL_VERDICT_FAILED: (GOAL_VERDICT_DISPUTED, True),
    GOAL_VERDICT_QUOTED: (GOAL_VERDICT_UNCONFIRMED, True),
    GOAL_VERDICT_NOT_FOUND: (GOAL_VERDICT_UNCONFIRMED, False),
    GOAL_VERDICT_NOTHING_CHECKABLE: (GOAL_VERDICT_UNCONFIRMED, False),
}
GOAL_VERDICT_WHYS = tuple(GOAL_VERDICT_PAIRS)
GOAL_VERDICT_KEYS = ("at", "check", "why", "cites")
# A dispute that rests on a file taken away names the file and the moment, so the card can say which
# and when. Both or neither, and only beside the two removal tokens.
VERDICT_PATH_CAP_CHARS = 240
GOAL_VERDICT_REMOVAL_KEYS = ("path", "changed_at")
GOAL_VERDICT_REMOVAL_WHYS = (GOAL_VERDICT_DELETED_AFTER, GOAL_VERDICT_MOVED_AFTER)
# The quoted-text answer carries how many distinct quoted spans were found, and nothing of them.
GOAL_VERDICT_QUOTED_KEYS = ("quoted",)
# At most this many spans of a reason are looked for, each between these lengths once whitespace is
# folded: a shorter span ("ok", "4 passed") matches the output of nearly any check.
MAX_QUOTED_SPANS = 8
MIN_QUOTED_SPAN_CHARS = 12
# The output searched is only the last `check_results.TOOL_REPORT_TAIL_CHARS` characters, so a
# longer span could never match.
MAX_QUOTED_SPAN_CHARS = 180
# A file name the evaluator's prose names: a stem of at least two characters and a lettered
# extension, so "e.g." and a version such as "2.1" are not read as files.
_VERDICT_FILE = re.compile(r"(?:[\w\-]+/)*[\w\-]{2,}\.[A-Za-z][A-Za-z0-9]{0,4}")


# The evaluator elides the head of a long path as ".../" (measured on a real session, 2026-10-22).
# What is left is a tail of the real path, which `_same_path` already matches by its end.
_ELIDED_HEAD = re.compile(r"(?:\.\.\.|\u2026)/")


def _verdict_files(reason: str) -> tuple[str, ...]:
    text = _ELIDED_HEAD.sub("", reason)
    return tuple(
        path
        for path in verdict_words._path_tokens(text, files=True)  # noqa: SLF001
        if _VERDICT_FILE.fullmatch(path)
    )


# A pull request the evaluator's prose names: "PR #7", "PR 7", "PR (#7)", "pull request #7",
# "MR !7", a list of them ("PRs #6 and #7", "PRs #7, #8"), or a `pull/7` path, which may carry
# the repository before it (owner, 2026-10-23). A bare "#7" is not read: it is as often an issue.
_VERDICT_PR_URL = re.compile(
    r"(?:github\.com/(?P<repo>[\w.-]+/[\w.-]+)/pull/|\bpull/)(?P<number>\d{1,10})\b",
    re.IGNORECASE,
)
_VERDICT_PR_LIST = re.compile(
    r"\b(?:PRs?|MRs?|pull\s+requests?|merge\s+requests?)\s*\(?\s*"
    r"(?P<list>[#!]?\d{1,10}\b(?:\s*(?:,|and|&)\s*[#!]?\d{1,10}\b)*)",
    re.IGNORECASE,
)
# A GitLab merge request by its URL, which names the host and the project the way `ci_read` stores
# them, so a verdict that names another project's merge request number does not match this one.
_VERDICT_MR_URL = re.compile(
    r"(?<![\w.-])(?:https://)?"
    r"(?P<repo>(?:[A-Za-z0-9-]{1,63}\.){1,10}[A-Za-z0-9-]{1,63}(?:/[\w.-]{1,100}){2,20})"
    r"/-/merge_requests/(?P<number>\d{1,10})\b",
    re.IGNORECASE,
)


def _verdict_prs(reason: str) -> tuple[tuple[str, int], ...]:
    named = [
        ((found["repo"] or "").lower(), int(found["number"]))
        for found in _VERDICT_PR_URL.finditer(reason)
    ]
    named.extend(
        (found["repo"].lower(), int(found["number"])) for found in _VERDICT_MR_URL.finditer(reason)
    )
    named.extend(
        ("", int(number))
        for found in _VERDICT_PR_LIST.finditer(reason)
        for number in re.findall(r"\d{1,10}", found["list"])
    )
    return tuple(dict.fromkeys(named))


def _names_pr(named: Sequence[tuple[str, int]], repository: str, number: int) -> bool:
    return any(n == number and r in ("", repository) for r, n in named)


def _job_spans(text: str, name: str) -> list[tuple[int, int]]:
    """Where a reason names this CI job: each occurrence of its whole name, bounded as a token.

    A name that is one plain word ("build", "lint") is also an ordinary word of a reason, so only a
    quoted or backticked occurrence names a job. A joined name ("server-unittest", "unit / python
    3.12") is not an ordinary word, and stands unquoted.
    """
    if not name:
        return []
    plain = re.fullmatch(r"\w+", name) is not None
    pattern = rf"(?<![\w-]){re.escape(name)}(?![\w-])"
    spans: list[tuple[int, int]] = []
    for found in re.finditer(pattern, text, re.IGNORECASE):
        # Index the two neighbours: slicing the text either side of every match copies it whole
        # each time, which is quadratic in a reason that repeats the name.
        start, end = found.span()
        quoted = (
            start > 0
            and end < len(text)
            and text[start - 1] in _JOB_QUOTES
            and text[end] in _JOB_QUOTES
        )
        if not plain or quoted:
            spans.append((start, end))
    return spans


def _names_job(text: str, name: str) -> bool:
    return bool(_job_spans(text, name))


_JOB_QUOTES = frozenset({"`", "'", '"', "\u2018", "\u2019", "\u201c", "\u201d"})
_JOB_MARK = "\ue001"
# A clause that names a job counts only when it says how the job came out. A promise or a doubt
# ("will fail until", "is not passing yet", "never ran green") is no claim of a result, and a CI
# pass must not agree with it.
_JOB_RESULT = re.compile(
    r"\b(?:pass(?:es|ed|ing)?|green|clean|ok|okay|succe(?:ed|eds|eded|ss|ssful|ssfully))\b",
    re.IGNORECASE,
)
# A failure word names a job only against a job the record shows failed. Against a green job an
# affirmed failure ("the unit-tests job failed") is no claim that agrees with it, and counting it
# as one let a passing record confirm a reason that said the opposite.
_JOB_FAILURE = re.compile(r"\bfail(?:s|ed|ing|ure)?\b", re.IGNORECASE)
_JOB_HEDGE = re.compile(
    r"\b(?:will|would|might|may|could|going\s+to|until|once|yet|if|when)\b"
    r"|\b(?:not|never|no\s+longer)\s+(?:\w+\s+){0,2}(?:pass\w*|green|succe\w*)"
    r"|\wn['\u2019]t\s+(?:\w+\s+){0,2}(?:pass\w*|green|succe\w*)"
    r"|\bfail\w*\s+(?:\w+\s+){0,2}(?:pass\w*|green|succe\w*)"
    # A doubt, a requirement or a question about a result is no report of one.
    r"|\bcannot\b|\bcan\s+not\b|\b(?:should|must|ought|supposed)\b"
    r"|\b(?:needs?|has|have)\s+to\b|\bdoubt\w*\b|\bwhether\b|\bunsure\b",
    re.IGNORECASE,
)


# A pass the reason scopes to the reader's own machine says nothing about the CI job of that name.
_JOB_LOCAL = re.compile(
    r"\blocal(?:ly)?\b|\bon\s+(?:my|this|our)\s+(?:machine|laptop|computer|box|end)\b",
    re.IGNORECASE,
)


def _job_claimed(text: str, name: str, *, failed: bool = False) -> bool:
    """Whether a clause that names this CI job also claims how it came out.

    `failed` is the record's own result for the job: only then does a failure word count as a claim.
    """
    spans = _job_spans(text, name)
    if not spans:
        return False
    result_words = (_JOB_RESULT, _JOB_FAILURE) if failed else (_JOB_RESULT,)
    # Only an occurrence that names the job is marked: a plain word of the reason that happens to be
    # the job's name ("the lint is clean") is not a claim about the job, whatever else is quoted.
    # One join of the gaps, not a rebuild of the whole text per span.
    pieces: list[str] = []
    last = 0
    for start, end in spans:
        pieces.extend((text[last:start], _JOB_MARK))
        last = end
    pieces.append(text[last:])
    marked = "".join(pieces)
    return any(
        _JOB_MARK in clause
        and any(words.search(clause) for words in result_words)
        and not _JOB_HEDGE.search(clause)
        and not _JOB_LOCAL.search(clause)
        and not _NOT_A_RESULT.search(clause)
        for clause in verdict_words._CLAIM_CLAUSE_BREAK.split(marked)  # noqa: SLF001
    )


def _verdict_check_kinds(reason: str) -> frozenset[str]:
    clauses = verdict_words._local_clauses(reason)  # noqa: SLF001
    return frozenset(
        kind
        for kind in _LINE_KINDS
        if verdict_words._clauses_claim_result(clauses, kind)  # noqa: SLF001
    )


# Text a reason quotes is looked for only in a recorded check's output, never in the transcript at
# large, where an echo would satisfy it:
# [DEC-26](docs/design-reading-a-session.md#amended-2026-10-27-owner-text-a-reason-quotes-found-in-a-recorded-checks-output)  # noqa: E501
# A span the evaluator put in double or curly double quotes, which it may have copied from a tool's
# output. Backticks and single quotes are not read: a reason sets a file, a command or an identifier
# in them far more often than a line a run printed, and a name is no quote of output.
# The span is bounded so an unbalanced run of opening quotes costs a fixed scan per quote, not the
# rest of the text (measured: 100,000 curly openers took 63 s unbounded). The bound is looser than
# `MAX_QUOTED_SPAN_CHARS` because that limit is applied after whitespace is folded.
_QUOTED_SPAN = re.compile(r"\"([^\"\n]{1,400})\"|\u201c([^\u201d\n]{1,400})\u201d")
# The words that report a result and nothing else. A span made of them alone says how a run came out
# and names nothing a run printed, so it is no quote.
_QUOTED_FILLER = frozenset(
    {"pass", "passed", "passes", "passing", "ok", "okay", "green", "success", "succeeded",
     "successful", "successfully", "fail", "failed", "fails", "failing", "failure", "clean",
     "done", "all", "and", "check", "checks", "test", "tests", "no", "issues", "errors", "found",
     "ran", "zero"}
)  # fmt: skip


def _fold(text: str) -> str:
    return " ".join(text.casefold().split())


def _quoted_spans(reason: str) -> tuple[str, ...]:
    """The folded text a reason quotes that a check's output could be asked for.

    Not read: a span that names a remote job (left to the CI facts), one that holds a credential
    shape (never searched, and never carried), one too short or too long, and one made only of
    result words. At most `MAX_QUOTED_SPANS`, in the order the reason gives them.
    """
    found: list[str] = []
    for match in _QUOTED_SPAN.finditer(reason):
        raw = next(group for group in match.groups() if group is not None)
        span = _fold(raw)
        if (
            not MIN_QUOTED_SPAN_CHARS <= len(span) <= MAX_QUOTED_SPAN_CHARS
            or span in found
            or all(word.strip(".,:;!()[]") in _QUOTED_FILLER for word in span.split())
            or redaction_rows.redact_secrets(raw) != raw
            or patterns.SECRET_MARKER in raw
            or verdict_words._drop_remote_jobs(raw) != raw  # noqa: SLF001
            or _REMOTE_CLAUSE.search(raw)
        ):
            continue
        found.append(span)
    return tuple(found[:MAX_QUOTED_SPANS])


# A package runner (npm, pnpm, yarn) prints `> <text>` lines before each script it runs, once per
# package in a workspace, and a tail can start inside one. pytest prints its failing source lines as
# `>` and then two or more spaces, which is output the check printed and must stay searchable.
_RUNNER_ECHO_LINE = re.compile(r"^> \S")


def _without_runner_echo(text: str) -> str:
    return "\n".join(row for row in text.splitlines() if not _RUNNER_ECHO_LINE.match(row))


def _quoted_in_checks(
    reason: str, recorded: recorded_departures.Recorded, set_at: float, verdict_at: float
) -> tuple[list[str], int]:
    """The recorded checks whose own output holds text the reason quotes, and how many distinct
    spans were found.

    Only a check run no later than the verdict (a quote cannot come from output that did not yet
    exist), no earlier than the goal, and with no change to files after it: the output
    `recorded.outputs` holds is already only what its call attributes to that one check. The
    searched text is not kept: the answer is entry ids and a count.
    """
    spans = _quoted_spans(reason)
    if not spans or not recorded.outputs:
        return [], 0
    cited: list[str] = []
    seen: set[str] = set()
    for entry in sorted(recorded.checks, key=lambda row: row["at"]):
        stamp = reading_records.evidence_at(entry) or entry["at"]
        held = recorded.outputs.get(entry["id"])
        if (
            held is None
            or entry.get("changed_after") is True
            or entry.get("stale") is True
            or not set_at <= stamp <= verdict_at
        ):
            continue
        # A span the check's own command line holds is text the agent typed, and a runner's recipe
        # echo (`> echo ...`) is the script's own text: neither shows the check printed it.
        line = _fold(held.line)
        text = _fold(_without_runner_echo(held.text))
        hits = [span for span in spans if span in text and span not in line]
        if hits:
            cited.append(entry["id"])
            seen.update(hits)
    return cited, len(seen)


def _removed_after(
    named: Sequence[str], recorded: recorded_departures.Recorded, set_at: float, verdict_at: float
) -> recorded_departures.RecordedRemoval | None:
    """The latest removal after the verdict of a named file, or of a folder holding it.

    A file written again after the removal stands again, so that is a write after the verdict and
    not a removal. Nothing found is None: no recorded removal says nothing about the file.
    """
    hits = [
        removal
        for removal in recorded.removals
        if removal.at > verdict_at
        and removal.at >= set_at
        and any(_removal_covers(removal.path, path) for path in named)
        and not any(
            write.at > removal.at and _removal_covers(removal.path, write.path)
            for write in recorded.writes
        )
    ]
    # `rm file && rmdir folder` records both at one time; name the file the verdict relied on.
    return (
        max(
            hits,
            key=lambda removal: (
                removal.at,
                any(verdict_words._same_path(removal.path, p) for p in named),  # noqa: SLF001
            ),
        )
        if hits
        else None
    )


def _removal_covers(removed: str, path: str) -> bool:
    """Whether taking `removed` away takes `path` with it: that file, or the folder holding it."""
    return (
        verdict_words._same_path(removed, path)  # noqa: SLF001
        or f"/{removed}/" in f"/{path}/"
        or path.startswith(f"{removed}/")
    )


def check_goal_verdict(  # noqa: C901, PLR0911 - one return per answer the record can give
    goal: Any, recorded: recorded_departures.Recorded
) -> reading_records.GoalVerdictCheck | None:
    """Test the harness's `met` verdict on a session's goal against what the record holds.

    The facts the evaluator's reason cites are the files it names, the kinds of check it says
    passed, and a pull request it names by number that the record shows created. A verdict with
    an empty reason, which is every Codex verdict, is read the same way against the goal's words.
    A cited file the record shows written, or a check of a claimed kind that passed, at or
    before the verdict and since undone by nothing, agrees. A cited file written after the verdict,
    or a check of a claimed kind whose latest run failed (and that no later whole-suite run before
    the verdict superseded), disputes it, and a dispute outweighs what agrees. Nothing found, or
    nothing checkable in the reason, is `unconfirmed`: the listing is capped, so the absence of a
    write says nothing. Only the record from the goal's own set time is read. None where the row
    holds no well-formed verdict.
    """
    if not isinstance(goal, dict) or not isinstance(goal.get("verdict"), dict):
        return None
    verdict = goal["verdict"]
    set_at, at = reading_records._number(goal.get("at")), reading_records._number(verdict.get("at"))  # noqa: SLF001
    reason = verdict.get("reason")
    if verdict.get("met") is not True or not set_at or not at or not isinstance(reason, str):
        return None

    verdict_at: float = at

    def result(why: str, cites: Sequence[str] = ()) -> reading_records.GoalVerdictCheck:
        check, cited = GOAL_VERDICT_PAIRS[why]
        if cited != bool(cites):
            msg = f"a {why} verdict {'needs' if cited else 'never carries'} cites"
            raise ValueError(msg)
        return {
            "at": verdict_at,
            "check": check,
            "why": why,
            "cites": tuple(cites[: recorded_departures.MAX_RECORDED_CITES]),
        }

    def unconfirmed(why: str) -> reading_records.GoalVerdictCheck:
        # Where nothing else settles it, text the reason quotes that a recorded check printed is the
        # one thing worth saying. It never agrees: output that holds a phrase is no passing check.
        cited, count = _quoted_in_checks(reason, recorded, set_at, verdict_at)
        if not cited:
            return result(why)
        return {**result(GOAL_VERDICT_QUOTED, cited), "quoted": count}

    # A claim with no reason (Codex records none) is tested against what the goal itself names: the
    # claim is that the goal is met, so the goal's files and checks are what it says is done.
    basis = reason if reason.strip() else str(goal.get("text") or "")
    files, kinds = _verdict_files(basis), _verdict_check_kinds(basis)
    named_prs = _verdict_prs(basis)
    # A reason that names no pull request but names jobs of the one the press read for this session
    # (the facts hold CI only where that read bound one): the jobs it names stand for themselves.
    named_jobs = (
        frozenset(
            ci.id
            for ci in recorded.ci
            if _job_claimed(basis, ci.name, failed=ci.result == reading_records.CI_RESULT_FAILED)
        )
        if not named_prs
        else frozenset()
    )
    # The condition names files too ("the file docs/e2e/notes.md exists"), and a file it names that
    # the record shows taken away after the verdict contradicts the claim whatever the reason said.
    named = tuple(dict.fromkeys((*files, *_verdict_files(str(goal.get("text") or "")))))
    taken = _removed_after(named, recorded, set_at, at)
    if taken is not None:
        return {
            **result(
                GOAL_VERDICT_DELETED_AFTER if taken.kind == "deleted" else GOAL_VERDICT_MOVED_AFTER,
            ),
            "path": redaction_rows.safe_text(taken.path, VERDICT_PATH_CAP_CHARS),
            "changed_at": taken.at,
        }
    if not files and not kinds and not named_prs and not named_jobs:
        return unconfirmed(GOAL_VERDICT_NOTHING_CHECKABLE)
    writes = [
        write
        for write in recorded.writes
        if write.at >= set_at and any(verdict_words._same_path(path, write.path) for path in files)  # noqa: SLF001
    ]
    later = [write.id for write in writes if write.at > at]
    if later:
        return result(GOAL_VERDICT_WRITTEN_AFTER, later)
    checks = [
        entry
        for entry in recorded.checks
        if (reading_records.evidence_at(entry) or entry["at"]) >= set_at
        and kinds & verdict_words._check_kinds(check_scopes._check_text(entry))  # noqa: SLF001
    ]
    named_ci = [
        ci
        for ci in recorded.ci
        if _names_pr(named_prs, ci.repository, ci.number) or ci.id in named_jobs
    ]
    failed = [
        entry["id"]
        for entry in checks
        if entry.get("result") == reading_records.RESULT_FAILED
        and not check_scopes._superseded(entry, at, recorded.checks)  # noqa: SLF001
    ] + [ci.id for ci in named_ci if ci.counts and ci.result == reading_records.CI_RESULT_FAILED]
    if failed:
        return result(GOAL_VERDICT_FAILED, failed)
    if writes:
        return result(GOAL_VERDICT_WRITTEN, [write.id for write in writes])
    green = [ci for ci in named_ci if ci.counts and ci.result == reading_records.CI_RESULT_PASSED]
    if green:
        why = GOAL_VERDICT_CI_CAUTION if any(ci.caution for ci in green) else GOAL_VERDICT_CI
        return result(why, [ci.id for ci in green])
    created = [
        pr.id
        for pr in recorded.prs
        if set_at <= pr.at <= at
        and any(
            number == pr.number and repository in ("", pr.repository.lower())
            for repository, number in named_prs
        )
    ]
    if created:
        return result(GOAL_VERDICT_PR, created)
    passed = [
        entry["id"]
        for entry in checks
        if entry.get("result") == reading_records.RESULT_PASSED
        and (reading_records.evidence_at(entry) or entry["at"]) <= at
        and entry.get("changed_after") is not True
    ]
    if passed:
        return result(GOAL_VERDICT_PASSED, passed)
    return unconfirmed(GOAL_VERDICT_NOT_FOUND)
