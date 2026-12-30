"""Run state round-trips through its scripts: init, set, events, the ledger, scope points, lens
verdicts, the generated HANDOFF.md and status page, the resumable watcher and the checkpoints."""

from __future__ import annotations

import contextlib
import io
import os
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".claude/skills/burndown/scripts"))
# `python3 -m unittest scripts.tests.<module>` from the repository root needs the support module.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bdlib
import checkpoint
import run_state

if TYPE_CHECKING:
    from tests.burndown_support import TempDirTest, make_run
else:
    from burndown_support import TempDirTest, make_run


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = run_state.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class InitTest(TempDirTest):
    def test_init_creates_the_run_files_and_copies_the_templates(self) -> None:
        run_dir = make_run(self.root)
        for name in ("state.json", "events.jsonl", "HANDOFF.md", "status.html"):
            self.assertTrue((run_dir / name).is_file(), name)
        for sub in ("logs", "out", "exit", "prompts", "checkpoints"):
            self.assertTrue((run_dir / sub).is_dir(), sub)
        self.assertTrue((run_dir / "templates" / "builder.md").is_file())
        state = bdlib.read_state(run_dir)
        self.assertEqual(state["stage"], "PLAN")
        self.assertEqual(state["target"]["tracker"], "github")

    def test_a_second_init_on_the_same_directory_is_refused(self) -> None:
        run_dir = make_run(self.root)
        code, _, err = run("init", str(run_dir), "--target", "x", "--tracker", "github")
        self.assertEqual(code, 2)
        self.assertIn("already holds a run", err)


class SetAndEventTest(TempDirTest):
    def setUp(self) -> None:
        super().setUp()
        self.run_dir = make_run(self.root)

    def test_i_see_unknown_after_clearing_either_allowance_or_saving_invalid_minutes(self) -> None:
        directory = str(self.run_dir)
        cases = {
            "clearfix": ("review_minutes=80", "fix_minutes=null"),
            "clearreview": ("review_minutes=null",),
            "small": ("review_minutes=30", "fix_minutes=60"),
            "empty": ("review_minutes=90", "fix_minutes="),
            "half": ("review_minutes=90",),
            "otherhalf": ("fix_minutes=60",),
            "negative": ("review_minutes=90", "fix_minutes=-1"),
            "boolean": ("review_minutes=90", "fix_minutes=true"),
        }
        for number, (name, fields) in enumerate(cases.items(), 1):
            run("group", directory, name, f"issues={number}")
            if name.startswith("clear"):
                code, _, err = run("group", directory, name, "review_minutes=90", "fix_minutes=60")
                self.assertEqual(code, 0, err)
            code, _, err = run("group", directory, name, "tier=standard", *fields)
            self.assertEqual(code, 0, err)
        run("approve", directory)
        for name in cases:
            for stage in ("BUILD", "REVIEW"):
                code, _, err = run("set", directory, f"groups.{name}.stage", stage)
                self.assertEqual(code, 0, err)
        _, status = run_state.report(self.run_dir)
        page = status.read_text(encoding="utf-8")
        for name in cases:
            with self.subTest(group=name):
                row = page.split(f"<tr><td>{name}</td>")[1].split("</tr>")[0]
                self.assertIn("<td>REVIEW</td><td>unknown</td>", row)

    def test_i_see_the_approved_fix_allowance_after_resuming_review_and_fix(self) -> None:
        directory = str(self.run_dir)
        for tier, total, fix in (
            ("standard", 90, 60),
            ("full-adversarial", 120, 50),
            ("self-verify", 0, 0),
        ):
            code, _, err = run(
                "group",
                directory,
                tier,
                "issues=12",
                f"tier={tier}",
                f"review_minutes={total}",
                f"fix_minutes={fix}",
            )
            self.assertEqual(code, 0, err)
        run("group", directory, "legacy", "tier=standard", "issues=13")
        run("approve", directory)
        for stage in ("BUILD", "REVIEW", "FIX"):
            for group in ("standard", "full-adversarial"):
                code, _, err = run("set", directory, f"groups.{group}.stage", stage)
                self.assertEqual(code, 0, err)
            if stage == "BUILD":
                continue
            _, status = run_state.report(self.run_dir)
            page = status.read_text(encoding="utf-8")
            groups = page.split("<h2>Groups</h2>")[1].split("</table>")[0]
            self.assertIn("<th>Review budget</th>", groups)
            for group, expected in (
                ("standard", "90 min including 60 min for fixes"),
                ("full-adversarial", "120 min including 50 min for fixes"),
                ("self-verify", "0 min including 0 min for fixes"),
                ("legacy", "unknown"),
            ):
                row = groups.split(f"<tr><td>{group}</td>")[1].split("</tr>")[0]
                self.assertIn(f"<td>{expected}</td>", row)
                if group in ("standard", "full-adversarial"):
                    self.assertIn(f"<td>{stage}</td>", row)

    def test_set_and_get_round_trip_json_and_plain_values(self) -> None:
        run("set", str(self.run_dir), "tracker_ids.status_comments.12", "987654")
        run("set", str(self.run_dir), "rulings.12", "Can't tell is safe")
        run("set", str(self.run_dir), "owner_corrections", "freeze", "--append")
        state = bdlib.read_state(self.run_dir)
        self.assertEqual(state["tracker_ids"]["status_comments"]["12"], 987654)
        self.assertEqual(state["rulings"]["12"], "Can't tell is safe")
        self.assertEqual(state["owner_corrections"], ["freeze"])
        code, out, _ = run("get", str(self.run_dir), "rulings.12")
        self.assertEqual(code, 0)
        self.assertIn("Can't tell is safe", out)

    def test_a_group_moves_only_along_the_state_machine(self) -> None:
        run("set", str(self.run_dir), "groups.g1", '{"stage": "PLAN", "order": 1}')
        for stage in ("APPROVED", "BUILD", "REVIEW", "FIX", "FIX"):
            code, _, err = run("set", str(self.run_dir), "groups.g1.stage", stage)
            self.assertEqual(code, 0, err)
        code, _, err = run("set", str(self.run_dir), "groups.g1.stage", "PLAN")
        self.assertEqual(code, 2)
        self.assertIn("FIX", err)
        group = bdlib.read_state(self.run_dir)["groups"]["g1"]
        self.assertEqual(group["fix_rounds"], 2)
        self.assertEqual(group["lens_rounds"], 1)
        stages = [
            e for e in bdlib.read_jsonl(self.run_dir / "events.jsonl") if e["type"] == "stage"
        ]
        self.assertEqual([e["stage"] for e in stages][-2:], ["FIX", "FIX"])

    def test_a_second_lens_round_on_one_group_is_flagged(self) -> None:
        with bdlib.update_state(self.run_dir) as state:
            state["groups"]["g1"] = {"stage": "BUILD"}
        run("set", str(self.run_dir), "groups.g1.stage", "REVIEW")
        with bdlib.update_state(self.run_dir) as state:
            state["groups"]["g1"]["stage"] = "BUILD"
        _, _, err = run("set", str(self.run_dir), "groups.g1.stage", "REVIEW")
        self.assertIn("lens round", err)

    def test_events_are_numbered_in_order(self) -> None:
        for index in range(3):
            run("event", str(self.run_dir), "note", f"n={index}", "who=coordinator")
        events = bdlib.read_jsonl(self.run_dir / "events.jsonl")
        seqs = [e["seq"] for e in events]
        self.assertEqual(seqs, sorted(seqs))
        self.assertEqual(len(set(seqs)), len(seqs))
        self.assertEqual(events[-1]["n"], 2)

    def test_the_ledger_tracks_what_is_still_open(self) -> None:
        run("ledger", str(self.run_dir), "created", "branch", "p4/g1", "pr=12")
        run("ledger", str(self.run_dir), "created", "port", "4801")
        run("ledger", str(self.run_dir), "removed", "port", "4801")
        items = bdlib.ledger_open_items(self.run_dir)
        self.assertEqual([(i["kind"], i["id"]) for i in items], [("branch", "p4/g1")])

    def test_a_scope_point_carries_forward_the_counts_it_does_not_name(self) -> None:
        run("scope", str(self.run_dir), "--planned", "7", "--open", "7")
        run("scope", str(self.run_dir), "--closed", "2", "--open", "5")
        history = bdlib.read_state(self.run_dir)["scope"]["history"]
        self.assertEqual(history[-1]["planned"], 7)
        self.assertEqual(history[-1]["closed"], 2)
        self.assertEqual(history[-1]["filed_in"], 0)


class ReportTest(TempDirTest):
    def setUp(self) -> None:
        super().setUp()
        self.run_dir = make_run(self.root)
        with bdlib.update_state(self.run_dir) as state:
            state["groups"]["g1"] = {"stage": "BUILD", "issues": [12, 13], "order": 1}
            state["groups"]["g2"] = {"stage": "PLAN", "issues": [14], "order": 2}
            state["blocked"] = {"14": "waits on a ruling"}
            state["jobs"]["build-g1"] = {
                "kind": "build",
                "cli": "codex",
                "model": "codex-model",
                "state": "running",
                "started_at": time.time() - 600,
                "rss_kb": 2048,
                "weight": 1,
            }
            for job_id, model, verdict, counts in (
                ("lens-g0-a", "codex-model", "NO-GO", {"blocking": 2, "reproduced": 1}),
                ("lens-g0-b", "agy-model", "GO", {"blocking": 0, "reproduced": 0}),
            ):
                cli = model.split("-")[0]
                state["jobs"][job_id] = {
                    "kind": "lens",
                    "cli": cli,
                    "model": model,
                    "state": "exited",
                }
                state["jobs"][job_id]["verdict"] = verdict
                state["jobs"][job_id]["findings"] = counts
        run("scope", str(self.run_dir), "--planned", "3", "--open", "3")
        run("scope", str(self.run_dir), "--closed", "1", "--open", "2")

    def test_handoff_names_every_group_job_and_blocker(self) -> None:
        handoff, _ = run_state.report(self.run_dir)
        text = handoff.read_text(encoding="utf-8")
        for needle in ("g1", "BUILD", "g2", "build-g1", "waits on a ruling", "run_state.py watch"):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)

    def test_the_status_page_refreshes_itself_and_draws_scope_over_time(self) -> None:
        _, status = run_state.report(self.run_dir)
        html = status.read_text(encoding="utf-8")
        self.assertIn('http-equiv="refresh"', html)
        self.assertIn("<svg", html)
        self.assertIn("build-g1", html)
        self.assertIn("Lens precision", html)

    def test_lens_precision_counts_no_go_and_reproduction_per_model(self) -> None:
        rows = run_state.lens_precision(bdlib.read_state(self.run_dir))
        table = {row["model"]: row for row in rows}
        self.assertEqual(table["codex:codex-model"]["nogo"], 1)
        self.assertEqual(table["codex:codex-model"]["reproduced"], 1)
        self.assertEqual(table["codex:codex-model"]["blocking"], 2)
        self.assertEqual(table["agy:agy-model"]["nogo"], 0)

    def test_lens_result_refuses_an_unknown_verdict(self) -> None:
        code, _, err = run("lens-result", str(self.run_dir), "lens-g0-a", "--verdict", "MAYBE")
        self.assertEqual(code, 2)
        self.assertIn("verdict", err)


class WatchTest(TempDirTest):
    def test_a_rearmed_watcher_resumes_after_the_last_event_it_printed(self) -> None:
        run_dir = make_run(self.root)
        run("event", str(run_dir), "first")
        _, out, _ = run(
            "watch", str(run_dir), "--name", "t", "--max-seconds", "0", "--poll", "0.01"
        )
        self.assertIn("first", out)
        self.assertIn("init", out)
        run("event", str(run_dir), "second")
        _, out, _ = run(
            "watch", str(run_dir), "--name", "t", "--max-seconds", "0", "--poll", "0.01"
        )
        self.assertIn("second", out)
        self.assertNotIn("first", out)
        _, out, _ = run(
            "watch", str(run_dir), "--name", "t", "--max-seconds", "0", "--poll", "0.01"
        )
        self.assertEqual(out.splitlines(), [out.splitlines()[0]])
        self.assertIn("[watch] exited; re-arm now, before replying", out)
        self.assertIn(f"watch {run_dir} --name t", out)

    def test_status_says_so_when_no_watcher_has_polled_while_jobs_are_live(self) -> None:
        run_dir = make_run(self.root)
        now = time.time()
        with bdlib.update_state(run_dir) as state:
            state["jobs"]["build-g1"] = {"state": "running", "weight": 1}

        def status(at: float) -> str:
            return checkpoint.status_text(bdlib.read_state(run_dir), run_dir, at)

        self.assertIn("WATCHER NOT ARMED: no watcher has run", status(now))
        run("watch", str(run_dir), "--max-seconds", "0")
        self.assertNotIn("WATCHER NOT ARMED", status(now))
        # The 2026-12-05 shape: the watcher exited and nobody re-armed it.
        later = now + checkpoint.WATCHER_STALE_S + 120
        self.assertIn("WATCHER NOT ARMED: no watcher for 32 min", status(later))
        self.assertIn(f"watch {run_dir} --name {run_state.WATCH_NAME}", status(later))
        # Re-arming clears it, and a run with nothing live does not nag.
        cursor = run_dir / f"watch-{run_state.WATCH_NAME}.cursor"
        os.utime(cursor, (later, later))
        self.assertNotIn("WATCHER NOT ARMED", status(later))
        with bdlib.update_state(run_dir) as state:
            state["jobs"]["build-g1"]["state"] = "exited"
        self.assertNotIn("WATCHER NOT ARMED", status(later + 7200))

    def test_a_half_written_event_waits_for_its_newline(self) -> None:
        run_dir = make_run(self.root)
        run("watch", str(run_dir), "--name", "t", "--max-seconds", "0")
        with (run_dir / "events.jsonl").open("a") as handle:
            handle.write('{"seq": 99, "type": "partial"')
        _, out, _ = run("watch", str(run_dir), "--name", "t", "--max-seconds", "0")
        self.assertNotIn("partial", out)
        with (run_dir / "events.jsonl").open("a") as handle:
            handle.write("}\n")
        _, out, _ = run("watch", str(run_dir), "--name", "t", "--max-seconds", "0")
        self.assertIn("partial", out)


class CheckpointTest(TempDirTest):
    def setUp(self) -> None:
        super().setUp()
        self.run_dir = make_run(self.root, estimate_hours=4)

    def test_the_plan_critic_is_due_once_the_plan_is_approved(self) -> None:
        state = bdlib.read_state(self.run_dir)
        self.assertNotIn("plan-critic", checkpoint.due(state, time.time()))
        state["stage"] = "APPROVED"
        self.assertIn("plan-critic", checkpoint.due(state, time.time()))
        state["checkpoints"]["announced"] = ["plan-critic"]
        self.assertNotIn("plan-critic", checkpoint.due(state, time.time()))

    def test_the_midpoint_is_due_at_half_the_scope_or_half_the_estimate(self) -> None:
        state = bdlib.read_state(self.run_dir)
        state["stage"] = "APPROVED"
        state["scope"]["history"] = [{"t": 0, "planned": 6, "filed_in": 0, "closed": 3}]
        self.assertIn("midpoint", checkpoint.due(state, float(state["created"])))
        state["scope"]["history"] = [{"t": 0, "planned": 6, "filed_in": 0, "closed": 1}]
        self.assertNotIn("midpoint", checkpoint.due(state, float(state["created"]) + 60))
        self.assertIn("midpoint", checkpoint.due(state, float(state["created"]) + 2.1 * 3600))

    def test_events_that_call_for_a_checkpoint(self) -> None:
        state = bdlib.read_state(self.run_dir)
        state["groups"] = {"g1": {"fix_rounds": 2, "ci_red": {"abcdef1234567": 2}}}
        state["owner_corrections"] = ["scope-balloon"]
        due = checkpoint.due(state, time.time())
        self.assertIn("event:second-fix-round:g1", due)
        self.assertIn("event:ci-red-twice:g1:abcdef1234", due)
        self.assertIn("event:owner-correction:scope-balloon", due)

    def test_scope_filed_faster_than_closed_raises_one_alarm(self) -> None:
        state = bdlib.read_state(self.run_dir)
        state["scope"]["history"] = [
            {"planned": 4, "filed_in": 0, "closed": 0},
            {"planned": 4, "filed_in": 3, "closed": 1},
        ]
        alarms = checkpoint.scope_alarm(state)
        self.assertEqual(alarms, [{"filed_in": 3, "closed": 1, "points": 1}])
        self.assertEqual(checkpoint.scope_alarm(state), [])

    def test_the_stop_checklist_fires_on_each_rule(self) -> None:
        state = bdlib.read_state(self.run_dir)
        state["created"] = time.time() - 7 * 3600
        state["groups"] = {
            "g1": {"fix_rounds": 2, "lens_rounds": 2, "ci_red": {"abc": 2}, "tier": "full"},
            "g2": {"tier": "two-lens"},
            "g3": {"tier": "full-adversarial"},
        }
        state["jobs"] = {
            "arb-g1": {"kind": "arbiter", "group": "g1", "verdict": "NO-GO"},
            "arb-g2": {"kind": "arbiter", "group": "g2", "verdict": "NO-GO"},
            "arb-g3": {"kind": "arbiter", "group": "g3", "verdict": "NO-GO"},
        }
        fired = {name for name, fires, _ in checkpoint.stop_checklist(state, time.time()) if fires}
        self.assertEqual(
            fired,
            {
                "CI red twice on one head",
                "second fix round with no named user-visible regression",
                "more than one lens round on a PR",
                "work past the estimate by half",
                "full-adversarial arbiter said NO-GO",
            },
        )
        arbiter = [
            row for row in checkpoint.stop_checklist(state, time.time()) if "arbiter" in row[0]
        ]
        self.assertEqual(arbiter[0][2], "arb-g1, arb-g3")
        state["groups"]["g1"]["regression_named"] = True
        fired = {name for name, fires, _ in checkpoint.stop_checklist(state, time.time()) if fires}
        self.assertNotIn("second fix round with no named user-visible regression", fired)

    def test_render_fills_the_template_for_a_fresh_subagent(self) -> None:
        path = checkpoint.render(self.run_dir, "midpoint", "half the scope closed")
        text = path.read_text(encoding="utf-8")
        self.assertIn("Checkpoint: midpoint", text)
        self.assertIn(str(self.run_dir), text)
        self.assertIn("half the scope closed", text)
        self.assertNotIn("{{", text)

    def test_a_skill_change_records_whether_it_fits_the_budget(self) -> None:
        size = (bdlib.SKILL_DIR / "SKILL.md").stat().st_size
        fits = checkpoint.propose(self.run_dir, "SKILL.md", "shorter stop list", -100)
        grows = checkpoint.propose(self.run_dir, "SKILL.md", "new section", 5000 - size + 1)
        self.assertTrue(fits["within_budget"])
        self.assertFalse(grows["within_budget"])
        records = bdlib.read_jsonl(self.run_dir / "skill-changes.jsonl")
        self.assertEqual(len(records), 2)

    def test_status_names_what_can_start_and_what_is_frozen(self) -> None:
        with bdlib.update_state(self.run_dir) as state:
            state["groups"] = {"g1": {"stage": "APPROVED"}, "g2": {"stage": "REVIEW"}}
        text = checkpoint.status_text(bdlib.read_state(self.run_dir), self.run_dir, time.time())
        self.assertIn("Groups that can start: g1", text)
        self.assertIn("Frozen for review (no rebase, restack or stack on top): g2", text)
        self.assertIn("Stop checklist:", text)


class ResumeFieldsTest(TempDirTest):
    """What a resumed coordinator needs is written by commands, not by hand."""

    def setUp(self) -> None:
        super().setUp()
        self.run_dir = make_run(self.root, estimate_hours=0)
        self.path = str(self.run_dir)

    def test_groups_carry_their_plan_and_resume_fields(self) -> None:
        code, _, _ = run("group", self.path, "g1", "issues=[12,13]", "tier=two-lens", "order=1")
        self.assertEqual(code, 0)
        run("group", self.path, "g1", "branch=p1/g1", "worktree=/wt/g1", "base=origin/main")
        run("group", self.path, "g1", "pr=1301", "head=abc1234", "next=watch CI")
        run("group", self.path, "g1", "blocked_on=owner ruling on copy")
        group = bdlib.read_state(self.run_dir)["groups"]["g1"]
        self.assertEqual(group["issues"], [12, 13])
        self.assertEqual((group["pr"], group["head"], group["stage"]), (1301, "abc1234", "PLAN"))
        code, _, err = run("group", self.path, "g1", "stage=BUILD")
        self.assertEqual(code, 2)
        self.assertIn("unknown group fields", err)
        run("report", self.path)
        handoff = (self.run_dir / "HANDOFF.md").read_text(encoding="utf-8")
        for text in ("p1/g1", "/wt/g1", "origin/main", "abc1234", "watch CI", "owner ruling"):
            self.assertIn(text, handoff)
        status = (self.run_dir / "status.html").read_text(encoding="utf-8")
        self.assertIn("1301", status)
        self.assertIn("watch CI", status)

    def test_i_can_name_a_groups_issues_as_a_comma_list_or_a_single_number(self) -> None:
        # 2026-12-23: `issues=1882,1884` was stored as a string and `issues=1886` as an int, and
        # `report` then crashed on the int and split the string into characters.
        for raw, expected in (
            ("1882,1884", [1882, 1884]),
            ("1886", [1886]),
            ("#1880, #1881", [1880, 1881]),
            ("[12,13]", [12, 13]),
        ):
            code, _, err = run("group", self.path, "g1", f"issues={raw}")
            self.assertEqual(code, 0, err)
            self.assertEqual(bdlib.read_state(self.run_dir)["groups"]["g1"]["issues"], expected)
        code, _, err = run("group", self.path, "g1", "issues=12,abc")
        self.assertEqual(code, 2)
        self.assertIn("issues", err)

    def test_i_can_read_the_report_of_a_run_that_stored_issues_as_text_or_a_number(self) -> None:
        with bdlib.update_state(self.run_dir) as state:
            state["groups"]["bA"] = {"stage": "BUILD", "issues": "1882,1884,1888"}
            state["groups"]["bC"] = {"stage": "BUILD", "issues": 1886}
        code, _, err = run("report", self.path)
        self.assertEqual(code, 0, err)
        handoff = (self.run_dir / "HANDOFF.md").read_text(encoding="utf-8")
        self.assertIn("| bA | 1882 1884 1888 |", handoff)
        self.assertIn("| bC | 1886 |", handoff)
        status = (self.run_dir / "status.html").read_text(encoding="utf-8")
        self.assertIn("<td>1882 1884 1888</td>", status)
        self.assertIn("<td>1886</td>", status)

    def test_a_group_walks_the_whole_stage_sequence(self) -> None:
        run("group", self.path, "g1", "tier=two-lens", "issues=12")
        code, out, _ = run("approve", self.path)
        self.assertEqual((code, out.strip()), (0, "approved: g1"))
        self.assertEqual(bdlib.read_state(self.run_dir)["stage"], "APPROVED")
        sequence = ["UNDERSTAND", "BUILD", "REVIEW", "FIX", "SUBMIT", "QUEUED"]
        sequence += ["LANDED", "RECONCILED", "VERIFY", "CLOSEOUT"]
        for stage in sequence:
            code, _, err = run("set", self.path, "groups.g1.stage", stage)
            self.assertEqual(code, 0, f"{stage}: {err}")
        code, _, err = run("set", self.path, "groups.g1.stage", "BUILD")
        self.assertEqual(code, 2)
        self.assertIn("cannot move from CLOSEOUT", err)

    def test_owner_waits_come_out_of_the_work_time(self) -> None:
        state = bdlib.read_state(self.run_dir)
        created = float(state["created"])
        run_state.owner_wait(self.run_dir, "start", "plan approval", now=created + 600)
        state = bdlib.read_state(self.run_dir)
        self.assertAlmostEqual(bdlib.work_seconds(state, created + 4200), 600, delta=1)
        run_state.owner_wait(self.run_dir, "stop", "", now=created + 4200)
        state = bdlib.read_state(self.run_dir)
        self.assertAlmostEqual(bdlib.work_seconds(state, created + 4800), 1200, delta=1)
        state["stage"] = "APPROVED"
        state["estimate_hours"] = 1
        state["checkpoints"]["announced"] = ["plan-critic"]
        self.assertNotIn("midpoint", checkpoint.due(state, created + 4800))
        self.assertIn("midpoint", checkpoint.due(state, created + 3600 + 1900))
        code, _, err = run("wait", self.path, "stop")
        self.assertEqual(code, 2)
        self.assertIn("no wait is open", err)

    def test_an_owner_correction_makes_a_checkpoint_due_until_it_is_rendered(self) -> None:
        code, out, _ = run("correction", self.path, "keep the stack together")
        self.assertEqual((code, out.strip()), (0, "c1"))
        state = bdlib.read_state(self.run_dir)
        self.assertIn("event:owner-correction:c1", checkpoint.due(state, time.time()))
        with bdlib.update_state(self.run_dir) as fresh:
            fresh["checkpoints"]["announced"] = ["event:owner-correction:c1"]
        state = bdlib.read_state(self.run_dir)
        self.assertEqual(run_state.due_unrendered(state), ["event:owner-correction:c1"])
        run("report", self.path)
        self.assertIn("event:owner-correction:c1", (self.run_dir / "HANDOFF.md").read_text())
        checkpoint.render(
            self.run_dir, "event", "owner correction", key="event:owner-correction:c1"
        )
        self.assertEqual(run_state.due_unrendered(bdlib.read_state(self.run_dir)), [])

    def test_an_owner_ruling_is_counted_apart_from_corrections_and_raises_no_checkpoint(
        self,
    ) -> None:
        code, out, _ = run("ruling", self.path, "Can't tell is the safe answer", "--issue", "12")
        self.assertEqual((code, out.strip()), (0, "12"))
        self.assertEqual(
            run("ruling", self.path, "a second ruling on 12", "--issue", "12")[1], "12-2\n"
        )
        self.assertEqual(run("ruling", self.path, "freeze the scope")[1], "r1\n")
        run("correction", self.path, "that PR was not mergeable")
        state = bdlib.read_state(self.run_dir)
        self.assertEqual(
            state["rulings"],
            {
                "12": "Can't tell is the safe answer",
                "12-2": "a second ruling on 12",
                "r1": "freeze the scope",
            },
        )
        self.assertEqual(state["owner_corrections"], ["c1"])
        self.assertEqual(run_state.owner_counts(state), {"rulings": 3, "corrections": 1})
        due = checkpoint.due(state, time.time())
        self.assertEqual([k for k in due if "owner-correction" in k], ["event:owner-correction:c1"])
        events = [e["type"] for e in bdlib.read_jsonl(self.run_dir / "events.jsonl")]
        self.assertEqual(events.count("owner_ruling"), 3)
        run("report", self.path)
        handoff = (self.run_dir / "HANDOFF.md").read_text(encoding="utf-8")
        self.assertIn("- Owner rulings: 3. Owner corrections: 1.", handoff)
        self.assertIn("- r1: freeze the scope", handoff)
        status = (self.run_dir / "status.html").read_text(encoding="utf-8")
        self.assertIn("Owner rulings 3, corrections 1.", status)

    def test_a_ruling_on_an_older_run_that_kept_a_list_appends_to_it(self) -> None:
        with bdlib.update_state(self.run_dir) as state:
            state["rulings"] = ["an older ruling"]
        self.assertEqual(run("ruling", self.path, "a newer one")[1], "r2\n")
        self.assertEqual(
            bdlib.read_state(self.run_dir)["rulings"], ["an older ruling", "a newer one"]
        )

    def test_the_announced_key_clears_with_or_without_its_kind_prefix(self) -> None:
        for _ in range(3):
            run("correction", self.path, "a correction")
        with bdlib.update_state(self.run_dir) as fresh:
            fresh["checkpoints"]["announced"] = [f"event:owner-correction:c{n}" for n in (1, 2, 3)]
        # c1 verbatim; c2 as announced without `event:`, the 2026-12-05 shape, through the CLI.
        checkpoint.render(self.run_dir, "event", "", key="event:owner-correction:c1")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = checkpoint.main(["render", self.path, "event", "--key", "owner-correction:c2"])
        self.assertEqual(code, 0, err.getvalue())
        state = bdlib.read_state(self.run_dir)
        self.assertEqual(run_state.due_unrendered(state), ["event:owner-correction:c3"])
        status = checkpoint.status_text(state, self.run_dir, time.time())
        self.assertIn("Checkpoints due: event:owner-correction:c3\n", status)
        rendered = state["checkpoints"]["rendered"]
        self.assertEqual(rendered[-1]["key"], "event:owner-correction:c2")
        # A record written before the fix, with the bare key, still clears its announcement.
        with bdlib.update_state(self.run_dir) as fresh:
            fresh["checkpoints"]["rendered"].append({"kind": "event", "key": "owner-correction:c3"})
        self.assertEqual(run_state.due_unrendered(bdlib.read_state(self.run_dir)), [])

    def test_the_handoff_names_the_watcher_the_skill_uses(self) -> None:
        run("report", self.path)
        handoff = (self.run_dir / "HANDOFF.md").read_text(encoding="utf-8")
        self.assertIn(f"--name {run_state.WATCH_NAME}", handoff)
        skill = (bdlib.SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn(f"--name {run_state.WATCH_NAME}", skill)

    def test_lens_and_arbiter_verdicts_take_the_written_label(self) -> None:
        with bdlib.update_state(self.run_dir) as state:
            state["jobs"]["lens-g1-a"] = {"kind": "lens", "cli": "codex", "model": "m"}
            state["jobs"]["arb-g1"] = {"kind": "arbiter", "group": "g1"}
            state["jobs"]["build-g1"] = {"kind": "build"}
        code, _, err = run("lens-result", self.path, "lens-g1-a", "--verdict", "GO with should-fix")
        self.assertEqual(code, 0, err)
        run("lens-result", self.path, "arb-g1", "--verdict", "NO-GO")
        jobs = bdlib.read_state(self.run_dir)["jobs"]
        self.assertEqual(
            (jobs["lens-g1-a"]["verdict"], jobs["arb-g1"]["verdict"]), ("GO-SF", "NO-GO")
        )
        code, _, err = run("lens-result", self.path, "build-g1", "--verdict", "GO")
        self.assertEqual(code, 2)


class EventSequenceTest(TempDirTest):
    def test_numbering_continues_after_an_event_longer_than_the_read_window(self) -> None:
        run_dir = make_run(self.root)
        before = bdlib.append_event(run_dir, "small")["seq"]
        bdlib.append_event(run_dir, "large", text="x" * 70_000)
        self.assertEqual(bdlib.append_event(run_dir, "after")["seq"], before + 2)
        seqs = [e["seq"] for e in bdlib.read_jsonl(run_dir / "events.jsonl")]
        self.assertEqual(seqs, list(range(1, len(seqs) + 1)))
