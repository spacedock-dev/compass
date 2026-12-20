"""`surface_lock.py` admits one pull request at a time on each serial surface, in plan order,
refuses to stack on a parent still in review, and names who rebases after a landing."""

from __future__ import annotations

import contextlib
import io
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".claude/skills/burndown/scripts"))
# `python3 -m unittest scripts.tests.<module>` from the repository root needs the support module.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bdlib
import surface_lock

if TYPE_CHECKING:
    from tests.burndown_support import (
        REPO_ROOT,
        TempDirTest,
        add_worktree,
        commit,
        make_repo,
        make_run,
    )
else:
    from burndown_support import REPO_ROOT, TempDirTest, add_worktree, commit, make_repo, make_run

SERIAL = ["web", "shipped_skill", "config", "fingerprint", "flaky_ledger"]


def state_with(**groups: dict[str, Any]) -> dict[str, Any]:
    return {"groups": groups}


class ClassifyTest(TempDirTest):
    def test_i_can_queue_a_ready_stamp_refresh_while_another_stack_is_in_review(self) -> None:
        profile = bdlib.load_profile()
        serial = profile["surfaces"]["serial"]
        for paths, expected in (
            (["scripts/codex_case_source_compat.py"], True),
            (["parser.py"], True),
            (["parser.py", "frontend/page.ts"], False),
        ):
            with self.subTest(paths=paths):
                found = surface_lock.classify(paths, profile, ["parser.py"])
                self.assertIn("fingerprint", found)
                state = state_with(
                    earlier={
                        "stage": "REVIEW",
                        "stack": "a",
                        "order": 1,
                        "surfaces": ["web", "fingerprint"],
                    },
                    ready={"stage": "SUBMIT", "order": 2, "surfaces": found},
                )
                self.assertEqual(surface_lock.can_queue(state, "ready", serial)[0], expected)

    def test_paths_map_to_their_surfaces(self) -> None:
        profile = bdlib.load_profile()
        paths = [
            "frontend/src/board/Card.tsx",
            "compass/skills/compass/SKILL.md",
            "compass/skills/compass/compass_runtime/config.py",
            "docs/flaky-tests.md",
            "compass/skills/compass/compass_runtime/reading.py",
            "README.md",
        ]
        found = surface_lock.classify(
            paths, profile, ["compass/skills/compass/compass_runtime/reading.py"]
        )
        self.assertEqual(found, ["config", "fingerprint", "flaky_ledger", "shipped_skill", "web"])
        self.assertEqual(surface_lock.classify(["README.md"], profile, []), [])

    def test_the_fingerprint_list_comes_from_the_repository_stamp_script(self) -> None:
        files = surface_lock.stamp_files(REPO_ROOT, bdlib.load_profile())
        self.assertIn("compass/skills/compass/compass_runtime/io.py", files)

    def test_a_profile_without_a_fingerprint_runs_nothing_and_lists_no_files(self) -> None:
        profile = bdlib.load_profile(bdlib.profile_path("paseo-plugins"))
        with mock.patch("subprocess.run") as run:
            self.assertEqual(surface_lock.stamp_files(REPO_ROOT, profile), [])
        run.assert_not_called()
        self.assertEqual(
            surface_lock.classify([".github/workflows/ci.yml"], profile, []), ["ci_config"]
        )
        self.assertEqual(surface_lock.classify(["compass/index.server.ts"], profile, []), [])


class QueueOrderTest(TempDirTest):
    def test_the_first_group_in_plan_order_on_a_surface_queues_and_the_next_waits(self) -> None:
        state = state_with(
            g1={"order": 1, "stage": "SUBMIT", "surfaces": ["web"]},
            g2={"order": 2, "stage": "SUBMIT", "surfaces": ["web", "config"]},
            g3={"order": 3, "stage": "SUBMIT", "surfaces": ["config"]},
        )
        self.assertEqual(surface_lock.can_queue(state, "g1", SERIAL), (True, []))
        ok, waits = surface_lock.can_queue(state, "g2", SERIAL)
        self.assertFalse(ok)
        self.assertEqual(waits, ["web: g1 lands first"])
        self.assertFalse(surface_lock.can_queue(state, "g3", SERIAL)[0])

    def test_a_stack_is_one_landing_unit(self) -> None:
        state = state_with(
            g1={"order": 1, "stage": "SUBMIT", "surfaces": ["web"], "stack": "s1"},
            g2={"order": 2, "stage": "SUBMIT", "surfaces": ["web"], "stack": "s1"},
            g3={"order": 3, "stage": "SUBMIT", "surfaces": ["web"]},
        )
        self.assertEqual(surface_lock.can_queue(state, "g2", SERIAL), (True, []))
        self.assertEqual(
            surface_lock.can_queue(state, "g3", SERIAL)[1], ["web: stack:s1 lands first"]
        )
        lines = surface_lock.next_after_landing(state, bdlib.load_profile(), SERIAL)
        self.assertEqual(len(lines), 1)
        self.assertIn("stack:s1 is next", lines[0])

    def test_a_landed_holder_releases_the_surface(self) -> None:
        state = state_with(
            g1={"order": 1, "stage": "LANDED", "surfaces": ["web"]},
            g2={"order": 2, "stage": "SUBMIT", "surfaces": ["web"]},
        )
        self.assertTrue(surface_lock.can_queue(state, "g2", SERIAL)[0])

    def test_a_surface_that_is_not_serial_never_waits(self) -> None:
        state = state_with(
            g1={"order": 1, "stage": "SUBMIT", "surfaces": ["docs"]},
            g2={"order": 2, "stage": "SUBMIT", "surfaces": ["docs"]},
        )
        self.assertTrue(surface_lock.can_queue(state, "g2", SERIAL)[0])

    def test_stacking_on_a_parent_in_review_or_fix_is_refused(self) -> None:
        for stage, allowed in (("REVIEW", False), ("FIX", False), ("SUBMIT", True)):
            state = state_with(g1={"stage": stage}, g2={"stage": "BUILD"})
            self.assertEqual(surface_lock.can_stack(state, "g2", "g1")[0], allowed, stage)

    def test_next_after_landing_names_the_holder_and_the_regeneration(self) -> None:
        state = state_with(
            g1={"order": 1, "stage": "LANDED", "surfaces": ["web"]},
            g2={"order": 2, "stage": "SUBMIT", "surfaces": ["web"]},
        )
        lines = surface_lock.next_after_landing(state, bdlib.load_profile(), SERIAL)
        self.assertEqual(len(lines), 1)
        self.assertIn("web: g2 is next", lines[0])
        self.assertIn("pnpm -s build", lines[0])


class ClaimTest(TempDirTest):
    def test_the_coordinator_keeps_the_claim_and_gets_retry_advice_when_the_read_fails(
        self,
    ) -> None:
        _, clone = make_repo(self.root)
        run_dir = make_run(self.root)
        with bdlib.update_state(run_dir) as state:
            state["groups"]["g1"] = {"surfaces": ["fingerprint"]}
        argv = ["claim", str(run_dir), "g1", "--repo", str(clone), "--base", "main"]
        script = clone / "scripts/codex_parser_stamp.py"
        script.parent.mkdir()
        for program in (None, "print('partial'); raise SystemExit(1)", "print(' ')"):
            with self.subTest(program=program):
                if program:
                    script.write_text(program, encoding="utf-8")
                with (
                    contextlib.redirect_stderr(io.StringIO()) as err,
                    contextlib.redirect_stdout(io.StringIO()) as out,
                ):
                    self.assertEqual(surface_lock.main(argv), 2)
                self.assertEqual(out.getvalue(), "")
                self.assertIn("could not check the fingerprint claim", err.getvalue())
                self.assertIn("--repo", err.getvalue())
                self.assertEqual(
                    bdlib.read_state(run_dir)["groups"]["g1"]["surfaces"], ["fingerprint"]
                )

    def test_claim_records_the_surfaces_from_the_diff_and_flags_a_shared_one(self) -> None:
        _, clone = make_repo(self.root)
        worktree = add_worktree(clone, "b1", "p4/g2")
        commit(worktree, "scripts/codex_parser_stamp.py", "print('other.py')", "test: stamp")
        commit(worktree, "compass/skills/compass/SKILL.md", "# skill\n", "docs: skill")
        run_dir = make_run(self.root)
        with bdlib.update_state(run_dir) as state:
            state["groups"]["g1"] = {"order": 1, "stage": "BUILD", "surfaces": ["shipped_skill"]}
            state["groups"]["g2"] = {"order": 2, "stage": "BUILD"}
        argv = ["claim", str(run_dir), "g2", "--repo", str(worktree), "--base", "main"]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(surface_lock.main(argv), 0)
        self.assertIn("shares shipped_skill with g1", out.getvalue())
        self.assertEqual(bdlib.read_state(run_dir)["groups"]["g2"]["surfaces"], ["shipped_skill"])
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(surface_lock.main(["can-queue", str(run_dir), "g2"]), 1)
        self.assertIn("WAIT: shipped_skill: g1 lands first", out.getvalue())
