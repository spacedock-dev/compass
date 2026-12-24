"""What a session checkout's branch names, for the lane session join.

The owner ruled (2026-12-01) that a session with no lane folder joins the one tracker lane its
branch names. `plan_checkouts.plan_session_checkout` supplies the branch and remote. The remote
stays in process. A matched branch may appear in the publisher's session explanation.
"""

from __future__ import annotations

import re
from itertools import pairwise
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from compass_runtime.plan_checkouts import PlanCheckout

    from .model import IssueRef

# Reasons for an empty or incomplete list. SECURITY.md's published plan fields own the meanings.
NONE_FOUND: Final = "none-found"
CANNOT_MATCH: Final = "cannot-match"
NOT_CHECKED: Final = "not-checked"
REASONS: Final = (NONE_FOUND, CANNOT_MATCH, NOT_CHECKED)

# A `.` after a key or number marks a version (`py-3.12`, `release/2.x`) unless a word other
# than a lone `x` follows it, as in `orc-3.wip` or `1180.fix-typo`.
_NOT_VERSION = r"(?!\.(?:[^a-z]|x(?![a-z0-9])|$))"
# A key counts as a separate word: `drc-5675-fix` names DRC-5675, `drc-5675abc` names nothing.
_LINEAR = re.compile(
    r"(?<![a-z0-9])([a-z][a-z0-9]{0,9}-[1-9][0-9]{0,8})(?![a-z0-9])" + _NOT_VERSION
)
_NUMBER = re.compile(r"[1-9][0-9]{0,8}")
_DIGITS = re.compile(r"[0-9]+")
_HASH = re.compile(r"(?<![0-9a-z])#([1-9][0-9]{0,8})(?![0-9])" + _NOT_VERSION)
_TOKEN = re.compile(r"([-_.])")
_ISSUE_WORDS = frozenset({"issue", "issues", "gh"})


def _number(tokens: list[str], separators: list[str], index: int) -> int | None:
    # A run of numbers is a date or a version, not an issue: 2026-12-01, 1.2. So is a number
    # followed by `.` and anything but a word: release/2.x, 1180.-x (see _NOT_VERSION).
    token = tokens[index]
    following = tokens[index + 1] if index + 1 < len(tokens) else ""
    separator = separators[index] if index < len(separators) else ""
    version = separator == "." and not (following[:1].isalpha() and following != "x")
    if _NUMBER.fullmatch(token) and not version and not _DIGITS.fullmatch(following):
        return int(token)
    return None


def issue_keys(branch: str) -> tuple[set[str], set[int]]:
    """Linear keys (folded) and GitHub issue numbers a branch name spells out.

    A number counts when it opens a path segment (`1180-x`, `jared/1180-x`), follows `issue`,
    `issues` or `gh`, or is written `#1180`. `fix-1180` and `drc-1180` name no GitHub issue:
    a word before the number could be anything, including another tracker's key. A number or
    key followed by `.` is a version and names nothing, unless a word other than `x` follows the
    `.`: `release/2.x` and `py-3.12` name nothing, `orc-3.wip` names ORC-3.
    """
    folded = branch.casefold()
    keys = set(_LINEAR.findall(folded))
    numbers = {int(found) for found in _HASH.findall(folded)}
    for segment in folded.split("/"):
        parts = _TOKEN.split(segment)
        tokens, separators = parts[0::2], parts[1::2]
        if (first := _number(tokens, separators, 0)) is not None:
            numbers.add(first)
        for index, (before, _) in enumerate(pairwise(tokens), start=1):
            if before in _ISSUE_WORDS and (found := _number(tokens, separators, index)) is not None:
                numbers.add(found)
    return keys, numbers


def _unplaced(checkout: PlanCheckout) -> bool:
    """Whether Compass cannot place the checkout's repository, so any might be it.

    An origin it could not read, or that is not on github.com, such as an SSH host alias. A
    checkout with no origin remote is placed: it is in no repository.
    """
    if checkout.origin is None:
        return not checkout.origin_absent
    return checkout.origin[0] != "github.com"


def _in(checkout: PlanCheckout, repositories: tuple[str, ...]) -> bool:
    return (
        checkout.origin is not None
        and checkout.origin[0] == "github.com"
        and checkout.origin[1].casefold() in repositories
    )


def could_name(checkout: PlanCheckout, issue: IssueRef) -> bool:
    """Whether a branch of this checkout, read or not, could name the issue.

    A GitHub issue only in a checkout of its own repository, and a Linear one that its source
    limits to listed repositories only in one of those, or in one Compass cannot place
    (`_unplaced`). A Linear issue with no such limit could be named anywhere. A checkout with no
    origin remote names no GitHub issue, and no limited Linear one.
    """
    if issue.provider == "linear":
        return (
            issue.branch_repos is None or _in(checkout, issue.branch_repos) or _unplaced(checkout)
        )
    return _unplaced(checkout) or checkout.origin == ("github.com", issue.scope)


def has_evidence(checkout: PlanCheckout, issue: IssueRef) -> bool:
    """Whether this checkout could have named the issue: a branch that names some issue, and its
    repository when the issue is GitHub's or its Linear source lists repositories."""
    if not names_an_issue(checkout.branch):
        return False
    if issue.provider == "linear":
        return issue.branch_repos is None or _in(checkout, issue.branch_repos)
    return checkout.origin == ("github.com", issue.scope)


def _spells(issue: IssueRef, keys: set[str], numbers: set[int]) -> bool:
    if issue.provider == "linear":
        return issue.key.casefold() in keys
    return int(issue.key) in numbers


def unsure_lanes(checkout: PlanCheckout, issues: Mapping[str, IssueRef]) -> set[str]:
    """The lanes whose key or number a read branch spells out in a checkout Compass cannot place.

    A Linear lane only when its source lists repositories: without that, any checkout is evidence.
    """
    if checkout.branch is None:
        return set()
    keys, numbers = issue_keys(checkout.branch)
    return {
        slug
        for slug, issue in issues.items()
        if _spells(issue, keys, numbers)
        and could_name(checkout, issue)
        and not has_evidence(checkout, issue)
    }


def named_lanes(checkout: PlanCheckout, issues: Mapping[str, IssueRef]) -> set[str]:
    """The lanes whose issue the checkout's branch names.

    A GitHub number counts only in a checkout whose origin is that issue's repository on
    github.com (owner ruling, 2026-12-01), and so does a Linear key whose source lists
    repositories. The caller links a session only to exactly one.
    """
    if checkout.branch is None:
        return set()
    keys, numbers = issue_keys(checkout.branch)
    return {
        slug
        for slug, issue in issues.items()
        if has_evidence(checkout, issue) and _spells(issue, keys, numbers)
    }


# A prompt names an issue only in a form no other text takes by accident: the issue's own web
# address, or `owner/repo#number` (owner ruling, 2026-12-07). A bare `#2` or `DRC-5` could be
# anything, including another repository's issue or a version.
_GITHUB_ISSUE_URL = re.compile(
    r"\bhttps?://(?:www\.)?github\.com/([a-z0-9][a-z0-9-]{0,38})/([a-z0-9._-]{1,100})"
    r"/issues/([1-9][0-9]{0,8})(?![0-9])",
    re.IGNORECASE,
)
_GITHUB_REFERENCE = re.compile(
    r"(?<![\w./-])([a-z0-9][a-z0-9-]{0,38})/([a-z0-9._-]{1,100})#([1-9][0-9]{0,8})(?!\w|\.[0-9])",
    re.IGNORECASE,
)
_LINEAR_ISSUE_URL = re.compile(
    r"\bhttps?://linear\.app/([a-z0-9_-]{1,64})/issue/([a-z][a-z0-9]{0,9}-[1-9][0-9]{0,8})"
    r"(?![0-9])",
    re.IGNORECASE,
)


def _prompt_issues(text: str, clip: int | None) -> set[tuple[str, str, str]]:
    # A prompt as long as the cap may have been cut there, and a number or key that ends the text
    # may be the front of a longer one: `/issues/1180` cut to `/issues/11`.
    cut = clip is not None and len(text) >= clip
    named: set[tuple[str, str, str]] = set()
    for pattern in (_GITHUB_ISSUE_URL, _GITHUB_REFERENCE, _LINEAR_ISSUE_URL):
        for found in pattern.finditer(text):
            if cut and found.end() == len(text.rstrip()):
                continue
            if pattern is _LINEAR_ISSUE_URL:
                workspace, key = found.groups()
                named.add(("linear", workspace.casefold(), key.casefold()))
            else:
                owner, repo, number = found.groups()
                named.add(("github", f"{owner}/{repo}".casefold(), str(int(number))))
    return named


def prompt_lanes(
    prompts: Iterable[str], issues: Mapping[str, IssueRef], *, clip: int | None = None
) -> set[str]:
    """The lanes whose issue a session's prompt names by address or `owner/repo#number`.

    The caller joins a session only when exactly one lane is named, as with a branch. An issue
    outside the plan is not counted, so a prompt naming it beside one plan issue still joins.
    `clip` is the length a stored prompt was cut to, if any: a link ending a text that long is
    ignored, since it may have lost digits.
    """
    named: set[tuple[str, str, str]] = set()
    for text in prompts:
        named |= _prompt_issues(text, clip)
    return {
        slug
        for slug, issue in issues.items()
        if (issue.provider, issue.scope.casefold(), issue.key.casefold()) in named
    }


def names_an_issue(branch: str | None) -> bool:
    """Whether a branch spells out any issue at all.

    A checkout on `main` says nothing about which issue its session works on, so it is not
    evidence that nobody works on a lane (owner ruling, 2026-12-07): a coordinating session on
    the default branch may be driving any of them from a worktree.
    """
    if branch is None:
        return False
    keys, numbers = issue_keys(branch)
    return bool(keys or numbers)
