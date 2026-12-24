"""Dispatch admits a job only when the machine and the slot budget allow it, starts it sandboxed
with its prompt on stdin and no tokens, and reroutes or resumes it on the right CLI. Fake system
readings and fake `codex` and `claude` executables stand in for the real ones."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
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
        write_fake_system,
        write_sample,
    )

PROFILE = bdlib.load_profile()


def running(weight: float, worktree: str = "/elsewhere") -> dict[str, Any]:
    return {"state": "running", "weight": weight, "worktree": worktree}


class AdmitTest(unittest.TestCase):
    def admit(
        self, jobs: dict[str, Any], kind: str = "build", cli: str = "codex", **reading: Any
    ) -> dispatch.Decision:
        return dispatch.admit(
            {"jobs": jobs}, fake_reading(**reading), PROFILE, kind, cli, "/wt/new", 100.0
        )

    def test_a_healthy_machine_with_free_slots_admits_a_builder(self) -> None:
        decision = self.admit({})
        self.assertTrue(decision.ok, decision.reasons)
        self.assertEqual(decision.weight, 1)

    def test_nothing_heavy_starts_below_thirty_percent_free_memory(self) -> None:
        decision = self.admit({}, free_pct=29)
        self.assertFalse(decision.ok)
        self.assertIn("free memory 29%", decision.reasons[0])

    def test_unreadable_memory_refuses_rather_than_guessing(self) -> None:
        self.assertFalse(self.admit({}, free_pct=None).ok)

    def test_growing_swap_refuses(self) -> None:
        decision = dispatch.admit(
            {"jobs": {}}, fake_reading(swap_used_mb=900), PROFILE, "build", "codex", None, 400
        )
        self.assertFalse(decision.ok)
        self.assertIn("swap grew", decision.reasons[0])

    def test_unreadable_swap_or_no_recent_sample_refuses(self) -> None:
        self.assertFalse(self.admit({}, swap_used_mb=None).ok)
        missing = dispatch.admit(
            {"jobs": {}}, fake_reading(), PROFILE, "build", "codex", None, dispatch.NO_SAMPLE
        )
        self.assertEqual(missing.reasons, [dispatch.NO_SAMPLE])

    def test_an_unreadable_load_refuses(self) -> None:
        decision = self.admit({}, load1=bdlib.UNREADABLE_LOAD)
        self.assertFalse(decision.ok)
        self.assertIn("load", decision.reasons[0])

    def test_last_swap_needs_a_fresh_sample_with_a_reading(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            self.assertEqual(dispatch.last_swap(run_dir, time.time()), dispatch.NO_SAMPLE)
            write_sample(run_dir, age_s=600)
            self.assertEqual(dispatch.last_swap(run_dir, time.time()), dispatch.NO_SAMPLE)
            write_sample(run_dir, swap_used_mb=None)
            self.assertIsInstance(dispatch.last_swap(run_dir, time.time()), str)
            write_sample(run_dir, swap_used_mb=250)
            self.assertEqual(dispatch.last_swap(run_dir, time.time()), 250.0)

    def test_foreign_load_alone_does_not_refuse_while_memory_is_healthy(self) -> None:
        # 2026-12-14: Spotlight and a browser held load at 16.9 on ten cores, swap 0 MB, 89% free.
        decision = dispatch.admit(
            {"jobs": {}},
            fake_reading(load1=16.9, cores=10, free_pct=89, swap_used_mb=0),
            PROFILE,
            "lens",
            "codex",
            None,
            0.0,
        )
        self.assertTrue(decision.ok, decision.reasons)

    def test_load_above_one_and_a_half_per_core_refuses_under_memory_pressure(self) -> None:
        short = self.admit({}, load1=16.9, cores=10, free_pct=25)
        self.assertFalse(short.ok)
        self.assertIn("load 16.9 > 15.0 under memory pressure", short.reasons)
        growing = dispatch.admit(
            {"jobs": {}},
            fake_reading(load1=16.9, swap_used_mb=900),
            PROFILE,
            "build",
            "codex",
            None,
            400,
        )
        self.assertIn("load 16.9 > 15.0 under memory pressure", growing.reasons)
        self.assertEqual(
            self.admit({}, load1=14, cores=10, free_pct=25).reasons, ["free memory 25% < 30%"]
        )

    def test_load_above_the_hard_ceiling_refuses_even_with_healthy_memory(self) -> None:
        over = self.admit({}, load1=31, cores=10)
        self.assertFalse(over.ok)
        self.assertEqual(over.reasons, ["load 31.0 > hard ceiling 30.0"])
        self.assertTrue(self.admit({}, load1=29, cores=10).ok)

    def test_three_weighted_slots_with_an_agy_lens_as_half_below_load_fifteen(self) -> None:
        two = {"a": running(1), "b": running(1)}
        self.assertTrue(self.admit(two).ok)
        three = {**two, "c": running(1)}
        self.assertFalse(self.admit(three).ok)
        two_and_half = {**two, "c": running(0.5)}
        self.assertTrue(self.admit(two_and_half, kind="lens", cli="agy").ok)
        self.assertFalse(self.admit(two_and_half, kind="lens", cli="codex").ok)
        busy = self.admit(two_and_half, kind="lens", cli="agy", load1=15)
        self.assertEqual(busy.weight, 1)
        self.assertFalse(busy.ok)

    def test_planning_jobs_take_no_slot(self) -> None:
        full = {"a": running(1), "b": running(1), "c": running(1)}
        self.assertTrue(self.admit(full, kind="plan").ok)

    def test_a_second_job_in_the_same_worktree_is_refused(self) -> None:
        jobs = {"build-g1": running(1, str(Path("/wt/new").resolve()))}
        decision = self.admit(jobs, kind="lens")
        self.assertFalse(decision.ok)
        self.assertIn("build-g1", decision.reasons[-1])


class BuildCommandTest(unittest.TestCase):
    def build(
        self, cli: str, kind: str = "build", resume: str | None = None, effort: str = "medium"
    ) -> dispatch.Plan:
        return dispatch.build_command(
            cli,
            kind=kind,
            model="m",
            effort=effort,
            worktree="/wt",
            prompt="/run/prompts/p.md",
            output="/run/out/p.md",
            log="/run/logs/p.log",
            run_dir=Path("/run"),
            profile=PROFILE,
            resume_session=resume,
        )

    def test_codex_reads_its_prompt_from_stdin_inside_the_sandbox(self) -> None:
        plan = self.build("codex")
        self.assertEqual(plan.argv[:2], ["codex", "exec"])
        self.assertEqual(plan.argv[-1], "-")
        self.assertEqual(plan.stdin, "/run/prompts/p.md")
        for arg in PROFILE["codex_args"]:
            self.assertIn(arg, plan.argv)
        self.assertNotIn("danger-full-access", " ".join(plan.argv))
        self.assertIn("-C", plan.argv)

    def test_a_codex_or_claude_launch_without_an_effort_is_refused_before_it_starts(self) -> None:
        # Codex exits at config load on an empty model_reasoning_effort, after admission.
        for cli in ("codex", "claude"):
            with self.subTest(cli=cli), self.assertRaises(bdlib.BurndownError):
                self.build(cli, effort="")

    def test_a_codex_resume_keeps_the_session_and_grants_the_run_directory(self) -> None:
        plan = self.build("codex", resume="0199aaaa-0000-0000-0000-000000000000")
        self.assertEqual(plan.argv[:4], ["codex", "exec", "resume", plan.argv[3]])
        self.assertIn('sandbox_workspace_write.writable_roots=["/run"]', plan.argv)
        self.assertNotIn("-C", plan.argv)
        self.assertEqual(plan.argv[-1], "-")

    def test_codex_shells_get_the_run_marker_and_lock_whatever_the_user_config(self) -> None:
        for plan in (self.build("codex"), self.build("codex", resume="0199aaaa")):
            self.assertIn('shell_environment_policy.set.BURNDOWN_RUN_DIR="/run"', plan.argv)
            self.assertIn(
                'shell_environment_policy.set.BURNDOWN_SUITE_LOCK="/run/suite.lock"', plan.argv
            )
            self.assertEqual(plan.argv[-1], "-")

    def test_agy_gets_a_path_to_its_prompt_never_the_prompt_text(self) -> None:
        lens = self.build("agy", kind="lens")
        self.assertIn("--sandbox", lens.argv)
        self.assertIn("--dangerously-skip-permissions", lens.argv)
        self.assertEqual(lens.argv[-2], "-p")
        self.assertIn("/run/prompts/p.md", lens.argv[-1])
        self.assertIsNone(lens.stdin)
        builder = self.build("agy")
        self.assertNotIn("--dangerously-skip-permissions", builder.argv)

    def test_claude_takes_its_prompt_on_stdin(self) -> None:
        plan = self.build("claude")
        self.assertEqual(plan.argv[:2], ["claude", "-p"])
        self.assertEqual(plan.stdin, "/run/prompts/p.md")


class EnvironmentTest(TempDirTest):
    def test_a_delegate_gets_no_tokens_and_cannot_push(self) -> None:
        _, clone = make_repo(self.root)
        git(clone, "remote", "set-url", "origin", "https://github.com/OWNER/REPO.git")
        run_dir = make_run(self.root)
        planted = {"GH_TOKEN": "placeholder", "SSH_AUTH_SOCK": "/nowhere", "GITHUB_TOKEN": "x"}
        with mock.patch.dict(os.environ, planted):
            env = dispatch.delegate_env(run_dir, "build-g1", PROFILE)
        for name in planted:
            self.assertNotIn(name, env)
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(env["BURNDOWN_JOB"], "build-g1")
        self.assertNotEqual(env["GH_CONFIG_DIR"], os.environ.get("GH_CONFIG_DIR"))
        done = subprocess.run(
            ["git", "remote", "get-url", "--push", "origin"],  # noqa: S607 - local Git
            cwd=clone,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        out = done.stdout.strip()
        self.assertTrue(out.startswith("https://push-disabled.invalid/"), out)

    def parent_of(self, **ids: str) -> str | None:
        """The parent a job is told, when the coordinator's shell holds only these variables."""
        cleared = ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "COMPASS_PARENT_SESSION")
        kept = {k: v for k, v in os.environ.items() if k not in cleared}
        with mock.patch.dict(os.environ, {**kept, **ids}, clear=True):
            env = dispatch.delegate_env(self.root / "run", "build-g1", PROFILE)
        return env.get("COMPASS_PARENT_SESSION")

    def test_a_worker_names_the_session_that_launched_it(self) -> None:
        claude = "abcdef12-3456-7890-abcd-ef1234567890"
        codex = "fedcba98-3456-7890-abcd-ef1234567890"
        self.assertEqual(self.parent_of(CLAUDE_CODE_SESSION_ID=claude), f"claude:{claude}")
        self.assertEqual(self.parent_of(CODEX_THREAD_ID=codex), f"codex:{codex}")
        inherited = {"COMPASS_PARENT_SESSION": f"codex:{codex}"}
        self.assertEqual(
            self.parent_of(CLAUDE_CODE_SESSION_ID=claude, **inherited),
            f"claude:{claude}",
            "the coordinator's own parent is not the worker's",
        )

    def test_a_worker_names_no_parent_when_the_launcher_is_not_certain(self) -> None:
        inherited = {"COMPASS_PARENT_SESSION": "claude:abcdef12"}
        self.assertIsNone(self.parent_of(**inherited))
        self.assertIsNone(
            self.parent_of(CLAUDE_CODE_SESSION_ID="a", CODEX_THREAD_ID="b", **inherited)
        )


class FreshBaseTest(TempDirTest):
    def test_a_lens_on_a_head_behind_main_is_refused(self) -> None:
        _, clone = make_repo(self.root)
        review = add_worktree(clone, "rv", None)
        commit(clone, "later.txt", "x\n", "main moves on")
        with self.assertRaises(bdlib.BurndownError):
            dispatch.check_fresh_base(str(review), "main")
        git(review, "checkout", "-q", "--detach", "main")
        dispatch.check_fresh_base(str(review), "main")


def wait_for(path: Path, seconds: float = 10.0) -> dict[str, Any]:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if path.is_file() and path.read_text(encoding="utf-8").strip():
            return dict(json.loads(path.read_text(encoding="utf-8")))
        time.sleep(0.05)
    raise AssertionError(f"{path} never appeared")


def write_exe(path: Path, body: str) -> Path:
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


class LaunchFixture(TempDirTest):
    def setUp(self) -> None:
        super().setUp()
        self.run_dir = make_run(self.root)
        self.worktree = self.root / "wt"
        self.worktree.mkdir()
        self.prompt = self.run_dir / "prompts" / "p.md"
        self.prompt.write_text("PROMPT BODY\n", encoding="utf-8")
        self.bin = self.root / "bin"
        self.bin.mkdir()
        fake = write_fake_system(self.root / "system.json")
        write_sample(self.run_dir)
        self.addCleanup(self.stop_all)
        patcher = mock.patch.dict(
            os.environ,
            {
                "BURNDOWN_FAKE_SYSTEM": str(fake),
                "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
                "GH_TOKEN": "placeholder",
            },
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def stop_all(self) -> None:
        table = bdlib.process_table()
        for job in bdlib.read_state(self.run_dir)["jobs"].values():
            if job.get("pid") and bdlib.same_process(int(job["pid"]), job.get("start"), table):
                tree = bdlib.job_tree(table, int(job["pid"]), job.get("start"))
                bdlib.stop_tree(tree, grace=2)

    def args(self, label: str, *extra: str, **values: Any) -> argparse.Namespace:
        base = {
            "kind": "other",
            "cli": "cmd",
            "label": label,
            "group": "g1",
            "model": None,
            "effort": None,
            "worktree": str(self.worktree),
            "prompt": str(self.prompt),
            "output": None,
            "typical": 0.1,
            "probe": None,
            "ref": [],
            "resume_from": None,
            "stale_ok": False,
            "base_ref": "origin/main",
            "wait": 0,
            "extra": list(extra),
        }
        base.update(values)
        return argparse.Namespace(**base)


class LaunchTest(LaunchFixture):
    def test_a_job_runs_capped_with_its_prompt_on_stdin_and_leaves_an_exit_record(self) -> None:
        # `cat` alone can end before `ps` reads its start time, which then has none to give.
        args = self.args("echo", "sh", "-c", "cat; sleep 2")
        job = dispatch.launch(self.run_dir, args, PROFILE)
        record = wait_for(Path(job["exit_file"]))
        self.assertEqual(record["status"], 0)
        self.assertEqual(record["reason"], "exit")
        self.assertEqual(Path(job["output"]).read_text(encoding="utf-8"), "PROMPT BODY\n")
        self.assertEqual(job["cap_s"], 12)
        self.assertTrue(job["start"])
        items = bdlib.ledger_open_items(self.run_dir)
        self.assertIn(("pid", str(job["pid"])), [(i["kind"], i["id"]) for i in items])
        events = [e["type"] for e in bdlib.read_jsonl(self.run_dir / "events.jsonl")]
        self.assertIn("dispatch", events)

    def test_the_cli_output_never_takes_the_hand_back_path_the_templates_name(self) -> None:
        # 2026-12-05: `codex -o` at out/<label>.md overwrote three builders' hand-backs.
        job = dispatch.launch(self.run_dir, self.args("build-g1", "cat"), PROFILE)
        wait_for(Path(job["exit_file"]))
        self.assertEqual(job["output"], str(self.run_dir / "out" / "build-g1.final.md"))
        for name in ("builder.md", "fix-round.md"):
            template = (self.run_dir / "templates" / name).read_text(encoding="utf-8")
            self.assertIn("`{{RUN_DIR}}/out/{{LABEL}}.handback.md`", template)
            self.assertNotIn(".final.md", template)

    def test_relative_paths_are_read_from_the_shells_directory(self) -> None:
        # The 2026-12-05 shape: the shell sits in a symlinked directory, as `/tmp` is on macOS,
        # and `..` from the physical directory lands somewhere else.
        physical = self.root / "private" / "tmp" / "here"
        physical.mkdir(parents=True)
        (self.root / "tmp").symlink_to(physical.parent)
        logical = str(self.root / "tmp" / "here")
        target = self.root / "wt"
        relative = "../../wt"
        self.assertEqual(
            dispatch.absolute(relative, cwd=str(physical), pwd=logical), str(target.resolve())
        )
        # A `$PWD` naming another directory is stale, and the real cwd wins.
        stale = dispatch.absolute(relative, cwd=str(physical), pwd=str(self.root))
        self.assertEqual(stale, str((self.root / "private" / "wt").resolve()))
        self.assertEqual(dispatch.absolute(str(target)), str(target.resolve()))

    def test_relative_worktree_probe_and_ref_are_stored_absolute(self) -> None:
        probe = self.root / "probe"
        probe.mkdir()
        self.enterContext(contextlib.chdir(self.root))
        self.enterContext(mock.patch.dict(os.environ, {"PWD": str(self.root)}))
        args = self.args("rel", "true", worktree="wt", probe="probe", ref=["probe"])
        args.prompt = os.path.relpath(self.prompt, self.root)
        job = dispatch.launch(self.run_dir, args, PROFILE)
        wait_for(Path(job["exit_file"]))
        stored = bdlib.read_state(self.run_dir)["jobs"]["rel"]
        self.assertEqual(stored["worktree"], str(self.worktree.resolve()))
        self.assertEqual(stored["watch"], [str(probe.resolve())])
        self.assertEqual(stored["refs"], [str(probe.resolve())])
        self.assertEqual(stored["prompt"], str(self.prompt.resolve()))

    def test_a_worktree_that_is_not_a_directory_is_refused_before_admission(self) -> None:
        missing = str(self.root / "private" / "Users" / "wt")
        with self.assertRaises(bdlib.BurndownError) as raised:
            dispatch.launch(self.run_dir, self.args("bad", "true", worktree=missing), PROFILE)
        self.assertIn("git worktree list", str(raised.exception))
        self.assertEqual(bdlib.read_state(self.run_dir)["jobs"], {})

    def builder(self, label: str, worktree: Path, **values: Any) -> argparse.Namespace:
        write_exe(self.bin / "claude", "cat >/dev/null; sleep 1\n")
        base = {"kind": "build", "cli": "claude", "model": "m", "effort": "medium"}
        return self.args(label, worktree=str(worktree), **{**base, **values})

    def test_a_builder_is_not_started_on_files_the_coordinator_left_behind(self) -> None:
        _, clone = make_repo(self.root)
        worktree = add_worktree(clone, "g1", "feat/g1")
        copied = worktree / "tools" / "check it.py"
        copied.parent.mkdir()
        copied.write_text("x\n", encoding="utf-8")
        with self.assertRaises(bdlib.BurndownError) as raised:
            dispatch.launch(self.run_dir, self.builder("build-g1", worktree), PROFILE)
        self.assertIn("tools/check it.py", str(raised.exception))
        self.assertIn(str(self.run_dir / "tools"), str(raised.exception))
        self.assertEqual(bdlib.read_state(self.run_dir)["jobs"], {})
        copied.unlink()
        job = dispatch.launch(self.run_dir, self.builder("build-g1", worktree), PROFILE)
        wait_for(Path(job["exit_file"]))
        with bdlib.update_state(self.run_dir) as state:
            state["jobs"]["build-g1"]["state"] = "exited"
        # A second job of the same group carries on from what a stopped builder left.
        copied.write_text("half done\n", encoding="utf-8")
        again = dispatch.launch(self.run_dir, self.builder("build-g1-r1", worktree), PROFILE)
        wait_for(Path(again["exit_file"]))

    def test_a_reviewer_may_start_beside_untracked_files(self) -> None:
        _, clone = make_repo(self.root)
        worktree = add_worktree(clone, "rv", "feat/rv")
        (worktree / "probe.py").write_text("x\n", encoding="utf-8")
        args = self.builder("rv-g1-a", worktree, kind="other")
        wait_for(Path(dispatch.launch(self.run_dir, args, PROFILE)["exit_file"]))

    def test_a_codex_launch_without_an_effort_is_refused_before_admission(self) -> None:
        args = self.args("build-g1", kind="build", cli="codex", model="m")
        with self.assertRaises(bdlib.BurndownError) as raised:
            dispatch.launch(self.run_dir, args, PROFILE)
        self.assertIn("--effort", str(raised.exception))
        self.assertEqual(bdlib.read_state(self.run_dir)["jobs"], {})

    def test_the_job_environment_holds_no_token(self) -> None:
        job = dispatch.launch(self.run_dir, self.args("env", "env"), PROFILE)
        wait_for(Path(job["exit_file"]))
        text = Path(job["output"]).read_text(encoding="utf-8")
        self.assertNotIn("GH_TOKEN=", text)
        self.assertIn("BURNDOWN_JOB=env", text)

    def test_a_refused_launch_exits_75_and_starts_nothing(self) -> None:
        write_fake_system(self.root / "system.json", free_pct=12)
        out, err = io.StringIO(), io.StringIO()
        argv = ["launch", str(self.run_dir), "--kind", "build", "--cli", "cmd", "--label", "x"]
        argv += ["--worktree", str(self.worktree), "--", "true"]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = dispatch.main(argv)
        self.assertEqual(code, dispatch.REFUSED)
        self.assertIn("free memory 12%", err.getvalue())
        self.assertEqual(bdlib.read_state(self.run_dir)["jobs"], {})
        events = [e["type"] for e in bdlib.read_jsonl(self.run_dir / "events.jsonl")]
        self.assertIn("refused", events)

    def launch_together(self, labels: list[str], heavy: bool = True) -> list[str]:
        """Launch every label at once from its own thread; return the labels admitted.

        Building the environment is slowed so that, if admission and registration were two
        steps, every thread would pass admission before any of them registered."""
        real_env = dispatch.delegate_env

        def slow_env(*args: Any) -> dict[str, str]:
            time.sleep(0.3)
            return real_env(*args)

        admitted: list[str] = []
        barrier = threading.Barrier(len(labels))

        def one(label: str, worktree: Path) -> None:
            barrier.wait()
            with contextlib.suppress(bdlib.BurndownError):
                args = self.args(label, "sleep", "30", worktree=str(worktree))
                args.kind = "build" if heavy else "other"
                dispatch.launch(self.run_dir, args, PROFILE)
                admitted.append(label)

        threads = []
        for index, label in enumerate(labels):
            worktree = self.root / f"wt-{index}"
            worktree.mkdir(exist_ok=True)
            threads.append(threading.Thread(target=one, args=(label, worktree)))
        with mock.patch.object(dispatch, "delegate_env", slow_env):
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(30)
        return admitted

    def test_concurrent_launches_never_pass_the_slot_cap(self) -> None:
        admitted = self.launch_together([f"b{n}" for n in range(6)])
        self.assertEqual(len(admitted), PROFILE["admission"]["heavy_slots"], admitted)
        jobs = bdlib.read_state(self.run_dir)["jobs"]
        self.assertEqual(sorted(jobs), sorted(admitted))
        refused = [
            e for e in bdlib.read_jsonl(self.run_dir / "events.jsonl") if e["type"] == "refused"
        ]
        self.assertEqual(len(refused), 6 - len(admitted))

    def test_two_launches_with_one_label_start_one_job(self) -> None:
        admitted = self.launch_together(["same", "same"], heavy=False)
        self.assertEqual(admitted, ["same"])

    def test_a_relaunch_needs_a_new_label(self) -> None:
        job = dispatch.launch(self.run_dir, self.args("same", "true"), PROFILE)
        wait_for(Path(job["exit_file"]))
        with self.assertRaises(bdlib.BurndownError):
            dispatch.launch(self.run_dir, self.args("same", "true"), PROFILE)

    def test_a_content_filtered_job_is_rerouted_to_claude_as_a_new_job(self) -> None:
        write_exe(self.bin / "claude", 'printf "argv:%s\\n" "$*"; cat\n')
        with bdlib.update_state(self.run_dir) as state:
            state["jobs"]["lens-g1-a"] = {
                "kind": "lens",
                "cli": "codex",
                "group": "g1",
                "worktree": str(self.worktree),
                "prompt": str(self.prompt),
                "typical_min": 0.1,
                "state": "exited",
                "failures": ["content_filter"],
            }
        job = dispatch.reroute(self.run_dir, "lens-g1-a", PROFILE, "opus", "high")
        wait_for(Path(job["exit_file"]))
        self.assertEqual(job["id"], "lens-g1-a-claude")
        text = Path(job["output"]).read_text(encoding="utf-8")
        self.assertIn("PROMPT BODY", text)
        self.assertIn("--model opus", text)
        self.assertNotIn("PROMPT BODY", text.splitlines()[0])
        state = bdlib.read_state(self.run_dir)
        self.assertEqual(state["jobs"]["lens-g1-a"]["rerouted_to"], "lens-g1-a-claude")
        with self.assertRaises(bdlib.BurndownError):
            dispatch.reroute(self.run_dir, "lens-g1-a", PROFILE, "opus", "high")

    def test_a_fix_round_resumes_the_builders_codex_session(self) -> None:
        calls = self.root / "codex-calls.txt"
        write_exe(
            self.bin / "codex",
            f'echo "$*" >> "{calls}"\ncase "$*" in *--help*) exit 0;; esac\ncat >> "{calls}"\n',
        )
        with bdlib.update_state(self.run_dir) as state:
            state["jobs"]["build-g1"] = {
                "state": "exited",
                "session_id": "0199aaaa-0000-0000-0000-000000000000",
            }
        args = self.args("fix1-g1", kind="fix", cli="codex", model="m", effort="medium")
        args.resume_from = "build-g1"
        job = dispatch.launch(self.run_dir, args, PROFILE)
        wait_for(Path(job["exit_file"]))
        text = calls.read_text(encoding="utf-8")
        self.assertIn("exec resume 0199aaaa-0000-0000-0000-000000000000", text)
        self.assertIn("PROMPT BODY", text)
        self.assertEqual(job["resumed_session"], "0199aaaa-0000-0000-0000-000000000000")

    def test_a_fix_round_without_a_session_falls_back_to_a_fresh_run(self) -> None:
        calls = self.root / "codex-calls.txt"
        write_exe(self.bin / "codex", f'echo "$*" >> "{calls}"\ncat > /dev/null\n')
        with bdlib.update_state(self.run_dir) as state:
            state["jobs"]["build-g1"] = {"state": "exited"}
        args = self.args("fix1-g1", kind="fix", cli="codex", model="m", effort="medium")
        args.resume_from = "build-g1"
        job = dispatch.launch(self.run_dir, args, PROFILE)
        wait_for(Path(job["exit_file"]))
        self.assertNotIn("resume", calls.read_text(encoding="utf-8"))
        events = [e["type"] for e in bdlib.read_jsonl(self.run_dir / "events.jsonl")]
        self.assertIn("resume_unavailable", events)


class StopAndRelaunchTest(LaunchFixture):
    """A job whose premise was refuted is stopped with the reason, and restarts on a corrected
    task in the worktree that holds its work."""

    def setUp(self) -> None:
        super().setUp()
        # capped.sh waits this long between TERM and KILL; nothing here needs the grace.
        patcher = mock.patch.dict(os.environ, {"CAPPED_GRACE_SECONDS": "0"})
        patcher.start()
        self.addCleanup(patcher.stop)
        # The builder's uncommitted work, which a stop must never touch.
        (self.worktree / "work-in-progress.txt").write_text("half done\n", encoding="utf-8")

    def gone(self, job: dict[str, Any]) -> bool:
        deadline = time.time() + 10
        while time.time() < deadline:
            if not bdlib.same_process(int(job["pid"]), job.get("start")):
                return True
            time.sleep(0.05)
        return False

    def test_stop_ends_the_job_records_the_reason_the_watcher_shows_and_keeps_the_worktree(
        self,
    ) -> None:
        job = dispatch.launch(self.run_dir, self.args("build-g1", "sleep", "30"), PROFILE)
        out, err = io.StringIO(), io.StringIO()
        argv = ["stop", str(self.run_dir), "build-g1", "--reason", "cause F refuted on the board"]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = dispatch.main(argv)
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn("worktree kept", out.getvalue())
        self.assertTrue(self.gone(job))
        stored = bdlib.read_state(self.run_dir)["jobs"]["build-g1"]
        self.assertEqual(stored["state"], "exited")
        self.assertEqual(stored["reason"], "stopped")
        self.assertEqual(stored["stop_reason"], "cause F refuted on the board")
        self.assertEqual(
            (self.worktree / "work-in-progress.txt").read_text(encoding="utf-8"), "half done\n"
        )
        events = bdlib.read_jsonl(self.run_dir / "events.jsonl")
        stopped = [e for e in events if e["type"] == "stopped"]
        self.assertEqual(len(stopped), 1)
        self.assertEqual(stopped[0]["reason"], "cause F refuted on the board")
        watched = io.StringIO()
        with contextlib.redirect_stdout(watched):
            run_state.watch(self.run_dir, "test", max_seconds=0, poll=0)
        self.assertIn("stopped", watched.getvalue())
        self.assertIn("cause F refuted on the board", watched.getvalue())
        self.assertNotIn("build-g1", checkpoint.unread_handbacks(bdlib.read_state(self.run_dir)))

    def test_stop_needs_a_reason_and_a_running_job(self) -> None:
        job = dispatch.launch(self.run_dir, self.args("done", "true"), PROFILE)
        wait_for(Path(job["exit_file"]))
        with self.assertRaisesRegex(bdlib.BurndownError, "reason"):
            dispatch.stop(self.run_dir, "done", "  ")
        with bdlib.update_state(self.run_dir) as state:
            state["jobs"]["done"]["state"] = "exited"
        with self.assertRaisesRegex(bdlib.BurndownError, "not running"):
            dispatch.stop(self.run_dir, "done", "too late")
        with self.assertRaisesRegex(bdlib.BurndownError, "no job"):
            dispatch.stop(self.run_dir, "missing", "typo")

    def test_a_stopped_builder_relaunches_on_the_corrected_prompt_in_the_same_worktree(
        self,
    ) -> None:
        # The fake Claude prints where it ran and its prompt, and keeps working until it is given
        # the corrected task.
        write_exe(
            self.bin / "claude",
            'body=$(cat); echo "cwd:$(pwd -P)"; echo "$body"\n'
            'case "$body" in *CORRECTED*) ;; *) sleep 30 ;; esac\n',
        )
        args = self.args("build-g1", kind="build", cli="claude", model="sonnet", effort="medium")
        job = dispatch.launch(self.run_dir, args, PROFILE)
        with self.assertRaisesRegex(bdlib.BurndownError, "still running"):
            dispatch.relaunch(self.run_dir, "build-g1", PROFILE, str(self.prompt))
        dispatch.stop(self.run_dir, "build-g1", "cause F refuted")
        self.assertTrue(self.gone(job))
        corrected = self.run_dir / "prompts" / "build-g1-r1.md"
        corrected.write_text("CORRECTED TASK: cause E only\n", encoding="utf-8")
        again = dispatch.relaunch(self.run_dir, "build-g1", PROFILE, str(corrected))
        record = wait_for(Path(again["exit_file"]))
        self.assertEqual(record["reason"], "exit")
        self.assertEqual(again["id"], "build-g1-r1")
        self.assertEqual(again["worktree"], job["worktree"])
        self.assertEqual(
            (again["kind"], again["model"], again["effort"]), ("build", "sonnet", "medium")
        )
        text = Path(again["output"]).read_text(encoding="utf-8")
        self.assertIn(f"cwd:{self.worktree.resolve()}", text)
        self.assertIn("CORRECTED TASK", text)
        self.assertTrue((self.worktree / "work-in-progress.txt").is_file())
        state = bdlib.read_state(self.run_dir)
        self.assertEqual(state["jobs"]["build-g1"]["relaunched_to"], "build-g1-r1")
        relaunched = [
            e for e in bdlib.read_jsonl(self.run_dir / "events.jsonl") if e["type"] == "relaunch"
        ]
        self.assertEqual(relaunched[0]["to"], "build-g1-r1")
        with self.assertRaisesRegex(bdlib.BurndownError, "already relaunched"):
            dispatch.relaunch(self.run_dir, "build-g1", PROFILE, str(corrected))

    def test_a_relaunch_of_a_relaunch_takes_the_next_number(self) -> None:
        state: dict[str, Any] = {"jobs": {"build-g1": {}, "build-g1-r1": {}}}
        self.assertEqual(dispatch.relaunch_label(state, "build-g1-r1"), "build-g1-r2")
        self.assertEqual(dispatch.relaunch_label({"jobs": {}}, "lens-g2-a"), "lens-g2-a-r1")


# A delegate that starts a test runner which leaves the job's process group, as a test that starts
# its child in a new session does. It writes "<child pid> <grandchild pid>" once both are running.
ESCAPING_CHILD = """
import os, subprocess, sys, time
grandchild = subprocess.Popen(
    [sys.executable, "-c", "import time; time.sleep(120)"], start_new_session=True
)
with open(sys.argv[1] + ".tmp", "w") as handle:
    handle.write(f"{os.getpid()} {grandchild.pid}")
os.replace(sys.argv[1] + ".tmp", sys.argv[1])
time.sleep(120)
"""


class CappedJobTest(LaunchFixture):
    """A job stopped at its cap tells the coordinator which commits it left."""

    # Waits out a real cap of a few seconds.
    REAL_TIME_TESTS = True

    def test_i_see_the_commits_a_job_made_before_it_reached_its_cap(self) -> None:
        # 2026-12-23: a merge job reached its cap with its commits made and no hand-back.
        _, clone = make_repo(self.root)
        worktree = add_worktree(clone, "m1", "p4/m1")
        # An earlier commit that is on no remote either: the job did not make it.
        commit(worktree, "earlier.txt", "e\n", "fix: before the job")
        script = (
            "git -c user.name=t -c user.email=t@example.invalid commit -q --no-verify "
            "--allow-empty -m 'fix: from the job' && exec sleep 30"
        )
        args = self.args("merge-g1", "sh", "-c", script, worktree=str(worktree), typical=3 / 120)
        with mock.patch.dict(os.environ, {"CAPPED_GRACE_SECONDS": "0"}):
            job = dispatch.launch(self.run_dir, args, PROFILE)
        self.assertEqual(wait_for(Path(job["exit_file"]), seconds=20)["reason"], "timeout")
        made = git(worktree, "rev-parse", "--short=12", "HEAD").strip()
        watcher = supervise.Supervisor(self.run_dir, PROFILE, pause=False, auto_reroute=False)
        deadline = time.time() + 10
        while bdlib.proc_start(int(job["pid"])) and time.time() < deadline:
            time.sleep(0.05)
        exits = [e for e in watcher.tick() if e["type"] == "exit"]
        self.assertEqual(exits[0]["commits"], [f"{made} fix: from the job"])
        handoff, _ = run_state.report(self.run_dir)
        text = handoff.read_text(encoding="utf-8")
        self.assertIn("## Capped jobs", text)
        self.assertIn(f"- merge-g1: 1 commit beyond {job['head_before'][:12]}", text)
        self.assertIn(f"  - {made} fix: from the job", text)


class ProcessTreeTest(LaunchFixture):
    """A capped or stopped job leaves nothing running, even a grandchild in another session."""

    # Waits out a real two-second cap and the kill of processes outside the job's group.
    REAL_TIME_TESTS = True

    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.dict(os.environ, {"CAPPED_GRACE_SECONDS": "0"})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.pids_file = self.root / "pids.txt"

    def start_escaping_job(self, label: str, typical: float) -> tuple[dict[str, Any], list[int]]:
        args = self.args(label, sys.executable, "-c", ESCAPING_CHILD, str(self.pids_file))
        args.typical = typical
        job = dispatch.launch(self.run_dir, args, PROFILE)
        deadline = time.time() + 10
        while not self.pids_file.is_file() and time.time() < deadline:
            time.sleep(0.05)
        pids = [int(pid) for pid in self.pids_file.read_text(encoding="utf-8").split()]
        self.addCleanup(self.kill_leftovers, pids)
        self.assertNotEqual(os.getpgid(pids[1]), os.getpgid(pids[0]), "the grandchild escaped")
        return job, pids

    @staticmethod
    def kill_leftovers(pids: list[int]) -> None:
        for pid in pids:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(pid, 9)

    def assert_all_gone(self, pids: list[int]) -> None:
        deadline = time.time() + 5
        while time.time() < deadline and any(bdlib.proc_start(pid) for pid in pids):
            time.sleep(0.05)
        self.assertEqual([pid for pid in pids if bdlib.proc_start(pid)], [], "left running")

    def test_a_stopped_job_leaves_no_child_or_grandchild_running(self) -> None:
        job, pids = self.start_escaping_job("lens-g1-b", typical=1)
        dispatch.stop(self.run_dir, "lens-g1-b", "the cap is not the point here")
        self.assert_all_gone([int(job["pid"]), *pids])

    def test_a_job_at_its_cap_leaves_no_child_or_grandchild_running(self) -> None:
        # Two minutes of typical time is a cap of two seconds.
        job, pids = self.start_escaping_job("lens-g1-b", typical=2 / 120)
        self.assertEqual(job["cap_s"], 2)
        record = wait_for(Path(job["exit_file"]), seconds=20)
        self.assertEqual(record["reason"], "timeout")
        self.assert_all_gone(pids)


if __name__ == "__main__":
    unittest.main()
