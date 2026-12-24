"""`watch_pr.py` arms a pull request only once its head is safe to land: every check complete and
green, no retry-pass in a module the branch touches and every other retry-pass in the flaky-test
ledger, without waiting for an optional macOS job. Recorded CI logs stand in for real ones and a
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
# `python3 -m unittest scripts.tests.<module>` from the repository root needs the support module.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bdlib
import watch_pr

if TYPE_CHECKING:
    from tests.burndown_support import TempDirTest, make_run
else:
    from burndown_support import TempDirTest, make_run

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
    head = scenario.get("rollup_head", snap["headRefOid"])
    print(json.dumps({"headRefOid": head, "statusCheckRollup": scenario["rollup"]}))
elif args[:2] == ["pr", "diff"]:
    print("\\n".join(scenario["touched"]))
elif args[:2] == ["pr", "checks"]:
    if "required" not in scenario:
        print("no required checks reported on the 'main' branch", file=sys.stderr)
        sys.exit(1)
    print(json.dumps([{"name": name} for name in scenario["required"]]))
    # gh exits 1 when a required check failed, with the JSON already printed.
    sys.exit(scenario.get("checks_exit", 0))
elif args[0] == "api" and args[-1].endswith("/logs"):
    text = scenario["logs"].get(args[-1].split("/")[-2], "")
    if text == "!fail":
        sys.exit(1)
    # gh 2.105 refuses a response holding terminal escapes unless told to print them.
    if "\\x1b" in text and "--allow-escape-sequences" not in args:
        print("the response contains terminal escape sequences", file=sys.stderr)
        sys.exit(1)
    print(text)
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
        result = watch_pr.assess([check("Tests", None)], {}, [], "")
        self.assertFalse(result.complete)
        self.assertFalse(result.armable)

    def test_a_retry_pass_in_a_touched_module_is_red(self) -> None:
        touched = ["compass/skills/compass/tests/test_fixture_flake.py"]
        result = watch_pr.assess([check("Tests", "SUCCESS")], {"Tests": RETRY_LOG}, touched, "")
        self.assertTrue(result.red)
        self.assertEqual(result.retry_touched, [FLAKE])

    def test_the_same_retry_pass_when_the_source_module_is_touched_is_red(self) -> None:
        # The case that let a regression land: green CI, one retry-pass, in the rewritten module.
        touched = ["compass/skills/compass/compass_runtime/fixture_flake.py"]
        result = watch_pr.assess([check("Tests", "SUCCESS")], {"Tests": RETRY_LOG}, touched, "")
        self.assertTrue(result.red)

    def test_an_unrecorded_retry_pass_elsewhere_holds_until_the_ledger_has_it(self) -> None:
        rollup = [check("Tests", "SUCCESS")]
        held = watch_pr.assess(rollup, {"Tests": RETRY_LOG}, ["docs/x.md"], "")
        self.assertFalse(held.red)
        self.assertFalse(held.armable)
        self.assertEqual(held.retry_unrecorded, [FLAKE])
        ledger = "| test_a_socket_read_finishes_in_time | 2 | ... |"
        ok = watch_pr.assess(rollup, {"Tests": RETRY_LOG}, ["docs/x.md"], ledger)
        self.assertTrue(ok.armable)

    def test_a_failed_job_is_red(self) -> None:
        rollup = [check("Tests", "FAILURE"), check("Lint", "SUCCESS", 2)]
        result = watch_pr.assess(rollup, {"Tests": FAILED_LOG}, [], "")
        self.assertTrue(result.red)
        self.assertEqual(result.failed_jobs, ["Tests"])
        self.assertEqual(len(result.failed_tests), 1)

    def test_only_a_required_check_failing_is_red(self) -> None:
        audit = check("Audit npm dependencies", "FAILURE", 3)
        rollup = [check("quality-gate", "SUCCESS"), audit]
        logs = {"quality-gate": PASSING_LOG, "Audit npm dependencies": PASSING_LOG}
        required = {"quality-gate", "validate"}
        result = watch_pr.assess(rollup, logs, [], "", required=required)
        self.assertFalse(result.red)
        self.assertTrue(result.armable, result.blockers)
        self.assertEqual(result.nonblocking_failed, ["Audit npm dependencies"])
        self.assertEqual(result.red_keys, [])
        gate = [check("quality-gate", "FAILURE", 4), audit]
        red = watch_pr.assess(gate, logs, [], "", required=required)
        self.assertTrue(red.red)
        self.assertEqual((red.failed_jobs, red.red_keys), (["quality-gate"], ["4"]))
        # Unknown required checks fail closed: every failure counts, as before.
        unknown = watch_pr.assess(rollup, logs, [], "")
        self.assertTrue(unknown.red)

    def test_every_job_that_ran_must_have_its_log_read(self) -> None:
        floor = "Runtime floor (Python 3.12, scripts 1)"
        rollup = [check(floor, "SUCCESS", 5), check("Lint", "SKIPPED", 6)]
        unread = watch_pr.assess(rollup, {}, [], "")
        self.assertEqual(unread.unread_logs, [floor])
        self.assertFalse(unread.armable)
        failed = {floor: f"{watch_pr.UNREADABLE}: HTTP 502)"}
        self.assertFalse(watch_pr.assess(rollup, failed, [], "").armable)
        touched = ["compass/skills/compass/tests/test_fixture_flake.py"]
        read = watch_pr.assess(rollup, {floor: RETRY_LOG}, touched, "")
        self.assertTrue(read.red)
        clean = watch_pr.assess(rollup, {floor: PASSING_LOG}, [], "")
        self.assertTrue(clean.armable, clean.blockers)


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
            ledger=str(self.root / "flaky-tests.md"),
        )
        self.watcher = watch_pr.Watcher(args, bdlib.load_profile())

    def scene(
        self,
        rollup: list[dict[str, Any]],
        *,
        head: str = "a" * 40,
        logs: dict[str, str] | None = None,
        rollup_head: str | None = None,
        required: list[str] | None = None,
        checks_exit: int = 0,
        touched: list[str] | None = None,
        **snap: Any,
    ) -> None:
        snapshot = {
            "state": "OPEN",
            "mergeStateStatus": "CLEAN",
            "headRefOid": head,
            "autoMergeRequest": None,
            "mergeQueueEntry": None,
            **snap,
        }
        scenario: dict[str, Any] = {
            "snapshot": snapshot,
            "rollup": rollup,
            "touched": touched or ["docs/x.md"],
            "logs": {"1": PASSING_LOG, "2": FAILED_LOG, **(logs or {})},
        }
        if rollup_head:
            scenario["rollup_head"] = rollup_head
        if required is not None:
            scenario["required"] = required
            scenario["checks_exit"] = checks_exit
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

    def test_it_never_arms_a_draft_and_arms_once_it_is_ready(self) -> None:
        self.scene([check("Tests", "SUCCESS")], isDraft=True)
        self.assertIsNone(self.watcher.step())
        self.assertEqual(self.merges(), [])
        self.assertNotIn("armed", self.events())
        query = json.loads(self.calls.read_text(encoding="utf-8").splitlines()[0])
        self.assertTrue(any("isDraft" in arg for arg in query))
        self.scene([check("Tests", "SUCCESS")], isDraft=False)
        self.assertIsNone(self.watcher.step())
        self.assertEqual(len(self.merges()), 1)
        self.assertIn("armed", self.events())

    def test_auto_merge_armed_before_checks_finish_is_turned_off(self) -> None:
        self.scene([check("Tests", None)], autoMergeRequest={"enabledAt": "now"})
        self.watcher.step()
        self.assertIn("--disable-auto", self.merges()[0])
        self.assertIn("auto_merge_disarmed", self.events())

    def test_red_twice_on_one_head_fires_the_stop_rule(self) -> None:
        self.scene([check("Tests", "FAILURE", 2)])
        self.assertEqual(self.watcher.step(), "RED")
        self.scene([check("Tests", "FAILURE", 3)], logs={"3": FAILED_LOG})
        self.watcher.assessed.clear()
        self.assertEqual(self.watcher.step(), "RED")
        self.assertIn("stop_rule", self.events())
        self.assertEqual(bdlib.read_state(self.run_dir)["groups"]["g1"]["ci_red"]["a" * 40], 2)
        self.assertEqual(self.merges(), [])

    def test_one_failing_run_read_on_two_polls_counts_once(self) -> None:
        # #1295: a relaunched watcher re-read the same failed run and raised the stop.
        self.scene([check("Tests", "FAILURE", 2)])
        self.assertEqual(self.watcher.step(), "RED")
        self.watcher.assessed.clear()
        self.assertEqual(self.watcher.step(), "RED")
        self.assertNotIn("stop_rule", self.events())
        self.assertEqual(bdlib.read_state(self.run_dir)["groups"]["g1"]["ci_red"]["a" * 40], 1)

    def test_a_failed_check_the_rules_do_not_require_is_a_note_and_still_arms(self) -> None:
        audit = check("Audit npm dependencies", "FAILURE", 2)
        self.scene(
            [check("quality-gate", "SUCCESS"), audit],
            required=["quality-gate", "validate"],
            checks_exit=1,
        )
        for _ in range(2):
            self.watcher.assessed.clear()
            self.assertIsNone(self.watcher.step())
        events = bdlib.read_jsonl(self.run_dir / "events.jsonl")
        self.assertNotIn("ci_red", self.events())
        self.assertNotIn("stop_rule", self.events())
        green = [e for e in events if e["type"] == "ci_green"]
        self.assertEqual(green[0]["nonblocking_failed"], ["Audit npm dependencies"])
        self.assertNotIn("note", green[0])
        # The stub never records the arm, so each poll arms again; none disarms.
        self.assertTrue(self.merges())
        self.assertTrue(all("--squash" in merge for merge in self.merges()))
        self.assertNotIn("ci_red", bdlib.read_state(self.run_dir)["groups"]["g1"])

    def test_an_optional_macos_job_that_never_ran_does_not_hold_the_merge(self) -> None:
        gate = check("quality-gate", "SUCCESS")
        waiting = [
            check("Tests (macos-latest, Python 3.12, scripts 1)", None, 8),
            check("Package the CLI (darwin_arm64)", "CANCELLED", 9),
        ]
        self.scene([gate, *waiting], required=["quality-gate"], logs={"9": "!fail"})
        self.assertIsNone(self.watcher.step())
        self.assertEqual(len(self.merges()), 1)
        events = bdlib.read_jsonl(self.run_dir / "events.jsonl")
        (green,) = [e for e in events if e["type"] == "ci_green"]
        # Said out loud, so nobody reports them as passed.
        self.assertEqual(
            green["macos_not_run"],
            ["Package the CLI (darwin_arm64)", "Tests (macos-latest, Python 3.12, scripts 1)"],
        )

    def test_a_linux_job_still_running_holds_the_merge_beside_a_macos_one(self) -> None:
        mac = check("Frontend (macos-latest)", None, 8)
        self.scene(
            [check("quality-gate", "SUCCESS"), check("Storybook", None, 3), mac],
            required=["quality-gate"],
        )
        self.assertIsNone(self.watcher.step())
        self.assertEqual(self.merges(), [])

    def test_a_macos_job_that_ran_and_failed_holds_the_merge(self) -> None:
        mac = check("Tests (macos-latest)", "FAILURE", 2)
        self.scene([check("quality-gate", "SUCCESS"), mac], required=["quality-gate"])
        self.assertIsNone(self.watcher.step())
        self.assertEqual(self.merges(), [])
        self.assertIn("ci_held", self.events())
        self.assertNotIn("ci_red", self.events())

    def test_a_macos_job_that_finishes_badly_after_a_green_read_holds_the_merge(self) -> None:
        name, gate = "Tests (macos-latest)", check("quality-gate", "SUCCESS")
        touched_retry = f"FLAKY-RETRY-PASSED: {FLAKE}\n"
        for conclusion, log, outcome in (
            ("FAILURE", FAILED_LOG, None),
            ("SUCCESS", touched_retry, "RED"),
        ):
            with self.subTest(conclusion=conclusion):
                self.watcher.assessed.clear()
                self.scene([gate, check(name, None, 8)], required=["quality-gate"], isDraft=True)
                self.assertIsNone(self.watcher.step())
                # Ready now, and armed by the time the job ends.
                self.scene(
                    [gate, check(name, conclusion, 8)],
                    required=["quality-gate"],
                    logs={"8": log},
                    touched=["compass/skills/compass/tests/test_fixture_flake.py"],
                    autoMergeRequest={"enabledAt": "now"},
                )
                before = len(self.merges())
                self.assertEqual(self.watcher.step(), outcome)
                (disarm,) = self.merges()[before:]
                self.assertIn("--disable-auto", disarm)

    def test_a_macos_job_the_rules_require_is_waited_for(self) -> None:
        mac = check("Tests (macos-latest)", None, 8)
        for required in (["Tests", "Tests (macos-latest)"], None):  # None: the rules are unreadable
            with self.subTest(required=required):
                self.scene([check("Tests", "SUCCESS"), mac], required=required)
                self.assertIsNone(self.watcher.step())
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

    def test_a_log_that_fails_to_download_holds_the_pr(self) -> None:
        self.scene([check("Tests", "SUCCESS", 3)], logs={"3": "!fail"})
        self.assertIsNone(self.watcher.step())
        self.assertEqual(self.merges(), [])
        self.assertIn("ci_held", self.events())

    def test_a_coloured_log_is_read_and_a_clean_head_arms(self) -> None:
        self.scene([check("Tests", "SUCCESS", 4)], logs={"4": f"\x1b[32m{PASSING_LOG}\x1b[0m"})
        self.assertIsNone(self.watcher.step())
        self.assertEqual(len(self.merges()), 1)
        self.assertIn("armed", self.events())

    def test_a_coloured_retry_pass_is_read_without_its_escape_codes(self) -> None:
        self.scene(
            [check("Tests", "SUCCESS", 5)],
            logs={"5": f"\x1b[33mFLAKY-RETRY-PASSED: {FLAKE}\x1b[0m\n"},
        )
        logs = watch_pr.job_logs("o/r", [check("Tests", "SUCCESS", 5)])
        self.assertEqual(watch_pr.parse_log(logs["Tests"]), ([FLAKE], []))

    def test_auto_merge_armed_by_hand_is_turned_off_on_a_red_head(self) -> None:
        self.scene([check("Tests", "FAILURE", 2)], autoMergeRequest={"enabledAt": "now"})
        self.assertEqual(self.watcher.step(), "RED")
        self.assertIn("--disable-auto", self.merges()[0])
        self.assertIn("auto_merge_disarmed", self.events())

    def test_auto_merge_armed_by_hand_is_turned_off_on_a_held_head(self) -> None:
        self.scene(
            [check("Tests", "SUCCESS", 3)],
            autoMergeRequest={"enabledAt": "now"},
            logs={"3": RETRY_LOG},
        )
        self.assertIsNone(self.watcher.step())
        merges = self.merges()
        self.assertEqual(len(merges), 1)
        self.assertIn("--disable-auto", merges[0])

    def test_checks_for_an_older_head_never_arm(self) -> None:
        self.scene([check("Tests", "SUCCESS")], rollup_head="b" * 40)
        self.assertIsNone(self.watcher.step())
        self.assertEqual(self.merges(), [])

    def test_the_pr_and_head_are_kept_on_the_group(self) -> None:
        self.scene([check("Tests", None)], head="c" * 40)
        self.watcher.step()
        group = bdlib.read_state(self.run_dir)["groups"]["g1"]
        self.assertEqual((group["pr"], group["head"]), (7, "c" * 40))
