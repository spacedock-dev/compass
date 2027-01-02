"""A maintainer hears of a scheduled run that really failed, once, and not of a missing runner."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import fitness_weekly
import scheduled_failure

URL = "https://github.com/o/r/actions/runs/7"
FLOOR = "Runtime floor (Python 3.12, scripts 2)"
MAC = "Tests (macos-latest, Python 3.12, dashboard 1)"


def job(name: str, how: str, runner: str = "GitHub Actions 1") -> dict[str, Any]:
    return {"name": name, "status": "completed", "conclusion": how, "runner_name": runner}


PASSED, NO_RUNNER = job("Lint", "success"), job(MAC, "cancelled", "")


class GitHub:
    """Keeps the issues it is asked to write, as the workflow's own bot would own them."""

    def __init__(self) -> None:
        self.issues: list[dict[str, Any]] = []
        self.comments: list[str] = []
        self.assigned: list[str] = []
        self.run: dict[str, Any] = {}
        self.jobs: list[dict[str, Any]] = []
        self.refuse_assignee = False

    def __call__(self, args: list[str], body: str | None = None) -> str:
        path = next(a for a in args if a.startswith("repos/")).removeprefix("repos/o/r/")
        if body is None:
            if "/jobs" in path:
                return json.dumps([{"jobs": self.jobs}])
            if path.startswith("actions/runs/"):
                return json.dumps(self.run)
            return json.dumps([[i for i in self.issues if i["state"] == "open"]])
        sent = json.loads(body)
        if path.endswith("/comments"):
            self.comments.append(sent["body"])
        elif path.endswith("/assignees"):
            if self.refuse_assignee:
                raise fitness_weekly.GitHubError("gh: HTTP 422")
            self.assigned += sent["assignees"]
        elif path == "issues":
            user = {"login": "github-actions[bot]"}
            self.issues.append(
                {"number": len(self.issues) + 1, "state": "open", "user": user, **sent}
            )
            return json.dumps(self.issues[-1])
        else:
            self.issues[int(path.split("/")[1]) - 1].update(sent)
        return "{}"


class AScheduledRunEndsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.github = GitHub()

    def ended(self, *jobs: dict[str, Any], code: int = 0, **run: Any) -> None:
        red = any(j["conclusion"] != "success" for j in jobs)
        self.github.jobs = list(jobs)
        self.github.run = {
            "name": "Quality Gate",
            "workflow_id": 5,
            "event": "schedule",
            "head_branch": "main",
            "html_url": URL,
            "conclusion": "failure" if red else "success",
            **run,
        }
        argv = ["--repo", "o/r", "--run", "7", "--assignee", "someone"]
        self.assertEqual(code, scheduled_failure.main(argv, gh=self.github))

    def test_only_a_real_failure_opens_an_issue(self) -> None:
        # Jobs, what the run says of itself, and the words in the issue, or none for no issue.
        cases: dict[str, tuple[list[Any], dict[str, Any], list[str]]] = {
            "2026-12-28, a failed job beside a macos job no runner took": (
                [PASSED, job(FLOOR, "failure"), NO_RUNNER],
                {},
                [URL, f"- `{FLOOR}`: `failure`", f"Did not run, no runner: `{MAC}`"],
            ),
            "2026-12-31, only macos jobs no runner took": ([PASSED, NO_RUNNER], {}, []),
            "a macos job that ran and failed": ([job(MAC, "failure")], {}, [f"- `{MAC}`"]),
            "a job stopped at its time limit": ([job(FLOOR, "cancelled")], {}, [f"- `{FLOOR}`"]),
            "a run that broke before its first job": (
                [],
                {"conclusion": "startup_failure"},
                ["- `the run itself`: `startup_failure`"],
            ),
            "a clean run": ([PASSED], {}, []),
            "a run someone started by hand": (
                [job(FLOOR, "failure")],
                {"event": "workflow_dispatch"},
                [],
            ),
            "another branch": ([job(FLOOR, "failure")], {"head_branch": "topic"}, []),
            "a job name that mentions somebody": (
                [job("a `b` @team", "failure")],
                {},
                ["- `a 'b' @team`: `failure`"],
            ),
        }
        for name, (jobs, run, words) in cases.items():
            with self.subTest(name):
                self.github = GitHub()
                self.ended(*jobs, **run)
                self.assertEqual(bool(words), bool(self.github.issues))
                self.assertEqual(["someone"] if words else [], self.github.assigned)
                for word in words:
                    self.assertIn(word, self.github.issues[0]["body"])

    def test_one_issue_follows_the_workflow_until_what_failed_passes(self) -> None:
        self.ended(job(MAC, "failure"))
        self.ended(job(FLOOR, "failure"), NO_RUNNER)
        # Another workflow's failure is its own issue.
        self.ended(job("Semgrep Scan", "failure"), workflow_id=6)
        self.assertEqual(2, len(self.github.issues))
        first = self.github.issues[0]
        self.assertIn(f"- `{FLOOR}`: `failure`", first["body"])
        self.assertIn(f"- `{MAC}`: failed earlier, no runner since", first["body"])
        self.assertEqual([f"Failed again: `{FLOOR}`. {URL}"], self.github.comments)
        # The macos job that failed still has not run, so nothing shows it is fixed.
        self.ended(PASSED, NO_RUNNER)
        self.assertEqual("open", first["state"])
        self.ended(PASSED, job(MAC, "success"))
        self.assertEqual(["closed", "open"], [i["state"] for i in self.github.issues])
        # A failure after that is news again.
        self.ended(job(FLOOR, "failure"))
        self.assertEqual(3, len(self.github.issues))

    def test_an_issue_is_open_even_when_nobody_can_be_assigned(self) -> None:
        self.github.refuse_assignee = True
        self.ended(job(FLOOR, "failure"), code=1)
        self.assertEqual("open", self.github.issues[0]["state"])


if __name__ == "__main__":
    unittest.main()
