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


class InvalidBranchRepos(grammar.SettingsError):
    """Report the refused field without exposing its values."""


class LinearOnly(grammar.SettingsError):
    """A setting only Linear sources take, found on a GitHub source."""

    def __init__(self, key: str) -> None:
        super().__init__()
        self.key = key


def _github_keys(raw: dict[str, object], required: str, optional: str) -> dict[str, object]:
    try:
        return grammar.keys(raw, required, optional=optional)
    except grammar.UnknownKeyError as exc:
        if "branch_repos" in exc.names:
            raise LinearOnly("branch_repos") from None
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


_KEY_NAME_CHARS = 40


def _key_names(names: tuple[str, ...]) -> str:
    shown = [
        "".join(ch if ch.isprintable() else "?" for ch in name[:_KEY_NAME_CHARS]) for name in names
    ]
    return ", ".join(f'"{name}"' for name in shown)


def _problem(exc: grammar.SettingsError) -> str:
    if isinstance(exc, InvalidAskLabels):
        return (
            f"invalid ask_labels (a list of 1 to {MAX_ASK_LABELS} different labels, each not "
            f"blank and at most {MAX_ASK_LABEL_CHARS} characters)"
        )
    if isinstance(exc, InvalidBranchRepos):
        return (
            f"invalid branch_repos (a list of 1 to {MAX_BRANCH_REPOS} different owner/repo names)"
        )
    if isinstance(exc, LinearOnly):
        return f"{exc.key} is only for Linear sources"
    if isinstance(exc, grammar.UnknownKeyError):
        noun = "key" if len(exc.names) == 1 else "keys"
        return f"Compass does not know the {noun} {_key_names(exc.names)}"
    return "not a valid source"


@dataclass(frozen=True)
class RepositoryDeclaration:
    provider: Literal["github"]
    kind: Literal["milestone", "parent-issue"]
    repo: str
    number: int
    ask_labels: tuple[str, ...] = ()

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


def _ask_labels(raw: dict[str, object]) -> tuple[str, ...]:
    if "ask_labels" not in raw:
        return ()
    try:
        labels = grammar.strings(
            raw["ask_labels"], MAX_ASK_LABELS, MAX_ASK_LABEL_CHARS, min_items=1
        )
    except grammar.SettingsError:
        raise InvalidAskLabels from None
    if any(not label.strip() for label in labels):
        raise InvalidAskLabels
    return labels


def declaration(value: object) -> Declaration:
    raw = grammar.dictionary(value)
    if raw.get("provider") == "linear":
        return _linear_declaration(raw)
    if raw.get("provider") != "github":
        raise grammar.SettingsError
    number = grammar.integer(raw.get("number"), MAX_NUMBER)
    kind = raw.get("kind")
    if kind == "project":
        raw = _github_keys(raw, "provider kind owner number status_field words", "ask_labels")
        owner = grammar.string(raw["owner"], 39)
        if not _OWNER.fullmatch(owner):
            raise grammar.SettingsError
        words = grammar.word_map(raw["words"], model.BOARD_GROUPS, grammar.folded)
        return ProjectDeclaration(
            "github",
            "project",
            owner.lower(),
            number,
            node_id(raw["status_field"]),
            MappingProxyType(words),
            _ask_labels(raw),
        )
    if kind in ("milestone", "parent-issue"):
        raw = _github_keys(raw, "provider kind repo number", "ask_labels")
        return RepositoryDeclaration(
            "github", kind, repository(raw["repo"]), number, _ask_labels(raw)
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
    raw = grammar.keys(
        value,
        "provider kind workspace project",
        optional="milestone words ask_labels branch_repos",
    )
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
    return LinearDeclaration(
        "linear",
        kind,
        workspace,
        _linear_selector(raw["project"]),
        milestone,
        MappingProxyType(words),
        _ask_labels(raw),
        _branch_repos(raw),
    )
