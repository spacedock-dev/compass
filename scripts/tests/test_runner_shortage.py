"""A job GitHub never gave a runner is re-run once, then warned about; a job that ran stays strict.

The fixtures under fixtures/runner_shortage/ are Quality Gate runs on this repository, read through
the jobs and check-run annotations APIs on 2026-12-17 and trimmed to the fields the script reads:

- no-runner-five-legs: a push to main whose five macOS legs got no runner.
- no-runner-one-leg: a push to main with one macOS leg that got no runner.
- cancelled-while-queued: a pull request run cancelled by a newer push. Its change detector has
  the no-runner job fields but a "Canceling since a higher priority waiting request" annotation.
- cancelled-after-start: a pull request run cancelled by a newer push while macOS legs ran.

No timed-out job was found in the last 400 runs, so the timeout case is built from a started leg.
"""

from __future__ import annotations

import copy
import io
import json
import os
import sys
import tempfile
import unittest
import unittest.mock
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import runner_shortage as shortage

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "runner_shortage"
REPO = "spacedock-dev/compass"


def recorded(name: str) -> dict[str, Any]:
    found: dict[str, Any] = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    return found


def reader(run: dict[str, Any]) -> shortage.Annotations:
    def read(job_id: object) -> list[dict[str, object]]:
        found: list[dict[str, object]] = run["annotations"].get(str(job_id), [])
        return found

    return read


def job_named(run: dict[str, Any], name: str) -> dict[str, Any]:
    found: dict[str, Any] = next(job for job in run["jobs"] if job["name"] == name)
    return found


def second_attempt(run: dict[str, Any], *, ran: str | None = None) -> dict[str, Any]:
    """The run after a re-run of its failed jobs, every re-run leg again without a runner.

    With `ran`, that leg got a runner on the re-run and failed.
    """
    later = copy.deepcopy(run)
    for job in run["jobs"]:
        if job["conclusion"] in {"success", "skipped"}:
            continue
        again = {**copy.deepcopy(job), "id": job["id"] + 1_000_000, "run_attempt": 2}
        if job["name"] == ran:
            again |= {
                "conclusion": "failure",
                "runner_id": 1000083147,
                "runner_name": "GitHub Actions 1000083147",
                "steps": [{"name": "Run script unit tests", "conclusion": "failure"}],
            }
        later["jobs"].append(again)
        later["annotations"][str(again["id"])] = (
            [] if job["name"] == ran else run["annotations"].get(str(job["id"]), [])
        )
    later["total_count"] = len(later["jobs"])
    return later


class SignalTest(unittest.TestCase):
    def test_every_no_runner_leg_on_record_is_recognized(self) -> None:
        for name, expected in (("no-runner-five-legs", 5), ("no-runner-one-leg", 1)):
            run = recorded(name)
            found = [job["name"] for job in run["jobs"] if shortage.unassigned(job, reader(run))]
            with self.subTest(run=name):
                self.assertEqual(expected, len(found))
                self.assertTrue(all("macos" in job_named(run, n)["labels"][0] for n in found))

    def test_the_job_fields_alone_are_not_enough(self) -> None:
        # The change detector, cancelled in its first second by a newer push, has every job field
        # of a job that got no runner. Only GitHub's annotation tells them apart.
        run = recorded("cancelled-while-queued")
        detector = job_named(run, "Detect what the gate can measure")
        self.assertTrue(shortage.looks_unassigned(detector))
        self.assertFalse(shortage.unassigned(detector, reader(run)))

    def test_no_job_cancelled_while_queued_or_after_starting_is_recognized(self) -> None:
        for name in ("cancelled-while-queued", "cancelled-after-start"):
            run = recorded(name)
            with self.subTest(run=name):
                self.assertEqual(
                    [],
                    [job["name"] for job in run["jobs"] if shortage.unassigned(job, reader(run))],
                )

    def test_a_timed_out_leg_ran_on_a_runner_so_it_is_not_recognized(self) -> None:
        run = recorded("cancelled-after-start")
        started = job_named(run, "Tests (macos-latest, scripts 1)")
        timed_out = {**started, "conclusion": "cancelled"}
        notes = [
            {
                "annotation_level": "failure",
                "message": "The job has exceeded the maximum execution time of 25m0s",
            }
        ]
        self.assertFalse(shortage.never_got_a_runner(timed_out, notes))

    def test_annotations_are_read_only_for_a_job_whose_fields_match(self) -> None:
        run = recorded("cancelled-after-start")
        asked: list[object] = []

        def read(job_id: object) -> list[dict[str, object]]:
            asked.append(job_id)
            return []

        for job in run["jobs"]:
            shortage.unassigned(job, read)
        self.assertEqual([], asked)

    def test_each_gate_job_name_matches_its_own_legs_only(self) -> None:
        legs = {
            "platform-tests": "Tests (macos-latest, dashboard 2)",
            "platform-tests-current": "Tests (macos-latest, Python 3.15, dashboard 1)",
            "frontend-macos": "Frontend (macos-latest)",
            "frontend-contract": "Frontend tests that read the runtime",
        }
        for job_id, template in shortage.MACOS_JOBS.items():
            pattern = shortage.name_pattern(template)
            for other, leg in legs.items():
                with self.subTest(job=job_id, leg=leg):
                    self.assertEqual(job_id == other, bool(pattern.fullmatch(leg)))


class RerunTest(unittest.TestCase):
    def decide(self, run: dict[str, Any], **overrides: Any) -> shortage.Decision:
        facts: dict[str, Any] = {
            "event": "push",
            "conclusion": "failure",
            "attempt": 1,
            "jobs": run["jobs"],
            "annotations": reader(run),
        } | overrides
        return shortage.decide_rerun(**facts)

    def test_a_run_whose_only_failures_got_no_runner_is_re_run_naming_them(self) -> None:
        decision = self.decide(recorded("no-runner-five-legs"))
        self.assertEqual("rerun", decision.action)
        self.assertEqual(5, len(decision.jobs))
        self.assertIn("Frontend (macos-latest)", decision.jobs)

    def test_a_job_that_ran_and_failed_beside_them_stops_the_re_run(self) -> None:
        run = recorded("no-runner-five-legs")
        job_named(run, "Tests (macos-latest, dashboard 1)").update(
            {"conclusion": "failure", "runner_id": 7, "runner_name": "GitHub Actions 7"}
        )
        decision = self.decide(run)
        self.assertEqual("skip", decision.action)
        self.assertIn("Tests (macos-latest, dashboard 1)", decision.why)

    def test_cancelled_runs_are_never_re_run(self) -> None:
        for name in ("cancelled-while-queued", "cancelled-after-start"):
            run = recorded(name)
            with self.subTest(run=name):
                self.assertEqual("skip", self.decide(run, conclusion="cancelled").action)
                # Even read as a failure, these jobs did not fail for want of a runner.
                self.assertEqual("skip", self.decide(run).action)

    def test_only_the_first_attempt_is_re_run(self) -> None:
        run = recorded("no-runner-five-legs")
        self.assertEqual("skip", self.decide(run, attempt=2).action)

    def test_a_merge_queue_run_is_left_to_the_queue(self) -> None:
        run = recorded("no-runner-five-legs")
        self.assertEqual("skip", self.decide(run, event="merge_group").action)

    def test_a_run_where_only_the_aggregator_failed_is_not_re_run(self) -> None:
        run = recorded("no-runner-five-legs")
        for job in run["jobs"]:
            if job["name"] != shortage.AGGREGATOR:
                job["conclusion"] = "success"
        self.assertEqual("skip", self.decide(run).action)


class TolerateTest(unittest.TestCase):
    def test_legs_without_a_runner_on_both_attempts_are_a_warning(self) -> None:
        run = second_attempt(recorded("no-runner-five-legs"))
        found = shortage.tolerated(shortage.MACOS_JOBS, run["jobs"], reader(run))
        self.assertEqual(
            {
                "platform-tests": (
                    "Tests (macos-latest, scripts 1)",
                    "Tests (macos-latest, scripts 3)",
                ),
                "platform-tests-current": (
                    "Tests (macos-latest, Python 3.15, dashboard 1)",
                    "Tests (macos-latest, Python 3.15, dashboard 2)",
                ),
                "frontend-macos": ("Frontend (macos-latest)",),
            },
            found,
        )

    def test_a_leg_that_got_a_runner_on_the_re_run_and_failed_stays_a_failure(self) -> None:
        run = second_attempt(recorded("no-runner-five-legs"), ran="Tests (macos-latest, scripts 1)")
        found = shortage.tolerated(shortage.MACOS_JOBS, run["jobs"], reader(run))
        self.assertNotIn("platform-tests", found)
        self.assertIn("frontend-macos", found)

    def test_a_leg_that_failed_on_a_runner_before_getting_none_stays_a_failure(self) -> None:
        run = recorded("no-runner-one-leg")
        leg = job_named(run, "Tests (macos-latest, dashboard 2)")
        failed_first = {
            **leg,
            "id": 1,
            "run_attempt": 1,
            "conclusion": "failure",
            "runner_id": 7,
            "runner_name": "GitHub Actions 7",
            "steps": [{"name": "Run dashboard test discovery", "conclusion": "failure"}],
        }
        leg["run_attempt"] = 2
        run["jobs"].append(failed_first)
        found = shortage.tolerated(["platform-tests"], run["jobs"], reader(run))
        self.assertEqual({}, found)

    def test_a_linux_leg_without_a_runner_is_never_a_warning(self) -> None:
        run = second_attempt(recorded("no-runner-one-leg"))
        for job in run["jobs"]:
            if job["name"] == "Tests (macos-latest, dashboard 2)":
                job["labels"] = ["ubuntu-latest"]
        self.assertEqual({}, shortage.tolerated(["platform-tests"], run["jobs"], reader(run)))

    def test_a_job_with_no_legs_to_read_is_not_a_warning(self) -> None:
        self.assertEqual({}, shortage.tolerated(["frontend-macos"], [], lambda _: []))


class GhStub:
    """Answers the gh calls the script makes from a recorded run."""

    def __init__(self, run: dict[str, Any], newest: object = None, broken: bool = False) -> None:
        self.run, self.newest, self.broken = run, newest, broken
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str]) -> str:
        self.calls.append(args)
        if self.broken:
            raise shortage.ShortageError("gh failed")
        path = next(arg for arg in args if arg.startswith("repos/"))
        if "/annotations" in path:
            job_id = path.split("/check-runs/")[1].split("/")[0]
            return json.dumps(self.run["annotations"].get(job_id, []))
        if "/workflows/" in path:
            return json.dumps({"workflow_runs": [{"id": self.newest or self.run["run_id"]}]})
        return json.dumps({"total_count": self.run["total_count"], "jobs": self.run["jobs"]})


class MainTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.output = Path(tmp.name) / "output"
        self.summary = Path(tmp.name) / "summary"
        patcher = unittest.mock.patch.dict(
            os.environ,
            {"GITHUB_OUTPUT": str(self.output), "GITHUB_STEP_SUMMARY": str(self.summary)},
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def rerun(self, gh: GhStub, **overrides: str) -> tuple[int, str]:
        args = {
            "--repo": REPO,
            "--run-id": str(gh.run["run_id"]),
            "--run-attempt": "1",
            "--event": "push",
            "--conclusion": "failure",
            "--head-branch": "main",
            "--workflow-id": "123",
        } | overrides
        printed = io.StringIO()
        with redirect_stdout(printed):
            status = shortage.main(["rerun", *[part for item in args.items() for part in item]], gh)
        return status, printed.getvalue()

    def gate(self, gh: GhStub, needs: dict[str, str], attempt: str = "2") -> tuple[int, str]:
        runs = dict.fromkeys(shortage.MACOS_JOBS, True)
        printed = io.StringIO()
        with redirect_stdout(printed):
            status = shortage.main(
                [
                    "gate",
                    "--repo",
                    REPO,
                    "--run-id",
                    str(gh.run["run_id"]),
                    "--run-attempt",
                    attempt,
                    "--jobs",
                    json.dumps(runs),
                    "--needs",
                    json.dumps({job: {"result": result} for job, result in needs.items()}),
                ],
                gh,
            )
        return status, printed.getvalue()

    def outputs(self) -> str:
        return self.output.read_text(encoding="utf-8")

    def test_a_no_runner_failure_is_re_run_and_the_summary_names_the_jobs(self) -> None:
        status, _ = self.rerun(GhStub(recorded("no-runner-one-leg")))
        self.assertEqual(0, status)
        self.assertEqual("action=rerun\n", self.outputs())
        summary = self.summary.read_text(encoding="utf-8")
        self.assertIn("never assigned a runner", summary)
        self.assertIn("`Tests (macos-latest, dashboard 2)`", summary)

    def test_a_newer_run_of_the_same_branch_stops_the_re_run(self) -> None:
        gh = GhStub(recorded("no-runner-one-leg"), newest=1)
        status, printed = self.rerun(gh)
        self.assertEqual((0, "action=skip\n"), (status, self.outputs()))
        self.assertIn("newer run", printed)
        branch_query = next(call for call in gh.calls if any("/workflows/" in a for a in call))
        self.assertIn("branch=main", branch_query)
        self.assertIn("event=push", branch_query)

    def test_an_unreadable_answer_re_runs_nothing(self) -> None:
        status, printed = self.rerun(GhStub(recorded("no-runner-one-leg"), broken=True))
        self.assertEqual((0, "action=skip\n"), (status, self.outputs()))
        self.assertIn("could not be read", printed)

    def test_a_short_job_list_re_runs_nothing(self) -> None:
        run = recorded("no-runner-one-leg")
        run["total_count"] = 500
        self.rerun(GhStub(run))
        self.assertEqual("action=skip\n", self.outputs())

    def test_a_run_that_did_not_fail_reads_nothing(self) -> None:
        gh = GhStub(recorded("no-runner-one-leg"))
        self.rerun(gh, **{"--conclusion": "success"})
        self.assertEqual(("action=skip\n", []), (self.outputs(), gh.calls))

    def test_malformed_input_fails_the_step(self) -> None:
        gh = GhStub(recorded("no-runner-one-leg"))
        for key, value in (("--run-id", "1; rm"), ("--repo", "nope"), ("--workflow-id", "")):
            with self.subTest(key=key):
                status, _ = self.rerun(gh, **{key: value})
                self.assertEqual(1, status)
        self.assertEqual([], gh.calls)

    def test_the_gate_tolerates_a_job_that_still_got_no_runner_and_warns(self) -> None:
        gh = GhStub(second_attempt(recorded("no-runner-one-leg")))
        status, printed = self.gate(
            gh, {"platform-tests": "abandoned", "frontend-macos": "success"}
        )
        self.assertEqual(0, status)
        self.assertEqual('tolerated=["platform-tests"]\n', self.outputs())
        self.assertIn("::warning::platform-tests got no runner", printed)
        self.assertIn("infrastructure warning", self.summary.read_text(encoding="utf-8"))

    def test_the_first_attempt_tolerates_nothing_and_reads_nothing(self) -> None:
        gh = GhStub(recorded("no-runner-one-leg"))
        status, _ = self.gate(gh, {"platform-tests": "abandoned"}, attempt="1")
        self.assertEqual((0, "tolerated=[]\n", []), (status, self.outputs(), gh.calls))

    def test_a_gate_with_nothing_failed_reads_nothing(self) -> None:
        gh = GhStub(recorded("no-runner-one-leg"))
        self.gate(gh, dict.fromkeys(shortage.MACOS_JOBS, "success"))
        self.assertEqual(("tolerated=[]\n", []), (self.outputs(), gh.calls))

    def test_a_gate_that_cannot_read_the_jobs_tolerates_nothing(self) -> None:
        gh = GhStub(recorded("no-runner-one-leg"), broken=True)
        status, printed = self.gate(gh, {"platform-tests": "abandoned"})
        self.assertEqual((0, "tolerated=[]\n"), (status, self.outputs()))
        self.assertIn("every job stays strict", printed)

    def test_a_real_failure_is_not_tolerated(self) -> None:
        run = second_attempt(recorded("no-runner-one-leg"), ran="Tests (macos-latest, dashboard 2)")
        self.gate(GhStub(run), {"platform-tests": "failure"})
        self.assertEqual("tolerated=[]\n", self.outputs())


if __name__ == "__main__":
    unittest.main()
