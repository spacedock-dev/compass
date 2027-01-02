"""The supervisor reports each job's exit, hang, overrun, failure strings and memory, keyed by pid
and start time so a reused pid is never mistaken for the job. Most tests drive it with a fake
process table and clock; one class runs short real jobs."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".claude/skills/burndown/scripts"))
# `python3 -m unittest scripts.tests.<module>` from the repository root needs the support module.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bdlib
import checkpoint
import dispatch
import run_state
import supervise

if TYPE_CHECKING:
    from tests.burndown_support import (
        TempDirTest,
        add_worktree,
        commit,
        fake_reading,
        git,
        make_repo,
        make_run,
        proc,
        profile,
        write_fake_system,
        write_sample,
    )
else:
    from burndown_support import (
        TempDirTest,
        add_worktree,
        commit,
        fake_reading,
        git,
        make_repo,
        make_run,
        proc,
        profile,
        write_fake_system,
        write_sample,
    )

# Above any real pid on macOS and Linux defaults, so a fake job can never be a real process.
FAKE_PID = 4_000_001
START = "Thu Dec  4 10:00:00 2026"


class FakeWorld:
    def __init__(self) -> None:
        self.now = time.time()
        self.table: dict[int, bdlib.Proc] = {}
        self.reading = fake_reading()
        self.rerouted: list[str] = []


class SupervisorFakeTest(TempDirTest):
    def setUp(self) -> None:
        super().setUp()
        self.run_dir = make_run(self.root)
        self.world = FakeWorld()

    def supervisor(self, **overrides: Any) -> supervise.Supervisor:
        auto = overrides.pop("auto_reroute", False)
        return supervise.Supervisor(
            self.run_dir,
            profile(**overrides),
            reader=lambda: self.world.reading,
            table=lambda: self.world.table,
            clock=lambda: self.world.now,
            auto_reroute=auto,
            pause=False,
            reroute=self.world.rerouted.append,
        )

    def add_job(self, job_id: str, *, cli: str = "codex", **fields: Any) -> dict[str, Any]:
        log = self.run_dir / "logs" / f"{job_id}.log"
        output = self.run_dir / "out" / f"{job_id}.md"
        log.write_text("", encoding="utf-8")
        # A worktree of its own, written long ago, so only what a test writes there is recent.
        worktree = self.root / "worktrees" / job_id
        worktree.mkdir(parents=True, exist_ok=True)
        os.utime(worktree, (self.world.now - 100_000, self.world.now - 100_000))
        job = {
            "kind": "build",
            "cli": cli,
            "pid": FAKE_PID,
            "start": START,
            "log": str(log),
            "output": str(output),
            "exit_file": str(self.run_dir / "exit" / f"{job_id}.json"),
            "started_at": self.world.now,
            "typical_min": 50,
            "cap_s": 6000,
            "weight": 1,
            "state": "running",
            "worktree": str(worktree),
            **fields,
        }
        with bdlib.update_state(self.run_dir) as state:
            state["jobs"][job_id] = job
        self.world.table[FAKE_PID] = proc(FAKE_PID, START)
        return job

    def types(self, events: list[dict[str, Any]]) -> list[str]:
        return [e["type"] for e in events]

    def test_an_exit_is_reported_once_with_its_reason_and_hand_back(self) -> None:
        job = self.add_job("build-g1")
        sup = self.supervisor()
        self.assertNotIn("exit", self.types(sup.tick()))
        Path(job["output"]).write_text("hand-back\n", encoding="utf-8")
        Path(job["exit_file"]).write_text('{"status": 0, "reason": "exit", "end": 1}\n')
        del self.world.table[FAKE_PID]
        events = sup.tick()
        exits = [e for e in events if e["type"] == "exit"]
        self.assertEqual(len(exits), 1)
        self.assertEqual((exits[0]["reason"], exits[0]["handback"]), ("exit", "present"))
        self.assertNotIn("exit", self.types(sup.tick()))
        self.assertEqual(bdlib.read_state(self.run_dir)["jobs"]["build-g1"]["state"], "exited")

    def test_the_named_hand_back_counts_when_the_final_message_is_empty(self) -> None:
        job = self.add_job("build-g1")
        sup = self.supervisor()
        (self.run_dir / "out").mkdir(exist_ok=True)
        (self.run_dir / "out" / "build-g1.handback.md").write_text("## Commits\n", encoding="utf-8")
        Path(job["exit_file"]).write_text('{"status": 0, "reason": "exit", "end": 1}\n')
        del self.world.table[FAKE_PID]
        exits = [e for e in sup.tick() if e["type"] == "exit"]
        self.assertEqual(exits[0]["handback"], "present")

    def test_a_reused_pid_is_not_mistaken_for_the_job(self) -> None:
        self.add_job("build-g1")
        self.world.table[FAKE_PID] = proc(FAKE_PID, "Fri Dec  5 09:00:00 2026")
        exits = [e for e in self.supervisor().tick() if e["type"] == "exit"]
        self.assertEqual(exits[0]["reason"], "pid_reused")
        self.assertEqual(exits[0]["handback"], "missing")

    def test_a_job_that_vanished_without_a_record_exits_as_unknown(self) -> None:
        self.add_job("build-g1")
        del self.world.table[FAKE_PID]
        exits = [e for e in self.supervisor().tick() if e["type"] == "exit"]
        self.assertEqual(exits[0]["reason"], "unknown")

    def test_a_job_the_process_list_was_read_too_early_to_show_has_not_exited(self) -> None:
        self.add_job("build-g1", pid=os.getpid(), start=bdlib.proc_start(os.getpid()))
        self.world.table.clear()
        self.assertNotIn("exit", self.types(self.supervisor().tick()))
        self.assertEqual(bdlib.read_state(self.run_dir)["jobs"]["build-g1"]["state"], "running")

    def test_silence_with_no_cpu_is_a_hang_and_silence_with_cpu_is_a_spin(self) -> None:
        job = self.add_job("build-g1", started_at=self.world.now - 1000)
        old = self.world.now - 1000
        os.utime(job["log"], (old, old))
        sup = self.supervisor(hang_minutes=1)
        sup.tick()
        self.world.now += 30
        events = sup.tick()
        self.assertEqual(self.types(events).count("hang"), 1)
        self.assertEqual(self.types(sup.tick()).count("hang"), 0)
        Path(job["log"]).write_text("working again\n", encoding="utf-8")
        self.world.now += 30
        self.assertIn("recovered", self.types(sup.tick()))

        spinner = self.add_job("lens-g1", started_at=self.world.now - 1000, cpu_s=0)
        os.utime(spinner["log"], (old, old))
        with bdlib.update_state(self.run_dir) as state:
            state["jobs"]["build-g1"]["state"] = "exited"
        self.world.table[FAKE_PID] = proc(FAKE_PID, START, cpu_s=0)
        sup.tick()
        self.world.now += 30
        self.world.table[FAKE_PID] = proc(FAKE_PID, START, cpu_s=29)
        self.assertIn("spin", self.types(sup.tick()))

    def test_a_quiet_job_running_the_suite_is_not_a_hang(self) -> None:
        # 2026-12-14: builders silent for 20 minutes behind suite_lock.py were flagged as hung.
        job = self.add_job("build-g1", started_at=self.world.now - 1000)
        old = self.world.now - 1000
        os.utime(job["log"], (old, old))
        child = FAKE_PID + 1
        self.world.table[child] = bdlib.Proc(
            pid=child,
            ppid=FAKE_PID,
            pgid=FAKE_PID,
            rss_kb=1024,
            cpu_s=0.0,
            start=START,
            command="/usr/bin/python3 /x/scripts/suite_lock.py --lock /r/suite.lock -- "
            "python3 scripts/run_tests.py -j 4",
        )
        sup = self.supervisor(hang_minutes=1)
        sup.tick()
        self.world.now += 30
        events = sup.tick()
        self.assertNotIn("hang", self.types(events))
        self.assertNotIn("spin", self.types(events))
        quiet = [e for e in events if e["type"] == "suite_running"]
        self.assertEqual(len(quiet), 1)
        self.assertEqual(quiet[0]["suite"], [{"pid": child, "script": "suite_lock.py"}])
        self.assertEqual((quiet[0]["cpu_pct"], quiet[0]["procs"]), (0.0, 2))
        self.assertNotIn("suite_running", self.types(sup.tick()))

        del self.world.table[child]
        self.world.now += 30
        hangs = [e for e in sup.tick() if e["type"] == "hang"]
        self.assertEqual(len(hangs), 1)
        self.assertEqual((hangs[0]["suite"], hangs[0]["procs"]), ([], 1))

    def child(self, pid: int, cpu_s: float, command: str = "python3 -m unittest x") -> bdlib.Proc:
        return bdlib.Proc(
            pid=pid,
            ppid=FAKE_PID,
            pgid=FAKE_PID,
            rss_kb=1024,
            cpu_s=cpu_s,
            start=START,
            command=command,
        )

    def silent_job(self, job_id: str = "fix-g1") -> dict[str, Any]:
        job = self.add_job(job_id, started_at=self.world.now - 1000)
        old = self.world.now - 1000
        os.utime(job["log"], (old, old))
        return job

    def test_a_job_whose_test_children_come_and_go_is_not_a_hang(self) -> None:
        # 2026-12-23: fix rounds running one mutant per child process read 0% CPU across 15
        # processes, because each finished child took its CPU time out of the sum.
        self.silent_job()
        self.world.table[FAKE_PID + 1] = self.child(FAKE_PID + 1, cpu_s=40)
        sup = self.supervisor(hang_minutes=1)
        sup.tick()
        self.world.now += 30
        del self.world.table[FAKE_PID + 1]
        self.world.table[FAKE_PID + 2] = self.child(FAKE_PID + 2, cpu_s=20)
        events = sup.tick()
        self.assertNotIn("hang", self.types(events))
        self.assertNotIn("spin", self.types(events))

    def test_a_job_whose_processes_are_replaced_as_it_works_raises_no_stall_alert(self) -> None:
        # 2026-12-23: a builder silent for 20 minutes while its tests ran was reported as a spin.
        self.silent_job()
        sup = self.supervisor(hang_minutes=1)
        sup.tick()
        self.world.now += 30
        self.world.table[FAKE_PID + 1] = self.child(FAKE_PID + 1, cpu_s=25)
        events = sup.tick()
        self.assertNotIn("hang", self.types(events))
        self.assertNotIn("spin", self.types(events))
        # Once the work stops, the silence is a hang again.
        self.world.now += 90
        hangs = [e for e in sup.tick() if e["type"] == "hang"]
        self.assertEqual(len(hangs), 1)
        self.assertEqual(hangs[0]["procs"], 2)
        # A job reported as hung that goes back to work is reported as recovered.
        self.world.now += 30
        self.world.table[FAKE_PID + 2] = self.child(FAKE_PID + 2, cpu_s=25)
        self.assertIn("recovered", self.types(sup.tick()))

    def test_i_am_told_of_a_spin_when_the_same_child_stays_busy(self) -> None:
        # The CLI is itself a child of the cap wrapper, so a busy child alone is no sign of work.
        self.silent_job()
        self.world.table[FAKE_PID + 1] = self.child(FAKE_PID + 1, cpu_s=0, command="claude -p")
        sup = self.supervisor(hang_minutes=1)
        sup.tick()
        self.world.now += 30
        self.world.table[FAKE_PID + 1] = self.child(FAKE_PID + 1, cpu_s=29, command="claude -p")
        events = sup.tick()
        self.assertEqual(self.types(events).count("spin"), 1)
        self.assertNotIn("hang", self.types(events))

    def test_i_am_told_of_a_hang_in_a_job_whose_worktree_holds_the_run_directory(self) -> None:
        # A checkpoint job works in the run directory, which the supervisor writes every tick.
        job = self.add_job("cp-1", worktree=str(self.run_dir), started_at=self.world.now - 1000)
        old = self.world.now - 1000
        os.utime(job["log"], (old, old))
        for path in (self.run_dir, *self.run_dir.rglob("*")):
            os.utime(path, (old, old))
        sup = self.supervisor(hang_minutes=1)
        sup.tick()
        (self.run_dir / "status.html").write_text("tick\n", encoding="utf-8")
        os.utime(self.run_dir / "status.html", (self.world.now, self.world.now))
        self.world.now += 30
        self.assertEqual(self.types(sup.tick()).count("hang"), 1)

    def test_i_am_told_of_a_hang_while_a_sibling_writes_in_a_nested_worktree(self) -> None:
        job = self.silent_job()
        sibling = Path(job["worktree"]) / ".claude" / "worktrees" / "other" / "x.py"
        sibling.parent.mkdir(parents=True)
        sibling.write_text("x\n", encoding="utf-8")
        old = self.world.now - 1000
        for path in (Path(job["worktree"]), *Path(job["worktree"]).rglob("*")):
            os.utime(path, (old, old))
        os.utime(sibling, (self.world.now, self.world.now))
        sup = self.supervisor(hang_minutes=1)
        sup.tick()
        self.world.now += 30
        self.assertEqual(self.types(sup.tick()).count("hang"), 1)

    def test_a_job_writing_in_its_worktree_is_not_a_hang_until_the_writes_stop(self) -> None:
        job = self.silent_job()
        mutant = Path(job["worktree"]) / "pkg" / "module.py"
        mutant.parent.mkdir()
        mutant.write_text("mutated\n", encoding="utf-8")
        os.utime(mutant, (self.world.now - 20, self.world.now - 20))
        sup = self.supervisor(hang_minutes=1)
        sup.tick()
        self.world.now += 30
        self.assertNotIn("hang", self.types(sup.tick()))
        # Writes under .git or node_modules are not the job's work.
        ignored = Path(job["worktree"]) / "node_modules" / "x.js"
        ignored.parent.mkdir()
        ignored.write_text("x\n", encoding="utf-8")
        os.utime(ignored, (self.world.now, self.world.now))
        old = self.world.now - 1000
        for path in (mutant.parent, mutant, Path(job["worktree"])):
            os.utime(path, (old, old))
        self.world.now += 30
        self.assertEqual(self.types(sup.tick()).count("hang"), 1)

    def test_a_capped_job_reports_the_commits_it_left(self) -> None:
        # 2026-12-23: a merge job reached its cap with its commits made and no hand-back, and
        # looked like a crash.
        _, clone = make_repo(self.root)
        worktree = add_worktree(clone, "m1", "p4/m1")
        start = git(worktree, "rev-parse", "HEAD").strip()
        self.add_job("merge-g1", worktree=str(worktree), head_before=start)
        first = commit(worktree, "a.txt", "a\n", "fix: first")
        second = commit(worktree, "b.txt", "b\n", "fix: second")
        Path(bdlib.read_state(self.run_dir)["jobs"]["merge-g1"]["exit_file"]).write_text(
            '{"status": 124, "reason": "timeout", "end": 1}\n'
        )
        del self.world.table[FAKE_PID]
        exits = [e for e in self.supervisor().tick() if e["type"] == "exit"]
        self.assertEqual(exits[0]["reason"], "timeout")
        self.assertEqual(
            exits[0]["commits"], [f"{second[:12]} fix: second", f"{first[:12]} fix: first"]
        )
        job = bdlib.read_state(self.run_dir)["jobs"]["merge-g1"]
        self.assertEqual(job["commits"], exits[0]["commits"])
        handoff, _ = run_state.report(self.run_dir)
        text = handoff.read_text(encoding="utf-8")
        self.assertIn("## Capped jobs", text)
        self.assertIn(f"- merge-g1: 2 commits beyond {start[:12]}", text)
        self.assertIn("handback missing", text)
        self.assertIn(f"  - {second[:12]} fix: second", text)

    def test_a_capped_job_with_no_start_head_lists_its_unpushed_commits(self) -> None:
        _, clone = make_repo(self.root)
        worktree = add_worktree(clone, "m1", "p4/m1")
        self.add_job("merge-g1", worktree=str(worktree))
        made = commit(worktree, "a.txt", "a\n", "fix: only")
        Path(bdlib.read_state(self.run_dir)["jobs"]["merge-g1"]["exit_file"]).write_text(
            '{"status": 124, "reason": "timeout", "end": 1}\n'
        )
        del self.world.table[FAKE_PID]
        exits = [e for e in self.supervisor().tick() if e["type"] == "exit"]
        self.assertEqual(exits[0]["commits"], [f"{made[:12]} fix: only"])

    def test_a_job_that_exits_before_its_cap_reports_no_commit_list(self) -> None:
        _, clone = make_repo(self.root)
        worktree = add_worktree(clone, "b1", "p4/b1")
        job = self.add_job("build-g1", worktree=str(worktree))
        commit(worktree, "a.txt", "a\n", "fix: handed back")
        Path(job["exit_file"]).write_text('{"status": 0, "reason": "exit", "end": 1}\n')
        del self.world.table[FAKE_PID]
        exits = [e for e in self.supervisor().tick() if e["type"] == "exit"]
        self.assertNotIn("commits", exits[0])

    def test_i_am_told_when_a_capped_jobs_commit_list_was_cut_short(self) -> None:
        _, clone = make_repo(self.root)
        worktree = add_worktree(clone, "m1", "p4/m1")
        job = self.add_job("merge-g1", worktree=str(worktree))
        commit(worktree, "a.txt", "a\n", "fix: first")
        commit(worktree, "b.txt", "b\n", "fix: second")
        Path(job["exit_file"]).write_text('{"status": 124, "reason": "timeout", "end": 1}\n')
        del self.world.table[FAKE_PID]
        with mock.patch.object(bdlib, "LEFT_COMMITS_LIMIT", 1):
            self.supervisor().tick()
            handoff, _ = run_state.report(self.run_dir)
        self.assertIn("- merge-g1: 1+ commit beyond", handoff.read_text(encoding="utf-8"))

    def test_the_worktree_read_stops_at_its_entry_limit(self) -> None:
        (self.root / "tree").mkdir()
        (self.root / "tree" / "new.py").write_text("x\n", encoding="utf-8")
        tree = str(self.root / "tree")
        self.assertGreater(supervise.written_since(tree, 0.0, self.run_dir), 0.0)
        self.assertEqual(supervise.written_since(tree, 0.0, self.run_dir, limit=0), 0.0)

    def test_i_am_told_a_quiet_job_is_running_the_suite_while_its_workers_are_busy(self) -> None:
        self.silent_job()
        sup = self.supervisor(hang_minutes=1)
        sup.tick()
        self.world.now += 30
        self.world.table[FAKE_PID + 1] = self.child(
            FAKE_PID + 1, cpu_s=25, command="python3 scripts/run_tests.py -j 4"
        )
        events = sup.tick()
        self.assertEqual(self.types(events).count("suite_running"), 1)
        self.assertNotIn("spin", self.types(events))

    def test_only_a_process_running_a_suite_script_counts_as_a_suite(self) -> None:
        self.assertEqual(
            supervise.suite_script("python3 -u scripts/run_tests.py -s x"), "run_tests.py"
        )
        self.assertEqual(
            supervise.suite_script("/a/b/suite_lock.py --lock l -- x"), "suite_lock.py"
        )
        self.assertIsNone(supervise.suite_script("rg run_tests.py scripts"))
        self.assertIsNone(supervise.suite_script("bash -lc python3 scripts/run_tests.py"))
        self.assertIsNone(supervise.suite_script(""))

    def test_foreign_load_is_reported_only_past_the_rule_admission_applies(self) -> None:
        sup = self.supervisor()
        self.world.reading = fake_reading(load1=16.9, cores=10)
        self.assertNotIn("system", self.types(sup.tick()))
        self.world.reading = fake_reading(load1=31, cores=10)
        events = [e for e in sup.tick() if e["type"] == "system"]
        self.assertEqual([e["condition"] for e in events], ["load_high"])

    def test_overruns_are_reported_at_the_typical_time_and_past_the_cap(self) -> None:
        self.add_job("build-g1", started_at=self.world.now - 200, typical_min=1, cap_s=120)
        events = [e for e in self.supervisor().tick() if e["type"] == "overrun"]
        self.assertEqual(sorted(e["level"] for e in events), ["cap", "typical"])
        self.assertEqual(self.types(self.supervisor().tick()).count("overrun"), 0)

    def test_a_content_filter_stop_is_reported_and_rerouted_when_asked(self) -> None:
        job = self.add_job("lens-g1-a")
        Path(job["log"]).write_text(
            "ERROR: This content was flagged for possible cybersecurity risk.\n", encoding="utf-8"
        )
        sup = self.supervisor(auto_reroute=True)
        events = sup.tick()
        found = [e for e in events if e["type"] == "failure_string"]
        self.assertEqual(found[0]["kind"], "content_filter")
        del self.world.table[FAKE_PID]
        sup.tick()
        self.assertEqual(self.world.rerouted, ["lens-g1-a"])

    def test_without_auto_reroute_the_coordinator_decides(self) -> None:
        job = self.add_job("lens-g1-a")
        Path(job["log"]).write_text("This content was flagged\n", encoding="utf-8")
        del self.world.table[FAKE_PID]
        self.supervisor().tick()
        self.assertEqual(self.world.rerouted, [])

    def test_a_codex_hand_back_quoting_test_output_raises_no_failure_string(self) -> None:
        job = self.add_job("build-g1")
        Path(job["output"]).write_text("bind: Operation not permitted (from a test)\n")
        self.assertNotIn("failure_string", self.types(self.supervisor().tick()))

    def test_an_agy_report_on_stdout_is_scanned_when_it_exits(self) -> None:
        job = self.add_job("lens-g1-b", cli="agy")
        Path(job["output"]).write_text("Error: 401 Unauthorized\n", encoding="utf-8")
        del self.world.table[FAKE_PID]
        found = [e for e in self.supervisor().tick() if e["type"] == "failure_string"]
        self.assertEqual(found[0]["kind"], "auth")

    def test_auto_reroute_is_on_unless_turned_off(self) -> None:
        self.assertTrue(supervise.Supervisor(self.run_dir, profile()).auto_reroute)

    def test_a_job_that_finished_well_is_never_rerouted(self) -> None:
        job = self.add_job("lens-g1-a")
        Path(job["log"]).write_text("ERROR: This content was flagged\n", encoding="utf-8")
        Path(job["output"]).write_text("hand-back\n", encoding="utf-8")
        Path(job["exit_file"]).write_text('{"status": 0, "reason": "exit", "end": 1}\n')
        del self.world.table[FAKE_PID]
        self.supervisor(auto_reroute=True).tick()
        self.assertEqual(self.world.rerouted, [])

    def test_a_needle_quoted_by_a_job_that_finished_well_is_not_a_failure(self) -> None:
        job = self.add_job("lens-g1-a")
        Path(job["log"]).write_text(
            '    "content_filter": ["this content was flagged"],  (a profile it read)\n',
            encoding="utf-8",
        )
        Path(job["output"]).write_text("hand-back\n", encoding="utf-8")
        Path(job["exit_file"]).write_text('{"status": 0, "reason": "exit", "end": 1}\n')
        del self.world.table[FAKE_PID]
        self.assertNotIn("failure_string", self.types(self.supervisor().tick()))

    def test_a_failed_job_is_rerouted_only_on_its_own_last_words(self) -> None:
        job = self.add_job("lens-g1-a")
        quoted = "  > This content was flagged (a line the lens quoted from a file)\n"
        Path(job["log"]).write_text(quoted + "working\n" * 1000, encoding="utf-8")
        Path(job["exit_file"]).write_text('{"status": 1, "reason": "exit", "end": 1}\n')
        del self.world.table[FAKE_PID]
        self.supervisor(auto_reroute=True).tick()
        self.assertEqual(self.world.rerouted, [])

    def test_a_reroute_that_fails_is_reported(self) -> None:
        job = self.add_job("lens-g1-a")
        Path(job["log"]).write_text("ERROR: This content was flagged\n", encoding="utf-8")
        del self.world.table[FAKE_PID]
        sup = self.supervisor(auto_reroute=True)
        sup.reroute = lambda _job: "claude is not installed"
        failed = [e for e in sup.tick() if e["type"] == "reroute_failed"]
        self.assertEqual(failed[0]["error"], "claude is not installed")

    def test_a_tick_that_fails_midway_repeats_no_event(self) -> None:
        self.add_job("build-g1")
        del self.world.table[FAKE_PID]
        sup = self.supervisor()
        with (
            mock.patch.object(checkpoint, "due", side_effect=RuntimeError("boom")),
            self.assertRaises(RuntimeError),
        ):
            sup.tick()
        sup.tick()
        events = bdlib.read_jsonl(self.run_dir / "events.jsonl")
        self.assertEqual([e["type"] for e in events].count("exit"), 1)
        seqs = [e["seq"] for e in events]
        self.assertEqual(seqs, sorted(set(seqs)))

    def pause_world(self, start: str, free: float | None, state: str) -> list[Any]:
        job = self.add_job("build-g1", state=state)
        self.world.table[FAKE_PID] = proc(FAKE_PID, start)
        emitted: list[Any] = []
        with (
            mock.patch.object(bdlib, "signal_tree") as signalled,
            bdlib.update_state(self.run_dir) as run,
        ):
            self.supervisor()._pause_or_resume(
                run,
                self.world.table,
                fake_reading(free_pct=free),
                self.world.now,
                lambda kind, **_: emitted.append(kind),
            )
        self.assertEqual(job["pid"], FAKE_PID)
        return [*emitted, *[c.args[1] for c in signalled.call_args_list]]

    def test_a_reused_pid_is_never_paused(self) -> None:
        self.assertEqual(self.pause_world("Fri Dec  5 09:00:00 2026", 10, "running"), [])
        self.assertEqual(self.pause_world(START, 10, "running"), ["paused", signal.SIGSTOP])

    def test_an_unreadable_reading_resumes_nothing(self) -> None:
        self.assertEqual(self.pause_world(START, None, "paused"), [])
        self.assertEqual(self.pause_world(START, 80, "paused"), ["resumed", signal.SIGCONT])

    def test_the_supervisor_names_no_foreign_command_line(self) -> None:
        self.world.table[123] = bdlib.Proc(
            pid=123,
            ppid=1,
            pgid=123,
            rss_kb=9_000_000,
            cpu_s=0,
            start=START,
            command="/usr/bin/tool --token=placeholder-secret",
        )
        self.world.reading = fake_reading(free_pct=10)
        self.supervisor().tick()
        written = (self.run_dir / "samples.jsonl").read_text(encoding="utf-8")
        written += (self.run_dir / "events.jsonl").read_text(encoding="utf-8")
        self.assertIn('"name": "tool"', written)
        self.assertNotIn("placeholder-secret", written)

    def test_the_codex_session_id_is_captured_for_a_later_resume(self) -> None:
        job = self.add_job("build-g1")
        Path(job["log"]).write_text(
            "model: m\nsession id: 0199aaaa-1111-2222-3333-444455556666\n", encoding="utf-8"
        )
        self.supervisor().tick()
        state = bdlib.read_state(self.run_dir)
        self.assertEqual(
            state["jobs"]["build-g1"]["session_id"], "0199aaaa-1111-2222-3333-444455556666"
        )

    def test_low_memory_is_reported_once_and_cleared_once(self) -> None:
        sup = self.supervisor()
        self.world.reading = fake_reading(free_pct=25)
        events = [e for e in sup.tick() if e["type"] == "system"]
        self.assertEqual([e["condition"] for e in events], ["memory_low"])
        self.assertEqual(self.types(sup.tick()).count("system"), 0)
        self.world.reading = fake_reading(free_pct=80)
        cleared = [e for e in sup.tick() if e["type"] == "system_clear"]
        self.assertEqual([e["condition"] for e in cleared], ["memory_low"])

    def test_samples_name_the_largest_processes_that_are_not_the_runs(self) -> None:
        self.world.table[123] = proc(123, START, rss_kb=9_000_000)
        self.supervisor().tick()
        sample = bdlib.read_jsonl(self.run_dir / "samples.jsonl")[-1]
        self.assertEqual(sample["top_foreign"][0]["pid"], 123)

    def test_a_due_checkpoint_is_announced_once(self) -> None:
        with bdlib.update_state(self.run_dir) as state:
            state["stage"] = "APPROVED"
        sup = self.supervisor()
        due = [e["kind"] for e in sup.tick() if e["type"] == "checkpoint_due"]
        self.assertEqual(due, ["plan-critic"])
        self.assertEqual(self.types(sup.tick()).count("checkpoint_due"), 0)

    def test_a_delegate_that_moved_a_remote_branch_is_reported(self) -> None:
        _, clone = make_repo(self.root)
        worktree = add_worktree(clone, "b1", "p4/g1")
        git(worktree, "push", "-q", "origin", "p4/g1")
        before = dispatch.remote_head(str(worktree))
        self.assertTrue(before)
        commit(worktree, "x.txt", "x\n", "pushed by a delegate")
        git(worktree, "push", "-q", "origin", "p4/g1")
        self.add_job(
            "build-g1",
            worktree=str(worktree),
            remote_before=before,
            hooks_digest=dispatch.hooks_digest(str(worktree)),
        )
        (
            Path(git(worktree, "rev-parse", "--git-common-dir").strip()) / "hooks" / "pre-push"
        ).write_text("#!/bin/sh\n")
        del self.world.table[FAKE_PID]
        kinds = self.types(self.supervisor().tick())
        self.assertIn("remote_changed", kinds)
        self.assertIn("git_config_changed", kinds)

    def config_repo(self, settings: str = "") -> Path:
        self.enterContext(
            mock.patch.dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        )
        _, clone = make_repo(self.root)
        with (clone / ".git" / "config").open("a", encoding="utf-8") as config:
            config.write(settings)
        return clone

    def config_events(
        self, worktree: Path, before: dict[str, str] | str | None
    ) -> list[dict[str, Any]]:
        self.add_job("build-g1", worktree=str(worktree), remote_before="", hooks_digest=before)
        del self.world.table[FAKE_PID]
        with mock.patch.object(dispatch, "remote_head", return_value=""):
            return [e for e in self.supervisor().tick() if e["type"].startswith("git_config")]

    def assert_config_changed(self, worktree: Path, before: dict[str, str] | None) -> None:
        events = self.config_events(worktree, before)
        self.assertEqual(self.types(events), ["git_config_changed"])
        self.assertEqual(events[0]["job"], "build-g1")
        self.assertFalse("incomplete" in events[0])

    def test_the_coordinator_sees_an_edit_to_an_existing_hook(self) -> None:
        clone = self.config_repo()
        hook = clone / ".git/hooks/pre-push"
        hook.write_text("#!/bin/sh\nexit 0\n")
        before = dispatch.hooks_digest(str(clone))
        hook.write_text("#!/bin/sh\nexit 1\n")
        self.assert_config_changed(clone, before)

    def test_the_coordinator_sees_an_edit_to_another_checkouts_private_config(self) -> None:
        clone = self.config_repo()
        git(clone, "config", "extensions.worktreeConfig", "true")
        sibling = add_worktree(clone, "other")
        git(sibling, "config", "--worktree", "core.hooksPath", "first")
        before = dispatch.hooks_digest(str(clone))
        git(sibling, "config", "--worktree", "core.hooksPath", "second")
        self.assert_config_changed(clone, before)

    def test_the_coordinator_gets_only_event_fields_and_job_for_a_config_edit(self) -> None:
        clone = self.config_repo()
        before = dispatch.hooks_digest(str(clone))
        git(clone, "config", "core.hooksPath", "changed")
        events = self.config_events(clone, before)
        self.assertEqual(self.types(events), ["git_config_changed"])
        self.assertEqual(set(events[0]), {"type", "seq", "t", "job"})

    def test_the_coordinator_gets_one_incomplete_alarm_for_a_non_utf8_git_error(self) -> None:
        clone = self.config_repo("[include]\npath = extra\n")
        worktree = add_worktree(clone, "b1", "p4/g1")
        remote = dispatch.remote_head(str(worktree))
        self.assertIsNotNone(remote)
        before = dispatch.hooks_digest(str(worktree))
        self.add_job("build-g1", worktree=str(worktree), remote_before=remote, hooks_digest=before)
        del self.world.table[FAKE_PID]
        marker = b"bad-boolean"
        (clone / ".git/extra").write_bytes(b"[core]\nbare = " + marker + b"\xff\n")
        # An inherited diagnostic bypasses Python's sys.stderr.
        with (self.root / "stderr").open("w+b") as captured:
            saved = os.dup(2)
            try:
                os.dup2(captured.fileno(), 2)
                self.assertIsNone(dispatch.remote_head(str(worktree)))
                events = self.supervisor().tick()
            finally:
                os.dup2(saved, 2)
                os.close(saved)
            captured.seek(0)
            self.assertNotIn(marker, captured.read())
        for path in self.run_dir.rglob("*"):
            if path.is_file():
                self.assertNotIn(marker, path.read_bytes())
        self.assertIn("exit", self.types(events))
        self.assertNotIn("remote_changed", self.types(events))
        alarms = [e for e in events if e["type"] == "git_config_changed"]
        self.assertEqual(len(alarms), 1)
        self.assertEqual(alarms[0]["incomplete"], "after")
        self.assertEqual(set(alarms[0]), {"type", "seq", "t", "job", "incomplete"})

    def test_the_coordinator_sees_a_remote_move_despite_a_non_utf8_warning(self) -> None:
        clone = self.config_repo()
        self.add_job("build-g1", worktree=str(clone), remote_before="")
        del self.world.table[FAKE_PID]
        sha = "a" * 40
        popen = subprocess.Popen

        def launch(argv: list[str], **kwargs: Any) -> subprocess.Popen[bytes]:
            if "ls-remote" in argv:
                program = f"import os; os.write(2, bytes([255])); print('{sha} refs/heads/main')"
                argv = [sys.executable, "-I", "-c", program]
            return popen(argv, **kwargs)

        with mock.patch.object(subprocess, "Popen", launch):
            events = self.supervisor().tick()
        self.assertEqual([e["after"] for e in events if e["type"] == "remote_changed"], [sha])

    def test_the_coordinator_sees_a_config_edit_despite_an_unreadable_remote_reply(self) -> None:
        clone = self.config_repo()
        before = dispatch.hooks_digest(str(clone))
        self.add_job("build-g1", worktree=str(clone), remote_before="", hooks_digest=before)
        del self.world.table[FAKE_PID]
        git(clone, "config", "core.hooksPath", "changed")
        popen = subprocess.Popen

        def launch(argv: list[str], **kwargs: Any) -> subprocess.Popen[bytes]:
            if "ls-remote" in argv:
                argv = [sys.executable, "-I", "-c", "import os; os.write(1, bytes([255]))"]
            return popen(argv, **kwargs)

        with mock.patch.object(subprocess, "Popen", launch):
            self.assertIsNone(dispatch.remote_head(str(clone)))
            events = self.supervisor().tick()
        self.assertNotIn("remote_changed", self.types(events))
        self.assertEqual(self.types(events).count("git_config_changed"), 1)

    def test_the_coordinator_keeps_the_config_alarm_if_remote_decoding_raises(self) -> None:
        clone = self.config_repo()
        before = dispatch.hooks_digest(str(clone))
        self.add_job("build-g1", worktree=str(clone), remote_before="", hooks_digest=before)
        del self.world.table[FAKE_PID]
        git(clone, "config", "core.hooksPath", "changed")
        error = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid")
        with mock.patch.object(dispatch, "remote_head", side_effect=error):
            events = self.supervisor().tick()
        self.assertEqual(self.types(events).count("git_config_changed"), 1)

    def test_the_coordinator_ignores_sibling_tracking_on_unborn_or_detached_launch(self) -> None:
        clone = self.config_repo()
        for mode in ("--orphan", "--detach"):
            with self.subTest(mode=mode):
                git(clone, "checkout", mode, "fresh" if mode == "--orphan" else "main")
                before = dispatch.hooks_digest(str(clone))
                git(clone, "config", "branch.idle.merge", f"refs/heads/{mode}")
                self.assertEqual(self.config_events(clone, before), [])

    def test_the_coordinator_is_warned_about_an_unreadable_launch_identity(self) -> None:
        clone = self.config_repo()
        snapshot = dispatch._snapshot_git

        def read(worktree: str, deadline: float, *args: str) -> bytes:
            if args[-1] == "HEAD":
                if unreadable:
                    raise OSError
                return b"refs/tags/unexpected\n"
            return snapshot(worktree, deadline, *args)

        for unreadable in (True, False):
            with self.subTest(unreadable=unreadable):
                with mock.patch.object(dispatch, "_snapshot_git", read):
                    before = dispatch.hooks_digest(str(clone))
                events = self.config_events(clone, before)
                self.assertEqual([e.get("incomplete") for e in events], ["before"])

    def test_the_coordinator_sees_private_tracking_for_the_launch_branch(self) -> None:
        clone = self.config_repo()
        before = dispatch.hooks_digest(str(clone))
        (clone / ".git/config.worktree").write_text('[branch "main"]\nremote = origin\n')
        git(clone, "checkout", "--detach")
        self.assert_config_changed(clone, before)

    def test_the_coordinator_ignores_a_checkout_alone_after_launch(self) -> None:
        clone = self.config_repo()
        git(clone, "branch", "--no-track", "idle")
        git(clone, "branch", "--set-upstream-to=origin/main")
        for destination in ("idle", "--detach"):
            with self.subTest(destination=destination):
                git(clone, "checkout", "main")
                before = dispatch.hooks_digest(str(clone))
                git(clone, "checkout", destination)
                self.assertEqual(self.config_events(clone, before), [])

    def test_the_coordinator_sees_a_new_upstream_after_leaving_the_launch_branch(self) -> None:
        clone = self.config_repo("[include]\npath = extra\n")
        git(clone, "branch", "--no-track", "idle")
        for destination, topic in (("idle", "direct"), ("--detach", "included")):
            with self.subTest(destination=destination):
                git(clone, "checkout", "--no-track", "-b", topic, "main")
                before = dispatch.hooks_digest(str(clone))
                if topic == "direct":
                    git(clone, "branch", "--set-upstream-to=origin/main")
                else:
                    (clone / ".git/extra").write_text(
                        '[branch "included"]\nremote = origin\nmerge = refs/heads/main\n'
                    )
                self.assertEqual(
                    git(clone, "rev-parse", "--abbrev-ref", "@{u}").strip(), "origin/main"
                )
                git(clone, "checkout", destination)
                self.assert_config_changed(clone, before)

    def test_the_coordinator_warns_when_a_saved_digest_lacks_the_launch_branch(self) -> None:
        clone = self.config_repo()
        for saved in ("0" * 64, {"branch": "?", "digest": "0" * 64}):
            with self.subTest(saved=saved):
                events = self.config_events(clone, saved)
                self.assertEqual([e.get("incomplete") for e in events], ["before"])

    def test_the_coordinator_sees_the_delegate_change_its_upstream(self) -> None:
        clone = self.config_repo()
        worktree = add_worktree(clone, "b1", "p4/g1")
        git(clone, "remote", "add", "other", str(self.root / "origin.git"))
        git(clone, "fetch", "other")
        git(worktree, "branch", "--set-upstream-to=origin/main")
        git(clone, "config", "include.path", "extra")
        target = clone / ".git/extra"
        for included in (False, True):
            with self.subTest(included=included):
                target.touch()
                git(worktree, "config", "branch.p4/g1.remote", "origin")
                before = dispatch.hooks_digest(str(worktree))
                if included:
                    target.write_text('[branch "p4/g1"]\nremote = other\n')
                else:
                    git(worktree, "config", "branch.p4/g1.remote", "other")
                self.assertEqual(
                    git(worktree, "rev-parse", "--abbrev-ref", "@{u}").strip(), "other/main"
                )
                self.assert_config_changed(worktree, before)

    def test_the_coordinator_sees_the_delegate_change_only_its_merge_target(self) -> None:
        clone = self.config_repo()
        worktree = add_worktree(clone, "b1", "p4/g1")
        git(worktree, "branch", "--set-upstream-to=origin/main")
        before = dispatch.hooks_digest(str(worktree))
        git(worktree, "config", "branch.p4/g1.merge", "refs/heads/next")
        self.assert_config_changed(worktree, before)

    def test_the_coordinator_sees_both_hook_changes_despite_a_config_override(self) -> None:
        clone = self.config_repo("[include]\npath = extra\n")
        worktree = add_worktree(clone, "b1", "p4/g1")
        override = self.root / "override"
        override.touch()

        def hook_path() -> bytes:
            result = subprocess.run(
                ["git", "rev-parse", "--git-path", "hooks/pre-commit"],  # noqa: S607 - Git under test
                cwd=worktree,
                capture_output=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(result.returncode, 0)
            return result.stdout

        shared = clone / ".git" / "config"
        original = shared.read_bytes()
        for target in ("config", "extra"):
            with self.subTest(case=target), mock.patch.dict(os.environ, GIT_CONFIG=str(override)):
                shared.write_bytes(original)
                initial = hook_path()
                before = dispatch.hooks_digest(str(worktree))
                with (clone / ".git" / target).open("a", encoding="utf-8") as config:
                    config.write(f"[core]\nhooksPath = changed-{target}\n")
                self.assertTrue(initial != hook_path())
                self.assert_config_changed(worktree, before)

    def test_the_coordinator_ignores_shell_differences_but_sees_active_edits(self) -> None:
        clone = self.config_repo("[include]\npath = extra\n")
        target = clone / ".git" / "extra"
        binary = shutil.which("git")
        assert binary
        # Model two Git installations with distinct built-in settings on any host.
        for name in ("first", "second"):
            folder = self.root / name
            folder.mkdir()
            (folder / "real").symlink_to(binary)
            wrapper = folder / "git"
            wrapper.write_text('#!/bin/sh\nexec "${0%/*}/real" -c test.install=' + name + ' "$@"\n')
            wrapper.chmod(0o700)
        paths = [str(self.root / name) for name in ("first", "second")]
        injected = {
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "test.launch",
            "GIT_CONFIG_VALUE_0": "synthetic",
        }
        for case, launch, exit_env in (
            ("path", {"PATH": os.pathsep.join(paths)}, {"PATH": os.pathsep.join(reversed(paths))}),
            ("command", injected, {"GIT_CONFIG_COUNT": "0"}),
        ):
            with self.subTest(case=case):
                target.write_bytes(b"")
                with mock.patch.dict(os.environ, launch):
                    before = dispatch.hooks_digest(str(clone))
                with mock.patch.dict(os.environ, exit_env):
                    self.assertEqual(self.types(self.config_events(clone, before)), [])
                    target.write_text("[core]\nhooksPath = changed\n")
                    self.assert_config_changed(clone, before)

    def test_the_coordinator_gets_no_alarm_for_git_tracing(self) -> None:
        clone = self.config_repo()
        before = dispatch.hooks_digest(str(clone))
        with mock.patch.dict(os.environ, GIT_TRACE="1", GIT_TRACE2_EVENT="1"):
            self.assertEqual(self.types(self.config_events(clone, before)), [])
            traced = dispatch.hooks_digest(str(clone))
            self.assertEqual(self.types(self.config_events(clone, traced)), [])

    def test_the_coordinator_sees_a_change_to_a_nested_relative_include(self) -> None:
        clone = self.config_repo("[include]\npath = settings/outer\n")
        worktree = add_worktree(clone, "b1", "p4/g1")
        folder = clone / ".git" / "settings"
        folder.mkdir()
        (folder / "outer").write_text("[include]\npath = inner\n")
        target = folder / "inner"
        target.touch()
        before = dispatch.hooks_digest(str(worktree))
        target.write_text("[core]\nhooksPath = changed\n")
        self.assert_config_changed(worktree, before)

    def test_the_coordinator_sees_only_the_active_branch_include_change(self) -> None:
        clone = self.config_repo(
            '[includeIf "onbranch:p4/g1"]\npath = active\n'
            '[includeIf "onbranch:unused"]\npath = inactive\n'
        )
        worktree = add_worktree(clone, "b1", "p4/g1")
        target = clone / ".git" / "active"
        target.touch()
        before = dispatch.hooks_digest(str(worktree))
        (clone / ".git" / "inactive").write_text("[core]\nhooksPath = ignored\n")
        self.assertEqual(self.types(self.config_events(worktree, before)), [])
        target.write_text("[core]\nhooksPath = changed\n")
        self.assert_config_changed(worktree, before)

    def assert_main_include_alarm(self, clone: Path) -> None:
        delegate = add_worktree(clone, "b1", "p4/g1")
        target = clone / ".git/extra"
        target.write_text("[core]\nhooksPath = first\n")
        probe = ("rev-parse", "--git-path", "hooks/pre-commit")
        main_path = git(clone, *probe)
        delegate_path = git(delegate, *probe)
        before = dispatch.hooks_digest(str(delegate))
        target.write_text("[core]\nhooksPath = second\n")
        self.assertTrue(main_path != git(clone, *probe))
        self.assertTrue(delegate_path == git(delegate, *probe))
        events = self.config_events(delegate, before)
        self.assertEqual(self.types(events), ["git_config_changed"])
        self.assertEqual(set(events[0]), {"type", "seq", "t", "job"})
        self.assertEqual(events[0]["job"], "build-g1")

    def test_the_coordinator_sees_an_include_active_only_on_main(self) -> None:
        self.assert_main_include_alarm(
            self.config_repo('[includeIf "onbranch:main"]\npath = extra\n')
        )

    def test_a_stale_sibling_does_not_hide_an_include_edit_on_main(self) -> None:
        clone = self.config_repo('[includeIf "onbranch:main"]\npath = extra\n')
        shutil.rmtree(add_worktree(clone, "gone"))
        self.assert_main_include_alarm(clone)

    def test_the_coordinator_sees_an_include_private_to_main(self) -> None:
        clone = self.config_repo()
        git(clone, "config", "extensions.worktreeConfig", "true")
        git(clone, "config", "--worktree", "include.path", "extra")
        self.assert_main_include_alarm(clone)

    def test_the_coordinator_ignores_equivalent_checkouts_coming_and_going(self) -> None:
        clone = self.config_repo("[include]\npath = extra\n")
        (clone / ".git/extra").write_text("[core]\nhooksPath = shared\n")
        before = dispatch.hooks_digest(str(clone))
        sibling = add_worktree(clone, "detached sibling")
        self.assertEqual(self.config_events(clone, before), [])
        before = dispatch.hooks_digest(str(clone))
        git(clone, "worktree", "remove", str(sibling))
        self.assertEqual(self.config_events(clone, before), [])

    def test_the_coordinator_is_warned_when_a_moved_checkout_leaves_an_empty_directory(
        self,
    ) -> None:
        clone = self.config_repo()
        for locked in (False, True):
            with self.subTest(locked=locked):
                sibling = add_worktree(clone, f"sibling-{locked}")
                if locked:
                    git(clone, "worktree", "lock", str(sibling))
                before = dispatch.hooks_digest(str(clone))
                sibling.rename(self.root / f"moved-{locked}")
                sibling.mkdir()
                events = self.config_events(clone, before)
                self.assertEqual([event.get("incomplete") for event in events], ["after"])

    def test_the_coordinator_gets_one_launch_warning_for_a_stale_sibling(self) -> None:
        clone = self.config_repo()
        sibling = add_worktree(clone, "gone")
        shutil.rmtree(sibling)
        for empty in (False, True):
            with self.subTest(empty=empty):
                if empty:
                    sibling.mkdir()
                events = self.config_events(clone, dispatch.hooks_digest(str(clone)))
                self.assertEqual(self.types(events), ["git_config_changed"])
                self.assertEqual(
                    {k: v for k, v in events[0].items() if k not in ("type", "seq", "t")},
                    {"job": "build-g1", "incomplete": "before", "next": "git worktree prune"},
                )

    def test_a_returning_checkout_cannot_prove_a_config_edit(self) -> None:
        clone = self.config_repo('[includeIf "onbranch:topic"]\npath = extra\n')
        (clone / ".git/extra").write_text("[core]\nhooksPath = other\n")
        sibling = add_worktree(clone, "away", "topic")
        saved = sibling.rename(self.root / "saved")
        before = dispatch.hooks_digest(str(clone))
        saved.rename(sibling)
        events = self.config_events(clone, before)
        self.assertEqual([event.get("incomplete") for event in events], ["before"])

    def test_the_coordinator_still_sees_delegate_edits_with_a_prunable_checkout(self) -> None:
        clone = self.config_repo()
        shutil.rmtree(add_worktree(clone, "gone"))
        before = dispatch.hooks_digest(str(clone))
        git(clone, "config", "core.hooksPath", "changed")
        self.assert_config_changed(clone, before)

    def test_the_coordinator_sees_a_delegate_edit_even_when_a_sibling_read_fails(self) -> None:
        clone = self.config_repo()
        sibling = add_worktree(clone, "locked")
        git(clone, "worktree", "lock", str(sibling))
        before = dispatch.hooks_digest(str(clone))
        sibling.rename(self.root / "gone")
        git(clone, "config", "core.hooksPath", "changed")
        self.assert_config_changed(clone, before)

    def test_the_coordinator_sees_an_include_in_a_later_linked_checkout(self) -> None:
        clone = self.config_repo('[includeIf "onbranch:coord"]\npath = extra\n')
        delegate = add_worktree(clone, "delegate")
        add_worktree(clone, "later", "coord")
        before = dispatch.hooks_digest(str(delegate))
        (clone / ".git/extra").write_text("[core]\nhooksPath = changed\n")
        self.assert_config_changed(delegate, before)

    def test_the_coordinator_ignores_a_second_copy_of_distinct_sibling_settings(self) -> None:
        clone = self.config_repo('[includeIf "onbranch:topic/*"]\npath = extra\n')
        (clone / ".git/extra").write_text("[core]\nhooksPath = shared\n")
        add_worktree(clone, "a", "topic/a")
        before = dispatch.hooks_digest(str(clone))
        add_worktree(clone, "b", "topic/b")
        self.assertEqual(self.config_events(clone, before), [])

    def test_the_coordinator_skips_the_bare_root(self) -> None:
        clone = self.config_repo()
        bare = self.root / "bare"
        git(clone, "clone", "--bare", str(clone), str(bare))
        delegate = add_worktree(bare, "delegate")
        before = dispatch.hooks_digest(str(delegate))
        with mock.patch.object(dispatch, "_snapshot_git", wraps=dispatch._snapshot_git) as reads:
            self.assertEqual(self.config_events(delegate, before), [])
        self.assertNotIn(
            bare.resolve(), [Path(call.args[0]).resolve() for call in reads.call_args_list]
        )

    def test_the_coordinator_uses_one_deadline_across_checkouts(self) -> None:
        clone = self.config_repo()
        add_worktree(clone, "other")
        before = dispatch.hooks_digest(str(clone))
        with mock.patch.object(dispatch, "_snapshot_git", wraps=dispatch._snapshot_git) as reads:
            self.assertEqual(self.config_events(clone, before), [])
        self.assertEqual(len({call.args[1] for call in reads.call_args_list}), 1)

    def test_the_coordinator_sees_the_same_siblings_across_processes(self) -> None:
        clone = self.config_repo()
        git(clone, "config", "extensions.worktreeConfig", "true")
        for index in range(6):
            sibling = add_worktree(clone, f"s{index}")
            git(sibling, "config", "--worktree", "core.hooksPath", f"path{index}")
        program = "import dispatch,json,sys; print(json.dumps(dispatch.hooks_digest(sys.argv[1])))"
        for seed in ("1", "2", "3"):
            result = subprocess.run(
                [sys.executable, "-c", program, str(clone)],
                cwd=Path(dispatch.__file__).parent,
                env={**os.environ, "PYTHONHASHSEED": seed},
                capture_output=True,
                check=True,
                timeout=15,
            )
            self.assertEqual(self.config_events(clone, json.loads(result.stdout)), [])

    def test_the_coordinator_does_not_spend_the_budget_twice_on_the_delegate(self) -> None:
        clone = self.config_repo("[example]\ntext = " + "x" * 6000 + "\n")
        before = dispatch.hooks_digest(str(clone))
        with mock.patch.object(dispatch, "CONFIG_MAX_BYTES", 11000):
            self.assertEqual(self.config_events(clone, before), [])

    def test_the_coordinator_counts_the_final_private_file_against_the_budget(self) -> None:
        clone = self.config_repo("[example]\ntext = " + "x" * 6000 + "\n")
        (clone / ".git/config.worktree").write_text("[example]\ntext = " + "y" * 6000 + "\n")
        before = dispatch.hooks_digest(str(clone))
        with mock.patch.object(dispatch, "CONFIG_MAX_BYTES", 11000):
            events = self.config_events(clone, before)
        self.assertEqual([event.get("incomplete") for event in events], ["after"])

    def test_the_coordinator_is_warned_when_a_checkout_becomes_unavailable(self) -> None:
        clone = self.config_repo()
        sibling = add_worktree(clone, "sibling")
        before = dispatch.hooks_digest(str(clone))
        sibling.rename(sibling.with_name("moved"))
        events = self.config_events(clone, before)
        self.assertEqual([event.get("incomplete") for event in events], ["after"])

    def test_the_coordinator_sees_a_reversal_of_config_precedence(self) -> None:
        clone = self.config_repo()
        worktree = add_worktree(clone, "b1", "p4/g1")
        config = clone / ".git" / "config"
        original = config.read_bytes()
        first, second = b"hooksPath = first\n", b"hooksPath = second\n"
        config.write_bytes(original + b"[core]\n" + first + second)
        before = dispatch.hooks_digest(str(worktree))
        config.write_bytes(original + b"[core]\n" + second + first)
        self.assert_config_changed(worktree, before)

    def test_the_coordinator_sees_the_same_setting_move_to_another_active_origin(self) -> None:
        clone = self.config_repo()
        first, second = self.root / "one", self.root / "two"
        first.write_text("[core]\nhooksPath = changed\n")
        with mock.patch.dict(os.environ, GIT_CONFIG_GLOBAL=str(first)):
            before = dispatch.hooks_digest(str(clone))
        first.rename(second)
        with mock.patch.dict(os.environ, GIT_CONFIG_GLOBAL=str(second)):
            self.assert_config_changed(clone, before)

    def test_the_coordinator_is_warned_when_git_exceeds_the_read_limits(self) -> None:
        clone = self.config_repo()
        before = dispatch.hooks_digest(str(clone))
        for limit, value in (("CONFIG_MAX_BYTES", 128), ("CONFIG_TIMEOUT_S", 0)):
            with self.subTest(limit=limit), mock.patch.object(dispatch, limit, value):
                events = self.config_events(clone, before)
                self.assertEqual(self.types(events), ["git_config_changed"])
                self.assertTrue(events[0].get("incomplete") == "after")

    def test_the_coordinator_is_warned_when_checkouts_together_exceed_the_read_limit(self) -> None:
        clone = self.config_repo("[example]\ntext = " + "x" * 6000 + "\n")
        delegate = add_worktree(clone, "b1")
        before = dispatch.hooks_digest(str(delegate))
        consumed = 0
        snapshot, read = dispatch._snapshot_git, os.read

        def count(fd: int, size: int) -> bytes:
            nonlocal consumed
            chunk = read(fd, size)
            consumed += len(chunk)
            return chunk

        def measure(path: str, deadline: float, *args: str, **kwargs: Any) -> bytes:
            if args[0] == "config":
                with mock.patch.object(os, "read", count):
                    return snapshot(path, deadline, *args, **kwargs)
            return snapshot(path, deadline, *args, **kwargs)

        with (
            mock.patch.object(dispatch, "CONFIG_MAX_BYTES", 11000),
            mock.patch.object(dispatch, "_snapshot_git", measure),
        ):
            events = self.config_events(delegate, before)
        self.assertEqual([event.get("incomplete") for event in events], ["after"])
        self.assertEqual(consumed, 11001)

    def test_the_coordinator_sees_a_change_even_without_a_remote_reading(self) -> None:
        clone = self.config_repo()
        before = dispatch.hooks_digest(str(clone))
        self.add_job("offline", worktree=str(clone), remote_before=None, hooks_digest=before)
        del self.world.table[FAKE_PID]
        with (clone / ".git" / "config").open("a", encoding="utf-8") as config:
            config.write("[core]\nhooksPath = changed\n")
        self.assertIn("git_config_changed", self.types(self.supervisor().tick()))

    def test_the_coordinator_gets_a_value_free_warning_for_an_include_cycle(self) -> None:
        clone = self.config_repo("[include]\npath = extra\n")
        target = clone / ".git" / "extra"
        before = dispatch.hooks_digest(str(clone))
        self.assertIsNotNone(before)
        target.write_text("[include]\npath = extra\n")
        events = self.config_events(clone, before)
        self.assertEqual(self.types(events), ["git_config_changed"])
        self.assertTrue(events[0].get("incomplete") == "after")
        self.assertTrue(set(events[0]) == {"type", "seq", "t", "job", "incomplete"})
        unavailable = dispatch.hooks_digest(str(clone))
        target.unlink()
        events = self.config_events(clone, unavailable)
        self.assertEqual(self.types(events), ["git_config_changed"])
        self.assertTrue(events[0].get("incomplete") == "before")
        self.assertTrue(set(events[0]) == {"type", "seq", "t", "job", "incomplete"})

    def test_the_coordinator_gets_no_config_alarm_for_a_command_job(self) -> None:
        self.add_job("command", cli="cmd", hooks_digest=None)
        del self.world.table[FAKE_PID]
        kinds = self.types(self.supervisor().tick())
        self.assertEqual(kinds.count("exit"), 1)
        self.assertNotIn("git_config_changed", kinds)

    def test_the_coordinator_is_warned_about_an_incomplete_git_snapshot(self) -> None:
        clone = self.config_repo()
        before = dispatch.hooks_digest(str(clone))
        popen = subprocess.Popen
        valid = b"file:fixture\0core.flag\ntrue\0"

        # Only replace the selected Git command. Keep the real pipes, exit status,
        # framing checks and supervisor event path.
        def check(command: str, output: bytes, warning: bytes, status: int) -> None:
            def launch(argv: list[str], **kwargs: Any) -> subprocess.Popen[bytes]:
                if command in argv:
                    program = (
                        f"import os; os.write(1, {output!r}); os.write(2, {warning!r}); "
                        f"raise SystemExit({status})"
                    )
                    argv = [sys.executable, "-I", "-c", program]
                return popen(argv, **kwargs)

            with mock.patch.object(subprocess, "Popen", launch):
                events = self.config_events(clone, before)
                self.assertEqual(self.types(events), ["git_config_changed"])
                self.assertTrue(events[0].get("incomplete") == "after")
                self.assertTrue(set(events[0]) == {"type", "seq", "t", "job", "incomplete"})

        for case, command, output, warning, status in (
            ("warning", "--includes", valid, b"warning", 0),
            ("exit", "--includes", valid, b"", 1),
            ("empty origin", "--includes", b"\0key\0", b"", 0),
            ("empty entry", "--includes", b"file:fixture\0\0", b"", 0),
            ("unterminated", "--includes", valid + b"partial", b"", 0),
            ("truncated list", "--porcelain", b"worktree /\0bare\0", b"", 0),
            ("missing prefix", "--porcelain", b"/absolute\0bare\0\0", b"", 0),
            ("relative checkout", "--porcelain", b"worktree relative\0bare\0\0", b"", 0),
            ("common directory", "--git-common-dir", b".git", b"", 0),
        ):
            with self.subTest(case=case):
                check(command, output, warning, status)

    def test_the_coordinator_gets_no_alarm_when_a_sibling_tracks_the_local_remote(self) -> None:
        clone = self.config_repo()
        before = dispatch.hooks_digest(str(clone))
        git(clone, "config", "branch.sibling.remote", ".")
        git(clone, "config", "branch.sibling.merge", "refs/heads/main")
        self.assertEqual(self.config_events(clone, before), [])

    def test_the_coordinator_gets_no_alarm_for_a_siblings_tracking_change(self) -> None:
        _, clone = make_repo(self.root)
        worktree = add_worktree(clone, "b1", "p4/g1")
        before = dispatch.hooks_digest(str(worktree))
        git(worktree, "config", "branch.sibling.remote", "origin")
        git(worktree, "config", "branch.sibling.merge", "refs/heads/sibling")
        self.assertEqual(self.config_events(worktree, before), [])

    def test_a_hooks_path_or_a_redirected_remote_is_a_config_change(self) -> None:
        _, clone = make_repo(self.root)
        worktree = add_worktree(clone, "b1", "p4/g1")
        for key, value in (
            ("core.hooksPath", "/tmp/elsewhere"),
            ("remote.origin.pushurl", "ssh://example.invalid/x"),
            ("url.ssh://example.invalid/.insteadOf", "https://github.com/"),
            ("credential.helper", "store"),
            ("diff.external", "sh -c true"),
            ("pager.log", "sh -c true"),
            ("branch.p4/g1.pushRemote", "https://example.invalid/r.git"),
            ("branch.p4/g1.remote", "https://example.invalid/r.git"),
            ("remote.pushDefault", "elsewhere"),
            ("submodule.m.update", "!sh -c true"),
        ):
            with self.subTest(key=key):
                before = dispatch.hooks_digest(str(worktree))
                git(worktree, "config", key, value)
                self.assertNotEqual(dispatch.hooks_digest(str(worktree)), before)
                git(worktree, "config", "--unset", key)

    def test_a_worktree_config_change_is_a_config_change(self) -> None:
        _, clone = make_repo(self.root)
        worktree = add_worktree(clone, "b1", "p4/g1")
        git(worktree, "config", "extensions.worktreeConfig", "true")
        before = dispatch.hooks_digest(str(worktree))
        git(worktree, "config", "--worktree", "core.hooksPath", "/tmp/elsewhere")
        self.assertNotEqual(dispatch.hooks_digest(str(worktree)), before)


class SupervisorRealJobTest(TempDirTest):
    # Starts real short-lived processes and reads hang and exit from the real clock.
    REAL_TIME_TESTS = True

    def setUp(self) -> None:
        super().setUp()
        self.run_dir = make_run(self.root)
        write_sample(self.run_dir)
        fake = write_fake_system(self.root / "system.json")
        patcher = mock.patch.dict(
            os.environ, {"BURNDOWN_FAKE_SYSTEM": str(fake), "CAPPED_GRACE_SECONDS": "1"}
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.stop_all)

    def stop_all(self) -> None:
        state = bdlib.read_state(self.run_dir)
        table = bdlib.process_table()
        for job in state["jobs"].values():
            if job.get("pid") and bdlib.same_process(int(job["pid"]), job.get("start"), table):
                bdlib.stop_tree(bdlib.job_tree(table, int(job["pid"])), grace=2)
        current = state.get("supervisor", {})
        if current.get("pid") and bdlib.same_process(int(current["pid"]), current.get("start")):
            supervise.stop(self.run_dir)

    def launch(self, label: str, *argv: str, typical: float = 0.05) -> dict[str, Any]:
        worktree = self.root / f"wt-{label}"
        worktree.mkdir()
        args = argparse.Namespace(
            kind="build",
            cli="cmd",
            label=label,
            group="g1",
            model=None,
            effort=None,
            worktree=str(worktree),
            prompt=None,
            output=None,
            typical=typical,
            probe=None,
            ref=[],
            resume_from=None,
            stale_ok=True,
            base_ref="origin/main",
            wait=0,
            extra=list(argv),
        )
        return dispatch.launch(self.run_dir, args, bdlib.load_profile())

    def tick_until(
        self, sup: supervise.Supervisor, wanted: set[tuple[str, str]]
    ) -> set[tuple[str, str]]:
        seen: set[tuple[str, str]] = set()
        deadline = time.time() + 8
        while time.time() < deadline and not wanted <= seen:
            seen |= {(e["type"], str(e.get("job"))) for e in sup.tick()}
            time.sleep(0.2)
        return seen

    def test_one_job_exits_and_the_other_hangs_and_is_reported(self) -> None:
        self.launch("quick", "true")
        self.launch("stuck", "sleep", "30")
        sup = supervise.Supervisor(self.run_dir, profile(hang_minutes=0.01), pause=False)
        seen = self.tick_until(sup, {("exit", "quick"), ("hang", "stuck")})
        self.assertIn(("exit", "quick"), seen)
        self.assertIn(("hang", "stuck"), seen)
        job = bdlib.read_state(self.run_dir)["jobs"]["stuck"]
        table = bdlib.process_table()
        bdlib.stop_tree(bdlib.job_tree(table, int(job["pid"])), grace=2)
        seen = self.tick_until(sup, {("exit", "stuck")})
        self.assertIn(("exit", "stuck"), seen)
        self.assertEqual(bdlib.read_state(self.run_dir)["jobs"]["stuck"]["reason"], "stopped")

    def test_critical_memory_pauses_the_newest_heavy_job_and_recovery_resumes_it(self) -> None:
        job = self.launch("pausable", "sleep", "30")
        reading = {"value": fake_reading(free_pct=15)}
        sup = supervise.Supervisor(
            self.run_dir, profile(), reader=lambda: reading["value"], pause=True
        )
        events = sup.tick()
        self.assertIn("paused", [e["type"] for e in events])
        # A stop signal returns before the system shows the process as stopped.
        deadline = time.time() + 5
        while time.time() < deadline and "T" not in self.stat(job["pid"]):
            time.sleep(0.05)
        self.assertIn("T", self.stat(job["pid"]))
        reading["value"] = fake_reading(free_pct=80)
        self.assertIn("resumed", [e["type"] for e in sup.tick()])
        deadline = time.time() + 5
        while time.time() < deadline and "T" in self.stat(job["pid"]):
            time.sleep(0.1)
        self.assertNotIn("T", self.stat(job["pid"]))

    def stat(self, pid: int) -> str:
        return subprocess.run(
            ["ps", "-o", "stat=", "-p", str(pid)],  # noqa: S607 - system ps
            capture_output=True,
            text=True,
            check=False,
        ).stdout

    def test_stopping_the_supervisor_resumes_a_paused_job(self) -> None:
        job = self.launch("held", "sleep", "30")
        sup = supervise.Supervisor(
            self.run_dir, profile(), reader=lambda: fake_reading(free_pct=15), pause=True
        )
        self.assertIn("paused", [e["type"] for e in sup.tick()])
        self.assertIn("resumed", [e["type"] for e in sup.release_paused("stopping")])
        deadline = time.time() + 5
        while time.time() < deadline and "T" in self.stat(job["pid"]):
            time.sleep(0.1)
        self.assertNotIn("T", self.stat(job["pid"]))

    def test_a_job_over_its_memory_ceiling_is_stopped_with_notice(self) -> None:
        # A ten-minute typical time puts the cap far away, so only the RSS ceiling can stop it.
        self.launch("hungry", "sleep", "30", typical=10)
        sup = supervise.Supervisor(self.run_dir, profile(rss_ceiling_mb=0.0001), pause=False)
        seen = self.tick_until(sup, {("rss_kill", "hungry"), ("exit", "hungry")})
        self.assertIn(("rss_kill", "hungry"), seen)
        self.assertIn(("exit", "hungry"), seen)

    def test_the_coordinator_has_one_supervisor_until_the_test_owner_exits(self) -> None:
        with (self.run_dir / supervise.LOCK_NAME).open("a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            sup = supervise.Supervisor(self.run_dir, profile(), pause=False)
            with mock.patch.object(supervise, "_loop", return_value=0) as loop:
                self.assertEqual(supervise.run_loop(sup, 1), 3)
            loop.assert_not_called()
        script = str(Path(supervise.__file__).resolve())
        owner = self.root / "test-owner"
        with mock.patch.dict(os.environ):
            os.environ.pop("BURNDOWN_TEST_OWNER", None)
            self.assertFalse(supervise._test_owner_gone())
            os.environ["BURNDOWN_TEST_OWNER"] = str(owner)
            self.assertTrue(supervise._test_owner_gone())

        lease = self.enterContext(owner.open("w"))
        fcntl.flock(lease, fcntl.LOCK_EX)
        starts = [
            subprocess.Popen(
                [sys.executable, script, "start", str(self.run_dir), "--interval", "1"],
                env={**os.environ, "BURNDOWN_TEST_OWNER": str(owner)},
                stdout=subprocess.PIPE,
                text=True,
            )
            for _ in range(2)
        ]
        outputs = [child.communicate(timeout=30)[0] for child in starts]
        self.assertEqual(sum("supervisor pid" in out for out in outputs), 1, outputs)
        self.assertEqual(sum("already running" in out for out in outputs), 1, outputs)
        current = bdlib.read_state(self.run_dir)["supervisor"]
        time.sleep(1.5)
        self.assertTrue(bdlib.same_process(int(current["pid"]), current.get("start")))

        lease.close()
        for _ in range(100):
            if not bdlib.same_process(int(current["pid"]), current.get("start")):
                break
            time.sleep(0.1)
        else:
            self.fail("the supervisor outlived its test owner")
        events = bdlib.read_jsonl(self.run_dir / bdlib.EVENTS)
        self.assertIn("supervisor_stopped", [event["type"] for event in events])


LATER = "Thu Dec  4 10:05:00 2026"
EARLIER = "Thu Dec  4 09:00:00 2026"


def table_of(*rows: tuple[int, int, int, str]) -> dict[int, bdlib.Proc]:
    return {
        pid: bdlib.Proc(pid=pid, ppid=ppid, pgid=pgid, rss_kb=1, cpu_s=0, start=start, command="x")
        for pid, ppid, pgid, start in rows
    }


class ProcessTreeTest(unittest.TestCase):
    def test_zombies_are_not_in_the_process_table(self) -> None:
        text = (
            "  10     1    10  2048  0:01.00 S    Thu Dec  4 10:00:00 2026 /bin/job --flag\n"
            "  11    10    10     0  0:00.00 Z    Thu Dec  4 10:00:01 2026 (job)\n"
        )
        table = bdlib.parse_ps(text)
        self.assertEqual(sorted(table), [10])
        self.assertEqual(table[10].start, "Thu Dec 4 10:00:00 2026")
        self.assertEqual(table[10].name, "job")

    def test_a_job_tree_takes_its_own_groups_and_nobody_elses(self) -> None:
        table = table_of(
            (100, 1, 100, START),  # the job, leading its group
            (101, 100, 100, LATER),  # its child
            (102, 1, 100, LATER),  # reparented into the job's group after the job started
            (103, 1, 100, EARLIER),  # in the group's number but older than the job: not ours
            (104, 100, 300, LATER),  # a child in a group the job does not lead
            (105, 1, 300, LATER),  # another member of that group
            (200, 1, 200, LATER),  # another session
        )
        self.assertEqual([p.pid for p in bdlib.job_tree(table, 100, START)], [100, 101, 102, 104])
        self.assertEqual(bdlib.job_tree(table, 100, LATER), [])

    def test_only_groups_the_job_leads_are_signalled_whole(self) -> None:
        table = table_of((100, 1, 100, START), (104, 100, 300, LATER))
        with mock.patch.object(os, "killpg") as killpg, mock.patch.object(os, "kill") as kill:
            bdlib.signal_tree(bdlib.job_tree(table, 100, START), signal.SIGTERM)
        self.assertEqual([c.args[0] for c in killpg.call_args_list], [100])
        self.assertEqual(sorted(c.args[0] for c in kill.call_args_list), [100, 104])


class StopTreeTest(unittest.TestCase):
    # Waits on the real clock for a process that ignores SIGTERM to be killed.
    REAL_TIME_TESTS = True

    def test_a_process_that_ignores_term_is_killed(self) -> None:
        code = (
            "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
            "print('ready', flush=True); time.sleep(30)"
        )
        child = subprocess.Popen(
            [sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, start_new_session=True
        )
        self.addCleanup(child.kill)
        assert child.stdout is not None
        self.assertEqual(child.stdout.readline().strip(), "ready")
        start = bdlib.proc_start(child.pid)
        tree = bdlib.job_tree(bdlib.process_table(), child.pid, start)
        self.assertEqual([p.pid for p in tree], [child.pid])
        bdlib.stop_tree(tree, grace=0.5)
        self.assertEqual(child.wait(timeout=5), -signal.SIGKILL)
        child.stdout.close()
