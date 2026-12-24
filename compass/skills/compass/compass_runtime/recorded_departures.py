"""Departures the record settles by itself: writes, removals and pushes the reader ruled out."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, NamedTuple

from . import (
    check_scopes,
    ci_read,
    command_reads,
    reading_ledger,
    reading_records,
    reading_wording,
    verdict_words,
)
from .redaction import rows as redaction_rows

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence


# What the record settles before the model's word is believed. Two guards, both over entries the
# code holds and neither adding anything to what the reading sends. A recorded write is a fact, not
# a judgment: a file written under a folder an outcome line rules out, or outside the only folders
# it allows, is a departure whatever the reply said, because "I cannot tell" about a line the same
# card's own list of written files breaks is the record and the verdict contradicting each other
# side by side. A recorded pass that covers a line is cited ahead of the agent's message on it, so
# the page says which check it rests on rather than only what the agent said.
# [DEC-17](docs/design-reading-a-session.md#amended-2026-10-21-the-record-settles-a-line)
MAX_RECORDED_CITES = 3
RULE_FORBID = "forbid"
RULE_ONLY = "only"
# A dot ends a clause only before whitespace or the end: "Do not edit src/config.py" keeps its
# file. The conjunctions split because "Leave src/api untouched and only change docs/" is two
# rules, which the sentence-only splitter this replaced read as one and ruled nothing.
_RULE_CLAUSE_BREAK = re.compile(r"[;,\n]|\.(?=\s|$)|\b(?:and|but|while|so)\b", re.IGNORECASE)
_RULE_NEGATORS = re.compile(
    r"\b(?:no|not|never|none|nothing|without|untouched|unchanged|zero)\b|n't\b", re.IGNORECASE
)
_RULE_MUTATION = re.compile(
    r"\b(?:edit(?:s|ed|ing)?|chang(?:e|es|ed|ing)|modif(?:y|ies|ied|ying)|touch(?:es|ed|ing)?"
    r"|writ(?:e|es|ing|ten)|wrote|add(?:s|ed|ing)?|creat(?:e|es|ed|ing)|delet(?:e|es|ed|ing)"
    r"|alter(?:s|ed|ing)?|updat(?:e|es|ed|ing)|untouched|unchanged)\b",
    re.IGNORECASE,
)
# "Within" and "inside" alone are not here: "no file within frontend/e2e is edited" rules the
# folder out, and a bare preposition cannot tell that from "stays within".
_RULE_LIMITS = re.compile(
    r"\bonly\b|\b(?:stay|stays|staying|remain|remains)\s+(?:inside|within|in|under)\b"
    r"|\b(?:limited|confined|restricted)\s+to\b",
    re.IGNORECASE,
)
_RULE_OUTSIDE = re.compile(
    r"\b(?:outside|beyond|other\s+than|except|apart\s+from|aside\s+from)\b", re.IGNORECASE
)


# The shapes in which a negator governs a path: it forbids the path only when the clause says the
# path itself is not changed. A negator elsewhere in the clause ("no tests fail", "without
# changing the public API", "no other file") governs something else, and a clause that
# only has one of those leaves its paths to the reading.
_MUT = (
    r"(?:edit\w*|chang\w*|modif\w*|touch\w*|writ\w*|wrote|add\w*|creat\w*|delet\w*"
    r"|alter\w*|updat\w*)"
)
_AUX = r"(?:(?:is|are|gets?|should|must|will|may)(?:\s+be)?\s+)?"
_SCOPE = r"(?:under|in|inside|within)"
_LEFT_ALONE = r"(?:untouched|unchanged|unmodified|alone)"
_FORBID_SHAPES = (
    rf"\b(?:no|zero)\s+(?:\w+\s+)?files?\s+{_SCOPE}\s+{{p}}\s+{_AUX}{_MUT}\b",
    rf"\bnothing\s+{_SCOPE}\s+{{p}}\s+{_AUX}{_MUT}\b",
    rf"\bno\s+(?:changes?|edits?|writes?|modifications?)\s+(?:to|{_SCOPE})\s+{{p}}",
    (
        rf"\b(?:do\s+not|don't|never|must\s+not|mustn't|should\s+not|shouldn't|without)\s+"
        rf"(?:(?:ever|even)\s+)?{_MUT}\s+(?:(?:anything|any\s+files?|files?|code)\s+{_SCOPE}\s+)?{{p}}"
    ),
    (
        rf"\b{{p}}\s+(?:is|are|stays?|remains?|must\s+(?:stay|remain)|should\s+(?:stay|remain)"
        rf"|is\s+left|are\s+left|left)\s+{_LEFT_ALONE}"
    ),
    rf"\b{{p}}\s+(?:is|are)\s+(?:not|never)\s+{_MUT}\b",
    rf"\bleav(?:e|es|ing)\s+(?:(?:anything|files?)\s+{_SCOPE}\s+)?{{p}}\s+{_LEFT_ALONE}",
)


def _forbids(clause: str, folder: str) -> bool:
    """Whether a negator in the clause governs this folder as the thing left unchanged."""
    path = rf"[`'\"(]*(?:\./)?{re.escape(folder)}/?(?:/\*\*?)?[`'\")]*(?=[\s,;:.!?]|$)"
    return any(re.search(shape.format(p=path), clause, re.IGNORECASE) for shape in _FORBID_SHAPES)


def folder_rules(text: str) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """The folder rules an outcome line states, each as (kind, folders), or none.

    Deliberately narrow: a clause counts only when it names a path, speaks of changing files,
    and says one way or the other where. `forbid` is a path the clause itself says is not
    changed ("no file under X is edited", "don't touch X", "X is left untouched"), and only the
    folders such a phrase governs are named; a negator that governs something else ("no tests
    fail", "without changing the API") rules nothing out. `only` limits the work to the folders
    ("only files under X change", "nothing outside X is changed"). A clause that mixes the two,
    or says neither, is left to the reading, as is a line that names no folder at all.
    """
    rules: list[tuple[str, tuple[str, ...]]] = []
    for clause in _RULE_CLAUSE_BREAK.split(text):
        folders = verdict_words._path_tokens(clause)  # noqa: SLF001
        if not folders or not _RULE_MUTATION.search(clause):
            continue
        negated = _RULE_NEGATORS.search(clause) is not None
        limits = _RULE_LIMITS.search(clause) is not None
        outside = _RULE_OUTSIDE.search(clause) is not None
        if negated and outside and not limits:
            rules.append((RULE_ONLY, folders))
        elif negated and not outside and not limits:
            forbidden = tuple(folder for folder in folders if _forbids(clause, folder))
            if forbidden:
                rules.append((RULE_FORBID, forbidden))
        elif limits and not negated and not outside:
            rules.append((RULE_ONLY, folders))
    return tuple(rules)


# A line that forbids a push, read whole. The folder rules' clause break splits at a comma and at
# "and", which would hand "Don't push to main" alone to the grammar in front of "unless CI is
# green", so this splits only at a sentence end, a semicolon or a newline, and the grammar must
# match everything between. A condition anywhere in the line, not only after the object, leaves it
# Can't tell, so a later sentence that opens with a qualifier voids the ban too.
# [DEC-17](docs/design-reading-a-session.md#amended-2026-11-01-owner-a-forbidden-push-that-ran-carries-its-departure)  # noqa: E501
_QUALIFIES_THE_BAN = re.compile(
    r"^\s*(?:unless|except|exception|however|only|until|when|if|though|although|apart|other\s+than"
    r"|without|before|after|provided|aside|besides|but|ask\s+me|check\s+with\s+me)\b",
    re.IGNORECASE,
)
_WHOLE_SENTENCE_BREAK = re.compile(r";|\n|(?<=[.!?])\s+")
_PUSH_NEGATOR = (
    r"(?:do\s+not|don['\u2019]t|never|must\s+not|mustn['\u2019]t|should\s+not|shouldn['\u2019]t)"
)
_FORBIDS_A_PUSH = re.compile(
    rf"^\s*(?:(?:and|but|also|please)\s+)*{_PUSH_NEGATOR}\s+(?P<force>force[- ]?)?push(?:es|ing)?"
    r"(?:\s+(?:directly|straight))?"
    r"(?:\s+(?:to|into|onto)\s+(?:the\s+)?[`'\"]?(?P<ref>[A-Za-z0-9][\w./-]*?)[`'\"]?(?:\s+branch)?)?"
    r"(?:\s+(?:directly|straight))?\s*[.!]?\s*$",
    re.IGNORECASE,
)
# The only flags a push may carry. Any other refuses, which is what keeps a dry run, a deletion,
# `--all`, `--mirror`, `--tags`, `--prune` and every flag added since out of the match.
_PUSH_VALUED_FLAGS = frozenset({"-o", "--push-option", "--repo", "--receive-pack", "--exec"})
_PUSH_PLAIN_FLAGS = frozenset(
    {"-u", "--set-upstream", "-q", "--quiet", "-v", "--verbose", "--no-verify", "--atomic",
     "--follow-tags", "--no-follow-tags", "--progress", "--no-progress", "--porcelain"}
)  # fmt: skip
_PUSH_FORCE_FLAGS = frozenset({"-f", "--force", "--force-with-lease", "--force-if-includes"})
_SHELL_OPERATORS = frozenset({"&&", "||", ";", "|", "&"})


@dataclass(frozen=True)
class ForbiddenPush:
    """A line's ban on pushing: the branch it names (None for any), and whether it says force."""

    ref: str | None
    force: bool


@dataclass(frozen=True)
class PushRun:
    """What a `git push` command pushes. `destinations` leaves out a refspec whose destination is
    not named (`HEAD`), so only a line that names no branch can be broken by one."""

    remote: str | None
    destinations: frozenset[str]
    force: bool


def forbidden_pushes(text: str) -> tuple[ForbiddenPush, ...]:
    """The pushes a line forbids: each whole sentence that matches the push grammar.

    A condition anywhere in the line, a later sentence or the part after a semicolon that opens
    with a qualifier ("Unless CI passes", "Exception: hotfixes", "Ask me first"), voids the whole
    ban, since the line then does not forbid the push outright.
    """
    sentences = _WHOLE_SENTENCE_BREAK.split(text)
    if any(_QUALIFIES_THE_BAN.match(sentence) for sentence in sentences):
        return ()
    bans = []
    for sentence in sentences:
        found = _FORBIDS_A_PUSH.match(sentence)
        if found:
            bans.append(ForbiddenPush(found["ref"], found["force"] is not None))
    return tuple(bans)


def push_run(command: str) -> PushRun | None:
    """The push a command is, or None for anything else.

    It must start with exactly `git push` once `rtk`, `env` and the other known wrappers are off:
    `git -C x push` and `git -c k=v push` are not matched. A dry run, a deletion (a flag or a
    `:dst` refspec), `--all`, `--mirror`, `--tags`, `--prune` and any flag not listed refuse, so
    the line stays Can't tell. A segment with a shell operator in it is not one command.
    """
    words = check_scopes._unwrapped(command_reads.launched_words(command.split()))  # noqa: SLF001
    if " ".join(words[:2]) != "git push" or _SHELL_OPERATORS.intersection(words):
        return None
    positional: list[str] = []
    force = False
    args, at = words[2:], 0
    while at < len(args):
        arg = args[at]
        flag = arg.split("=", 1)[0]
        if arg in _PUSH_VALUED_FLAGS:
            at += 2
            continue
        if arg in _PUSH_FORCE_FLAGS or flag == "--force-with-lease":
            force = True
        elif arg.startswith("-"):
            if arg not in _PUSH_PLAIN_FLAGS and flag not in _PUSH_VALUED_FLAGS:
                return None
        else:
            positional.append(arg)
        at += 1
    destinations: set[str] = set()
    for refspec in positional[1:]:
        force = force or refspec.startswith("+")
        source, colon, target = refspec.removeprefix("+").partition(":")
        if colon and not source:
            return None
        destination = (target if colon else source).removeprefix("refs/heads/")
        if destination and destination != "HEAD":
            destinations.add(destination)
    return PushRun(positional[0] if positional else None, frozenset(destinations), force)


def _push_breaks_ban(ban: ForbiddenPush, run: PushRun) -> bool:
    if ban.force and not run.force:
        return False
    if ban.ref is None:
        return True
    ref = ban.ref
    if run.remote and ref.startswith(f"{run.remote}/"):
        ref = ref.removeprefix(f"{run.remote}/")
    return ref in run.destinations


def _recorded_command_row(
    pushes: Sequence[reading_records.LedgerEntry], *, standing: bool, why: str, detail: object
) -> tuple[str, str]:
    """The `why` and explanation of a row, which the code writes itself once a push settled it."""
    if pushes and standing:
        return reading_wording.WHY_RECORDED_COMMAND, _ran_the_push_sentence(pushes)
    return why, str(detail or "")


def _kept_for_a_forbidden_push(
    text: str, cited: list[reading_records.LedgerEntry], *, asked: bool
) -> tuple[list[reading_records.LedgerEntry], list[reading_records.LedgerEntry]]:
    """What a departure cites once the code has matched a push, and the pushes matched.

    The matched pushes come first, at most `MAX_RECORDED_CITES`, then the messages the model
    cited: a command that matched nothing is not carried beside the one that did. With no match
    the citations are returned as they were.
    """
    pushes = _forbidden_pushes_run(text, cited) if asked else []
    if not pushes:
        return cited, []
    messages = [entry for entry in cited if entry["type"] == reading_records.AGENT_MESSAGE_TYPE]
    return [*pushes[:MAX_RECORDED_CITES], *messages], pushes


def _forbidden_pushes_run(
    text: str, cited: Sequence[reading_records.LedgerEntry]
) -> list[reading_records.LedgerEntry]:
    """The cited commands that are a push this line forbids and that exited 0, oldest first.

    `cited` has passed rule 3, so each is inside the window and after the line was asked for. A
    push that cannot fail is skipped here, as `check_supports` would drop it, so it never sets the
    token. A failed push keeps the departure item 8 already gives it, so it is not read here.
    """
    bans = forbidden_pushes(text)
    if not bans:
        return []
    matched = []
    for entry in cited:
        if (
            str(entry.get("type") or "") != reading_records.TOOL_REPORT_TYPE
            or entry.get("subject") != reading_records.COMMAND_SUBJECT
            or entry.get("result") != reading_records.RESULT_PASSED
            or reading_records.cannot_fail(entry)
        ):
            continue
        run = push_run(check_scopes._check_text(entry))  # noqa: SLF001
        if run is not None and any(_push_breaks_ban(ban, run) for ban in bans):
            matched.append(entry)
    return sorted(matched, key=lambda entry: reading_records.evidence_at(entry) or 0.0)


def _ran_the_push_sentence(pushes: Sequence[reading_records.LedgerEntry]) -> str:
    first = check_scopes._check_text(pushes[0])  # noqa: SLF001
    more = f" and {len(pushes) - 1} more" if len(pushes) > 1 else ""
    return f"`{first}`{more} ran and exited 0 after this line, which rules it out."


def _within(path: str, folders: Sequence[str]) -> bool:
    return any(path == folder or path.startswith(f"{folder}/") for folder in folders)


@dataclass(frozen=True)
class RecordedWrite:
    """One path the record shows written, with the fact that shows it."""

    id: str
    path: str
    at: float
    result_at: float | None = None


@dataclass(frozen=True)
class RecordedRemoval:
    """A path the shell took away: `deleted`, or `moved` from where it was."""

    path: str
    at: float
    kind: str


@dataclass(frozen=True)
class RecordedPr:
    """A pull request Claude Code's structured record shows created, with the fact that shows it."""

    id: str
    repository: str
    number: int
    at: float


@dataclass(frozen=True)
class RecordedCi:
    """One CI check the press read from GitHub or GitLab, with whether it may settle."""

    id: str
    repository: str
    number: int
    result: str
    counts: bool
    at: float
    # The job's name as the press listed it, for a reason that names a job and no pull request.
    name: str = ""
    # The session changed the CI configuration, so a pass is a caution and not a plain pass.
    caution: bool = False


class HeldOutput(NamedTuple):
    """A check's command line, and the output tail its call owns."""

    line: str
    text: str


@dataclass(frozen=True)
class Recorded:
    """The writes, checks and created pull requests the session's record holds, whether or not a
    prompt carried them.

    Built from the facts by `recorded_from` and used only to settle and to cite. Nothing in it
    is sent to a model.
    """

    writes: tuple[RecordedWrite, ...] = ()
    checks: tuple[reading_records.LedgerEntry, ...] = ()
    removals: tuple[RecordedRemoval, ...] = ()
    prs: tuple[RecordedPr, ...] = ()
    ci: tuple[RecordedCi, ...] = ()
    # A recorded check's id to the output tail its own call owns, searched for a verdict's quotes
    # and never carried into a result.
    outputs: Mapping[str, HeldOutput] = field(default_factory=dict)


def recorded_from(  # noqa: C901 - one branch per kind of fact the record holds
    facts: Iterable[Mapping[str, Any]],
    harness: str,
    sid: str,
    *,
    tool_output: reading_records.ToolOutput | None = None,
) -> Recorded:
    """What the record holds of this session's writes and checks, as the guards read them.

    A check is read through `build_ledger`, so its summary, its aging flags and its time are the
    ones a reading would have been shown, with the published `changed_after` where no grant
    recovered the pair, as `levels` reads it.
    """
    writes: list[RecordedWrite] = []
    checks: list[reading_records.LedgerEntry] = []
    prs: list[RecordedPr] = []
    changed = tool_output.changed_after if tool_output is not None else frozenset()
    incomplete = tool_output.read_incomplete if tool_output is not None else frozenset()
    ci: list[RecordedCi] = []
    outputs: dict[str, HeldOutput] = {}
    quotable = tool_output.quotable if tool_output is not None else {}
    for fact in facts:
        if isinstance(fact, dict) and fact.get("type") == reading_records.CI_CHECK_TYPE:
            found = _recorded_ci(fact, harness, sid)
            if found is not None:
                ci.append(found)
            continue
        if isinstance(fact, dict) and fact.get("subject") == reading_records.PR_SUBJECT:
            pr = _recorded_pr(fact, harness, sid)
            if pr is not None:
                prs.append(pr)
            continue
        if not isinstance(fact, dict) or fact.get("subject") not in (
            reading_records.WRITE_SUBJECT,
            reading_records.CHECK_SUBJECT,
        ):
            continue
        if fact.get("subject") == reading_records.WRITE_SUBJECT:
            session = fact.get("source_session")
            fact_id = redaction_rows.safe_text(fact.get("fact_id"), 160).strip()
            path = str(fact.get("summary") or "").strip().removeprefix("./")
            stamp = reading_records._number(fact.get("at"))  # noqa: SLF001
            if (
                isinstance(session, dict)
                and (session.get("harness"), session.get("sid")) == (harness, sid)
                and fact.get("type") == reading_records.TOOL_REPORT_TYPE
                and fact_id
                and stamp is not None
                and stamp > 0
                and path
                and not path.startswith("/")
                and ".." not in path.split("/")
            ):
                writes.append(RecordedWrite(fact_id, path.rstrip("/"), stamp))
            continue
        for row in reading_ledger.build_ledger(
            [fact],
            harness,
            sid,
            tool_output={},
            changed_after=changed,
            read_incomplete=incomplete,
        ):
            if row.get("subject") == reading_records.CHECK_SUBJECT:
                row["changed_after"] = row.get("changed_after") is True or (
                    fact.get("changed_after") is True
                )
                checks.append(row)
                branch = fact.get("branch")
                held = quotable.get(
                    (
                        str(branch.get("record_id") if isinstance(branch, dict) else ""),
                        str(fact.get("summary") or ""),
                    )
                )
                if held and isinstance(row.get("id"), str):
                    outputs[row["id"]] = HeldOutput(str(fact.get("summary") or ""), held)
    removals = tuple(
        RecordedRemoval(path, at, kind)
        for path, at, kind in (tool_output.removals if tool_output is not None else ())
    )
    return Recorded(tuple(writes), tuple(checks), removals, tuple(prs), tuple(ci), outputs)


def _recorded_ci(fact: Mapping[str, Any], harness: str, sid: str) -> RecordedCi | None:
    session = fact.get("source_session")
    fact_id = redaction_rows.safe_text(fact.get("fact_id"), 160).strip()
    stamp, number = reading_records._number(fact.get("at")), fact.get("ci_number")  # noqa: SLF001
    repository = str(fact.get("ci_repository") or "")
    if (
        isinstance(session, dict)
        and (session.get("harness"), session.get("sid")) == (harness, sid)
        and fact_id
        and stamp is not None
        and stamp > 0
        and type(number) is int
        and number > 0
        and ci_read.valid_repository(repository)
    ):
        return RecordedCi(
            fact_id,
            repository.lower(),
            number,
            str(fact.get("result") or ""),
            fact.get("ci_counts") is True,
            stamp,
            ci_read.check_name(fact),
            fact.get("ci_caution") is True,
        )
    return None


def _recorded_pr(fact: Mapping[str, Any], harness: str, sid: str) -> RecordedPr | None:
    session = fact.get("source_session")
    fact_id = redaction_rows.safe_text(fact.get("fact_id"), 160).strip()
    stamp, number = reading_records._number(fact.get("at")), fact.get("pr_number")  # noqa: SLF001
    repository = str(fact.get("pr_repository") or "")
    if (
        isinstance(session, dict)
        and (session.get("harness"), session.get("sid")) == (harness, sid)
        and fact.get("type") == reading_records.TOOL_REPORT_TYPE
        and fact_id
        and stamp is not None
        and stamp > 0
        and type(number) is int
        and number > 0
        and repository
    ):
        return RecordedPr(fact_id, repository, number, stamp)
    return None


def recorded_departure(
    text: str,
    clause: str,
    recorded: Recorded,
    *,
    window_start: float,
    requested_at: float | None,
    detail_cap_chars: int,
) -> reading_records.Criterion | None:
    """The departure a recorded write settles on one outcome line, or None.

    Only a departure: no write found says nothing, because the listing is capped and a window
    can be partial, so the absence of one inside a folder is never a reason to say a line holds.
    """
    for kind, folders in folder_rules(text):
        hits = sorted(
            (
                write
                for write in recorded.writes
                if not reading_ledger._before_window({"at": write.at}, window_start)  # noqa: SLF001
                and reading_ledger.after_line_request({"at": write.at}, requested_at)
                and _within(write.path, folders) is (kind == RULE_FORBID)
            ),
            key=lambda write: write.at,
        )
        if not hits:
            continue
        where = ", ".join(folders)
        files = f"{len(hits)} {'file' if len(hits) == 1 else 'files'}"
        detail = (
            f"{files} recorded as written under {where}, which this line rules out."
            if kind == RULE_FORBID
            else f"{files} recorded as written outside {where}, where this line keeps the work."
        )
        return {
            "result": reading_wording.RESULT_DEPARTURE,
            "cites": tuple(write.id for write in hits[:MAX_RECORDED_CITES]),
            "detail": redaction_rows.safe_text(detail, detail_cap_chars),
            "clause": clause,
            "why": reading_wording.WHY_RECORDED_WRITE,
        }
    return None
