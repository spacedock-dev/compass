"""What a burndown may not do on the coordinator's word alone: grow its scope, skip a review, keep a
reviewer that misses blockers, move its own overrun stop, or call itself finished."""

from __future__ import annotations

import contextlib
import io
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".claude/skills/burndown/scripts"))
# `python3 -m unittest scripts.tests.<module>` from the repository root needs the support module.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bdlib
import checkpoint
import dispatch
import guards
import run_state
from bdlib import BurndownError

if TYPE_CHECKING:
    from tests.burndown_support import (
        TempDirTest,
        approved_run,
        fake_reading,
        make_run,
        move,
        profile,
        write_sample,
    )
else:
    from burndown_support import (
        TempDirTest,
        approved_run,
        fake_reading,
        make_run,
        move,
        profile,
        write_sample,
    )

TO_LANDED = ("BUILD", "REVIEW", "SUBMIT", "LANDED")


def run(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = run_state.main(list(argv))
    return code, out.getvalue()


def answer(run_dir: Path, kind: str) -> None:
    path = checkpoint.render(run_dir, kind, "test")
    guards.answer_path(path).write_text("ok", encoding="utf-8")


class ScopeTest(TempDirTest):
    def setUp(self) -> None:
        super().setUp()
        self.run_dir = approved_run(self.root, {"g1": [1, 2], "g2": [2, 3]})
        self.path = str(self.run_dir)

    def counts(self) -> dict[str, int]:
        return guards.counts(bdlib.read_state(self.run_dir))

    def test_the_scope_counts_itself_as_groups_are_reconciled(self) -> None:
        self.assertEqual((self.counts()["planned"], self.counts()["closed"]), (3, 0))
        move(self.run_dir, "g1", *TO_LANDED)
        self.assertEqual(self.counts()["closed"], 0)
        move(self.run_dir, "g1", "RECONCILED")
        # Issue 2 is also in g2, so only issue 1 is closed.
        self.assertEqual(self.counts()["closed"], 1)
        move(self.run_dir, "g2", *TO_LANDED, "RECONCILED")
        self.assertEqual((self.counts()["closed"], self.counts()["open"]), (3, 0))
        history = bdlib.read_state(self.run_dir)["scope"]["history"]
        self.assertEqual([p["closed"] for p in history], [0, 1, 3])

    def test_an_issue_a_group_only_part_finished_stays_open(self) -> None:
        run("group", self.path, "g1", "partial=1")
        move(self.run_dir, "g1", *TO_LANDED, "RECONCILED")
        self.assertEqual(self.counts()["closed"], 0)

    def test_nobody_can_type_a_count_in_after_approval(self) -> None:
        code, text = run("scope", self.path, "--closed", "3")
        self.assertEqual(code, 2)
        self.assertIn("counted from the groups", text)
        self.assertEqual(run("set", self.path, "scope.planned", "[9]")[0], 2)
        self.assertEqual(run("set", self.path, "groups.g1.issues", "[9]")[0], 2)

    def test_a_group_cannot_bring_in_an_issue_the_owner_never_approved(self) -> None:
        for argv in (
            ("group", self.path, "bA", "issues=9"),
            ("group", self.path, "g1", "issues=1,9"),
        ):
            code, text = run(*argv)
            self.assertEqual(code, 2)
            self.assertIn("#9", text)
        self.assertEqual(run("group", self.path, "bA", "tier=full")[0], 2)
        self.assertEqual(run("set", self.path, "groups.bA.stage", "APPROVED")[0], 2)
        self.assertNotIn("bA", bdlib.read_state(self.run_dir)["groups"])
        # Moving approved issues between groups is the coordinator's to do.
        self.assertEqual(run("group", self.path, "g3", "issues=3")[0], 0)

    def test_the_owner_can_add_an_issue_with_the_hours_it_takes(self) -> None:
        self.assertEqual(run("admit", self.path, "--issues", "9", "--owner", " ")[0], 2)
        code, _ = run("admit", self.path, "--issues", "9", "--owner", "yes, do 9", "--hours", "2")
        self.assertEqual(code, 0)
        self.assertEqual(run("group", self.path, "bA", "issues=9")[0], 0)
        self.assertEqual((self.counts()["filed_in"], self.counts()["open"]), (1, 4))
        self.assertEqual(guards.held_estimate(bdlib.read_state(self.run_dir)), 6)

    def test_adding_more_than_was_closed_raises_the_scope_alarm(self) -> None:
        guards.admit(self.run_dir, [9, 10], "yes to 9 and 10")
        state = bdlib.read_state(self.run_dir)
        self.assertEqual(checkpoint.scope_alarm(state)[0]["filed_in"], 2)
        guards.drop(self.run_dir, [9, 10], "no, leave them")
        self.assertEqual(self.counts()["filed_in"], 0)

    def test_dropping_needs_the_owner_and_a_dropped_issue_can_come_back(self) -> None:
        self.assertEqual(run("drop", self.path, "--issues", "3", "--owner", "")[0], 2)
        guards.drop(self.run_dir, [3], "not now")
        self.assertEqual(self.counts()["open"], 2)
        guards.admit(self.run_dir, [3], "do 3 after all")
        self.assertEqual((self.counts()["open"], self.counts()["filed_in"]), (3, 0))

    def test_what_the_scripts_keep_cannot_be_set_by_hand(self) -> None:
        for path in ("readiness", "first_estimate_hours", "admitted_hours", "groups", "groups.bA"):
            with self.subTest(path=path):
                self.assertEqual(run("set", self.path, path, "{}")[0], 2)

    def test_a_group_reopened_or_being_verified_is_not_done(self) -> None:
        move(self.run_dir, "g1", *TO_LANDED, "RECONCILED", "VERIFY")
        self.assertEqual(self.counts()["closed"], 0)
        move(self.run_dir, "g1", "CLOSEOUT")
        self.assertEqual(self.counts()["closed"], 1)
        move(self.run_dir, "g1", "STOPPED", "BUILD")
        self.assertEqual(self.counts()["closed"], 0)

    def test_a_stopped_group_closes_nothing(self) -> None:
        move(self.run_dir, "g1", *TO_LANDED, "RECONCILED", "STOPPED")
        self.assertEqual(self.counts()["closed"], 0)

    def test_issues_from_two_repositories_stay_apart(self) -> None:
        run_dir = make_run(self.root / "two")
        run("group", str(run_dir), "g1", "issues=o/a#12,o/b#12,DRC-12,12")
        run("approve", str(run_dir), "--accept-gaps", "fine")
        state = bdlib.read_state(run_dir)
        self.assertEqual(state["scope"]["planned"], [12, "DRC-12", "o/a#12", "o/b#12"])
        self.assertEqual(guards.shown(guards.in_scope(state)), "#12, DRC-12, o/a#12, o/b#12")

    def test_an_issue_somebody_put_on_the_board_is_named(self) -> None:
        code, text = run("refetch", self.path, "--open", "1,2,3,40", "--closed", "")
        self.assertEqual(code, 1)
        self.assertIn("#40", text)
        guards.drop(self.run_dir, [40], "leave 40 there")
        self.assertEqual(run("refetch", self.path, "--open", "1,2,3,40")[0], 0)


class ApprovalTest(TempDirTest):
    def test_a_target_with_gaps_waits_for_a_repair_or_the_owner(self) -> None:
        run_dir = make_run(self.root)
        run("group", str(run_dir), "g1", "issues=1")
        for readiness, words in (
            ({"errors": 4}, "4 gaps"),
            (None, "has not checked"),
            ({"errors": 0, "issues": [2]}, "did not read #1"),
        ):
            with bdlib.update_state(run_dir) as state:
                state["readiness"] = readiness
            code, text = run("approve", str(run_dir))
            self.assertEqual(code, 2)
            self.assertIn(words, text)
        self.assertEqual(run("approve", str(run_dir), "--accept-gaps", "fine as it is")[0], 0)

    def test_a_group_without_issues_cannot_be_approved(self) -> None:
        run_dir = make_run(self.root)
        run("group", str(run_dir), "g1", "tier=standard")
        code, text = run("approve", str(run_dir))
        self.assertEqual(code, 2)
        self.assertIn("names no issues", text)
        self.assertEqual(bdlib.read_state(run_dir)["stage"], "PLAN")

    def test_a_later_estimate_does_not_move_the_overrun_stop(self) -> None:
        run_dir = approved_run(self.root, {"g1": [1]}, estimate_hours=16)
        run("set", str(run_dir), "estimate_hours", "28")
        state = bdlib.read_state(run_dir)
        rows = checkpoint.stop_checklist(state, float(state["created"]) + 25 * 3600)
        fired = {name for name, fires, _ in rows if fires}
        self.assertIn("work past the estimate by half", fired)

    def test_an_estimate_saved_just_after_approval_is_the_first_one(self) -> None:
        run_dir = approved_run(self.root, {"g1": [1]}, estimate_hours=0)
        guards.admit(run_dir, [2], "add 2", hours=2)
        self.assertEqual(guards.held_estimate(bdlib.read_state(run_dir)), 0)
        run("set", str(run_dir), "estimate_hours", "10")
        run("set", str(run_dir), "estimate_hours", "30")
        self.assertEqual(guards.held_estimate(bdlib.read_state(run_dir)), 12)

    def test_the_midpoint_review_is_held_to_the_first_estimate_too(self) -> None:
        run_dir = approved_run(self.root, {"g1": [1], "g2": [2], "g3": [3]}, estimate_hours=4)
        run("set", str(run_dir), "estimate_hours", "40")
        state = bdlib.read_state(run_dir)
        self.assertIn("midpoint", checkpoint.due(state, float(state["created"]) + 2.5 * 3600))

    def test_a_run_approved_before_scope_was_frozen_can_be_finished(self) -> None:
        run_dir = make_run(self.root)
        for name, issue, stage in (("g1", 1, "CLOSEOUT"), ("g2", 2, "RECONCILED")):
            run("group", str(run_dir), name, f"issues={issue}")
            with bdlib.update_state(run_dir) as state:
                state["groups"][name].update(stage=stage, stage_since=1.0)
        with bdlib.update_state(run_dir) as state:
            state["stage"] = "CLOSEOUT"
            del state["readiness"]
        self.assertIn("run_state.py approve", run("finish", str(run_dir))[1])
        self.assertEqual(run("approve", str(run_dir))[0], 0)
        state = bdlib.read_state(run_dir)
        self.assertEqual((state["stage"], guards.counts(state)["closed"]), ("CLOSEOUT", 2))


class LandingReviewTest(TempDirTest):
    def setUp(self) -> None:
        super().setUp()
        self.run_dir = approved_run(self.root, {f"g{n}": [n] for n in range(1, 5)})

    def test_the_third_landing_holds_the_next_build_until_a_review_answers(self) -> None:
        move(self.run_dir, "g1", *TO_LANDED)
        move(self.run_dir, "g2", *TO_LANDED)
        self.assertIsNone(guards.build_refusal(bdlib.read_state(self.run_dir)))
        move(self.run_dir, "g3", *TO_LANDED)
        state = bdlib.read_state(self.run_dir)
        self.assertIn("landings:3", checkpoint.due(state, time.time()))
        self.assertIn("landings:3", str(guards.build_refusal(state)))
        prompt = checkpoint.render(self.run_dir, "landings", "third landing")
        state = bdlib.read_state(self.run_dir)
        self.assertIsNotNone(guards.build_refusal(state))
        self.assertEqual(guards.unanswered(state), ["landings:3"])
        guards.answer_path(prompt).write_text("fix the class", encoding="utf-8")
        self.assertIsNone(guards.build_refusal(bdlib.read_state(self.run_dir)))

    def test_the_sixth_landing_owes_another_review_that_covers_the_third(self) -> None:
        run_dir = approved_run(self.root / "six", {f"g{n}": [n] for n in range(1, 8)})
        for n in range(1, 7):
            move(run_dir, f"g{n}", *TO_LANDED)
            if n == 3:
                with bdlib.update_state(run_dir) as state:
                    state["checkpoints"].setdefault("announced", []).append("landings:3")
        owed = checkpoint.pending(bdlib.read_state(run_dir), time.time())
        self.assertIn("landings:6", owed)
        self.assertNotIn("landings:3", owed)
        answer(run_dir, "landings")
        self.assertIsNone(guards.build_refusal(bdlib.read_state(run_dir)))

    def test_only_builds_wait_for_the_review(self) -> None:
        for name in ("g1", "g2", "g3"):
            move(self.run_dir, name, *TO_LANDED)
        for kind, refused in (("build", True), ("fix", False), ("lens", False)):
            with self.subTest(kind=kind):
                self.assertEqual("landings:3" in self.reserve(kind), refused)

    def test_a_job_that_cannot_be_counted_is_refused(self) -> None:
        self.assertIn("needs --group", self.reserve("lens", group=None))
        self.assertIn("needs --group", self.reserve("arbiter", group=None))
        self.assertIn("not an approved group", self.reserve("build", group="issue99"))

    def test_a_dropped_reviewer_is_refused_a_review(self) -> None:
        with bdlib.update_state(self.run_dir) as state:
            for n in (1, 2):
                state["jobs"][f"a{n}"] = lens(f"g{n}", "m", "GO", cli="codex")
                state["jobs"][f"b{n}"] = lens(f"g{n}", "other", "NO-GO", 1)
        self.assertIn("missed 2", self.reserve("lens"))

    def reserve(self, kind: str, group: str | None = "g4") -> str:
        """The refusal, or nothing when the job got its slot."""
        write_sample(self.run_dir)
        args = dispatch.build_parser().parse_args(
            [
                "launch",
                str(self.run_dir),
                "--kind",
                kind,
                "--cli",
                "codex",
                "--label",
                f"x-{kind}",
                "--worktree",
                str(self.root),
                "--model",
                "m",
            ]
        )
        original = bdlib.system_reading
        bdlib.system_reading = fake_reading
        try:
            args.group = group
            dispatch.reserve(self.run_dir, args, profile(), str(self.root / kind))
        except BurndownError as error:
            return str(error)
        else:
            return ""
        finally:
            bdlib.system_reading = original


def lens(
    group: str, model: str, verdict: str, reproduced: int = 0, cli: str = "x"
) -> dict[str, Any]:
    job = {"kind": "lens", "group": group, "cli": cli, "model": model, "verdict": verdict}
    return {**job, "findings": {"reproduced": reproduced}}


class ReviewerTest(TempDirTest):
    def test_a_reviewer_is_dropped_after_two_confirmed_misses(self) -> None:
        jobs = {
            "a1": lens("g1", "sharp", "NO-GO", 1),
            "b1": lens("g1", "blunt", "GO-SF"),
            "a2": lens("g2", "sharp", "NO-GO", 1),
            "b2": lens("g2", "blunt", "GO"),
            "arb": {"kind": "arbiter", "group": "g2", "verdict": "GO"},
        }
        # The arbiter refuted g2's blocker, so passing it was right.
        self.assertEqual(guards.reviewer_records({"jobs": jobs})["x:blunt"]["missed"], 1)
        jobs["arb"]["verdict"] = "NO-GO"
        self.assertEqual(list(guards.dropped_reviewers({"jobs": jobs})), ["x:blunt"])
        self.assertIn("missed 2", str(guards.lens_refusal({"jobs": jobs}, "x", "blunt")))
        self.assertIsNone(guards.lens_refusal({"jobs": jobs}, "x", "sharp"))

    def test_a_reviewer_that_catches_as_much_as_it_misses_stays(self) -> None:
        jobs: dict[str, Any] = {}
        for n, verdict in enumerate(("NO-GO", "NO-GO", "GO", "GO")):
            jobs[f"a{n}"] = lens(f"g{n}", "fair", verdict, int(verdict == "NO-GO"))
            jobs[f"b{n}"] = {"kind": "arbiter", "group": f"g{n}", "verdict": "NO-GO"}
        self.assertEqual(guards.dropped_reviewers({"jobs": jobs}), {})

    def test_a_blocker_that_was_refuted_is_not_a_catch(self) -> None:
        jobs = {"a": lens("g1", "wild", "NO-GO"), "b": lens("g1", "sharp", "NO-GO", 1)}
        self.assertEqual(guards.reviewer_records({"jobs": jobs})["x:wild"]["caught"], 1)
        jobs["a"]["findings"]["refuted"] = 1
        records = guards.reviewer_records({"jobs": jobs})
        self.assertEqual(records["x:wild"], {"caught": 0, "missed": 0})


class HandBackTest(TempDirTest):
    def test_a_review_with_its_verdict_recorded_is_not_waiting_to_be_read(self) -> None:
        ended = {"state": "exited"}
        jobs = {
            "arb": {**ended, "kind": "arbiter"},
            "build": {**ended, "kind": "build"},
            "read": {**lens("g1", "m", "GO"), **ended},
        }
        self.assertEqual(checkpoint.unread_handbacks({"jobs": jobs}), ["arb", "build"])


class FinishTest(TempDirTest):
    def test_a_run_is_not_finished_until_nothing_is_left(self) -> None:
        run_dir = approved_run(self.root, {"g1": [1], "g2": [2]})
        path = str(run_dir)
        bdlib.ledger(run_dir, "created", "worktree", "/wt/g1")
        self.assertIn("groups not reconciled: g1, g2", run("finish", path)[1])
        for group in ("g1", "g2"):
            move(run_dir, group, *TO_LANDED, "RECONCILED")
        self.assertIn("closeout", checkpoint.due(bdlib.read_state(run_dir), time.time()))
        text = run("finish", path)[1]
        for needle in ("no tracker refetch", "closeout", "docs marker", "/wt/g1"):
            self.assertIn(needle, text)
        run("refetch", path, "--open", "2,7", "--closed", "1")
        text = run("finish", path)[1]
        self.assertIn("in scope and open: #2", text)
        self.assertIn("never approved: #7", text)
        run("refetch", path, "--closed", "1,2")
        checkpoint.render(run_dir, "closeout", "done")
        self.assertIn("closeout", run("finish", path)[1])
        answer(run_dir, "closeout")
        run("set", path, "docs_marker", "1950")
        bdlib.ledger(run_dir, "removed", "worktree", "/wt/g1")
        self.assertEqual(run("finish", path), (0, "finished\n"))
        run("report", path)
        self.assertIn("Finished: yes", (run_dir / "HANDOFF.md").read_text(encoding="utf-8"))
        self.assertEqual(run("set", path, "finished", "1")[0], 2)

    def finishable(self, count: int = 1) -> Path:
        """A run with nothing left to do; each test takes one thing away."""
        run_dir = approved_run(self.root, {f"g{n}": [n] for n in range(1, count + 1)})
        for n in range(1, count + 1):
            move(run_dir, f"g{n}", *TO_LANDED, "RECONCILED")
            if n % guards.LANDINGS_PER_REVIEW == 0:
                answer(run_dir, "landings")
        run("refetch", str(run_dir), "--closed", ",".join(str(n) for n in range(1, count + 1)))
        answer(run_dir, "closeout")
        run("set", str(run_dir), "docs_marker", "none")
        self.assertEqual(self.left(run_dir), "")
        return run_dir

    def left(self, run_dir: Path) -> str:
        state = bdlib.read_state(run_dir)
        return "\n".join(guards.unfinished(run_dir, state, checkpoint.pending(state, time.time())))

    def test_each_loose_end_holds_the_finish(self) -> None:
        run_dir = self.finishable(count=3)
        good = bdlib.read_state(run_dir)
        later = time.time() + 60

        def running(state: dict[str, Any]) -> None:
            state["jobs"]["j"] = {"kind": "build", "state": "running"}

        def corrected(state: dict[str, Any]) -> None:
            state["owner_corrections"] = ["c1"]

        def unread(state: dict[str, Any]) -> None:
            state["scope"]["tracker"]["closed"] = [1, 2]

        def verifying(state: dict[str, Any]) -> None:
            state["groups"]["g1"].pop("reconciled_at")

        def moved_later(state: dict[str, Any]) -> None:
            state["groups"]["g1"]["reconciled_at"] = later

        def unreviewed(state: dict[str, Any]) -> None:
            kept = [r for r in state["checkpoints"]["rendered"] if r["kind"] != "landings"]
            state["checkpoints"]["rendered"] = kept

        def rendered_only(state: dict[str, Any]) -> None:
            record = {"kind": "event", "key": "event:x", "path": str(self.root / "none.md"), "t": 1}
            state["checkpoints"]["rendered"].append(record)

        for change, words in (
            (running, "jobs still running: j"),
            (corrected, "event:owner-correction:c1"),
            (unread, "missing from the refetch: #3"),
            (verifying, "not reconciled: g1"),
            (moved_later, "no tracker refetch since"),
            (moved_later, "no answered closeout checkpoint since"),
            (unreviewed, "landings:3"),
            (rendered_only, "event:x"),
        ):
            with self.subTest(change=change.__name__, words=words):
                with bdlib.update_state(run_dir) as state:
                    change(state)
                self.assertIn(words, self.left(run_dir))
                with bdlib.update_state(run_dir) as state:
                    state.clear()
                    state.update(good)

    def test_a_run_nobody_approved_cannot_finish(self) -> None:
        self.assertIn("no approved scope", run("finish", str(make_run(self.root)))[1])
