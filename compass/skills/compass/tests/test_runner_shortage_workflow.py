"""Keep the read-only shortage check and the aggregator in sync with the macOS matrix."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path
from typing import Any, cast

import yaml

ROOT = Path(__file__).resolve().parents[4]
GATE = ROOT / ".github/workflows/quality-gate.yml"
sys.path.insert(0, str(ROOT / "scripts"))
import runner_shortage as shortage  # noqa: E402 - repository CI script


def jobs() -> dict[str, Any]:
    return cast("dict[str, Any]", yaml.safe_load(GATE.read_text(encoding="utf-8"))["jobs"])


def aggregator() -> dict[str, Any]:
    return cast("dict[str, Any]", jobs()["quality-gate"])


class GateJobsTest(unittest.TestCase):
    def test_the_aggregator_reads_jobs_and_annotations_and_writes_nothing(self) -> None:
        self.assertEqual(
            {"contents": "read", "actions": "read", "checks": "read"},
            aggregator()["permissions"],
        )

    def test_the_names_match_the_workflow(self) -> None:
        gate = jobs()
        for job_id, template in shortage.MACOS_JOBS.items():
            with self.subTest(job=job_id):
                self.assertEqual(gate[job_id]["name"], template)

    def test_every_gate_job_that_can_run_on_macos_is_listed_and_no_other(self) -> None:
        gate = jobs()
        gated = set(aggregator()["needs"]) - {"changes"}

        def can_run_on_macos(job: dict[str, Any]) -> bool:
            runs_on = str(job["runs-on"])
            if "matrix.os" in runs_on:
                runs_on = str(job["strategy"]["matrix"]["os"])
            return "macos" in runs_on

        self.assertEqual(
            {job_id for job_id in gated if can_run_on_macos(gate[job_id])},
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
        self.assertEqual("python3 -I scripts/runner_shortage.py gate", step["run"])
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
