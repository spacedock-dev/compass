"""What a session checkout's branch names, for the lane session join.

The owner ruled (2026-12-01) that a session with no lane folder joins the one tracker lane its
branch names. The branch and remote come from `io.plan_session_checkout` and stay in this
process: only the matched session keys are published.
"""

from __future__ import annotations

import re
from itertools import pairwise
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Mapping

    from compass_runtime.io import PlanCheckout

    from .model import IssueRef

# Why a lane's sessions are what they are when none is listed. SECURITY.md's published plan
# fields own the meanings.
NONE_FOUND: Final = "none-found"
CANNOT_MATCH: Final = "cannot-match"
NOT_CHECKED: Final = "not-checked"
REASONS: Final = (NONE_FOUND, CANNOT_MATCH, NOT_CHECKED)

# A key counts as a separate word: `drc-5675-fix` names DRC-5675, `drc-5675abc` names nothing,
# and `py-3.12` is a version, not PY-3.
_LINEAR = re.compile(r"(?<![a-z0-9])([a-z][a-z0-9]{0,9}-[1-9][0-9]{0,8})(?![a-z0-9.])")
_NUMBER = re.compile(r"[1-9][0-9]{0,8}")
_DIGITS = re.compile(r"[0-9]+")
_HASH = re.compile(r"(?<![0-9a-z])#([1-9][0-9]{0,8})(?![0-9])")
_TOKEN = re.compile(r"([-_.])")
_ISSUE_WORDS = frozenset({"issue", "issues", "gh"})


def _number(tokens: list[str], separators: list[str], index: int) -> int | None:
    # A run of numbers is a date or a version, not an issue: 2026-12-01, 1.2. A number
    # followed by `.` is a version too: release/2.x.
    token = tokens[index]
    following = tokens[index + 1] if index + 1 < len(tokens) else ""
    separator = separators[index] if index < len(separators) else ""
    if _NUMBER.fullmatch(token) and separator != "." and not _DIGITS.fullmatch(following):
        return int(token)
    return None


def issue_keys(branch: str) -> tuple[set[str], set[int]]:
    """Linear keys (folded) and GitHub issue numbers a branch name spells out.

    A number counts when it opens a path segment (`1180-x`, `jared/1180-x`), follows `issue`,
    `issues` or `gh`, or is written `#1180`. `fix-1180` and `drc-1180` name no GitHub issue:
    a word before the number could be anything, including another tracker's key. A number or
    key followed by `.` is a version and names nothing.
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


def could_name(checkout: PlanCheckout, issue: IssueRef) -> bool:
    """Whether a branch of this checkout, read or not, could name the issue.

    Any branch could name a Linear issue; a GitHub one only in its own repository's checkout,
    so a checkout with no known origin names no GitHub issue.
    """
    return issue.provider == "linear" or checkout.origin == ("github.com", issue.scope)


def has_evidence(checkout: PlanCheckout, issue: IssueRef) -> bool:
    """Whether this checkout could have named the issue: a branch, and for GitHub its repository."""
    return checkout.branch is not None and could_name(checkout, issue)


def named_lanes(checkout: PlanCheckout, issues: Mapping[str, IssueRef]) -> set[str]:
    """The lanes whose issue the checkout's branch names.

    A GitHub number counts only in a checkout whose origin is that issue's repository on
    github.com (owner ruling, 2026-12-01). The caller links a session only to exactly one.
    """
    if checkout.branch is None:
        return set()
    keys, numbers = issue_keys(checkout.branch)
    return {
        slug
        for slug, issue in issues.items()
        if has_evidence(checkout, issue)
        and (
            issue.key.casefold() in keys
            if issue.provider == "linear"
            else int(issue.key) in numbers
        )
    }
