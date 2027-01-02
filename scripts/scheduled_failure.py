#!/usr/bin/env python3
"""Open an issue when a scheduled run on main really fails, and close it once what failed passes.

    python3 scripts/scheduled_failure.py --repo OWNER/NAME --run ID [--assignee LOGIN]

`.github/workflows/scheduled-failure.yml` starts it after each scheduled run. Each workflow has at
most one open issue. A macOS job that no runner took checked nothing, so it is named and is neither
a failure nor a pass: on ten of the eleven red nights from 2026-12-21 that was all that was wrong.

It holds a token that can write issues, so it runs nothing from the run it reads. Job names are
written as inline code, where Markdown is not read and nobody is mentioned.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fitness_weekly import GitHubError, call_gh, code, ended_badly, jobs_of, names, own_issue

if TYPE_CHECKING:
    from fitness_weekly import GitHub

PASSED = ("success", "skipped", "neutral", "cancelled")


# How the issue lists a failed job, which is where a later run finds its name.
LISTED = re.compile(r"^- (`[^`\n]+`): ", re.MULTILINE)
RUN = re.compile(r"^<!-- run (\d{1,12}) -->$", re.MULTILINE)
ITSELF = "the run itself"


def judge(run: dict[str, Any], jobs: list[dict[str, Any]]) -> tuple[list[list[str]], list[str]]:
    failed, unrun = ended_badly(jobs)
    # A run that never started its jobs, such as one with a broken workflow file, lists none.
    if not failed and not unrun and run["conclusion"] not in PASSED:
        failed = [[ITSELF, run["conclusion"]]]
    return failed, unrun


def unproven(known: list[str], run: dict[str, Any], jobs: list[dict[str, Any]]) -> list[str]:
    """The jobs the issue names that this run does not show fixed, as the issue writes them.

    A job that was skipped, cancelled or got no runner shows nothing. Neither does a cancelled
    run about a job it never listed. In any other run with jobs, such a job was renamed or
    removed, and its new name speaks for itself.
    """
    ended = {code(job["name"]): job["conclusion"] for job in jobs}
    whole = bool(jobs) and run["conclusion"] != "cancelled"
    return [name for name in known if ended.get(name, "success" if whole else "") != "success"]


def report(args: argparse.Namespace, gh: GitHub) -> int:
    run = json.loads(gh(["api", f"repos/{args.repo}/actions/runs/{args.run}"]))
    if run["event"] != "schedule" or run["head_branch"] != "main" or run["status"] != "completed":
        # Started again by hand before this read it: the new attempt reports itself.
        print("not a finished scheduled run on main")
        return 0
    jobs = jobs_of(args.repo, args.run, gh)
    failed, unrun = judge(run, jobs)
    marker = f"<!-- compass-scheduled-failure: {int(run['workflow_id'])} -->"
    # Listed before anything is written: a listing that fails must not lead to a second issue.
    issue = own_issue(args.repo, gh, marker, "open")
    text = (issue["body"] or "") if issue else ""
    told = RUN.search(text)
    if told and int(run["run_number"]) < int(told[1]):
        print("an older run than the one the issue is about")
        return 0
    now = {code(name) for name, _ in failed}
    left = [name for name in unproven(LISTED.findall(text), run, jobs) if name not in now]
    if not failed and (not issue or left):
        print("nothing new failed, and nothing the issue names is shown fixed")
        return 0

    def send(method: str, path: str, **sent: Any) -> Any:
        out = gh(
            ["api", "--method", method, f"repos/{args.repo}/issues{path}", "--input", "-"],
            json.dumps(sent),
        )
        return json.loads(out)

    other = [name for name in unrun if code(name) not in left]
    missing = f"Did not run, no runner: {names(other)}" if other else ""
    if issue and not failed:
        said = f"What failed has passed: {run['html_url']}"
        send("POST", f"/{issue['number']}/comments", body=f"{said}\n\n{missing}".strip())
        send("PATCH", f"/{issue['number']}", state="closed", state_reason="completed")
        return 0
    body = "\n".join(
        [
            marker,
            f"<!-- run {int(run['run_number'])} -->",
            f"The latest scheduled {code(run['name'])} run on main failed: {run['html_url']}",
            "",
            *[f"- {code(name)}: {code(how)}" for name, how in failed],
            *[f"- {name}: failed earlier, and has not passed since" for name in left],
            *(["", missing] if missing else []),
            "",
            "This issue closes when each job listed above has passed in a scheduled run.",
        ]
    )
    if issue:
        # The comment first: it is what tells anybody, and an edit alone does not.
        again = names([name for name, _ in failed])
        send(
            "POST", f"/{issue['number']}/comments", body=f"Failed again: {again}. {run['html_url']}"
        )
        send("PATCH", f"/{issue['number']}", body=body)
        return 0
    title = f"Scheduled run failed: {run['name']}"
    opened = send("POST", "", title=title, body=body)
    if args.assignee:
        # Apart from opening it: a login that can no longer be assigned must not lose the issue.
        send("POST", f"/{opened['number']}/assignees", assignees=[args.assignee])
    return 0


def main(argv: list[str] | None = None, *, gh: GitHub = call_gh) -> int:
    top = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    top.add_argument("--repo", required=True)
    top.add_argument("--run", type=int, required=True)
    top.add_argument("--assignee", default="")
    try:
        return report(top.parse_args(argv), gh)
    except GitHubError as error:
        print(f"scheduled_failure: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
