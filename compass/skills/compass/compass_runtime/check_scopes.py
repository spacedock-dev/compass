"""Which runner a check command is, what it covers, and when a later pass replaces a failure."""

from __future__ import annotations

import os
import re
from typing import TYPE_CHECKING

from . import reading_records

if TYPE_CHECKING:
    from collections.abc import Sequence


def _superseded(
    entry: reading_records.LedgerEntry,
    claimed: float,
    carried: Sequence[reading_records.LedgerEntry],
) -> bool:
    """A failure from before the claim that a later whole-suite run of the same tool followed.

    A listed failure is its own identity's latest run, so "a later run of the
    same check" never exists; the agent's later runs are other identities of
    the same tool, often with no recorded result. A later run counts only when
    it falls after the failure's result and at or before the claim, so a
    failure at or after the claim always stands; did not fail, and carries no
    earlier failure of its own; and names nothing after the tool but flags or
    `.` (`_whole_suite`), so a narrower target, a flag's value (`-k expr`,
    `-s dir`) or a different target never supersedes. The fact carries no
    working directory, so the same command run in two directories reads as
    one. The ruling:
    [DEC-17](docs/design-reading-a-session.md#amended-2026-10-04-owner-what-the-agent-claims-is-its-own-constraint)
    """
    if (
        entry.get("subject") != reading_records.CHECK_SUBJECT
        or entry["type"] != reading_records.TOOL_REPORT_TYPE
    ):
        return False
    failed_at = reading_records.evidence_at(entry) or entry["at"]
    family = check_family(_check_text(entry))
    if not family:
        return False
    for other in carried:
        if (
            other["id"] == entry["id"]
            or other.get("subject") != reading_records.CHECK_SUBJECT
            or other["type"] != reading_records.TOOL_REPORT_TYPE
            or other.get("result") == reading_records.RESULT_FAILED
            or other.get("earlier_failed") is True
            or not failed_at < other["at"] <= claimed
        ):
            continue
        later_family, later_targets = check_scope(_check_text(other))
        if later_family == family and _whole_suite(later_targets):
            return True
    return False


# The only words besides flags a whole-suite run may name after its tool.
_WHOLE_SUITE = frozenset({".", "./"})


def _whole_suite(targets: Sequence[str]) -> bool:
    """Whether a run named nothing after its tool but flags and `.`.

    Deliberately minimal: no path, module or flag value is read as covering
    another, because a narrower or different target cannot show the failed
    one now passes (review, 2026-10-04).
    """
    return all(target in _WHOLE_SUITE for target in targets)


def _check_text(entry: reading_records.LedgerEntry) -> str:
    """A check row's own segment: its summary less the result words `build_ledger` appended."""
    summary = entry["summary"]
    return summary.rsplit(" (", 1)[0] if summary.endswith(")") else summary


# Runners whose next word names a different tool: `npm test` and `npm run lint`
# are two, as are `ruff check` and `ruff format`.
_SUBCOMMAND_RUNNERS = frozenset(
    {
        "npm", "pnpm", "yarn", "bun", "deno", "go", "cargo", "make", "ruff", "gh",
        "mvn", "gradle", "gradlew", "dotnet", "swift", "rake", "bundle", "coverage", "poetry",
    }
)  # fmt: skip
# Subcommands that run something named next: `npm run lint`, `deno task test`,
# `go run ./cmd/a`. With nothing named, or a flag first, the tool is not told.
_RUNNING_SUBCOMMANDS = frozenset({"run", "task", "exec", "x", "dlx"})
# Wrappers that run the command after them; that command is the tool.
_WRAPPERS = (
    ("rtk", "proxy"), ("rtk", "bypass"), ("rtk",), ("npx",), ("bunx",), ("uv", "run"),
    ("poetry", "run"), ("pipenv", "run"), ("pnpm", "exec"), ("npm", "exec"), ("yarn", "dlx"),
    ("pnpm", "dlx"), ("bundle", "exec"), ("coverage", "run", "-m"), ("env",), ("time",),
)  # fmt: skip
_INTERPRETERS = frozenset({"node", "bash", "sh", "zsh"})
_FAMILY_PYTHON_RE = re.compile(r"^python(?:\d+(?:\.\d+)?)?$")
_ASSIGNMENT_WORD_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_DURATION_WORD_RE = re.compile(r"^\d+(?:\.\d+)?[smhd]?$")


def check_family(line: str) -> str:
    """The tool a check's line runs, or "" where it cannot be told (`check_scope`)."""
    return check_scope(line)[0]


def check_scope(line: str) -> tuple[str, tuple[str, ...]]:  # noqa: PLR0911 - one per runner shape
    """The tool a check's line runs and the targets it names, or ("", ()).

    Deterministic and conservative: a wrapper (`rtk`, `npx`, `uv run`,
    `poetry run`, `bundle exec`, `env`, `time`, `timeout N` and the like) and
    `python -m` read as the command after them; an interpreter (python, node,
    bash, sh, zsh) running a script reads as that script's file name, and with
    a flag such as `-c` names no tool; a runner with subcommands keeps its
    subcommand, and a running subcommand what it runs (`npm run lint`). Two
    different tools are never one family; "" matches nothing. The targets are
    the words after the tool that are not flags.
    """
    words = _unwrapped(line.split())
    if not words or words[0].startswith("-") or words[0] == "cd":
        return "", ()
    first = os.path.basename(words[0])
    if _FAMILY_PYTHON_RE.match(first) or first in _INTERPRETERS:
        script = words[1] if len(words) > 1 else "-"
        if script.startswith("-"):
            return "", ()
        return os.path.basename(script), _targets(words[2:])
    if first not in _SUBCOMMAND_RUNNERS:
        return first, _targets(words[1:])
    if len(words) < 2:
        return first, ()
    sub = words[1]
    if sub.startswith("-"):
        return "", ()
    if sub not in _RUNNING_SUBCOMMANDS:
        return f"{first} {sub}", _targets(words[2:])
    named = words[2] if len(words) > 2 else "-"
    if named.startswith("-"):
        return "", ()
    return f"{first} {sub} {named}", _targets(words[3:])


def _targets(words: Sequence[str]) -> tuple[str, ...]:
    return tuple(word for word in words if not word.startswith("-"))


def _unwrapped(words: list[str]) -> list[str]:
    """The words with leading assignments, wrappers and `python -m` taken off."""
    while words:
        first = os.path.basename(words[0])
        wrapper = next((w for w in _WRAPPERS if [first, *words[1 : len(w)]] == list(w)), None)
        if _ASSIGNMENT_WORD_RE.match(words[0]):
            words = words[1:]
        elif wrapper is not None:
            words = words[len(wrapper) :]
        elif (first == "timeout" and len(words) > 1 and _DURATION_WORD_RE.match(words[1])) or (
            _FAMILY_PYTHON_RE.match(first) and words[1:2] == ["-m"]
        ):
            words = words[2:]
        else:
            break
    return words
