"""Render through the real publication paths. Only argv supplies known values to echo."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from compass_runtime import (
    check_results,
    value_scrub,
)
from compass_runtime.annotation_prompts import direction_review
from compass_runtime.redaction import prose, rows
from compass_runtime.redaction import words as redaction_words

ROOT = Path(__file__).resolve().parents[4]
SURFACES = ("page", "clip", "row", "model", "direction", "output", "words", "echo")


def render_text(raw: str, limit: int) -> dict[str, str]:
    return {
        "page": rows.redact_secrets(raw),
        "clip": rows.redact_clip(raw, limit),
        "row": rows.safe_text(raw, limit),
        "model": prose.mask_prose(raw),
        "direction": direction_review(raw, 4096)[0],
        "output": check_results._scrubbed_tail(raw, []),
    }


def render(raw: str, echo: str) -> dict[str, str]:
    words = (["curl", "-H"] if raw.startswith("Authorization") else ["cmd"]) + raw.split()
    return {
        **render_text(raw, 4096),
        "words": " ".join(redaction_words.mask_words(words)),
        "echo": value_scrub.scrub_values("echo " + echo, redaction_words.masked_values(words)),
    }


def summary(line: str) -> None:
    print(line, flush=True)
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(path).open("a", encoding="utf-8") as report:
            print(line, file=report)


def _git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True)  # noqa: S607


def _ancestor() -> str:
    base = os.environ["BASE_SHA"] or "origin/" + os.environ["BASE_REF"].removeprefix("refs/heads/")
    return _git("merge-base", base, os.environ["HEAD_SHA"]).strip()


def predecessor(path: Path) -> str | None:
    """Validate checks out full history. Only the PR introducing a fixture has no old file."""
    ancestor = _ancestor()
    name = path.relative_to(ROOT).as_posix()
    return _git("show", f"{ancestor}:{name}") if _git("ls-tree", ancestor, "--", name) else None


def held_by_base(pattern: str) -> list[str]:
    """The merge base's files with a line of this pattern, whatever they are called."""
    tree = _ancestor()
    found = subprocess.run(
        ["git", "grep", "-l", "-e", pattern, tree],  # noqa: S607
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    # One means no match. Anything else is a failed search, which must not read as none.
    if found.returncode not in (0, 1):
        raise AssertionError(f"git grep failed: {found.stderr.strip()}")
    return [row.removeprefix(f"{tree}:") for row in found.stdout.splitlines()]
