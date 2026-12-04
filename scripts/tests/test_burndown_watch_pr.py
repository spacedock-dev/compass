"""`watch_pr.py` arms a pull request only once its head is safe to land: every check complete and
green, no retry-pass in a module the branch touches, every other retry-pass in the flaky-test
ledger, and a macOS pass when the branch needs one. Recorded CI logs stand in for real ones and a
stub `gh` on PATH stands in for GitHub, so nothing reaches the network."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import stat
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".claude/skills/burndown/scripts"))

import bdlib
import watch_pr

if TYPE_CHECKING:
    from tests.burndown_support import REPO_ROOT, TempDirTest, make_run
else:
    from burndown_support import REPO_ROOT, TempDirTest, make_run

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "flaky_tally"
RETRY_LOG = (FIXTURES / "log-42226958994.log").read_text(encoding="utf-8")
FAILED_LOG = (FIXTURES / "failed-42225631356-1.log").read_text(encoding="utf-8")
PASSING_LOG = (FIXTURES / "log-passing.log").read_text(encoding="utf-8")
FLAKE = "compass.skills.compass.tests.test_fixture_flake.FixtureFlakeTest.test_a_socket_read_finishes_in_time"

STUB_GH = """#!/usr/bin/env python3
import json, os, sys
scenario = json.load(open(os.environ["GH_STUB"], encoding="utf-8"))
args = sys.argv[1:]
with open(os.environ["GH_STUB_CALLS"], "a", encoding="utf-8") as calls:
    calls.write(json.dumps(args) + "\\n")
snap = scenario["snapshot"]
if args[:2] == ["api", "graphql"]:
    print(json.dumps({"data": {"repository": {"pullRequest": snap}}}))
elif args[:2] == ["pr", "view"]:
    print(json.dumps({"headRefOid": snap["headRefOid"], "statusCheckRollup": scenario["rollup"]}))
elif args[:2] == ["pr", "diff"]:
    print("\\n".join(scenario["touched"]))
elif args[0] == "api" and args[1].endswith("/logs"):
    print(scenario["logs"].get(args[1].split("/")[-2], ""))
elif args[:2] == ["pr", "merge"]:
    pass
else:
    sys.exit(1)
"""


def check(name: str, conclusion: str | None, job: int = 1) -> dict[str, Any]:
    return {
        "__typename": "CheckRun",
        "name": name,
        "status": "COMPLETED" if conclusion else "IN_PROGRESS",
        "conclusion": conclusion,
        "detailsUrl": f"https://github.com/o/r/actions/runs/9/job/{job}",
    }


class AssessTest(TempDirTest):
    def test_parse_log_reads_retry_passes_and_failures_from_recorded_logs(self) -> None:
        self.assertEqual(watch_pr.parse_log(RETRY_LOG), ([FLAKE], []))
        retried, failed = watch_pr.parse_log(FAILED_LOG)
        self.assertEqual(retried, [])
        self.assertEqual(watch_pr.module_of(failed[0]), "test_supervise")

    def test_pending_checks_never_assess_complete(self) -> None:
        result = watch_pr.assess([check("Tests", None)], {}, [], "", macos_required=False)
        self.assertFalse(result.complete)
        self.assertFalse(result.armable)

    def test_a_retry_pass_in_a_touched_module_is_red(self) -> None:
        touched = ["compass/skills/compass/tests/test_fixture_flake.py"]
        result = watch_pr.assess(
            [check("Tests", "SUCCESS")], {"Tests": RETRY_LOG}, touched, "", macos_required=False
        )
        self.assertTrue(result.red)
        self.assertEqual(result.retry_touched, [FLAKE])

    def test_the_same_retry_pass_when_the_source_module_is_touched_is_red(self) -> None:
        # The case that let a regression land: green CI, one retry-pass, in the rewritten module.
        touched = ["compass/skills/compass/compass_runtime/fixture_flake.py"]
        result = watch_pr.assess(
            [check("Tests", "SUCCESS")], {"Tests": RETRY_LOG}, touched, "", macos_required=False
        )
        self.assertTrue(result.red)

    def test_an_unrecorded_retry_pass_elsewhere_holds_until_the_ledger_has_it(self) -> None:
        rollup = [check("Tests", "SUCCESS")]
        held = watch_pr.assess(
            rollup, {"Tests": RETRY_LOG}, ["docs/x.md"], "", macos_required=False
        )
        self.assertFalse(held.red)
        self.assertFalse(held.armable)
        self.assertEqual(held.retry_unrecorded, [FLAKE])
        ledger = "| test_a_socket_read_finishes_in_time | 2 | ... |"
        ok = watch_pr.assess(
            rollup, {"Tests": RETRY_LOG}, ["docs/x.md"], ledger, macos_required=False
        )
        self.assertTrue(ok.armable)

    def test_a_failed_job_is_red(self) -> None:
        rollup = [check("Tests", "FAILURE"), check("Lint", "SUCCESS", 2)]
        result = watch_pr.assess(rollup, {"Tests": FAILED_LOG}, [], "", macos_required=False)
        self.assertTrue(result.red)
        self.assertEqual(result.failed_jobs, ["Tests"])
        self.assertEqual(len(result.failed_tests), 1)

    def test_macos_is_required_when_the_branch_can_differ_there(self) -> None:
        linux = [check("Tests (ubuntu-latest)", "SUCCESS")]
        self.assertFalse(watch_pr.assess(linux, {}, [], "", macos_required=True).armable)
        both = [*linux, check("Tests (macos-latest)", "SUCCESS", 2)]
        self.assertTrue(watch_pr.assess(both, {}, [], "", macos_required=True).armable)
        skipped = [*linux, check("Tests (macos-latest)", "SKIPPED", 2)]
        self.assertTrue(watch_pr.assess(skipped, {}, [], "", macos_required=True).armable)
        cancelled = [*linux, check("Tests (macos-latest)", "CANCELLED", 2)]
        self.assertFalse(watch_pr.assess(cancelled, {}, [], "", macos_required=True).armable)

    def test_platform_required_asks_the_repository_ci_scope(self) -> None:
        self.assertTrue(watch_pr.platform_required(REPO_ROOT, ["compass/skills/compass/launch.py"]))
        self.assertFalse(watch_pr.platform_required(REPO_ROOT, ["docs/promise-map.md"]))


class WatcherTest(TempDirTest):
    def setUp(self) -> None:
        super().setUp()
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        stub = bin_dir / "gh"
        stub.write_text(STUB_GH, encoding="utf-8")
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
        self.scenario = self.root / "scenario.json"
        self.calls = self.root / "calls.jsonl"
        env = {
            "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
            "GH_STUB": str(self.scenario),
            "GH_STUB_CALLS": str(self.calls),
        }
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.run_dir = make_run(self.root)
        with bdlib.update_state(self.run_dir) as state:
            state["groups"]["g1"] = {"stage": "QUEUED"}
        args = argparse.Namespace(
            repo="o/r",
            pr=7,
            run_dir=str(self.run_dir),
            group="g1",
            arm=True,
            repo_dir=str(self.root),
            ledger=str(self.root / "flaky-tests.md"),
        )
        self.watcher = watch_pr.Watcher(args, bdlib.load_profile())

    def scene(self, rollup: list[dict[str, Any]], *, head: str = "a" * 40, **snap: Any) -> None:
        snapshot = {
            "state": "OPEN",
            "mergeStateStatus": "CLEAN",
            "headRefOid": head,
            "autoMergeRequest": None,
            "mergeQueueEntry": None,
            **snap,
        }
        logs = {"1": PASSING_LOG, "2": FAILED_LOG}
        scenario = {"snapshot": snapshot, "rollup": rollup, "touched": ["docs/x.md"], "logs": logs}
        self.scenario.write_text(json.dumps(scenario), encoding="utf-8")

    def merges(self) -> list[list[str]]:
        if not self.calls.is_file():
            return []
        rows = [json.loads(line) for line in self.calls.read_text(encoding="utf-8").splitlines()]
        return [r for r in rows if r[:2] == ["pr", "merge"]]

    def events(self) -> list[str]:
        return [e["type"] for e in bdlib.read_jsonl(self.run_dir / "events.jsonl")]

    def test_it_never_arms_while_checks_run_and_arms_once_they_are_green(self) -> None:
        self.scene([check("Tests", None)])
        self.assertIsNone(self.watcher.step())
        self.assertEqual(self.merges(), [])
        self.scene([check("Tests", "SUCCESS")])
        self.assertIsNone(self.watcher.step())
        merge = self.merges()
        self.assertEqual(len(merge), 1)
        self.assertIn("--match-head-commit", merge[0])
        self.assertIn("armed", self.events())

    def test_auto_merge_armed_before_checks_finish_is_turned_off(self) -> None:
        self.scene([check("Tests", None)], autoMergeRequest={"enabledAt": "now"})
        self.watcher.step()
        self.assertIn("--disable-auto", self.merges()[0])
        self.assertIn("auto_merge_disarmed", self.events())

    def test_red_twice_on_one_head_fires_the_stop_rule(self) -> None:
        self.scene([check("Tests", "FAILURE", 2)])
        self.assertEqual(self.watcher.step(), "RED")
        self.watcher.assessed.clear()
        self.assertEqual(self.watcher.step(), "RED")
        self.assertIn("stop_rule", self.events())
        self.assertEqual(bdlib.read_state(self.run_dir)["groups"]["g1"]["ci_red"]["a" * 40], 2)
        self.assertEqual(self.merges(), [])

    def test_leaving_the_queue_without_merging_is_an_ejection(self) -> None:
        self.scene([check("Tests", "SUCCESS")], mergeQueueEntry={"state": "AWAITING_CHECKS"})
        self.assertIsNone(self.watcher.step())
        self.scene([check("Tests", "SUCCESS")])
        self.assertEqual(self.watcher.step(), "EJECTED")
        self.assertIn("ejected", self.events())

    def test_merged_ends_the_watch(self) -> None:
        self.scene([], state="MERGED")
        self.assertEqual(self.watcher.step(), "MERGED")
