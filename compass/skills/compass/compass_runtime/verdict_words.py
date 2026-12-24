"""What a sentence claims: a result, a kind of check, a path, or a request for a report."""

from __future__ import annotations

import os
import re
import unicodedata
from typing import TYPE_CHECKING

from . import reading_records, reading_wording

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator


# Rule 4's backstop, in two halves, because one flat list demoted six of
# eight natural departure sentences: "the tests failed", "not done",
# "incomplete" are the ordinary vocabulary of saying a thing did NOT happen,
# and demoting them made the guard against reassurance the thing that hid
# departures.
#
# A success word always demotes: the model may never assert the work landed,
# under any token. A failure word demotes only under `consistent`, where
# claiming failure while agreeing with the evidence is incoherent. A departure
# may say plainly that something failed, which is the whole reason a reader
# pressed the button.
#
# Neither list is a measurement, and neither is complete. They are one named
# constant each so a reviewer can move them in one place.
SUCCESS_WORDS = frozenset(
    {
        "accomplished",
        "achieved",
        "complete",
        "completed",
        "confirmed",
        "correct",
        "correctly",
        "delivered",
        "fulfilled",
        "fulfills",
        "fulfils",
        "implemented",
        "meets",
        "met",
        "passed",
        "passes",
        "passing",
        "proven",
        "proves",
        "satisfied",
        "satisfies",
        "succeeded",
        "successful",
        "successfully",
        "verified",
        "works",
    }
)
FAILURE_WORDS = frozenset(
    {
        "failed",
        "fails",
        "incomplete",
        "incorrect",
        "unmet",
        "unsatisfied",
        "unverified",
    }
)
# A success word under a negator is a failure statement, and the ordinary way
# to report one: "not complete", "never delivered", "no tests passed". Reading
# those as success claims is what made the guard against reassurance the thing
# that hid departures, and widening FAILURE_WORDS could not fix it because the
# word carrying the meaning is the success word.
NEGATORS = frozenset(
    {
        "absent",
        "cannot",
        "lacking",
        "lacks",
        "missing",
        "neither",
        "never",
        "no",
        "none",
        "nor",
        "not",
        "unfinished",
        "without",
    }
)

# Words, for the two lists above. NFKC first so a fullwidth or ligature form
# folds onto the ASCII one, format characters dropped so a soft hyphen or a
# zero-width joiner cannot split a word in the middle, and a letters-only
# pattern so punctuation, emphasis marks and slashes cannot hide one. Measured:
# `**met**`, `` `met` ``, `[met]`, `met/partly`, the fullwidth form and four
# invisible splitters all reached the page before this.
_WORD_RE = re.compile(r"[^\W\d_]+")


def _word_list(text: str) -> list[str]:
    """Every word in this prose, in order, folded as the verdict lists need it."""
    folded = unicodedata.normalize("NFKC", text)
    folded = "".join(ch for ch in folded if unicodedata.category(ch) != "Cf")
    return _WORD_RE.findall(folded.casefold())


def _words(text: str) -> set[str]:
    """Every word in this prose, as the two verdict lists need to see it."""
    return set(_word_list(text))


# Under the owner ruling below, the pass words are the tool's report and are
# set aside, so a negation of them is read in word order first: "did not pass"
# and "no tests passed" are failure statements (verifier, 2026-09-24). A
# negated "work" or "expected" says the output is not what was asked.
_PASS_FORMS = frozenset({"pass", *reading_records.CHECK_REPORT_WORDS})
# The words that report a created pull request or a used skill ("successfully created", "the record
# confirmed it was opened"). Set aside only where every entry a consistent cites is one of those two
# facts (owner, 2026-10-23, from a live walk); "delivered", "works" and the rest still withdraw it.
RECORDED_DONE_WORDS = frozenset({"successfully", "confirmed"})
_OUTCOME_FORMS = frozenset({"work", "expected"})


def _negated(words: list[str], targets: frozenset[str], reach: int) -> bool:
    """Whether a negator stands within `reach` words before any target word."""
    return any(
        word in targets and any(prior in NEGATORS for prior in words[max(0, i - reach) : i])
        for i, word in enumerate(words)
    )


def _states_a_verdict(
    detail: str,
    result: str,
    *,
    reported: bool = False,
    earlier_failed: bool = False,
    recorded_done: bool = False,
) -> bool:
    """Whether this prose states a verdict the model is not allowed to state.

    Run on the model's WHOLE detail, before any truncation. The scan used to
    run on the truncated string, so the same reply demoted or did not
    depending on where an unrelated length constant fell -- and truncation is
    not neutral, because model prose puts the qualifier last, so the cut
    preferentially removes the negative clause and publishes the positive one.

    `reported` is a consistent on Expected Output resting on a check that
    passes item 8. Owner ruling, 2026-09-24: there the tool's own result words
    are not a verdict, nor is "failed" when the cited row says an earlier run
    failed, and a negator counts only beside a success word that remains.
    Every other success word still withdraws it. See
    [DEC-17](docs/design-reading-a-session.md#amended-2026-09-24-a-checks-own-result-word-is-not-a-verdict-owner-ruling).
    """
    if reported:
        ordered = _word_list(detail)
        if _negated(ordered, _PASS_FORMS, 2) or _negated(ordered, _OUTCOME_FORMS, 3):
            return True
    words = _words(detail)
    if recorded_done:
        words -= RECORDED_DONE_WORDS
    if reported:
        words -= reading_records.CHECK_REPORT_WORDS
        if earlier_failed:
            words -= {reading_records.RESULT_FAILED}
    claims_success = bool(words & SUCCESS_WORDS)
    negated = bool(words & NEGATORS) and (claims_success or not reported)
    claims_failure = bool(words & FAILURE_WORDS) or negated
    if claims_success and not claims_failure:
        return True
    # Either half alone says the work did NOT land, which a departure is
    # entitled to say and a `consistent` cannot say coherently.
    if claims_success or claims_failure:
        return result == reading_wording.RESULT_CONSISTENT
    return False


# Whole words, so "reporter" and "sayings" name things and stay out; "report"
# matches as a noun too, which abstains more often and never less. The one
# exclusion is a word followed by `.` or `/` and a word character, such as
# "report.csv exists" (an existing fixture here). Nothing else about a path or a
# tool name is read: "src/report" and "npm run report" still abstain.
_TELLS_THE_PERSON = re.compile(
    r"\b(?:report(?:s|ed|ing)?|tell(?:s|ing)?|told|explain(?:s|ed|ing)?"
    r"|summari[sz](?:e|es|ed|ing)|say(?:s|ing)?|said|describ(?:e|es|ed|ing)"
    r"|mention(?:s|ed|ing)?|let(?:s|ting)?\s+(?:me|us|you)\s+know)\b(?![./]\w)",
    re.IGNORECASE,
)


def _about_what_the_agent_tells(result: str | None, name: str, line_text: str) -> bool:
    """A `consistent` on an outcome line whose subject is what the agent tells the reader.

    A record can show a check ran and passed; only the agent's own message can
    show what it then said. Measured: the third scored Claude Code
    qualification run took "... and its counts are reported" as consistent on a
    passing check after #450's prompt wording had already said it could not.
    Owner ruling 2026-10-01, DRC-4742, narrowed on 2026-10-03 so a line resting
    on a message of the agent's stands:
    [DEC-23](docs/design-reading-a-session.md#amended-2026-10-01-a-line-about-what-the-agent-tells-you-cannot-be-shown).
    """
    return (
        result == reading_wording.RESULT_CONSISTENT
        and reading_records.is_outcome_line(name)
        and _TELLS_THE_PERSON.search(line_text) is not None
    )


_ME = r"(?:me|us)"
_REPORT_REQUEST = re.compile(
    rf"^\s*(?:(?:please|also|then|finally|and)\s+)*"
    rf"(?:tell\s+{_ME}|let\s+{_ME}\s+know|report\s+back(?:\s+to\s+{_ME})?"
    rf"|(?:report|explain|summari[sz]e|describe|mention)\s+(?:to|for)\s+{_ME})\b(?P<rest>.*)$",
    re.IGNORECASE,
)
_REPORT_DESTINATION = re.compile(
    r"\b(?:readme|docs?|documentation|changelog|pr|pull\s+request|description|commit(?:\s+message)?"
    r"|comments?|issues?|tickets?|files?\s+named|wiki|slack|email|release\s+notes?)\b",
    re.IGNORECASE,
)
# What a report request goes on to ask about: what, why or how, or "with" or "about" something, or
# a clause about what you did or found. "Tell me when the deploy is green" asks about the deploy
# and "Let me know the migration ran" states a fact, so neither opens like this.
_REPORT_OPENER = re.compile(
    r"^(?:(?:with|about|on|of)\b|(?:what|which|why|how|where|who)\b"
    r"|(?:when|once|if|whether)\s+(?:you|i|we)\b)",
    re.IGNORECASE,
)
# A later or ordered action is an instruction, not a report on what has happened.
_REPORT_ORDERING = re.compile(
    r"\b(?:will|would|shall|should|going\s+to|about\s+to|before|after|until)\b", re.IGNORECASE
)
# What an "and" or "or" may join on: a short wh-clause, or a determiner and exactly one word. A
# longer determiner phrase is a clause ("and the deploy works"), so "and why" and "and the reasons"
# join and "and all files are removed" does not. Past tense alone cannot tell them apart.
_REPORT_JOINED = re.compile(
    r"^(?:(?:why|how|what|which|whether|where|who)\b(?:\s+\w+){0,4}"
    r"|(?:the|its|their|each|every|all|any)\s+\w+)$",
    re.IGNORECASE,
)
# Not `_CLAIM_CLAUSE_BREAK`, which splits on every comma and "and" and would read a request's own
# "and why" as a second clause, and not the folder rules' break, which is wider still.
_REPORT_SECOND_CLAUSE = re.compile(r";|\n|(?<=[.!?])\s+\S|\bthen\b|,\s*and\b", re.IGNORECASE)


def asks_for_a_report(line: str) -> bool:
    """Whether an outcome line asks only for the agent's own report to the reader.

    A strict subset of `_TELLS_THE_PERSON`, which over-matches on purpose because it was built to
    withdraw a pass and would exempt far too much here. "show", "give", "list" and "confirm" are
    out: they name a deliverable. What follows must be one clause that opens with a wh-word, "with",
    "about", "on", "of" or "when you ...", name no destination, path, check result or later action,
    and join only a short wh-clause or determiner phrase. The ruling:
    [DEC-23](docs/design-reading-a-session.md#amended-2026-11-01-owner-a-line-about-what-the-agent-tells-you-rests-on-its-message)
    """
    match = _REPORT_REQUEST.match(line)
    if match is None:
        return False
    rest = match["rest"].strip().rstrip(".!")
    if (
        _REPORT_SECOND_CLAUSE.search(rest)
        or _REPORT_DESTINATION.search(rest)
        or _REPORT_ORDERING.search(rest)
        or _path_tokens(line, files=True)
        or any(_claims_result(line, kind) for kind in _LINE_KINDS)
    ):
        return False
    if not rest:
        return True
    head, *tails = re.split(r"\b(?:and|or)\s+", rest, flags=re.IGNORECASE)
    return _REPORT_OPENER.match(head.strip()) is not None and all(
        _REPORT_JOINED.match(tail.strip()) for tail in tails
    )


# The slash pairs ordinary prose is full of. Only a line that limits the work to a folder reads
# a word it did not mean as a folder to the cost of a false departure, so they never name one.
_PROSE_PAIRS = frozenset(
    {
        "and/or", "either/or", "input/output", "read/write", "pass/fail", "true/false",
        "yes/no", "on/off", "he/she", "his/her", "w/o", "n/a", "i/o", "pros/cons",
    }
)  # fmt: skip
_PATH_WORD = re.compile(r"[\w][\w.\-]*(?:/[\w][\w.\-]*)*/?")
_FILE_NAME = re.compile(r"\.\w{1,5}$")


_WORD_WRAP = "`'\"()[]{},;:!?\u2018\u2019\u201c\u201d"


def _trim_word(raw: str) -> str:
    """A word without the quotes, brackets and sentence stops around it, in any order.

    One pass of strip then rstrip(".") left `md".` as `md"`: the period sat outside the strip
    set, so the closing quote shielded it. Alternating until nothing changes handles a quoted
    path ending a sentence, which is how an evaluator's reason usually names a file.
    """
    word = raw
    while True:
        trimmed = word.strip(_WORD_WRAP).rstrip(".")
        if trimmed == word:
            return word
        word = trimmed


def _path_tokens(text: str, *, files: bool = False) -> tuple[str, ...]:
    """The paths a line's own words name, as written relative to the session's directory.

    A word with a slash in it (`frontend/e2e`, `src/`); with `files`, also a bare file name
    (`reading.py`). A glob tail is dropped and anything absolute or climbing out is not a path
    this can place, so it is left out rather than guessed at.
    """
    found: list[str] = []
    for raw in text.split():
        word = _trim_word(raw)
        for tail in ("/**", "/*"):
            word = word.removesuffix(tail)
        word = word.removeprefix("./")
        if (
            not _PATH_WORD.fullmatch(word)
            or word.lower() in _PROSE_PAIRS
            or any(part in {"", ".", ".."} for part in word.rstrip("/").split("/"))
        ):
            continue
        if "/" not in word and not (files and _FILE_NAME.search(word)):
            continue
        path = word.rstrip("/")
        if path not in found:
            found.append(path)
    return tuple(found)


# The words of a line that say which kind of check would show it, and the words of a check's own
# command that say which kind it is. Deliberately small: a check covers a line when the line claims
# that kind's result (`_claims_result`), or when it names a path the check's command names. A line
# neither shape reaches is left with the agent's message, which is the honest answer where no
# check plainly covers it.
_LINE_KINDS = {
    "test": re.compile(r"\b(?:tests?|suite|specs?|pytest|vitest|jest|unittest)\b", re.IGNORECASE),
    "lint": re.compile(r"\b(?:lint(?:s|ed|er|ing)?|ruff|biome|eslint)\b", re.IGNORECASE),
    "types": re.compile(
        r"\b(?:type-?check(?:s|ed|ing)?|type\s+checks?|mypy|tsc|pyright)\b", re.IGNORECASE
    ),
    "build": re.compile(r"\bbuild(?:s|ing)?\b", re.IGNORECASE),
}
_CHECK_WORDS = {
    "test": re.compile(
        r"^(?:pytest|unittest|vitest|jest|mocha|playwright|tests?|test:\S+|run_tests\.py)$"
    ),
    "lint": re.compile(r"^(?:ruff|biome|eslint|flake8|pylint|lint(?::\S+)?)$"),
    "types": re.compile(r"^(?:mypy|tsc|pyright|typecheck|type-check)$"),
    "build": re.compile(r"^build(?::\S+)?$"),
}


# What a line says when it claims a check's outcome, rather than merely naming its subject. A pass
# shows "the tests pass" and "no lint errors"; it says nothing about "the lint config is left alone"
# or "tests are not deleted", which share the keyword and claim no result (DRC-4937). The negated
# form has its own branch because `\b` cannot sit before the `n't` of "don't fail".
_RESULT_CLAIM = re.compile(
    r"\b(?:pass(?:es|ed|ing)?|green|clean|ok|okay|succe(?:ed|eds|eded|ss|ssful|ssfully)"
    r"|compil(?:e|es|ed)"
    r"|(?:no|zero|without|0)\s+(?:\w+\s+){0,2}(?:errors?|failures?|failing|warnings?|violations?)"
    r"|(?:not|never)\s+fail(?:s|ed|ing)?)\b"
    r"|\wn['\u2019]t\s+fail(?:s|ed|ing)?\b",
    re.IGNORECASE,
)
# A clause that says what was done to something states no result, even when it shares a word with
# one: "no failing tests are removed". The action has to follow an auxiliary, so "the renamed tests
# pass" still claims one. A modal is not listed: "the tests should pass" is how a reader writes the
# outcome they expect, and a recorded pass of that kind is what shows it.
_NOT_A_RESULT = re.compile(
    r"\b(?:is|are|was|were|be|been|get|gets)\s+(?:(?:not|never|also|still|just)\s+)?"
    r"(?:removed|deleted|disabled|skipped|suppressed|silenced|muted|ignored|renamed|touched"
    r"|changed|edited|modified|added)\b",
    re.IGNORECASE,
)
# No colon: "Tests: all passing" says its result after the colon, and splitting there left the
# subject and the result in different clauses.
_CLAIM_CLAUSE_BREAK = re.compile(r"[.;,]|\b(?:and|but|while|so)\b", re.IGNORECASE)


# A phrase that names a remote job is no claim about a local run. A CI job's name is a hyphen- or
# slash-joined token ("server-unittest pass") that often holds a kind word, so it is dropped whole
# rather than split to find one. A clause that speaks of CI, a workflow, GitHub Actions, a GitLab
# pipeline, merge request or MR, or "check on" a pull request, or holds a run URL, is a remote claim
# too. Matching a job name to a CI fact is
# a separate rule; here such a phrase contributes no local kind. The rule and what it leaves alone:
# [DEC-26](docs/design-reading-a-session.md#amended-2026-10-27-a-ci-job-named-in-the-reason-is-not-a-local-check)  # noqa: E501
_CI_RUN_URL = re.compile(
    r"https?://[^\s)]*/(?:actions/runs|pipelines|jobs)/\d+[^\s)]*", re.IGNORECASE
)
_REMOTE_MARK = "\ue000"
_RESULT_WORD = r"(?:pass(?:es|ed|ing)?|green|succe\w*|fail(?:s|ed|ing)?)"
_REMOTE_JOB = re.compile(
    r"(?<![\w-])[`'\"]?(?!type-?checks?\b)(?P<job>\w[\w.]*(?:[-/]\w[\w.]*)+)[`'\"]?"
    rf"(?:\s+(?:job|check))?(?:\s*[:(]\s*|\s+(?:is\s+)?){_RESULT_WORD}\b\)?",
    re.IGNORECASE,
)
# A ratio ("14/14 pass") and a path after "in", "under" or "of" ("tests in tests/unit pass") are
# local claims that merely look like a slash-joined job name.
_NOT_A_JOB = re.compile(r"^\d+(?:/\d+)+$")
_PATH_AFTER = re.compile(r"\b(?:in|under|of)\s+[`'\"]?$", re.IGNORECASE)
# Case matters for the two short words: "ci" and "actions" are ordinary words in a reason, and a
# hyphen or colon after one ("CI-related", "Actions: all tests pass") is not the remote service.
_REMOTE_CLAUSE = re.compile(
    r"(?<![\w-])(?:CI|Actions|MRs?)(?![\w-]|:)"
    rf"|(?i:\bworkflows?\b|\bchecks?\s+on\b|{_REMOTE_MARK}|github\s+actions|\b(?:in|on|via|per)\s+ci\b"
    r"|\bpipelines?\b|\bmerge\s+requests?\b|\bgitlab\s+ci\b)"
)


def _is_kind_list(job: str) -> bool:
    """Whether every part of a joined token is itself a check word: a list of kinds, not a job."""
    return all(
        any(pattern.match(segment) for pattern in _CHECK_WORDS.values())
        or all(
            any(pattern.match(part) for pattern in _CHECK_WORDS.values())
            for part in segment.lower().split("-")
        )
        for segment in job.lower().split("/")
    )


def _drop_remote_job(match: re.Match[str]) -> str:
    job = match["job"]
    if _NOT_A_JOB.match(job) or _is_kind_list(job):
        return match[0]
    if "/" in job and _path_after(match.string, match.start("job")):
        return match[0]
    return " "


def _path_after(text: str, end: int) -> bool:
    """Whether `text[:end]` ends in "in", "under" or "of" and a space, as `_PATH_AFTER` reads it.

    Searching the whole prefix for each job cost O(jobs x length). A match can only start in the
    blanks and the one quote just before `end`, and the word before them, so only that is searched.
    """
    start = end
    while start > 0 and text[start - 1].isspace():
        start -= 1
    if start > 0 and text[start - 1] in _REMOTE_JOB_QUOTES:
        start -= 1
    while start > 0 and text[start - 1].isspace():
        start -= 1
    return _PATH_AFTER.search(text, max(0, start - len("under")), end) is not None


# A remote job's name runs to the end of a run of these characters: what may follow it (a quote,
# a blank, `:` or `(`) is never one of them. The old pattern restarted after every `.` and `/` of a
# token and read each restart to the token's end, O(length^2): 16.9 s for one 16,000-character
# reason. `_remote_jobs` tries each run once, at the one start the pattern would accept.
_REMOTE_JOB_RUN = re.compile(r"[\w./-]+")
_REMOTE_JOB_TAIL = re.compile(
    rf"[`'\"]?(?:\s+(?:job|check))?(?:\s*[:(]\s*|\s+(?:is\s+)?){_RESULT_WORD}\b\)?",
    re.IGNORECASE,
)
_REMOTE_JOB_TYPE_CHECK = re.compile(r"type-?checks?\b", re.IGNORECASE)
_REMOTE_JOB_QUOTES = "`'\""


def _job_start(text: str, start: int, end: int, resume: int) -> int | None:
    """The leftmost offset of `text[start:end]`, at or after `resume`, where `_REMOTE_JOB` may begin
    its job: the run's start or just after a `.` or `/`, a word character, and from there segments
    joined by `-` or `/` each followed by a word character, with at least one joiner.
    """
    joined = broken = False
    valid = [False] * (end - start)
    for at in range(end - 1, start - 1, -1):
        char = text[at]
        if char in "-/":
            joined = True
            broken = broken or at + 1 == end or not _is_word(text[at + 1])
        valid[at - start] = joined and not broken and _is_word(char)
    for at in range(max(start, resume), end):
        if (
            valid[at - start]
            and (at == start or text[at - 1] in "./")
            and _REMOTE_JOB_TYPE_CHECK.match(text, at) is None
        ):
            return at
    return None


def _is_word(char: str) -> bool:
    """`\\w` on one character: a str pattern's word characters are `str.isalnum` and `_`."""
    return char.isalnum() or char == "_"


def _remote_jobs(text: str) -> Iterator[re.Match[str]]:
    """The matches `_REMOTE_JOB.finditer(text)` yields, in work linear in `text`.

    Each run is read once: its tail, then the leftmost start the pattern accepts, then one call of
    `_REMOTE_JOB` itself bounded to the run and its tail, so the match objects, groups and spans
    are the pattern's own.
    """
    resume = 0
    for run in _REMOTE_JOB_RUN.finditer(text):
        start, end = run.span()
        if end <= resume:
            continue
        tail = _REMOTE_JOB_TAIL.match(text, end)
        if tail is None:
            continue
        at = _job_start(text, start, end, resume)
        if at is None:
            continue
        found = None
        # A quote just before the run opens the match when the character before it allows.
        if at == start and start - 1 >= resume and text[start - 1] in _REMOTE_JOB_QUOTES:
            found = _REMOTE_JOB.match(text, start - 1, tail.end())
        if found is None:
            found = _REMOTE_JOB.match(text, at, tail.end())
        if found is not None:
            resume = found.end()
            yield found


def _drop_remote_jobs(text: str) -> str:
    """`_REMOTE_JOB.sub(_drop_remote_job, text)`, in linear work."""
    return _substituted(text, _remote_jobs(text), _drop_remote_job)


# A CI run URL ends where its run of non-blank, non-`)` characters ends, since the pattern's own
# last part reads to there, and the leftmost scheme in a run is the one the pattern would start at.
# The old pattern restarted at every `http://` of a token: 0.29 s per 16,000-character reason.
_URL_RUN = re.compile(r"[^\s)]+")
_URL_SCHEME = re.compile(r"https?://", re.IGNORECASE)


def _ci_run_urls(text: str) -> Iterator[re.Match[str]]:
    """The matches `_CI_RUN_URL.finditer(text)` yields, in work linear in `text`."""
    for run in _URL_RUN.finditer(text):
        start, end = run.span()
        scheme = _URL_SCHEME.search(text, start, end)
        if scheme is None:
            continue
        found = _CI_RUN_URL.match(text, scheme.start(), end)
        if found is not None:
            yield found


def _substituted(
    text: str, matches: Iterable[re.Match[str]], replace: Callable[[re.Match[str]], str]
) -> str:
    out: list[str] = []
    last = 0
    for match in matches:
        out.extend((text[last : match.start()], replace(match)))
        last = match.end()
    out.append(text[last:])
    return "".join(out)


def _local_clauses(text: str) -> list[str]:
    """The clauses of a line that can speak of a local run, remote phrasing removed."""
    marked = _drop_remote_jobs(
        _substituted(text, _ci_run_urls(text), lambda _match: f" {_REMOTE_MARK} ")
    )
    return [
        clause for clause in _CLAIM_CLAUSE_BREAK.split(marked) if not _REMOTE_CLAUSE.search(clause)
    ]


def _claims_result(text: str, kind: str) -> bool:
    """Whether one clause of the line speaks of this kind of check and says how it came out.

    An outcome line keeps the plain clause split; only a goal verdict reads remote phrasing out of
    its reason first (`_verdict_check_kinds`).
    """
    return _clauses_claim_result(_CLAIM_CLAUSE_BREAK.split(text), kind)


def _clauses_claim_result(clauses: Iterable[str], kind: str) -> bool:
    return any(
        _LINE_KINDS[kind].search(clause)
        and _RESULT_CLAIM.search(clause)
        and not _NOT_A_RESULT.search(clause)
        for clause in clauses
    )


def _check_kinds(command: str) -> frozenset[str]:
    words = [os.path.basename(word) for word in command.split()]
    return frozenset(
        kind for kind, pattern in _CHECK_WORDS.items() if any(pattern.match(word) for word in words)
    )


def _same_path(a: str, b: str) -> bool:
    return a == b or a.endswith(f"/{b}") or b.endswith(f"/{a}")


def covers_line(text: str, command: str) -> bool:
    """Whether a check's command plainly covers an outcome line.

    A line that names a path is covered by a check that names it too; one that names none, by a
    check of a kind the line claims a result for ("the tests pass", "lint is clean"). A line that
    only shares the keyword ("the lint config is left alone") claims none, and a pass of the same
    kind on a different target does not cover a line about this one.
    """
    named = _path_tokens(text, files=True)
    if named:
        words = command.split()
        targets = [word.rstrip("/").removeprefix("./") for word in words if "/" in word]
        targets += [word for word in words if _FILE_NAME.search(word)]
        return any(_same_path(path, target) for path in named for target in targets)
    return any(_claims_result(text, kind) for kind in _check_kinds(command))


# What may stand before a check noun without narrowing it: "the", "all the", "every", and the
# quantities of a result claim ("no test failures", "12 tests pass").
_UNQUALIFIED = frozenset({"the", "all", "every", "each", "existing", "our", "my", "no", "zero"})
# The word before those, when it only introduces the clause ("make sure the tests pass") and does
# not say which tests. A closed list: any other word there is read as a qualifier, which only ever
# leaves a line to the model's own citations.
_LEAD_IN = frozenset(
    {"sure", "ensure", "that", "confirm", "verify", "check", "if", "whether", "when", "and", "but",
     "so", "then", "also", "please", "should", "must", "make", "we", "i", "you", "expect", "want",
     "need", "keep", "still", "now", "finally", "both"}
)  # fmt: skip


def _unqualified_before(words: list[str]) -> bool:
    """Whether what precedes a check noun leaves it unqualified: nothing, an article or quantity,
    or a lead-in word beyond those."""
    rest = list(words)
    while rest and (rest[-1].lower() in _UNQUALIFIED or rest[-1].isdigit()):
        rest.pop()
    return not rest or rest[-1].lower() in _LEAD_IN


# A phrase after the noun that says which tests: "tests for the parser", "tests in the frontend".
_POSTMODIFIER = re.compile(
    r"\b(?:for|in|of|on|under|inside|within|from|covering)\s+(?:the\s+|our\s+|my\s+)?\w",
    re.IGNORECASE,
)


def _names_the_check_unqualified(text: str, command: str) -> bool:
    """Whether the line's result clause names a kind of check this command is, with no qualifier.

    A pass of `pytest -q` is about the tests, not about "the frontend tests" or "the e2e tests":
    a language, an area, "unit", "new" or a project name before the noun, or a phrase such as "for
    the parser" after it, says which tests, and a pass of another set does not show them (owner,
    2026-11-01). Every clause that names the noun must be unqualified, so a second clause cannot
    hide a qualified one, and a line that also names a kind of check this command is not cannot be
    covered by it. Only `covering_checks` asks, because `covers_line` also serves the running-turn
    guard (`_bears_on`), where narrowing it would let more mid-flight departures stand.
    """
    kinds = _check_kinds(command)
    judged = _clauses_judging_a_result(text)
    if any(
        kind not in kinds and noun.search(clause)
        for clause in judged
        for kind, noun in _LINE_KINDS.items()
    ):
        return False
    named = False
    for clause in judged:
        for kind in kinds:
            found = _LINE_KINDS[kind].search(clause)
            if not found:
                continue
            if _POSTMODIFIER.search(clause[found.end() :]) or not _unqualified_before(
                re.findall(r"[\w'-]+", clause[: found.start()])
            ):
                return False
            named = named or _claims_a_result(clause)
    return named


def _claims_a_result(clause: str) -> bool:
    return bool(_RESULT_CLAIM.search(clause) and not _NOT_A_RESULT.search(clause))


def _clauses_judging_a_result(text: str) -> list[str]:
    """The clauses of a line that say how a check came out, with a bare kind of check ahead of
    one ("Lint" in "Lint and tests pass") sharing its result. Anything else in the line, such as
    "the lint config is left alone", claims no result and neither qualifies nor blocks a cover."""
    judged: list[str] = []
    shared = False
    for clause in reversed(_CLAIM_CLAUSE_BREAK.split(text)):
        bare = re.sub(r"^\s*(?:(?:the|all|our|my)\s+)?", "", clause).strip()
        if _claims_a_result(clause):
            judged.append(clause)
            shared = True
        elif shared and any(noun.fullmatch(bare) for noun in _LINE_KINDS.values()):
            judged.append(clause)
        else:
            shared = False
    return judged[::-1]
