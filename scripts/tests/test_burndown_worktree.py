"""`wt.py remove` refuses every unsafe removal: changed or untracked files, commits on no remote,
an open pull request, a live process inside, a running job, and a lens checkout whose findings may
still need reproducing. Temporary git repositories stand in for real ones; `gh` is never called."""

from __future__ import annotations

import argparse
import contextlib
import io
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".claude/skills/burndown/scripts"))
# `python3 -m unittest scripts.tests.<module>` from the repository root needs the support module.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bdlib
import wt

if TYPE_CHECKING:
    from collections.abc import Callable

    from tests.burndown_support import TempDirTest, add_worktree, commit, git, make_repo, make_run
else:
    from burndown_support import TempDirTest, add_worktree, commit, git, make_repo, make_run


def no_pr(_repo: Path, _branch: str) -> str | None:
    return None


def nobody(_worktree: Path) -> list[bdlib.Proc]:
    return []


class RemovalRefusalTest(TempDirTest):
    def setUp(self) -> None:
        super().setUp()
        _, self.clone = make_repo(self.root)
        self.worktree = add_worktree(self.clone, "b1", "p4/g1")

    def refusals(
        self,
        state: dict[str, Any] | None = None,
        *,
        salvage: bool = False,
        pr: Callable[[Path, str], str | None] = no_pr,
        users: Callable[[Path], list[bdlib.Proc]] = nobody,
    ) -> list[str]:
        return wt.removal_refusals(self.worktree, state, salvage=salvage, pr_lookup=pr, users=users)

    def test_a_clean_worktree_with_nothing_unpushed_may_go(self) -> None:
        self.assertEqual(self.refusals(), [])

    def test_an_untracked_file_refuses_unless_salvaged(self) -> None:
        (self.worktree / "HANDOFF-analysis.md").write_text("notes\n", encoding="utf-8")
        reasons = self.refusals()
        self.assertEqual(len(reasons), 1)
        self.assertIn("untracked", reasons[0])
        self.assertEqual(self.refusals(salvage=True), [])

    def test_a_modified_tracked_file_refuses_even_with_salvage(self) -> None:
        (self.worktree / "README.md").write_text("changed\n", encoding="utf-8")
        self.assertIn("modified tracked", self.refusals(salvage=True)[0])

    def test_a_commit_on_no_remote_refuses_until_its_pull_request_merged(self) -> None:
        commit(self.worktree, "feature.txt", "work\n", "unpushed work")
        self.assertIn("on no remote", self.refusals()[0])
        self.assertEqual(self.refusals(pr=lambda _r, _b: "MERGED"), [])

    def test_a_detached_review_checkout_may_go_once_its_group_has_landed(self) -> None:
        # A lens checkout holds the pre-rebase head; the squash merge leaves it on no remote.
        commit(self.worktree, "feature.txt", "work\n", "reviewed head")
        git(self.worktree, "checkout", "--detach")
        lens = {"state": "exited", "kind": "lens", "group": "g2", "worktree": str(self.worktree)}
        group: dict[str, Any] = {"landed_at": 1.0}
        state = {"groups": {"g2": group}, "jobs": {"lens-g2-a": lens}}
        for stage in ("LANDED", "RECONCILED", "VERIFY", "CLOSEOUT"):
            with self.subTest(stage=stage):
                group["stage"] = stage
                self.assertEqual(self.refusals(state), [])
        # Landed once, then stopped or reopened: the checkout may hold newer work.
        for stage in ("STOPPED", "BUILD", "SUBMIT"):
            with self.subTest(stage=stage):
                group["stage"] = stage
                self.assertIn("on no remote", self.refusals(state)[0])
        self.assertIn("on no remote", self.refusals(None)[0])

    def test_a_lens_base_checkout_in_its_probe_directory_goes_with_its_group(self) -> None:
        commit(self.worktree, "feature.txt", "work\n", "the layer below, before its squash")
        git(self.worktree, "checkout", "--detach")
        lens: dict[str, Any] = {"state": "exited", "kind": "lens", "group": "g2"}
        lens.update({"worktree": "/elsewhere/rv-g2-a", "watch": [str(self.worktree.parent)]})
        group = {"stage": "CLOSEOUT", "landed_at": 1.0}
        state = {"groups": {"g2": group}, "jobs": {"lens-g2-a": lens}}
        self.assertEqual(self.refusals(state), [])
        lens["watch"] = [f"{self.worktree.parent}-other"]
        self.assertIn("on no remote", self.refusals(state)[0])

    def test_one_job_whose_work_did_not_land_keeps_a_shared_checkout(self) -> None:
        commit(self.worktree, "feature.txt", "work\n", "work on no branch")
        git(self.worktree, "checkout", "--detach")
        here = {"worktree": str(self.worktree)}
        probe = {"worktree": "/elsewhere/rv", "watch": [str(self.worktree.parent)]}
        landed = {"state": "exited", "group": "g1", "started_at": 5.0}
        groups = {
            "g1": {"stage": "CLOSEOUT", "landed_at": 10.0},
            "g2": {"stage": "STOPPED"},
            "g3": {"stage": "REVIEW"},
        }
        others: dict[str, dict[str, Any]] = {
            "a stopped layer of the same stack": {**landed, **here, "group": "g2"},
            "a job started after the group was reopened": {**landed, **here, "started_at": 15.0},
            "a running job with the same probe directory": {**landed, **probe, "state": "running"},
            "another group's review in the same probe directory": {
                **landed,
                **probe,
                "group": "g3",
            },
        }
        for first in (here, probe):
            jobs = {"first": {**landed, **first}}
            self.assertEqual(self.refusals({"groups": groups, "jobs": jobs}), [])
            for name, other in others.items():
                # Either order: the answer must not depend on which job is read first.
                for pair in ({**jobs, "other": other}, {"other": other, **jobs}):
                    with self.subTest(other=name, order=list(pair)):
                        reasons = self.refusals({"groups": groups, "jobs": pair})
                        self.assertTrue(any("on no remote" in r for r in reasons), reasons)

    def test_a_review_checkout_is_kept_when_its_group_closed_without_landing(self) -> None:
        # A check-only group goes from APPROVED to VERIFY to CLOSEOUT and merges nothing.
        commit(self.worktree, "feature.txt", "work\n", "reviewed head")
        git(self.worktree, "checkout", "--detach")
        lens = {"state": "exited", "kind": "lens", "group": "g2", "worktree": str(self.worktree)}
        for stage in ("VERIFY", "CLOSEOUT"):
            with self.subTest(stage=stage):
                state = {"groups": {"g2": {"stage": stage}}, "jobs": {"lens-g2-a": lens}}
                self.assertIn("on no remote", self.refusals(state)[0])

    def test_an_unreadable_pull_request_state_refuses(self) -> None:
        reasons = self.refusals(pr=lambda _r, _b: wt.UNKNOWN)
        self.assertIn("cannot read the pull request state", reasons[0])

    def test_ignored_files_no_build_recreates_refuse_unless_salvaged(self) -> None:
        exclude = Path(git(self.worktree, "rev-parse", "--git-common-dir").strip()) / "info"
        exclude = (self.worktree / exclude if not exclude.is_absolute() else exclude) / "exclude"
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text("*.png\nnode_modules/\n.env.local\n", encoding="utf-8")
        (self.worktree / "shot.png").write_bytes(b"png")
        (self.worktree / ".env.local").write_text("KEY=placeholder\n", encoding="utf-8")
        (self.worktree / "node_modules").mkdir()
        (self.worktree / "node_modules" / "x.js").write_text("x\n", encoding="utf-8")
        reasons = self.refusals()
        self.assertEqual(len(reasons), 1, reasons)
        self.assertIn("2 ignored paths", reasons[0])
        self.assertIn("shot.png", reasons[0])
        self.assertNotIn("node_modules", reasons[0])
        self.assertEqual(self.refusals(salvage=True), [])
        copied = wt.salvage_untracked(self.worktree, self.root / "salvage")
        self.assertEqual(sorted(copied), [".env.local", "shot.png"])
        self.assertTrue((self.root / "salvage" / "b1" / "shot.png").is_file())

    def test_an_open_pull_request_refuses(self) -> None:
        reasons = self.refusals(pr=lambda _r, _b: "OPEN")
        self.assertIn("still open", reasons[0])

    def test_a_live_process_inside_refuses(self) -> None:
        # Python, not `sh -c`: a shell execs its last command and drops the path from argv.
        sleeper = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(5)", str(self.worktree)]
        )
        self.addCleanup(sleeper.wait)
        self.addCleanup(sleeper.kill)

        def users(root: Path) -> list[bdlib.Proc]:
            return wt.processes_using(root, bdlib.process_table(), {})

        deadline = time.time() + 5
        while time.time() < deadline and not users(self.worktree):
            time.sleep(0.05)
        reasons = self.refusals(users=users)
        self.assertTrue(any(str(sleeper.pid) in r for r in reasons), reasons)

    def test_a_process_whose_working_directory_is_inside_refuses(self) -> None:
        fake = bdlib.Proc(4_000_002, 1, 4_000_002, 1, 0.0, "start", "codex exec")
        cwds = {4_000_002: str(self.worktree / "frontend")}
        (self.worktree / "frontend").mkdir()
        found = wt.processes_using(self.worktree, {fake.pid: fake}, cwds)
        self.assertEqual([p.pid for p in found], [4_000_002])

    def test_a_sibling_path_sharing_a_prefix_is_not_inside(self) -> None:
        fake = bdlib.Proc(4_000_003, 1, 4_000_003, 1, 0.0, "start", f"vim {self.worktree}-other/x")
        self.assertEqual(wt.processes_using(self.worktree, {fake.pid: fake}, {}), [])

    def test_a_running_job_that_names_the_worktree_refuses(self) -> None:
        state = {"jobs": {"build-g1": {"state": "running", "worktree": str(self.worktree)}}}
        self.assertIn("build-g1", self.refusals(state)[0])

    def test_a_lens_checkout_is_kept_while_its_group_is_in_review_or_fix(self) -> None:
        state = {
            "groups": {"g6": {"stage": "FIX"}},
            "jobs": {
                "lens-g6-b": {
                    "state": "exited",
                    "kind": "lens",
                    "group": "g6",
                    "worktree": str(self.worktree),
                }
            },
        }
        self.assertIn("reproduce", self.refusals(state)[0])
        state["groups"]["g6"]["stage"] = "SUBMIT"
        self.assertEqual(self.refusals(state), [])

    def test_the_main_checkout_and_a_subdirectory_are_refused(self) -> None:
        self.assertIn(
            "main checkout",
            wt.removal_refusals(self.clone, None, salvage=False, pr_lookup=no_pr, users=nobody)[0],
        )
        sub = self.worktree / "docs"
        sub.mkdir()
        (sub / "x.md").write_text("x\n", encoding="utf-8")
        git(self.worktree, "add", "docs/x.md")
        self.assertIn(
            "is not a",
            wt.removal_refusals(sub, None, salvage=False, pr_lookup=no_pr, users=nobody)[0],
        )


class RemoveAndNewTest(TempDirTest):
    def setUp(self) -> None:
        super().setUp()
        _, self.clone = make_repo(self.root)
        self.run_dir = make_run(self.root)

    def test_new_creates_a_ledgered_worktree_and_remove_salvages_then_records_it(self) -> None:
        args = argparse.Namespace(
            repo=str(self.clone),
            root=str(self.root / "wts"),
            name="b2",
            branch="p4/g2",
            base="main",
            detach=False,
            install=False,
            group="g2",
        )
        path = wt.new(self.run_dir, args)
        self.assertTrue((path / "README.md").is_file())
        group = bdlib.read_state(self.run_dir)["groups"]["g2"]
        self.assertEqual((group["branch"], group["worktree"]), ("p4/g2", str(path)))
        self.enterContext(mock.patch.object(wt, "pr_state", no_pr))
        (path / "probe.txt").write_text("evidence\n", encoding="utf-8")
        refused = wt.remove(self.run_dir, path, None)
        self.assertTrue(refused)
        self.assertTrue(path.exists())
        salvage = self.root / "salvage"
        patcher = mock.patch.object(wt, "default_users", nobody)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.assertEqual(wt.remove(self.run_dir, path, salvage), [])
        self.assertFalse(path.exists())
        self.assertEqual((salvage / "b2" / "probe.txt").read_text(encoding="utf-8"), "evidence\n")
        rows = bdlib.read_jsonl(self.run_dir / "ledger.jsonl")
        self.assertEqual(
            [r["action"] for r in rows if r["kind"] == "worktree"], ["created", "removed"]
        )

    def test_a_new_worktree_lands_under_the_main_repository_from_anywhere(self) -> None:
        # 2026-12-23: run from inside another worktree, `new` nested the new worktrees inside
        # that worktree's .claude/worktrees/.
        other = add_worktree(self.clone, "elsewhere", "p4/other")
        (self.clone / "sub").mkdir()
        expected_root = self.clone.resolve() / ".claude" / "worktrees"
        for index, start in enumerate((other, self.clone / "sub", self.clone)):
            with self.subTest(start=start):
                args = argparse.Namespace(
                    repo=str(start),
                    root=None,
                    name=f"n{index}",
                    branch=f"p4/n{index}",
                    base="main",
                    detach=False,
                    install=False,
                    group=None,
                )
                path = wt.new(self.run_dir, args)
                self.assertEqual(path, expected_root / f"n{index}")
                self.assertTrue((path / "README.md").is_file())

    def test_a_base_of_head_still_means_the_checkout_i_run_from(self) -> None:
        other = add_worktree(self.clone, "elsewhere", "p4/other")
        head = commit(other, "a.txt", "a\n", "work in progress")
        args = argparse.Namespace(
            repo=str(other),
            root=None,
            name="child",
            branch="p4/child",
            base="HEAD",
            detach=False,
            install=False,
            group=None,
        )
        path = wt.new(self.run_dir, args)
        self.assertEqual(git(path, "rev-parse", "HEAD").strip(), head)

    def test_census_lists_unledgered_worktrees_and_counts_untracked_files(self) -> None:
        base = self.clone / ".claude" / "worktrees"
        mine, theirs = (base / "mine").resolve(), (base / "theirs").resolve()
        base.mkdir(parents=True)
        git(self.clone, "worktree", "add", "-q", "-b", "p4/mine", str(mine), "main")
        git(self.clone, "worktree", "add", "-q", "-b", "p4/theirs", str(theirs), "main")
        (theirs / "notes.md").write_text("x\n", encoding="utf-8")
        bdlib.ledger(self.run_dir, "created", "worktree", str(mine))
        report = wt.census(self.clone, self.run_dir)
        rows = {Path(w["path"]).resolve(): w for w in report["worktrees"]}
        self.assertNotIn(mine, rows)
        self.assertEqual(rows[theirs]["branch"], "p4/theirs")
        self.assertEqual(rows[theirs]["untracked"], 1)
        self.assertIsInstance(report["orphans"], list)


class SweepAndCensusTest(TempDirTest):
    def setUp(self) -> None:
        super().setUp()
        _, self.clone = make_repo(self.root)
        self.run_dir = make_run(self.root)
        self.worktree = add_worktree(self.clone, "b3", "p4/g3")

    def sleeper(self, env: dict[str, str] | None = None) -> subprocess.Popen[bytes]:
        child = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(20)", str(self.worktree)],
            env={**os.environ, **(env or {})},
        )
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        return child

    def test_sweep_refuses_a_worktree_the_run_did_not_create(self) -> None:
        with self.assertRaises(bdlib.BurndownError):
            wt.sweep(self.run_dir, self.worktree, dry_run=True)

    def test_sweep_stops_only_what_the_run_started(self) -> None:
        bdlib.ledger(self.run_dir, "created", "worktree", str(self.worktree))
        foreign = self.sleeper()
        ours = self.sleeper({bdlib.RUN_MARKER: str(self.run_dir)})
        deadline = time.time() + 5
        while time.time() < deadline and len(wt.default_users(self.worktree)) < 2:
            time.sleep(0.05)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            stopped = wt.sweep(self.run_dir, self.worktree, dry_run=False)
        self.assertEqual([p.pid for p in stopped], [ours.pid])
        self.assertEqual(ours.wait(timeout=5), -15)
        self.assertIsNone(foreign.poll())
        self.assertIn(f"leaving {foreign.pid}", out.getvalue())
        self.assertNotIn(str(self.worktree), out.getvalue())

    def test_census_lists_only_orphans_a_burndown_made(self) -> None:
        old = time.strftime("%a %b %d %H:%M:%S %Y", time.localtime(time.time() - 7200))
        new = time.strftime("%a %b %d %H:%M:%S %Y", time.localtime(time.time() - 60))
        table = {
            11: bdlib.Proc(11, 1, 11, 1, 0.0, old, "python3 /home/u/compass/server.py --port 1"),
            12: bdlib.Proc(12, 1, 12, 1, 0.0, old, "node /r/.claude/worktrees/b9/x.js --t=s"),
            13: bdlib.Proc(13, 1, 13, 1, 0.0, new, "node /r/.claude/worktrees/b9/y.js"),
            14: bdlib.Proc(14, 1, 14, 1, 0.0, old, "python3 marked.py"),
        }
        with (
            mock.patch.object(bdlib, "process_table", return_value=table),
            mock.patch.object(bdlib, "run_marked_pids", return_value={14}),
        ):
            orphans = wt.census(self.clone, self.run_dir)["orphans"]
        self.assertEqual([o["pid"] for o in orphans], [12, 14])
        self.assertEqual(orphans[0]["name"], "node")
        self.assertNotIn("command", orphans[0])
