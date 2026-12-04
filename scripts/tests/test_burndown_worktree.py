"""`wt.py remove` refuses every unsafe removal: changed or untracked files, commits on no remote,
an open pull request, a live process inside, a running job, and a lens checkout whose findings may
still need reproducing. Temporary git repositories stand in for real ones; `gh` is never called."""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".claude/skills/burndown/scripts"))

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
        )
        path = wt.new(self.run_dir, args)
        self.assertTrue((path / "README.md").is_file())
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
