#!/usr/bin/env python3
"""Warn when GitHub never gave a macOS gate leg a runner, even on the first attempt.

The Quality Gate aggregator calls `gate` and reads `tolerated=<JSON list>`. A job can appear
there only if every leg that did not pass was on macOS and never got a runner on any attempt.
The gate names the missing legs and does not request a retry. A pull request may therefore
merge without those checks. Pushes to main and nightly runs still request every macOS leg.

The signal, read on this repository's Quality Gate runs on 2026-12-17. A job GitHub never handed
to a runner is `cancelled` with `runner_id` 0, an empty `runner_name`, no steps, and a failure
annotation "The job was not acquired by Runner of type hosted even after multiple attempts"; the
aggregator then reads its result as `abandoned`. Those fields alone are not enough: a change
detector cancelled by a newer push in its first second had the same `runner_id`, `runner_name`
and empty steps, and its annotation said "Canceling since a higher priority waiting request ...
exists". Jobs cancelled while queued had `runner_id` null instead, and jobs cancelled after they
started ran on a named runner and have steps, as a job that times out must. So the annotation
decides.

Stdlib only: the runner's Python runs it as checked out.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    Gh = Callable[[list[str]], str]
    Job = Mapping[str, object]
    Annotations = Callable[[object], list[dict[str, object]]]

NOT_ACQUIRED = "was not acquired by Runner"
PAGE = 100
GH_TIMEOUT = 60
MAX_PAGES = 10
NUMBER = re.compile(r"^[1-9]\d{0,19}$")
REPO = re.compile(r"^[\w.-]+/[\w.-]+$")
# The gate jobs that can run on macOS, by job id, with their `name:` exactly as quality-gate.yml
# writes it. The jobs API names a leg by its rendered name only, so this is how a leg is traced to
# the job the aggregator reads. Tests hold these to the workflow: the names, the set, and the
# aggregator's own list of the jobs it may excuse.
MACOS_JOBS = {
    "platform-tests": "Tests (${{ matrix.os }}, ${{ matrix.suite }} ${{ matrix.shard }})",
    "platform-tests-current": (
        "Tests (${{ matrix.os }}, Python 3.15, dashboard ${{ matrix.shard }})"
    ),
    "frontend-macos": "Frontend (macos-latest)",
    "frontend-contract": "Frontend tests that read the runtime",
}
EXPRESSION = re.compile(r"\$\{\{.*?\}\}")


class ShortageError(Exception):
    """GitHub's answer could not be read, so nothing is decided from it."""


def name_pattern(template: str) -> re.Pattern[str]:
    """A leg's rendered name, from the job's template. A matrix value never holds `,` `(` `)`."""
    parts = EXPRESSION.split(template)
    return re.compile(r"[^,()]+".join(re.escape(part) for part in parts))


def looks_unassigned(job: Job) -> bool:
    """The job fields of a job that never started. Necessary, not sufficient (module docstring)."""
    return (
        job.get("status") == "completed"
        and job.get("conclusion") == "cancelled"
        and job.get("runner_id") == 0
        and job.get("runner_name") == ""
        and not job.get("steps")
    )


def never_got_a_runner(job: Job, annotations: Iterable[Mapping[str, object]]) -> bool:
    """Cancelled before any runner took it, as GitHub's own annotation says."""
    return looks_unassigned(job) and any(
        note.get("annotation_level") == "failure" and NOT_ACQUIRED in str(note.get("message"))
        for note in annotations
    )


def on_macos(job: Job) -> bool:
    labels = job.get("labels")
    return isinstance(labels, list) and any(str(label).startswith("macos") for label in labels)


def _attempt(job: Job) -> int:
    attempt = job.get("run_attempt")
    return attempt if isinstance(attempt, int) else 0


def _label(text: object) -> str:
    # Job names come from the workflow file, which a pull request can edit.
    flat = re.sub(r"[`\r\n<>]", "", str(text)).strip()
    return flat[:120] or "unnamed"


def unassigned(job: Job, annotations: Annotations) -> bool:
    """`never_got_a_runner`, reading annotations only for a job whose fields already match."""
    return looks_unassigned(job) and never_got_a_runner(job, annotations(job.get("id")))


def tolerated(
    candidates: Iterable[str], jobs: Iterable[Job], annotations: Annotations
) -> dict[str, tuple[str, ...]]:
    """Which candidate gate jobs failed only because legs got no runner, on every attempt.

    A successful latest attempt clears a leg. Otherwise even an earlier failure on a runner
    keeps the job red, including when a manual re-run got no runner.
    """
    every = list(jobs)
    found: dict[str, tuple[str, ...]] = {}
    for job_id in candidates:
        pattern = name_pattern(MACOS_JOBS[job_id])
        legs: dict[str, list[Job]] = {}
        for job in every:
            if pattern.fullmatch(str(job.get("name"))):
                legs.setdefault(str(job.get("name")), []).append(job)
        accepted: list[str] = []
        refused = False
        for name, attempts in sorted(legs.items()):
            if max(attempts, key=_attempt).get("conclusion") == "success":
                continue
            if all(on_macos(leg) and unassigned(leg, annotations) for leg in attempts):
                accepted.append(_label(name))
            else:
                refused = True
        if accepted and not refused:
            found[job_id] = tuple(accepted)
    return found


def _run_gh(args: list[str]) -> str:
    path = next((arg for arg in args if arg.startswith("repos/")), "")
    try:
        result = subprocess.run(  # noqa: S603 - fixed gh argv, no shell
            ["gh", "api", *args],  # noqa: S607 - gh from PATH, preinstalled on the runner
            capture_output=True,
            text=True,
            check=False,
            timeout=GH_TIMEOUT,
        )
    except subprocess.TimeoutExpired as error:
        message = f"gh api {path} gave no answer in {GH_TIMEOUT} seconds"
        raise ShortageError(message) from error
    if result.returncode != 0:
        sys.stderr.write(result.stderr)
        message = f"gh api {path} failed with exit status {result.returncode}"
        raise ShortageError(message)
    return result.stdout


def _object(text: str) -> dict[str, object]:
    try:
        found = json.loads(text)
    except ValueError as error:
        raise ShortageError(str(error)) from error
    if not isinstance(found, dict):
        message = "expected a JSON object"
        raise ShortageError(message)
    return found


def read_jobs(repo: str, run_id: str, gh: Gh) -> list[dict[str, object]]:
    """Every job of every attempt of the run. A short or malformed list raises."""
    jobs: list[dict[str, object]] = []
    for page in range(1, MAX_PAGES + 1):
        answer = _object(
            gh([f"repos/{repo}/actions/runs/{run_id}/jobs?filter=all&per_page={PAGE}&page={page}"])
        )
        total, found = answer.get("total_count"), answer.get("jobs")
        if not isinstance(total, int) or not isinstance(found, list):
            message = "the jobs list has no total_count or jobs"
            raise ShortageError(message)
        jobs.extend(job for job in found if isinstance(job, dict))
        if len(jobs) >= total or not found:
            break
    if len(jobs) != total:
        message = f"read {len(jobs)} of {total} jobs"
        raise ShortageError(message)
    return jobs


def annotation_reader(repo: str, gh: Gh) -> Annotations:
    def read(check_run_id: object) -> list[dict[str, object]]:
        if not NUMBER.fullmatch(str(check_run_id)):
            return []
        try:
            found = json.loads(gh([f"repos/{repo}/check-runs/{check_run_id}/annotations"]))
        except ValueError as error:
            raise ShortageError(str(error)) from error
        if not isinstance(found, list):
            message = "the annotations are not a list"
            raise ShortageError(message)
        return [note for note in found if isinstance(note, dict)]

    return read


def _write(variable: str, text: str) -> None:
    path = os.environ.get(variable)
    if path:
        with Path(path).open("a", encoding="utf-8") as handle:
            handle.write(text)


def gate_main(args: argparse.Namespace, gh: Gh) -> int:
    try:
        needs = json.loads(args.needs)
        runs = json.loads(args.jobs)
    except ValueError:
        # The aggregator reports an unreadable answer itself; nothing is tolerated here.
        needs, runs = {}, {}
    if not isinstance(needs, dict) or not isinstance(runs, dict):
        needs, runs = {}, {}
    candidates = [
        job_id
        for job_id in MACOS_JOBS
        if runs.get(job_id) is True
        and isinstance(needs.get(job_id), dict)
        and needs[job_id].get("result") not in {"success", "skipped"}
    ]
    found: dict[str, tuple[str, ...]] = {}
    if candidates:
        if not (
            REPO.fullmatch(args.repo)
            and NUMBER.fullmatch(args.run_id)
            and NUMBER.fullmatch(args.run_attempt)
        ):
            print(
                "::warning::Invalid repository, run ID or attempt number. Every job stays strict."
            )
        else:
            try:
                found = tolerated(
                    candidates,
                    read_jobs(args.repo, args.run_id, gh),
                    annotation_reader(args.repo, gh),
                )
            except ShortageError as error:
                print(
                    f"::warning::Could not read this run's jobs ({error}); every job stays strict."
                )
    lines = []
    for job_id, legs in found.items():
        print(f"::warning::{job_id} got no runner for {', '.join(legs)}. These checks did not run.")
        lines.append(f"- `{job_id}`: {', '.join(f'`{leg}`' for leg in legs)}")
    if lines:
        _write(
            "GITHUB_STEP_SUMMARY",
            "## Jobs that got no runner\n\n"
            "The gate reports an infrastructure warning for these missing checks.\n"
            + "\n".join(lines)
            + "\n",
        )
    _write("GITHUB_OUTPUT", f"tolerated={json.dumps(sorted(found))}\n")
    return 0


def main(argv: list[str] | None = None, gh: Gh = _run_gh) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("mode", choices=("gate",))
    parser.add_argument("--repo", default=os.environ.get("REPO", ""))
    parser.add_argument("--run-id", default=os.environ.get("RUN_ID", ""))
    parser.add_argument("--run-attempt", default=os.environ.get("RUN_ATTEMPT", ""))
    parser.add_argument("--needs", default=os.environ.get("NEEDS", ""))
    parser.add_argument("--jobs", default=os.environ.get("JOBS", ""))
    args = parser.parse_args(argv)
    return gate_main(args, gh)


if __name__ == "__main__":
    sys.exit(main())
