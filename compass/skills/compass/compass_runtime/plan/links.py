"""Tracker addresses: rebuilt from validated parts and published only on the provider's host.

The owner ruled that `/api/plan` may carry a tracker address only as an `https` address on
github.com or linear.app, rebuilt from the validated selector or identifier rather than echoed
from tracker text. SECURITY.md's published plan fields own the rule; this module is its one
implementation.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Literal

from compass_runtime.redaction import rows

from .model import Address, IssueRef

if TYPE_CHECKING:
    from collections.abc import Callable

GITHUB = "github.com"
LINEAR = "linear.app"
HOSTS = frozenset({GITHUB, LINEAR})
# Every part is checked again here, whatever validated it upstream.
_SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
LINEAR_KEY = re.compile(r"[A-Z][A-Z0-9]{0,9}-[1-9][0-9]{0,8}")
# Linear's short project ID, as its CLI reports `slugId`: no part of the project's name.
LINEAR_SLUG_ID = re.compile(r"[0-9a-f]{12}")


def github_repository(repo: str, kind: Literal["milestone", "issues"], number: int) -> Address:
    owner, name = repo.split("/")
    # The joined name lets a marker written `owner/repo` match; a marker with no `/` can match
    # it only where it already matches the owner or the repository (test_plan_links).
    return Address(GITHUB, (owner, name, kind, str(number)), (owner, name, repo))


def github_project(owner: str, form: Literal["orgs", "users"], number: int) -> Address:
    return Address(GITHUB, (form, owner, "projects", str(number)), (owner,))


def linear_project(workspace: str, slug_id: str) -> Address:
    return Address(LINEAR, (workspace, "project", slug_id), (workspace,))


def issue_address(issue: IssueRef) -> Address:
    if issue.provider == "github":
        return github_repository(issue.scope, "issues", int(issue.key))
    return Address(LINEAR, (issue.scope, "issue", issue.key), (issue.scope,))


def published(address: Address | None, marked: Callable[[str], bool] | None) -> str | None:
    """The address as an `https` URL, or None when any part fails the host rule.

    A privacy marker matching the owner, repository, `owner/repository` or workspace drops the
    link (owner ruling, 2026-12-01), and so does credential redaction that would change any part
    of it.
    """
    if address is None or address.host not in HOSTS:
        return None
    if not address.path or any(
        _SEGMENT.fullmatch(part) is None or part.strip(".") == "" for part in address.path
    ):
        return None
    if marked is not None and any(marked(name) for name in address.names):
        return None
    url = f"https://{address.host}/{'/'.join(address.path)}"
    if rows.redact_secrets(url) != url:
        return None
    return url
