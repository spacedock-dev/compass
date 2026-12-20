"""`surface_lock.py` admits one pull request at a time on each serial surface, in plan order,
refuses to stack on a parent still in review, and names who rebases after a landing."""

from __future__ import annotations

import contextlib
import io
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar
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


def state_with(**groups: dict[str, Any]) -> dict[str, Any]:
    return {"groups": groups}


class CompassProfileTest(TempDirTest):
    def setUp(self) -> None:
        super().setUp()
        self.enterContext(mock.patch.dict(os.environ, {"BURNDOWN_PROFILE": "compass"}))


class ClassifyTest(CompassProfileTest):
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
                        "fingerprint_sources": ["other.py"],
                    },
                    ready={
                        "stage": "SUBMIT",
                        "order": 2,
                        "surfaces": found,
                        "fingerprint_sources": sorted(set(paths) & {"parser.py"}),
                    },
                )
                self.assertEqual(surface_lock.can_queue(state, "ready", serial)[0], expected)
                self.assertFalse(
                    surface_lock.can_queue(state, "ready", [*serial, "fingerprint"])[0]
                )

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


class QueueOrderTest(CompassProfileTest):
    # One path on each serial surface; a surface the profile adds without a path here fails below.
    PATHS: ClassVar[dict[str, str]] = {
        "web": "frontend/page.ts",
        "shipped_skill": "compass/skills/compass/SKILL.md",
        "config": "compass/skills/compass/compass_runtime/config.py",
        "flaky_ledger": "docs/flaky-tests.md",
    }

    def setUp(self) -> None:
        super().setUp()
        self.profile = bdlib.load_profile()
        self.serial = self.profile["surfaces"]["serial"]

    def test_i_wait_for_the_earlier_group_on_each_serial_surface(self) -> None:
        self.assertCountEqual(self.PATHS, self.serial)
        run_dir = make_run(self.root)
        for surface, path in self.PATHS.items():
            with self.subTest(surface=surface):
                # A shared fingerprint would make config wait even without its serial rule.
                found = surface_lock.classify([path], self.profile, [])
                with bdlib.update_state(run_dir) as state:
                    state["groups"] = {
                        "first": {"order": 1, "stage": "REVIEW", "surfaces": found},
                        "ready": {"order": 2, "stage": "SUBMIT", "surfaces": found},
                    }
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(surface_lock.main(["can-queue", str(run_dir), "ready"]), 1)
                self.assertEqual(out.getvalue().strip(), f"WAIT: {surface}: first lands first")

    def test_every_serial_surface_waits_whatever_profile_the_environment_names(self) -> None:
        with mock.patch.dict(os.environ, {"BURNDOWN_PROFILE": "paseo-plugins"}):
            compass = bdlib.load_profile(bdlib.profile_path("compass"))
        serial = compass["surfaces"]["serial"]
        state = state_with(
            first={"order": 1, "stage": "SUBMIT", "surfaces": serial},
            next_group={"order": 2, "stage": "SUBMIT", "surfaces": serial},
        )
        allowed, waits = surface_lock.can_queue(state, "next_group", serial)
        self.assertFalse(allowed)
        self.assertCountEqual(waits, [f"{surface}: first lands first" for surface in serial])

    def test_the_first_group_in_plan_order_on_a_surface_queues_and_the_next_waits(self) -> None:
        state = state_with(
            g1={"order": 1, "stage": "SUBMIT", "surfaces": ["web"]},
            g2={"order": 2, "stage": "SUBMIT", "surfaces": ["web", "config"]},
            g3={"order": 3, "stage": "SUBMIT", "surfaces": ["config"]},
        )
        self.assertEqual(surface_lock.can_queue(state, "g1", self.serial), (True, []))
        ok, waits = surface_lock.can_queue(state, "g2", self.serial)
        self.assertFalse(ok)
        self.assertEqual(waits, ["web: g1 lands first"])
        self.assertFalse(surface_lock.can_queue(state, "g3", self.serial)[0])

    def test_a_stack_is_one_landing_unit(self) -> None:
        state = state_with(
            g1={"order": 1, "stage": "SUBMIT", "surfaces": ["web"], "stack": "s1"},
            g2={"order": 2, "stage": "SUBMIT", "surfaces": ["web"], "stack": "s1"},
            g3={"order": 3, "stage": "SUBMIT", "surfaces": ["web"]},
        )
        self.assertEqual(surface_lock.can_queue(state, "g2", self.serial), (True, []))
        self.assertEqual(
            surface_lock.can_queue(state, "g3", self.serial)[1], ["web: stack:s1 lands first"]
        )
        lines = surface_lock.next_after_landing(state, self.profile, self.serial)
        self.assertEqual(len(lines), 1)
        self.assertIn("stack:s1 is next", lines[0])

    def test_all_layers_wait_for_a_shared_source_until_the_other_unit_lands(self) -> None:
        state = state_with(
            first={
                "order": 1,
                "stage": "REVIEW",
                "surfaces": ["fingerprint"],
                "fingerprint_sources": ["io.py"],
            },
            lower={"order": 2, "stage": "SUBMIT", "stack": "a"},
            upper={
                "order": 3,
                "stage": "SUBMIT",
                "stack": "a",
                "surfaces": ["fingerprint"],
                "fingerprint_sources": ["io.py"],
            },
        )
        serial = bdlib.load_profile()["surfaces"]["serial"]
        self.assertFalse(surface_lock.can_queue(state, "lower", serial)[0])
        state["groups"]["first"]["stage"] = "LANDED"
        self.assertTrue(surface_lock.can_queue(state, "lower", serial)[0])
        state["groups"]["upper"]["stage"] = "LANDED"
        state["groups"]["first"]["stage"] = "REVIEW"
        self.assertTrue(surface_lock.can_queue(state, "lower", serial)[0])

    def test_a_landed_holder_releases_the_surface(self) -> None:
        state = state_with(
            g1={"order": 1, "stage": "LANDED", "surfaces": ["web"]},
            g2={"order": 2, "stage": "SUBMIT", "surfaces": ["web"]},
        )
        self.assertTrue(surface_lock.can_queue(state, "g2", self.serial)[0])

    def test_a_surface_that_is_not_serial_never_waits(self) -> None:
        state = state_with(
            g1={"order": 1, "stage": "SUBMIT", "surfaces": ["docs"]},
            g2={"order": 2, "stage": "SUBMIT", "surfaces": ["docs"]},
        )
        self.assertTrue(surface_lock.can_queue(state, "g2", self.serial)[0])

    def test_stacking_on_a_parent_in_review_or_fix_is_refused(self) -> None:
        for stage, allowed in (("REVIEW", False), ("FIX", False), ("SUBMIT", True)):
            state = state_with(g1={"stage": stage}, g2={"stage": "BUILD"})
            self.assertEqual(surface_lock.can_stack(state, "g2", "g1")[0], allowed, stage)

    def test_next_after_landing_names_the_holder_and_the_regeneration(self) -> None:
        state = state_with(
            g1={"order": 1, "stage": "LANDED", "surfaces": ["web"]},
            g2={"order": 2, "stage": "SUBMIT", "surfaces": ["web"]},
        )
        lines = surface_lock.next_after_landing(state, self.profile, self.serial)
        self.assertEqual(len(lines), 1)
        self.assertIn("web: g2 is next", lines[0])
        self.assertIn("pnpm -s build", lines[0])


class ClaimTest(CompassProfileTest):
    def test_i_wait_for_shared_parser_sources_but_can_pass_a_shared_stamp(self) -> None:
        run_dir = make_run(self.root)
        with bdlib.update_state(run_dir) as state:
            state["groups"] = {
                "first": {"order": 1, "stage": "REVIEW", "stack": "a"},
                "ready": {"order": 2, "stage": "SUBMIT"},
            }

        def claim(group: str, *paths: str) -> str:
            with (
                mock.patch.object(surface_lock, "changed_paths", return_value=paths),
                mock.patch.object(
                    surface_lock, "stamp_files", return_value=["io.py", "records.py"]
                ),
                contextlib.redirect_stdout(io.StringIO()) as out,
            ):
                self.assertEqual(surface_lock.main(["claim", str(run_dir), group]), 0)
            return out.getvalue()

        def queue(group: str) -> tuple[int, str]:
            with contextlib.redirect_stdout(io.StringIO()) as out:
                status = surface_lock.main(["can-queue", str(run_dir), group])
            return status, out.getvalue().strip()

        stamp = "scripts/codex_case_source_compat.py"
        claim("ready", stamp, "io.py")
        self.assertIn("shares fingerprint with ready", claim("first", stamp, "io.py"))
        self.assertEqual(queue("ready"), (1, "WAIT: fingerprint: stack:a lands first"))
        self.assertEqual(queue("first"), (0, "QUEUE"))
        self.assertNotIn("shares", claim("ready", stamp, "records.py"))
        saved = bdlib.read_state(run_dir)["groups"]["ready"]
        self.assertEqual(saved["fingerprint_sources"], ["records.py"])
        self.assertEqual(
            bdlib.read_jsonl(run_dir / bdlib.EVENTS)[-1]["fingerprint_sources"], ["records.py"]
        )
        self.assertEqual(queue("ready"), (0, "QUEUE"))
        with bdlib.update_state(run_dir) as state:
            del state["groups"]["first"]["fingerprint_sources"]
        self.assertEqual(queue("ready")[0], 1)
        self.assertNotIn("shares", claim("ready", stamp))
        self.assertEqual(queue("ready"), (0, "QUEUE"))
        with bdlib.update_state(run_dir) as state:
            del state["groups"]["ready"]["fingerprint_sources"]
        claim("first", stamp, "io.py")
        self.assertEqual(queue("ready")[0], 1)
        claim("first", stamp)
        self.assertEqual(queue("ready"), (0, "QUEUE"))
        claim("ready", "io.py")
        claim("ready", "README.md")
        self.assertNotIn("fingerprint_sources", bdlib.read_state(run_dir)["groups"]["ready"])

    def test_the_coordinator_keeps_the_claim_and_gets_retry_advice_when_the_read_fails(
        self,
    ) -> None:
        run_dir = make_run(self.root)
        previous = {"surfaces": ["fingerprint"], "fingerprint_sources": ["io.py"]}
        with bdlib.update_state(run_dir) as state:
            state["groups"]["g1"] = previous
        argv = ["claim", str(run_dir), "g1", "--repo", str(self.root), "--base", "main"]

        def assert_refused() -> None:
            with (
                mock.patch.object(surface_lock, "changed_paths", return_value=[]),
                contextlib.redirect_stderr(io.StringIO()) as err,
                contextlib.redirect_stdout(io.StringIO()) as out,
            ):
                try:
                    self.assertEqual(surface_lock.main(argv), 2)
                except (UnicodeDecodeError, OSError) as error:
                    self.fail(f"claim leaked {error!r} instead of returning retry advice")
            self.assertEqual(out.getvalue(), "")
            self.assertIn("could not check the fingerprint claim", err.getvalue())
            self.assertIn("--repo", err.getvalue())
            self.assertEqual(bdlib.read_state(run_dir)["groups"]["g1"], previous)

        script = self.root / "scripts/codex_parser_stamp.py"
        script.parent.mkdir()
        (self.root / "io.py").touch()
        # Python 3.12 raises RuntimeError resolving a symlink loop; later versions do not.
        (self.root / "loop").symlink_to("loop")
        for program in (
            None,
            "pass",
            "print('io.py'); raise SystemExit(1)",
            "print('loop')",
            "print('../outside.py')",
            "print('could not read file inventory')",
            "print('io.py'); print('missing.py')",
            "print('scripts')",
            "print('./io.py')",
            "print(' io.py ')",
            "print('scripts/../io.py')",
            f"print({str(self.root / 'io.py')!r})",
            "print('partial'); raise SystemExit(1)",
            "print(' ')",
            "import sys; sys.stdout.buffer.write(bytes([255]))",
        ):
            with self.subTest(program=program):
                if program:
                    script.write_text(program, encoding="utf-8")
                assert_refused()
        with mock.patch("subprocess.run", side_effect=OSError):
            assert_refused()

    def test_a_checkout_reached_through_a_symlink_still_lists_its_fingerprint(self) -> None:
        real = self.root / "real"
        (real / "scripts").mkdir(parents=True)
        (real / "io.py").touch()
        (real / "scripts/codex_parser_stamp.py").write_text("print('io.py')", encoding="utf-8")
        alias = self.root / "alias"
        alias.symlink_to(real, target_is_directory=True)
        profile = {"surfaces": {"fingerprint_command": ["scripts/codex_parser_stamp.py"]}}
        self.assertEqual(surface_lock.stamp_files(alias, profile), ["io.py"])

    def test_claim_records_the_surfaces_from_the_diff_and_flags_a_shared_one(self) -> None:
        _, clone = make_repo(self.root)
        worktree = add_worktree(clone, "b1", "p4/g2")
        (worktree / "other file.py").touch()
        commit(worktree, "scripts/codex_parser_stamp.py", "print('other file.py')", "test: stamp")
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
