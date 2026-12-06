"""Typed selectors from the owned Plan settings file."""

from __future__ import annotations

import re
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal

from . import grammar, model

if TYPE_CHECKING:
    from collections.abc import Mapping

_OWNER = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}")
_REPO = re.compile(r"[A-Za-z0-9._-]{1,100}")
_NODE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_=/+:-]{0,255}")
MAX_SOURCES = 32
MAX_NUMBER = 10_000_000
MAX_ASK_LABELS = 32
MAX_ASK_LABEL_CHARS = 128
MAX_BRANCH_REPOS = 32
GITHUB_SOURCE_LABELS = MappingProxyType(
    {
        "milestone": "GitHub milestone",
        "parent-issue": "GitHub parent issue",
        "project": "GitHub project",
    }
)
LINEAR_SOURCE_LABELS = MappingProxyType(
    {"project": "Linear project", "milestone": "Linear project milestone"}
)

type SourceKey = tuple[str, str, str, int] | tuple[str, str, str, str, str | None]
type GitHubDeclaration = RepositoryDeclaration | ProjectDeclaration
type Declaration = GitHubDeclaration | LinearDeclaration


class InvalidAskLabels(grammar.SettingsError):
    """Report the refused field without exposing its values."""

    def __init__(self, field: str, *, outside_ask_labels: bool = False) -> None:
        super().__init__()
        self.field = field
        self.outside_ask_labels = outside_ask_labels

    @property
    def problem(self) -> str:
        if self.outside_ask_labels:
            return "add each review label to ask_labels or remove it from review_labels"
        return (
            f"invalid {self.field} (a list of 1 to {MAX_ASK_LABELS} different labels, each not "
            f"blank and at most {MAX_ASK_LABEL_CHARS} characters)"
        )


class InvalidBranchRepos(grammar.SettingsError):
    """Report the refused field without exposing its values."""


class InvalidDoneWhen(grammar.SettingsError):
    """Report the refused field without exposing its value."""


class InvalidIssueText(grammar.SettingsError):
    """Report the refused switch without exposing its value."""

    problem = "invalid issue_text (use true or false)"


class OtherProviderKey(grammar.SettingsError):
    """A key the other provider takes, found on this source: its name and who takes it."""

    def __init__(self, key: str, provider: str) -> None:
        super().__init__()
        self.key = key
        self.provider = provider


_LINEAR_KEYS = ("branch_repos", "workspace", "project", "milestone")
_GITHUB_KEYS = ("repo", "owner", "status_field")


def _other_provider_key(exc: grammar.UnknownKeyError, keys: tuple[str, ...], provider: str) -> None:
    for name in exc.names:
        if name in keys:
            raise OtherProviderKey(name, provider) from None


def _github_keys(raw: dict[str, object], required: str, optional: str) -> dict[str, object]:
    try:
        return grammar.keys(raw, required, optional=optional)
    except grammar.UnknownKeyError as exc:
        _other_provider_key(exc, _LINEAR_KEYS, "Linear")
        raise


class EntryRefused(grammar.SettingsError):
    """One entry of the `trackers` list is refused: its 1-based number and a closed reason.

    The reason may name a key, never a value: settings can hold private names and paths.
    """

    def __init__(self, number: int, problem: str) -> None:
        super().__init__()
        self.number = number
        self.problem = problem

    def __str__(self) -> str:
        return f"Tracker {self.number}: {self.problem}"


# Every key Compass knows is lower-case letters and underscores, at most 18 characters. A key
# outside this shape is never echoed: it may be a credential pasted as a name. Digits are refused
# because a lower-case hex key (32 characters) passes `redact_secrets`; this matches the letters-
# only rule `diagnostics._plan_status_word` applies to the other text --diagnose echoes.
_PLAIN_KEY = re.compile(r"[a-z][a-z_]{0,23}")
_KEY_NAMES_SHOWN = 3


def _unknown_key_problem(names: tuple[str, ...]) -> str:
    plain = [name for name in names if _PLAIN_KEY.fullmatch(name)]
    if len(plain) != len(names) or not plain:
        return "Compass does not know a key in this entry"
    shown = ", ".join(f'"{name}"' for name in plain[:_KEY_NAMES_SHOWN])
    more = f" and {len(plain) - _KEY_NAMES_SHOWN} more" if len(plain) > _KEY_NAMES_SHOWN else ""
    noun = "key" if len(plain) == 1 else "keys"
    return f"Compass does not know the {noun} {shown}{more}"


def _problem(exc: grammar.SettingsError) -> str:
    if isinstance(exc, (InvalidAskLabels, InvalidIssueText)):
        return exc.problem
    if isinstance(exc, InvalidBranchRepos):
        return (
            f"invalid branch_repos (a list of 1 to {MAX_BRANCH_REPOS} different owner/repo names)"
        )
    if isinstance(exc, InvalidDoneWhen):
        return (
            f"invalid done_when (a nonblank string of at most {grammar.MAX_STRING_CHARS} "
            "characters on one line without control characters)"
        )
    if isinstance(exc, OtherProviderKey):
        return f"{exc.key} is only for {exc.provider} sources"
    if isinstance(exc, grammar.UnknownKeyError):
        return _unknown_key_problem(exc.names)
    return "not a valid source"


@dataclass(frozen=True)
class RepositoryDeclaration:
    provider: Literal["github"]
    kind: Literal["milestone", "parent-issue"]
    repo: str
    number: int
    ask_labels: tuple[str, ...] = ()
    done_when: str | None = None
    review_labels: tuple[str, ...] = ()
    blocked_labels: tuple[str, ...] = ()
    issue_text: bool = True

    @property
    def key(self) -> SourceKey:
        return self.provider, self.kind, self.repo, self.number

    @property
    def executable(self) -> str:
        return "gh"


@dataclass(frozen=True)
class ProjectDeclaration:
    provider: Literal["github"]
    kind: Literal["project"]
    owner: str
    number: int
    status_field: str
    words: Mapping[str, str]
    ask_labels: tuple[str, ...] = ()
    done_when: str | None = None
    review_labels: tuple[str, ...] = ()
    blocked_labels: tuple[str, ...] = ()
    issue_text: bool = True

    @property
    def key(self) -> SourceKey:
        return self.provider, self.kind, self.owner, self.number

    @property
    def executable(self) -> str:
        return "gh"


def repository(value: object) -> str:
    owner, _, repo = grammar.string(value, 140).partition("/")
    if not (_OWNER.fullmatch(owner) and _REPO.fullmatch(repo)):
        raise grammar.SettingsError
    if not repo.strip(".") or repo.lower().endswith(".git"):
        raise grammar.SettingsError
    return f"{owner.lower()}/{repo.lower()}"


def node_id(value: object) -> str:
    identity = grammar.string(value, 256)
    if not _NODE_ID.fullmatch(identity):
        raise grammar.SettingsError
    return identity


def _labels(raw: dict[str, object], field: str) -> tuple[str, ...]:
    if field not in raw:
        return ()
    try:
        labels = grammar.strings(raw[field], MAX_ASK_LABELS, MAX_ASK_LABEL_CHARS, min_items=1)
    except grammar.SettingsError:
        raise InvalidAskLabels(field) from None
    if any(not label.strip() for label in labels):
        raise InvalidAskLabels(field)
    return labels


def _review_labels(raw: dict[str, object], ask_labels: tuple[str, ...]) -> tuple[str, ...]:
    reviews = _labels(raw, "review_labels")
    if not set(reviews).issubset(ask_labels):
        raise InvalidAskLabels("review_labels", outside_ask_labels=True)
    return reviews


def _done_when(raw: dict[str, object]) -> str | None:
    if "done_when" not in raw:
        return None
    try:
        text = grammar.string(raw["done_when"])
    except grammar.SettingsError:
        raise InvalidDoneWhen from None
    if not text.strip():
        raise InvalidDoneWhen
    return text


def _issue_text(raw: dict[str, object]) -> bool:
    try:
        return grammar.boolean(raw.get("issue_text", True))
    except grammar.SettingsError:
        raise InvalidIssueText from None


def declaration(value: object) -> Declaration:
    raw = grammar.dictionary(value)
    if raw.get("provider") == "linear":
        return _linear_declaration(raw)
    if raw.get("provider") != "github":
        raise grammar.SettingsError
    number = grammar.integer(raw.get("number"), MAX_NUMBER)
    kind = raw.get("kind")
    if kind == "project":
        raw = _github_keys(
            raw,
            "provider kind owner number status_field words",
            "ask_labels review_labels blocked_labels done_when issue_text",
        )
        owner = grammar.string(raw["owner"], 39)
        if not _OWNER.fullmatch(owner):
            raise grammar.SettingsError
        words = grammar.word_map(raw["words"], model.BOARD_GROUPS, grammar.folded)
        ask_labels = _labels(raw, "ask_labels")
        return ProjectDeclaration(
            "github",
            "project",
            owner.lower(),
            number,
            node_id(raw["status_field"]),
            MappingProxyType(words),
            ask_labels,
            _done_when(raw),
            _review_labels(raw, ask_labels),
            _labels(raw, "blocked_labels"),
            _issue_text(raw),
        )
    if kind in ("milestone", "parent-issue"):
        raw = _github_keys(
            raw,
            "provider kind repo number",
            "ask_labels review_labels blocked_labels done_when issue_text",
        )
        ask_labels = _labels(raw, "ask_labels")
        return RepositoryDeclaration(
            "github",
            kind,
            repository(raw["repo"]),
            number,
            ask_labels,
            _done_when(raw),
            _review_labels(raw, ask_labels),
            _labels(raw, "blocked_labels"),
            _issue_text(raw),
        )
    raise grammar.SettingsError


def declarations(value: object) -> tuple[Declaration, ...]:
    declared = []
    for number, item in enumerate(grammar.array(value, MAX_SOURCES, min_items=1), start=1):
        try:
            declared.append(declaration(item))
        except grammar.SettingsError as exc:
            raise EntryRefused(number, _problem(exc)) from None
    if len({item.key for item in declared}) != len(declared):
        raise grammar.SettingsError
    return tuple(declared)


_WORKSPACE = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
_LINEAR_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE)


@dataclass(frozen=True)
class LinearDeclaration:
    provider: Literal["linear"]
    kind: Literal["project", "milestone"]
    workspace: str
    project: str
    milestone: str | None
    words: Mapping[str, str]
    ask_labels: tuple[str, ...] = ()
    branch_repos: tuple[str, ...] | None = None
    done_when: str | None = None
    review_labels: tuple[str, ...] = ()
    blocked_labels: tuple[str, ...] = ()
    issue_text: bool = True

    @property
    def key(self) -> SourceKey:
        milestone = grammar.folded(self.milestone) if self.milestone is not None else None
        return self.provider, self.kind, self.workspace, self.project, milestone

    @property
    def executable(self) -> str:
        return "linear"


def is_linear_id(value: str) -> bool:
    return _LINEAR_ID.fullmatch(value) is not None


def linear_id(value: object) -> str:
    identity = grammar.string(value, 36)
    if not is_linear_id(identity):
        raise grammar.SettingsError
    return identity.lower()


def _linear_selector(value: object) -> str:
    text = grammar.string(value, 160)
    if text != text.strip() or text.startswith("-"):
        raise grammar.SettingsError
    return text.lower() if is_linear_id(text) else text


def _branch_repos(raw: dict[str, object]) -> tuple[str, ...] | None:
    if "branch_repos" not in raw:
        return None
    try:
        repos = tuple(
            repository(item)
            for item in grammar.array(raw["branch_repos"], MAX_BRANCH_REPOS, min_items=1)
        )
    except grammar.SettingsError:
        raise InvalidBranchRepos from None
    # `repository` folds case, so a repeat in another case is a duplicate.
    if len(set(repos)) != len(repos):
        raise InvalidBranchRepos
    return repos


def _linear_declaration(value: object) -> LinearDeclaration:
    try:
        raw = grammar.keys(
            value,
            "provider kind workspace project",
            optional=(
                "milestone words branch_repos ask_labels review_labels blocked_labels "
                "done_when issue_text"
            ),
        )
    except grammar.UnknownKeyError as exc:
        _other_provider_key(exc, _GITHUB_KEYS, "GitHub")
        raise
    workspace = grammar.string(raw["workspace"], 63)
    if _WORKSPACE.fullmatch(workspace) is None:
        raise grammar.SettingsError
    milestone = _linear_selector(raw["milestone"]) if "milestone" in raw else None
    kind: Literal["project", "milestone"] = "project" if milestone is None else "milestone"
    if raw["kind"] != kind:
        raise grammar.SettingsError
    words = (
        grammar.word_map(raw["words"], model.BOARD_GROUPS, grammar.folded) if "words" in raw else {}
    )
    ask_labels = _labels(raw, "ask_labels")
    return LinearDeclaration(
        "linear",
        kind,
        workspace,
        _linear_selector(raw["project"]),
        milestone,
        MappingProxyType(words),
        ask_labels,
        _branch_repos(raw),
        _done_when(raw),
        _review_labels(raw, ask_labels),
        _labels(raw, "blocked_labels"),
        _issue_text(raw),
    )
