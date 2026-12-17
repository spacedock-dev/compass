"""The no-runner re-run holds a write token on runs anyone can start, so its boundary is pinned.

`workflow_run` hands the base repository's token to a run that a fork pull request's gate run
can start. These tests hold what makes that safe here: only the default branch's own script is
checked out, every action is pinned to a commit, the token can write to Actions alone, nothing is
restored from a cache or another run, and only GitHub's own run fields reach the script, through
`env`. They also hold the gate's aggregator, which reads the same script with a read-only token,
to the jobs it can excuse. scripts/tests/test_runner_shortage.py tests the decisions themselves.
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path
from typing import Any, cast

import yaml

from .test_workflow_caches import holds_write_credential, restores_a_cache

ROOT = Path(__file__).resolve().parents[4]
WORKFLOW = ROOT / ".github/workflows/rerun-unassigned-jobs.yml"
GATE = ROOT / ".github/workflows/quality-gate.yml"
SCRIPT = "scripts/runner_shortage.py"
PINNED = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")

sys.path.insert(0, str(ROOT / "scripts"))
import runner_shortage as shortage  # noqa: E402 - repository CI script


def load(path: Path) -> dict[Any, Any]:
    return cast("dict[Any, Any]", yaml.safe_load(path.read_text(encoding="utf-8")))


def workflow() -> dict[Any, Any]:
    return load(WORKFLOW)


def rerun() -> dict[str, Any]:
    return cast("dict[str, Any]", workflow()["jobs"]["rerun"])


def aggregator() -> dict[str, Any]:
    return cast("dict[str, Any]", load(GATE)["jobs"]["quality-gate"])


class TriggerTest(unittest.TestCase):
    def test_it_runs_when_a_quality_gate_run_completes(self) -> None:
        found = workflow()
        # PyYAML reads the bare key `on` as the boolean True.
        triggers = found.get("on", found.get(True))
        self.assertEqual(
            {"workflow_run": {"workflows": [load(GATE)["name"]], "types": ["completed"]}},
            triggers,
        )

    def test_only_a_failed_first_attempt_outside_the_merge_queue_is_considered(self) -> None:
        condition = " ".join(rerun()["if"].split())
        for part in (
            "github.event.workflow_run.conclusion == 'failure'",
            "github.event.workflow_run.run_attempt == 1",
            "github.event.workflow_run.event != 'merge_group'",
        ):
            self.assertIn(part, condition)
        self.assertNotIn("||", condition)

    def test_each_gate_run_is_decided_once_at_a_time(self) -> None:
        concurrency = workflow()["concurrency"]
        self.assertIn("github.event.workflow_run.id", concurrency["group"])
        self.assertIs(False, concurrency["cancel-in-progress"])


class PermissionsTest(unittest.TestCase):
    def test_the_token_can_write_to_actions_and_nothing_else(self) -> None:
        self.assertEqual({}, workflow()["permissions"])
        self.assertEqual(
            {"contents": "read", "actions": "write", "checks": "read"}, rerun()["permissions"]
        )
        self.assertNotIn("secrets", WORKFLOW.read_text(encoding="utf-8"))

    def test_env_is_set_only_on_steps(self) -> None:
        self.assertNotIn("env", workflow())
        self.assertNotIn("env", rerun())

    def test_the_aggregator_reads_jobs_and_annotations_and_writes_nothing(self) -> None:
        self.assertEqual(
            {"contents": "read", "actions": "read", "checks": "read"},
            aggregator()["permissions"],
        )


class NoRunCodeTest(unittest.TestCase):
    def test_every_action_is_pinned_to_a_commit(self) -> None:
        for job in (rerun(), aggregator()):
            for step in job["steps"]:
                if "uses" in step:
                    with self.subTest(step=step["uses"]):
                        self.assertRegex(step["uses"], PINNED)

    def test_the_only_checkout_is_the_default_branchs_script(self) -> None:
        (checkout,) = [step for step in rerun()["steps"] if "uses" in step]
        self.assertTrue(checkout["uses"].startswith("actions/checkout@"))
        options = checkout["with"]
        # Under workflow_run, github.sha is the default branch's tip. The gate run's own head
        # (`github.event.workflow_run.head_sha`) would run a pull request's code with this token.
        self.assertEqual("${{ github.sha }}", options["ref"])
        self.assertIs(False, options["persist-credentials"])
        self.assertEqual(SCRIPT, options["sparse-checkout"])
        self.assertNotIn("repository", options)

    def test_the_aggregator_checks_out_only_the_script_without_credentials(self) -> None:
        (checkout,) = [step for step in aggregator()["steps"] if "uses" in step]
        self.assertTrue(checkout["uses"].startswith("actions/checkout@"))
        self.assertIs(False, checkout["with"]["persist-credentials"])
        self.assertEqual(SCRIPT, checkout["with"]["sparse-checkout"])

    def test_the_script_runs_isolated_and_the_re_run_follows_its_decision(self) -> None:
        decide, act = (step for step in rerun()["steps"] if "run" in step)
        self.assertEqual(f"python3 -I {SCRIPT} rerun", decide["run"])
        self.assertEqual("decide", decide["id"])
        self.assertEqual("steps.decide.outputs.action == 'rerun'", act["if"])
        self.assertIn('gh run rerun "$RUN_ID" --failed --repo "$REPO"', act["run"])
        (shortage_step,) = [step for step in aggregator()["steps"] if step.get("id") == "shortage"]
        self.assertEqual(f"python3 -I {SCRIPT} gate", shortage_step["run"])

    def test_nothing_is_restored_from_a_cache_or_another_run(self) -> None:
        self.assertTrue(holds_write_credential(workflow(), rerun()))
        for step in rerun()["steps"]:
            with self.subTest(step=step.get("name") or step.get("uses")):
                self.assertFalse(restores_a_cache(step))

    def test_no_run_block_interpolates_an_expression(self) -> None:
        for step in rerun()["steps"]:
            if "run" in step:
                with self.subTest(step=step.get("name")):
                    self.assertNotIn("${{", step["run"])

    def test_only_github_s_own_run_fields_reach_a_step(self) -> None:
        passed = {
            (step.get("name"), key): value
            for step in rerun()["steps"]
            for key, value in step.get("env", {}).items()
        }
        run = "${{ github.event.workflow_run."
        self.assertEqual(
            {
                ("Decide", "GH_TOKEN"): "${{ github.token }}",
                ("Decide", "REPO"): "${{ github.repository }}",
                ("Decide", "RUN_ID"): f"{run}id }}}}",
                ("Decide", "RUN_ATTEMPT"): f"{run}run_attempt }}}}",
                ("Decide", "EVENT"): f"{run}event }}}}",
                ("Decide", "CONCLUSION"): f"{run}conclusion }}}}",
                # A fork chooses its branch name. It reaches gh only as a query parameter.
                ("Decide", "HEAD_BRANCH"): f"{run}head_branch }}}}",
                ("Decide", "WORKFLOW_ID"): f"{run}workflow_id }}}}",
                ("Re-run the failed jobs", "GH_TOKEN"): "${{ github.token }}",
                ("Re-run the failed jobs", "REPO"): "${{ github.repository }}",
                ("Re-run the failed jobs", "RUN_ID"): f"{run}id }}}}",
            },
            passed,
        )


class GateJobsTest(unittest.TestCase):
    """The jobs the aggregator can excuse are the gate's macOS jobs, named as the workflow names them."""

    def test_the_names_match_the_workflow(self) -> None:
        jobs = load(GATE)["jobs"]
        for job_id, template in shortage.MACOS_JOBS.items():
            with self.subTest(job=job_id):
                self.assertEqual(jobs[job_id]["name"], template)

    def test_every_gate_job_that_can_run_on_macos_is_listed_and_no_other(self) -> None:
        jobs = load(GATE)["jobs"]
        gated = set(aggregator()["needs"]) - {"changes"}

        def can_run_on_macos(job: dict[str, Any]) -> bool:
            runs_on = str(job["runs-on"])
            if "matrix.os" in runs_on:
                runs_on = str(job["strategy"]["matrix"]["os"])
            return "macos" in runs_on

        self.assertEqual(
            {job_id for job_id in gated if can_run_on_macos(jobs[job_id])},
            set(shortage.MACOS_JOBS),
        )

    def test_the_aggregator_can_excuse_only_these_jobs(self) -> None:
        (verify,) = [
            step
            for step in aggregator()["steps"]
            if step.get("name") == "Verify all gate jobs succeeded"
        ]
        written = re.search(r"tolerated = set\(tolerated\) & \{(.*?)\}", verify["run"], re.DOTALL)
        self.assertIsNotNone(written, "the aggregator must intersect the list with its own set")
        assert written is not None
        self.assertEqual(set(shortage.MACOS_JOBS), set(re.findall(r'"([a-z-]+)"', written[1])))

    def test_the_script_reads_the_run_it_is_part_of(self) -> None:
        (step,) = [step for step in aggregator()["steps"] if step.get("id") == "shortage"]
        self.assertEqual(
            {
                "GH_TOKEN": "${{ github.token }}",
                "REPO": "${{ github.repository }}",
                "RUN_ID": "${{ github.run_id }}",
                "RUN_ATTEMPT": "${{ github.run_attempt }}",
                "JOBS": "${{ needs.changes.outputs.jobs }}",
                "NEEDS": "${{ toJSON(needs) }}",
            },
            step["env"],
        )


if __name__ == "__main__":
    unittest.main()
