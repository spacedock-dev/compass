"""The gate warns when macOS legs never got a runner, even on the first attempt.

The fixtures under fixtures/runner_shortage/ are Quality Gate runs on this repository, read through
the jobs and check-run annotations APIs on 2026-12-17 and trimmed to the fields the script reads:

- no-runner-five-legs: a push to main whose five macOS legs got no runner.
- no-runner-one-leg: a push to main with one macOS leg that got no runner.
- cancelled-while-queued: a pull request run cancelled by a newer push. Its change detector has
  the no-runner job fields but a "Canceling since a higher priority waiting request" annotation.
- cancelled-after-start: a pull request run cancelled by a newer push while macOS legs ran.
- re-run-by-hand-and-passed: a pull request run whose five macOS legs got no runner, re-run by
  hand to attempt 2, where they passed. Its 64 jobs are every job of both attempts: attempt 2
  lists a copy of each attempt-1 job, with a new id and, for a job it did not re-run, the same
  `started_at`.

No timed-out job was found in the last 400 runs, so the timeout case is built from a started leg.
"""

from __future__ import annotations

import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import runner_shortage as shortage

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "runner_shortage"
REPO = "spacedock-dev/compass"
RETRIED_AT = "2026-12-17T06:00:00Z"


def recorded(name: str) -> dict[str, Any]:
    found: dict[str, Any] = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    return found


def reader(run: dict[str, Any]) -> shortage.Annotations:
    def read(job_id: object) -> list[dict[str, object]]:
        found: list[dict[str, object]] = run["annotations"].get(str(job_id), [])
        return found

    return read


def job_named(run: dict[str, Any], name: str, attempt: int = 1) -> dict[str, Any]:
    found: dict[str, Any] = next(
        job for job in run["jobs"] if job["name"] == name and job["run_attempt"] == attempt
    )
    return found


def second_attempt(
    run: dict[str, Any], *, ran: str | None = None, rerun: bool = True
) -> dict[str, Any]:
    """The run at attempt 2, shaped as GitHub lists one (see the re-run-by-hand fixture).

    Every attempt-1 job is listed again at attempt 2 with a new id. A job that was not re-run keeps
    its `started_at`. With `rerun`, as Re-run failed jobs does, each job that did not pass is
    queued again with a new `started_at` and again gets no runner, except `ran`, which got a runner
    and failed. Without it, as when only the aggregator is re-run, every job is a plain copy.
    """
    later = copy.deepcopy(run)
    for job in run["jobs"]:
        again = {**copy.deepcopy(job), "id": job["id"] + 1_000_000, "run_attempt": 2}
        notes = run["annotations"].get(str(job["id"]), [])
        if rerun and job["conclusion"] not in {"success", "skipped"}:
            again["started_at"] = RETRIED_AT
            if job["name"] == ran:
                again |= {
                    "conclusion": "failure",
                    "runner_id": 1000083147,
                    "runner_name": "GitHub Actions 1000083147",
                    "steps": [{"name": "Run script unit tests", "conclusion": "failure"}],
                }
                notes = []
        later["jobs"].append(again)
        later["annotations"][str(again["id"])] = notes
    later["total_count"] = len(later["jobs"])
    later["run_attempt"] = 2
    return later


def no_runner_leg() -> tuple[dict[str, Any], list[dict[str, object]]]:
    run = recorded("no-runner-one-leg")
    leg = job_named(run, "Tests (macos-latest, dashboard 2)")
    notes: list[dict[str, object]] = run["annotations"][str(leg["id"])]
    return leg, notes


def ran_with_the_annotation(run: dict[str, Any], name: str, attempt: int = 1) -> None:
    """Give a leg a runner and steps while keeping GitHub's no-runner annotation on it."""
    job_named(run, name, attempt).update(
        {"runner_id": 7, "runner_name": "GitHub Actions 7", "steps": [{"name": "Set up job"}]}
    )


class SignalTest(unittest.TestCase):
    def test_every_no_runner_leg_on_record_is_recognized(self) -> None:
        for name, expected in (("no-runner-five-legs", 5), ("no-runner-one-leg", 1)):
            run = recorded(name)
            found = [job["name"] for job in run["jobs"] if shortage.unassigned(job, reader(run))]
            with self.subTest(run=name):
                self.assertEqual(expected, len(found))
                self.assertTrue(all("macos" in job_named(run, n)["labels"][0] for n in found))

    def test_every_field_and_the_annotation_level_must_match(self) -> None:
        leg, notes = no_runner_leg()
        self.assertTrue(shortage.never_got_a_runner(leg, notes))
        for field, value in (
            ("status", "in_progress"),
            ("conclusion", "failure"),
            ("runner_id", 7),
            ("runner_id", None),
            ("runner_name", "GitHub Actions 7"),
            ("runner_name", None),
            ("steps", [{"name": "Set up job", "conclusion": "success"}]),
        ):
            with self.subTest(field=field, value=value):
                self.assertFalse(shortage.never_got_a_runner({**leg, field: value}, notes))
        noticed = [{**note, "annotation_level": "notice"} for note in notes]
        self.assertFalse(shortage.never_got_a_runner(leg, noticed))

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


class TolerateTest(unittest.TestCase):
    def tolerate(self, run: dict[str, Any], candidates: Any = None) -> dict[str, tuple[str, ...]]:
        return shortage.tolerated(
            shortage.MACOS_JOBS if candidates is None else candidates,
            run["jobs"],
            reader(run),
        )

    def test_legs_without_a_runner_on_both_attempts_are_a_warning(self) -> None:
        run = second_attempt(recorded("no-runner-five-legs"))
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
            self.tolerate(run),
        )

    def test_a_leg_that_got_a_runner_on_the_re_run_and_failed_stays_a_failure(self) -> None:
        run = second_attempt(recorded("no-runner-five-legs"), ran="Tests (macos-latest, scripts 1)")
        found = self.tolerate(run)
        self.assertNotIn("platform-tests", found)
        self.assertIn("frontend-macos", found)

    def test_a_leg_with_a_runner_is_not_excused_whatever_its_annotation_says(self) -> None:
        run = second_attempt(recorded("no-runner-one-leg"))
        ran_with_the_annotation(run, "Tests (macos-latest, dashboard 2)", attempt=2)
        self.assertEqual({}, self.tolerate(run, ["platform-tests"]))

    def test_a_leg_that_failed_on_a_runner_before_getting_none_stays_a_failure(self) -> None:
        run = second_attempt(recorded("no-runner-one-leg"))
        job_named(run, "Tests (macos-latest, dashboard 2)").update(
            {
                "conclusion": "failure",
                "runner_id": 7,
                "runner_name": "GitHub Actions 7",
                "steps": [{"name": "Run dashboard test discovery", "conclusion": "failure"}],
            }
        )
        self.assertEqual({}, self.tolerate(run, ["platform-tests"]))

    def test_a_linux_leg_without_a_runner_is_never_a_warning(self) -> None:
        run = second_attempt(recorded("no-runner-one-leg"))
        for job in run["jobs"]:
            if job["name"] == "Tests (macos-latest, dashboard 2)":
                job["labels"] = ["ubuntu-latest"]
        self.assertEqual({}, self.tolerate(run, ["platform-tests"]))

    def test_legs_that_passed_when_re_run_need_no_warning(self) -> None:
        self.assertEqual({}, self.tolerate(recorded("re-run-by-hand-and-passed")))

    def test_a_job_with_no_legs_to_read_is_not_a_warning(self) -> None:
        self.assertEqual({}, shortage.tolerated(["frontend-macos"], [], lambda _: []))


class GhStub:
    """Answers the gh calls the script makes from a recorded run, a page at a time."""

    def __init__(
        self,
        run: dict[str, Any],
        *,
        broken: bool = False,
        jobs_answer: str | None = None,
        annotations_answer: str | None = None,
    ) -> None:
        self.run, self.broken = run, broken
        self.jobs_answer, self.annotations_answer = jobs_answer, annotations_answer
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str]) -> str:
        self.calls.append(args)
        if self.broken:
            message = "gh failed"
            raise shortage.ShortageError(message)
        path = next(arg for arg in args if arg.startswith("repos/"))
        if "/annotations" in path:
            if self.annotations_answer is not None:
                return self.annotations_answer
            job_id = path.split("/check-runs/")[1].split("/")[0]
            return json.dumps(self.run["annotations"].get(job_id, []))
        if self.jobs_answer is not None:
            return self.jobs_answer
        query = parse_qs(urlsplit(path).query)
        size, page = int(query["per_page"][0]), int(query["page"][0])
        jobs = self.run["jobs"][(page - 1) * size : page * size]
        return json.dumps({"total_count": self.run["total_count"], "jobs": jobs})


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

    def gate(
        self,
        gh: Any,
        run_id: object,
        needs: dict[str, str],
        *,
        attempt: str = "2",
        runs: dict[str, bool] | None = None,
        repo: str = REPO,
    ) -> tuple[int, str]:
        printed = io.StringIO()
        with redirect_stdout(printed):
            status = shortage.main(
                [
                    "gate",
                    "--repo",
                    repo,
                    "--run-id",
                    str(run_id),
                    "--run-attempt",
                    attempt,
                    "--jobs",
                    json.dumps(dict.fromkeys(shortage.MACOS_JOBS, True) if runs is None else runs),
                    "--needs",
                    json.dumps({job: {"result": result} for job, result in needs.items()}),
                ],
                gh,
            )
        return status, printed.getvalue()

    def outputs(self) -> str:
        return self.output.read_text(encoding="utf-8")

    def test_a_short_job_list_keeps_the_gate_strict(self) -> None:
        run = recorded("no-runner-one-leg")
        run["total_count"] = 500
        self.gate(GhStub(run), run["run_id"], {"platform-tests": "abandoned"})
        self.assertEqual("tolerated=[]\n", self.outputs())

    def test_a_malformed_job_list_keeps_the_gate_strict(self) -> None:
        run = recorded("no-runner-one-leg")
        for answer in ('{"total_count": 28, "jobs": "x"}', '{"jobs": []}', "[]", "{"):
            with self.subTest(answer=answer):
                self.output.unlink(missing_ok=True)
                self.gate(
                    GhStub(run, jobs_answer=answer), run["run_id"], {"platform-tests": "abandoned"}
                )
                self.assertEqual("tolerated=[]\n", self.outputs())

    def test_a_list_longer_than_a_page_is_read_page_by_page(self) -> None:
        run = recorded("re-run-by-hand-and-passed")
        gh = GhStub(run)
        with unittest.mock.patch.object(shortage, "PAGE", 30):
            jobs = shortage.read_jobs(REPO, str(run["run_id"]), gh)
        self.assertEqual([job["id"] for job in run["jobs"]], [job["id"] for job in jobs])
        self.assertEqual(3, len(gh.calls))

    def test_annotations_that_are_not_a_list_are_unreadable(self) -> None:
        run = recorded("no-runner-one-leg")
        _, printed = self.gate(
            GhStub(run, annotations_answer="{}"), run["run_id"], {"platform-tests": "abandoned"}
        )
        self.assertEqual("tolerated=[]\n", self.outputs())
        self.assertIn("every job stays strict", printed)

    def test_a_job_id_that_is_not_a_number_is_never_asked_about(self) -> None:
        gh = GhStub(recorded("no-runner-one-leg"))
        read = shortage.annotation_reader(REPO, gh)
        for job_id in (None, "1/../../x", "abc", ""):
            with self.subTest(job_id=job_id):
                self.assertEqual([], read(job_id))
        self.assertEqual([], gh.calls)

    def test_a_gh_that_hangs_keeps_the_gate_strict(self) -> None:
        hung = subprocess.TimeoutExpired(["gh", "api"], shortage.GH_TIMEOUT)
        with unittest.mock.patch.object(subprocess, "run", side_effect=hung):
            with self.assertRaisesRegex(shortage.ShortageError, "no answer"):
                shortage._run_gh([f"repos/{REPO}/actions/runs/1"])
            status, printed = self.gate(shortage._run_gh, 1, {"platform-tests": "abandoned"})
            self.assertEqual((0, "tolerated=[]\n"), (status, self.outputs()))
            self.assertIn("every job stays strict", printed)

    def test_the_gate_tolerates_a_job_that_still_got_no_runner_and_warns(self) -> None:
        run = second_attempt(recorded("no-runner-one-leg"))
        status, printed = self.gate(
            GhStub(run), run["run_id"], {"platform-tests": "abandoned", "frontend-macos": "success"}
        )
        self.assertEqual(0, status)
        self.assertEqual('tolerated=["platform-tests"]\n', self.outputs())
        self.assertIn("::warning::platform-tests got no runner", printed)
        self.assertIn("infrastructure warning", self.summary.read_text(encoding="utf-8"))

    def test_the_reader_sees_each_job_and_missing_leg_on_the_first_attempt(self) -> None:
        run = recorded("no-runner-five-legs")
        missing = {
            "frontend-macos": ["Frontend (macos-latest)"],
            "platform-tests": [
                "Tests (macos-latest, scripts 1)",
                "Tests (macos-latest, scripts 3)",
            ],
            "platform-tests-current": [
                "Tests (macos-latest, Python 3.15, dashboard 1)",
                "Tests (macos-latest, Python 3.15, dashboard 2)",
            ],
        }
        status, printed = self.gate(
            GhStub(run), run["run_id"], dict.fromkeys(missing, "abandoned"), attempt="1"
        )
        self.assertEqual(0, status)
        self.assertEqual(f"tolerated={json.dumps(sorted(missing))}\n", self.outputs())
        summary = self.summary.read_text(encoding="utf-8")
        for job, legs in missing.items():
            self.assertIn(f"::warning::{job} got no runner", printed)
            self.assertIn(f"`{job}`", summary)
            for leg in legs:
                self.assertIn(leg, printed)
                self.assertIn(leg, summary)
        self.assertNotIn("re-run", printed + summary)

    def assert_only_frontend_warns(self, run: dict[str, Any], result: str) -> None:
        # The stranded frontend job proves the gate considered shortages on this same attempt.
        status, printed = self.gate(
            GhStub(run),
            run["run_id"],
            {"platform-tests": result, "frontend-macos": "abandoned"},
            attempt="1",
        )
        self.assertEqual((0, 'tolerated=["frontend-macos"]\n'), (status, self.outputs()))
        self.assertNotIn("::warning::platform-tests", printed)

    def test_the_reader_still_sees_a_linux_shortage_fail_on_the_first_attempt(self) -> None:
        run = recorded("no-runner-five-legs")
        for job in run["jobs"]:
            if job["name"].startswith("Tests (macos-latest, scripts"):
                job["labels"] = ["ubuntu-latest"]
                job["name"] = job["name"].replace("macos-latest", "ubuntu-latest")
        self.assert_only_frontend_warns(run, "abandoned")

    def test_the_reader_still_sees_a_macos_failure_or_timeout_on_the_first_attempt(self) -> None:
        for result in ("failure", "timed_out"):
            with self.subTest(result=result):
                self.output.unlink(missing_ok=True)
                run = recorded("no-runner-five-legs")
                for shard in (1, 3):
                    name = f"Tests (macos-latest, scripts {shard})"
                    ran_with_the_annotation(run, name)
                    job_named(run, name)["conclusion"] = result
                self.assert_only_frontend_warns(run, "failure")

    def test_the_reader_sees_a_newer_push_cancel_the_job_even_with_no_runner(self) -> None:
        run = recorded("no-runner-five-legs")
        cancelled = recorded("cancelled-while-queued")
        detector = job_named(cancelled, "Detect what the gate can measure")
        leg = job_named(run, "Tests (macos-latest, scripts 1)")
        run["annotations"][str(leg["id"])] = reader(cancelled)(detector["id"])
        self.assert_only_frontend_warns(run, "cancelled")

    def test_the_reader_sees_the_failed_shard_even_when_another_got_no_runner(self) -> None:
        run = recorded("no-runner-five-legs")
        name = "Tests (macos-latest, scripts 1)"
        ran_with_the_annotation(run, name)
        job_named(run, name)["conclusion"] = "failure"
        self.assert_only_frontend_warns(run, "failure")

    def test_the_reader_still_gets_a_warning_when_only_the_aggregator_runs_again(self) -> None:
        run = second_attempt(recorded("no-runner-one-leg"), rerun=False)
        _, printed = self.gate(GhStub(run), run["run_id"], {"platform-tests": "abandoned"})
        self.assertEqual('tolerated=["platform-tests"]\n', self.outputs())
        self.assertIn("::warning::platform-tests got no runner", printed)

    def test_a_gate_with_nothing_failed_reads_nothing(self) -> None:
        run = recorded("no-runner-one-leg")
        gh = GhStub(run)
        self.gate(gh, run["run_id"], dict.fromkeys(shortage.MACOS_JOBS, "success"))
        self.assertEqual(("tolerated=[]\n", []), (self.outputs(), gh.calls))

    def test_a_job_the_detector_did_not_run_is_never_excused(self) -> None:
        run = second_attempt(recorded("no-runner-one-leg"))
        gh = GhStub(run)
        runs = {**dict.fromkeys(shortage.MACOS_JOBS, True), "platform-tests": False}
        self.gate(gh, run["run_id"], {"platform-tests": "abandoned"}, runs=runs)
        self.assertEqual(("tolerated=[]\n", []), (self.outputs(), gh.calls))

    def test_a_gate_with_a_malformed_repository_reads_nothing(self) -> None:
        run = second_attempt(recorded("no-runner-one-leg"))
        gh = GhStub(run)
        self.gate(gh, run["run_id"], {"platform-tests": "abandoned"}, repo="nope")
        self.assertEqual(("tolerated=[]\n", []), (self.outputs(), gh.calls))

    def test_the_reader_gets_no_exemption_without_a_valid_attempt_number(self) -> None:
        run = recorded("no-runner-one-leg")
        gh = GhStub(run)
        _, printed = self.gate(gh, run["run_id"], {"platform-tests": "abandoned"}, attempt="")
        self.assertEqual(("tolerated=[]\n", []), (self.outputs(), gh.calls))
        self.assertIn("attempt", printed)

    def test_a_gate_that_cannot_read_the_jobs_tolerates_nothing(self) -> None:
        run = second_attempt(recorded("no-runner-one-leg"))
        status, printed = self.gate(
            GhStub(run, broken=True), run["run_id"], {"platform-tests": "abandoned"}
        )
        self.assertEqual((0, "tolerated=[]\n"), (status, self.outputs()))
        self.assertIn("every job stays strict", printed)

    def test_a_real_failure_is_not_tolerated(self) -> None:
        run = second_attempt(recorded("no-runner-one-leg"), ran="Tests (macos-latest, dashboard 2)")
        self.gate(GhStub(run), run["run_id"], {"platform-tests": "failure"})
        self.assertEqual("tolerated=[]\n", self.outputs())


if __name__ == "__main__":
    unittest.main()
