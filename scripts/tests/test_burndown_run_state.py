"""Run state round-trips through its scripts: init, set, events, the ledger, scope points, lens
verdicts, the generated HANDOFF.md and status page, the resumable watcher and the checkpoints."""

from __future__ import annotations

import contextlib
import io
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".claude/skills/burndown/scripts"))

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
        run("set", str(self.run_dir), "groups.g1", '{"stage": "BUILD"}')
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
        self.assertEqual(out, "")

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
            "g1": {"fix_rounds": 2, "lens_rounds": 2, "ci_red": {"abc": 2}},
        }
        state["jobs"] = {"arb-g1": {"kind": "arbiter", "verdict": "NO-GO"}}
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
