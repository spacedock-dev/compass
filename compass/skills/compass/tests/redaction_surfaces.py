"""Render through the real publication paths. Only argv supplies known values to echo."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from compass_runtime import project_context, records
from compass_runtime.annotations import direction_review

ROOT = Path(__file__).resolve().parents[4]
SURFACES = ("page", "clip", "row", "model", "direction", "output", "words", "echo")


def render_text(raw: str, limit: int) -> dict[str, str]:
    return {
        "page": records.redact_secrets(raw),
        "clip": records.redact_clip(raw, limit),
        "row": records.safe_text(raw, limit),
        "model": records.mask_prose(raw),
        "direction": direction_review(raw, 4096)[0],
        "output": project_context._scrubbed_tail(raw, []),
    }


def render(raw: str, echo: str) -> dict[str, str]:
    words = (["curl", "-H"] if raw.startswith("Authorization") else ["cmd"]) + raw.split()
    return {
        **render_text(raw, 4096),
        "words": " ".join(records.mask_words(words)),
        "echo": records.scrub_values("echo " + echo, records.masked_values(words)),
    }


def summary(line: str) -> None:
    print(line, flush=True)
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(path).open("a", encoding="utf-8") as report:
            print(line, file=report)


def predecessor(path: Path) -> str | None:
    """Validate checks out full history. Only the PR introducing a fixture has no old file."""

    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True)  # noqa: S607

    base = os.environ["BASE_SHA"] or "origin/" + os.environ["BASE_REF"].removeprefix("refs/heads/")
    ancestor = git("merge-base", base, os.environ["HEAD_SHA"]).strip()
    name = path.relative_to(ROOT).as_posix()
    return git("show", f"{ancestor}:{name}") if git("ls-tree", ancestor, "--", name) else None
