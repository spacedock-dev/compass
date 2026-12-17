#!/usr/bin/env python3
"""Tell a Quality Gate job that never got a runner from one that ran, and act on it once.

Two callers, one rule:

- `rerun`, from `.github/workflows/rerun-unassigned-jobs.yml` on `workflow_run` `completed`. When
  the run's first attempt failed only because jobs got no runner, it prints `action=rerun` to
  `$GITHUB_OUTPUT` and names the jobs in the run summary; the workflow's next step re-runs the
  failed jobs. It never re-runs a run where a job that got a runner failed, a merge queue run, or a
  run a newer run of the same event and branch has replaced.
- `gate`, from the `quality-gate` aggregator. On attempt 2 or later it prints, as
  `tolerated=<JSON list>`, the macOS gate jobs whose every failed leg still got no runner, so
  the aggregator reports them as a warning instead of failing. Everything else stays strict.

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
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    Gh = Callable[[list[str]], str]
    Job = Mapping[str, object]
    Annotations = Callable[[object], list[dict[str, object]]]

Action = Literal["rerun", "skip"]

NOT_ACQUIRED = "was not acquired by Runner"
AGGREGATOR = "quality-gate"
PASSED = frozenset({"success", "skipped", "neutral"})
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


@dataclass(frozen=True)
class Decision:
    action: Action
    why: str
    jobs: tuple[str, ...] = ()


def unassigned(job: Job, annotations: Annotations) -> bool:
    """`never_got_a_runner`, reading annotations only for a job whose fields already match."""
    return looks_unassigned(job) and never_got_a_runner(job, annotations(job.get("id")))


def decide_rerun(  # noqa: PLR0911 - one return per guard, in order
    *,
    event: str,
    conclusion: str,
    attempt: int,
    current_attempt: int,
    jobs: Iterable[Job],
    annotations: Annotations,
) -> Decision:
    """Re-run once when every failed job of the first attempt got no runner.

    `attempt` is the one the webhook reported; `current_attempt` is the run's own, read when this
    runs. They differ when someone re-ran it in between, and then that re-run is the retry.
    """
    if conclusion != "failure":
        return Decision("skip", f"the run ended {conclusion or 'without a conclusion'}")
    if attempt != 1:
        return Decision("skip", f"this is attempt {attempt}; the one automatic re-run is spent")
    if current_attempt != attempt:
        return Decision("skip", f"it was re-run since, and is on attempt {current_attempt}")
    if event == "merge_group":
        return Decision("skip", "it is a merge queue run, which Re-queue After Ejection handles")
    red = [
        job
        for job in jobs
        if _attempt(job) == attempt
        and job.get("conclusion") not in PASSED
        and job.get("name") != AGGREGATOR
    ]
    if not red:
        return Decision("skip", "no job but the aggregator failed")
    ran = [_label(job.get("name")) for job in red if not unassigned(job, annotations)]
    if ran:
        return Decision(
            "skip", f"a job that got a runner failed or was cancelled: {', '.join(ran)}"
        )
    return Decision(
        "rerun", "every failed job got no runner", tuple(_label(job.get("name")) for job in red)
    )


def retried(attempts: list[Job], current: int) -> bool:
    """Whether the leg was queued again on this attempt, not carried over from an earlier one.

    A re-run lists every job again at the new attempt, a copy of each one it did not re-run: new
    id, same `started_at` (read on run 49876690182). So only a record at this attempt whose
    `started_at` differs from every earlier record's was queued again. Re-running the aggregator
    alone therefore retries no leg, and on the first attempt nothing is earlier, so nothing is.
    """
    earlier = [leg.get("started_at") for leg in attempts if _attempt(leg) < current]
    return bool(earlier) and any(
        _attempt(leg) == current and leg.get("started_at") not in earlier for leg in attempts
    )


def tolerated(
    candidates: Iterable[str], jobs: Iterable[Job], annotations: Annotations, current: int
) -> dict[str, tuple[str, ...]]:
    """Which candidate gate jobs failed only because legs got no runner, on every attempt.

    A candidate is a job in `MACOS_JOBS` that should have run and did not pass. A leg that did not
    pass is accepted only when it is on macOS, was queued again on this attempt (2 or later), and
    no attempt of it ever got a runner: a leg that failed on a runner and got none when re-run
    keeps its failure. A job is accepted only when each of its legs either passed on its latest
    attempt or is accepted.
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
            if retried(attempts, current) and all(
                on_macos(leg) and unassigned(leg, annotations) for leg in attempts
            ):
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


def read_current_attempt(repo: str, run_id: str, gh: Gh) -> int:
    """The run's attempt now, which a person's re-run may have moved past the webhook's."""
    attempt = _object(gh([f"repos/{repo}/actions/runs/{run_id}"])).get("run_attempt")
    if not isinstance(attempt, int):
        message = "the run has no run_attempt"
        raise ShortageError(message)
    return attempt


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


def is_newest(repo: str, workflow_id: str, event: str, branch: str, run_id: str, gh: Gh) -> bool:
    """Whether no later run of this workflow shares the run's event and branch."""
    answer = _object(
        gh(
            [
                "-X",
                "GET",
                f"repos/{repo}/actions/workflows/{workflow_id}/runs",
                "-f",
                f"event={event}",
                "-f",
                f"branch={branch}",
                "-f",
                "per_page=1",
            ]
        )
    )
    runs = answer.get("workflow_runs")
    if not isinstance(runs, list) or not runs or not isinstance(runs[0], dict):
        message = "the run list is empty or malformed"
        raise ShortageError(message)
    return str(runs[0].get("id")) == run_id


def _write(variable: str, text: str) -> None:
    path = os.environ.get(variable)
    if path:
        with Path(path).open("a", encoding="utf-8") as handle:
            handle.write(text)


def _summary(decision: Decision, run_id: str) -> str:
    lines = ["## Jobs that got no runner", ""]
    if decision.action == "rerun":
        lines.append(
            f"Run {run_id} failed only because GitHub never assigned a runner to these jobs, "
            "so its failed jobs are re-run once:"
        )
    else:
        lines.append(f"Run {run_id} is not re-run: {decision.why}.")
    lines.extend(f"- `{name}`" for name in decision.jobs)
    return "\n".join(lines) + "\n"


def rerun_main(args: argparse.Namespace, gh: Gh) -> int:
    if not (
        REPO.fullmatch(args.repo)
        and NUMBER.fullmatch(args.run_id)
        and NUMBER.fullmatch(args.workflow_id)
        and args.run_attempt.isdigit()
    ):
        print(f"::error::missing input: repo={args.repo!r} run={args.run_id!r}")
        return 1
    attempt = int(args.run_attempt)
    try:
        current, jobs = attempt, []
        if args.conclusion == "failure":
            current = read_current_attempt(args.repo, args.run_id, gh)
            jobs = read_jobs(args.repo, args.run_id, gh)
        decision = decide_rerun(
            event=args.event,
            conclusion=args.conclusion,
            attempt=attempt,
            current_attempt=current,
            jobs=jobs,
            annotations=annotation_reader(args.repo, gh),
        )
        # Asked only when a re-run is otherwise due. Re-running enters the run's concurrency
        # group, and that would cancel a newer run of the same event and branch in progress.
        if decision.action == "rerun" and not is_newest(
            args.repo, args.workflow_id, args.event, args.head_branch, args.run_id, gh
        ):
            decision = Decision(
                "skip", "a newer run of the same event and branch replaced it", decision.jobs
            )
    except ShortageError as error:
        decision = Decision("skip", f"GitHub's answer could not be read ({error})")
    print(f"run {args.run_id}: {decision.action}: {decision.why}")
    _write("GITHUB_STEP_SUMMARY", _summary(decision, args.run_id))
    _write("GITHUB_OUTPUT", f"action={decision.action}\n")
    return 0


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
    if candidates and not (args.run_attempt.isdigit() and int(args.run_attempt) >= 2):
        print(
            "A macOS job did not succeed on the first attempt. If it got no runner, "
            "Re-run Jobs That Got No Runner re-runs it once."
        )
    elif candidates:
        if not (REPO.fullmatch(args.repo) and NUMBER.fullmatch(args.run_id)):
            print(f"::warning::missing input: repo={args.repo!r} run={args.run_id!r}")
        else:
            try:
                found = tolerated(
                    candidates,
                    read_jobs(args.repo, args.run_id, gh),
                    annotation_reader(args.repo, gh),
                    int(args.run_attempt),
                )
            except ShortageError as error:
                print(
                    f"::warning::Could not read this run's jobs ({error}); every job stays strict."
                )
    lines = []
    for job_id, legs in found.items():
        print(
            f"::warning::{job_id} got no runner on attempt {args.run_attempt} after a re-run: "
            f"{', '.join(legs)}. This is GitHub runner capacity, not a test result."
        )
        lines.append(f"- `{job_id}`: {', '.join(f'`{leg}`' for leg in legs)}")
    if lines:
        _write(
            "GITHUB_STEP_SUMMARY",
            "## Jobs that got no runner\n\nStill no runner after a re-run, so these are an "
            "infrastructure warning, not a failure:\n" + "\n".join(lines) + "\n",
        )
    _write("GITHUB_OUTPUT", f"tolerated={json.dumps(sorted(found))}\n")
    return 0


def main(argv: list[str] | None = None, gh: Gh = _run_gh) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("mode", choices=("rerun", "gate"))
    parser.add_argument("--repo", default=os.environ.get("REPO", ""))
    parser.add_argument("--run-id", default=os.environ.get("RUN_ID", ""))
    parser.add_argument("--run-attempt", default=os.environ.get("RUN_ATTEMPT", ""))
    parser.add_argument("--event", default=os.environ.get("EVENT", ""))
    parser.add_argument("--conclusion", default=os.environ.get("CONCLUSION", ""))
    parser.add_argument("--head-branch", default=os.environ.get("HEAD_BRANCH", ""))
    parser.add_argument("--workflow-id", default=os.environ.get("WORKFLOW_ID", ""))
    parser.add_argument("--needs", default=os.environ.get("NEEDS", ""))
    parser.add_argument("--jobs", default=os.environ.get("JOBS", ""))
    args = parser.parse_args(argv)
    return rerun_main(args, gh) if args.mode == "rerun" else gate_main(args, gh)


if __name__ == "__main__":
    sys.exit(main())
