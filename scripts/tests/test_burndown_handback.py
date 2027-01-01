"""`check_handback.py` refuses a builder hand-back that is not ready for review, and blocks on a
failure the builder put down to load when it names a module the branch touches."""

from __future__ import annotations

import contextlib
import io
import sys
from pathlib import Path
from typing import TYPE_CHECKING

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".claude/skills/burndown/scripts"))
# `python3 -m unittest scripts.tests.<module>` from the repository root needs the support module.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bdlib
import check_handback

if TYPE_CHECKING:
    from tests.burndown_support import TempDirTest, add_worktree, commit, make_repo, make_run
else:
    from burndown_support import TempDirTest, add_worktree, commit, make_repo, make_run

CLEAN = "Head abc1234.\n\n## Unexplained failures\n\nNone.\n"


class AssessTest(TempDirTest):
    def test_none_passes(self) -> None:
        self.assertTrue(check_handback.assess(CLEAN, ["src/config.py"]).ok)

    def test_a_missing_section_refuses(self) -> None:
        verdict = check_handback.assess("All green.\n", [])
        self.assertFalse(verdict.ok)
        self.assertIn("Unexplained failures", verdict.reasons[0])

    def test_an_inline_bold_section_is_found(self) -> None:
        self.assertTrue(check_handback.assess("**Unexplained failures:** none\n", []).ok)

    def test_a_failure_in_a_touched_module_refuses(self) -> None:
        text = "## Unexplained failures\n\n- test_config.ThresholdTest fails once in four\n"
        verdict = check_handback.assess(text, ["compass/skills/compass/compass_runtime/config.py"])
        self.assertFalse(verdict.ok)
        self.assertIn("config", verdict.reasons[0])

    def test_a_failure_outside_the_change_only_warns(self) -> None:
        text = "## Unexplained failures\n\n- test_quota socket read timed out\n"
        verdict = check_handback.assess(text, ["frontend/src/board/Card.tsx"])
        self.assertTrue(verdict.ok)
        self.assertIn("test_quota", verdict.warnings[0])

    def test_a_load_excuse_naming_a_touched_module_refuses_anywhere_in_the_text(self) -> None:
        # The sentence that let a real regression through: the builder blamed local load for a
        # failure in the module the branch rewrote.
        text = (
            "Full suite: 1 failure, test_summary_source declared checks lost under local load.\n"
            "\n## Unexplained failures\n\nNone.\n"
        )
        touched = ["compass/skills/compass/compass_runtime/plan/summary_source.py"]
        verdict = check_handback.assess(text, touched)
        self.assertFalse(verdict.ok)
        self.assertIn("summary_source", verdict.reasons[0])

    def test_a_load_excuse_outside_the_change_passes(self) -> None:
        text = "test_http_api flaked under load on a port bind.\n\n## Unexplained failures\nNone\n"
        self.assertTrue(check_handback.assess(text, ["frontend/src/board/Card.tsx"]).ok)

    def test_a_list_of_modules_rerun_alone_is_not_a_load_excuse(self) -> None:
        # 2026-12-23: two hand-backs with no failures were refused because a module they reran
        # one at a time is called test_harness_contention.
        touched = [
            "compass/skills/compass/compass_runtime/history.py",
            "compass/skills/compass/tests/test_harness_records.py",
            "compass/skills/compass/tests/test_harness_contention.py",
        ]
        for line in (
            "Rerun alone: - harness_contention, harness_matrix, harness_records, history",
            "Modules run alone: `test_harness_contention`, `test_history`, `test_records`",
            "Ran test_history alone under no load: 41 tests, OK.",
            "Reran test_history alone to rule out contention: 41 tests, OK.",
            "test_harness_contention failed against my first draft; fixed in the second commit.",
        ):
            with self.subTest(line=line):
                text = f"## Suites\n\n{line}\n\n## Unexplained failures\n\nNone.\n"
                verdict = check_handback.assess(text, touched)
                self.assertTrue(verdict.ok, verdict.reasons)

    def test_a_failure_blamed_on_load_or_a_retry_in_a_touched_module_still_refuses(self) -> None:
        touched = ["compass/skills/compass/compass_runtime/history.py"]
        for line in (
            "test_history failed once in the full run, put down to contention.",
            "test_history timed out under load; it passed alone.",
            "test_history.HistoryTest passed only on retry.",
            "test_history is flaky on this machine.",
            "test_history failed under load/contention.",
            "A `TimeoutError` in test_history, put down to local load.",
            "test_history did not pass under load.",
            "test_history: the port was already in use, contention.",
        ):
            with self.subTest(line=line):
                text = f"{line}\n\n## Unexplained failures\n\nNone.\n"
                verdict = check_handback.assess(text, touched)
                self.assertFalse(verdict.ok, line)
                self.assertIn("history", verdict.reasons[0])

    def test_saying_nothing_passed_on_retry_is_not_a_load_excuse(self) -> None:
        # 2026-12-31: a clean hand-back was refused for the sentence that says it had no flakes.
        touched = ["compass/skills/compass/compass_runtime/history.py"]
        for line in (
            "test_history: 41 tests, OK, 2 expected failures. Nothing passed only on retry.",
            "test_history: 41 tests, OK; no test passed on retry",
            "test_history: 41 tests, OK (none passed only on retry).",
        ):
            with self.subTest(line=line):
                text = f"{line}\n\n## Unexplained failures\n\nNone.\n"
                verdict = check_handback.assess(text, touched)
                self.assertTrue(verdict.ok, verdict.reasons)

    def test_a_named_exception_to_no_retries_still_refuses(self) -> None:
        touched = ["compass/skills/compass/compass_runtime/history.py"]
        for line in (
            "Nothing passed only on retry except test_history.",
            "Nothing passed only on retry, apart from test_history.",
            "Nothing passed only on retry: test_history.",
            "Nothing passed only on retry. test_history flaked under load.",
            "Nothing passed only on retry. test_history passed only on retry in the second run.",
        ):
            with self.subTest(line=line):
                text = f"{line}\n\n## Unexplained failures\n\nNone.\n"
                self.assertFalse(check_handback.assess(text, touched).ok, line)

    def test_a_timing_test_name_alone_is_not_a_load_excuse(self) -> None:
        text = "Added test_timing_bounds for summary_source.\n\n## Unexplained failures\nNone\n"
        self.assertTrue(check_handback.assess(text, ["plan/summary_source.py"]).ok)

    def test_module_names_cover_test_and_story_forms(self) -> None:
        names = check_handback.module_names(
            ["a/test_cards.py", "b/Board.stories.tsx", "c/x.test.ts"]
        )
        self.assertTrue({"cards", "test_cards", "Board", "x"} <= names)


class CheckTest(TempDirTest):
    def setUp(self) -> None:
        super().setUp()
        _, self.clone = make_repo(self.root)
        self.worktree = add_worktree(self.clone, "b1", "p4/g1")
        self.handback = self.root / "handback.md"

    def write(self, head: str, extra: str = "") -> None:
        self.handback.write_text(f"Head {head[:10]}.\n{extra}\n## Unexplained failures\nNone\n")

    def test_a_branch_with_no_commits_refuses(self) -> None:
        self.write(bdlib.git(self.worktree, "rev-parse", "HEAD"))
        reasons = check_handback.check(self.handback, self.worktree, "main").reasons
        self.assertTrue(any("no commits beyond" in r for r in reasons), reasons)

    def test_a_good_hand_back_passes(self) -> None:
        head = commit(self.worktree, "feature.py", "x = 1\n", "feat: x")
        self.write(head)
        verdict = check_handback.check(self.handback, self.worktree, "main")
        self.assertTrue(verdict.ok, verdict.reasons)

    def test_a_stale_head_refuses(self) -> None:
        old = commit(self.worktree, "feature.py", "x = 1\n", "feat: x")
        commit(self.worktree, "feature.py", "x = 2\n", "fix: x")
        self.write(old)
        reasons = check_handback.check(self.handback, self.worktree, "main").reasons
        self.assertTrue(any("branch head" in r for r in reasons), reasons)

    def test_an_untracked_file_refuses(self) -> None:
        head = commit(self.worktree, "feature.py", "x = 1\n", "feat: x")
        (self.worktree / "notes.md").write_text("scratch\n", encoding="utf-8")
        self.write(head)
        reasons = check_handback.check(self.handback, self.worktree, "main").reasons
        self.assertTrue(any("not clean" in r for r in reasons), reasons)

    def test_a_missing_file_refuses(self) -> None:
        verdict = check_handback.check(self.root / "absent.md", self.worktree, "main")
        self.assertFalse(verdict.ok)

    def test_the_cli_records_the_result_on_the_job_and_as_an_event(self) -> None:
        run_dir = make_run(self.root)
        with bdlib.update_state(run_dir) as state:
            state.setdefault("jobs", {})["build-g1"] = {"state": "exited"}
        head = commit(self.worktree, "feature.py", "x = 1\n", "feat: x")
        self.write(head, "Full suite: test_feature flaked under load.")
        argv = [str(self.handback), "--worktree", str(self.worktree), "--base", "main"]
        argv += ["--run-dir", str(run_dir), "--job", "build-g1"]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = check_handback.main(argv)
        self.assertEqual(code, 1)
        self.assertIn("REFUSED", out.getvalue())
        self.assertEqual(
            bdlib.read_state(run_dir)["jobs"]["build-g1"]["handback_checked"], "refused"
        )
        events = [
            e for e in bdlib.read_jsonl(run_dir / "events.jsonl") if e["type"] == "handback_check"
        ]
        self.assertEqual(events[-1]["job"], "build-g1")
        self.assertFalse(events[-1]["ok"])
