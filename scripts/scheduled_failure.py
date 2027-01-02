#!/usr/bin/env python3
"""Open an issue when a scheduled run on main really fails, and close it once one passes.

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
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fitness_weekly import GitHubError, call_gh, code, ended_badly, jobs_of, names, own_issue

if TYPE_CHECKING:
    from fitness_weekly import GitHub

PASSED = ("success", "skipped", "neutral", "cancelled")


def line(name: str) -> str:
    """How the issue lists a failed job, and how a later run finds it there."""
    return f"- {code(name)}"


def judge(run: dict[str, Any], jobs: list[dict[str, Any]]) -> tuple[list[list[str]], list[str]]:
    failed, unrun = ended_badly(jobs)
    # A run that never started its jobs, such as one with a broken workflow file, lists none.
    if not failed and not unrun and run["conclusion"] not in PASSED:
        failed = [["the run itself", run["conclusion"]]]
    return failed, unrun


def report(args: argparse.Namespace, gh: GitHub) -> int:
    run = json.loads(gh(["api", f"repos/{args.repo}/actions/runs/{args.run}"]))
    if run["event"] != "schedule" or run["head_branch"] != "main":
        print("not a scheduled run on main")
        return 0
    failed, unrun = judge(run, jobs_of(args.repo, args.run, gh))
    marker = f"<!-- compass-scheduled-failure: {int(run['workflow_id'])} -->"
    # Listed before anything is written: a listing that fails must not lead to a second issue.
    issue = own_issue(args.repo, gh, marker, "open")
    known = (issue["body"] or "") if issue else ""
    # A job that failed before and has not run since has not been fixed.
    still = [name for name in unrun if f"{line(name)}:" in known]
    if not failed and (not issue or still):
        print("nothing new failed")
        return 0

    def send(method: str, path: str, **sent: Any) -> Any:
        out = gh(
            ["api", "--method", method, f"repos/{args.repo}/issues{path}", "--input", "-"],
            json.dumps(sent),
        )
        return json.loads(out)

    if issue and not failed:
        send("POST", f"/{issue['number']}/comments", body=f"Passed: {run['html_url']}")
        send("PATCH", f"/{issue['number']}", state="closed", state_reason="completed")
        return 0
    rows = [f"{line(name)}: {code(how)}" for name, how in failed]
    rows += [f"{line(name)}: failed earlier, no runner since" for name in still]
    other = [name for name in unrun if name not in still]
    body = "\n".join(
        [
            marker,
            f"The latest scheduled {code(run['name'])} run on main failed: {run['html_url']}",
            "",
            *rows,
            *(["", f"Did not run, no runner: {names(other)}"] if other else []),
            "",
            "This issue closes when a scheduled run passes.",
        ]
    )
    if issue:
        send("PATCH", f"/{issue['number']}", body=body)
        again = names([name for name, _ in failed])
        send(
            "POST", f"/{issue['number']}/comments", body=f"Failed again: {again}. {run['html_url']}"
        )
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
