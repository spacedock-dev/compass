"""`sized_suites.py` runs only the suites whose lanes a change turns on, fails open whenever it
cannot tell, and records each run's lanes, skips and wall time with any misses."""

from __future__ import annotations

import ast
import contextlib
import io
import json
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".claude/skills/burndown/scripts"))
# `python3 -m unittest scripts.tests.<module>` from the repository root needs the support module.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bdlib
import sized_suites
import suite_lock

if TYPE_CHECKING:
    from tests.burndown_support import REPO_ROOT, TempDirTest, commit, git, make_run
else:
    from burndown_support import REPO_ROOT, TempDirTest, commit, git, make_run

# A stand-in for ci_scope.py: it prints the lanes named in lanes.json, then exits 1 when told to.
SCOPE = """import json, sys
from pathlib import Path
data = json.loads(Path("lanes.json").read_text())
for name, on in data["lanes"].items():
    print(f"{name}={'true' if on else 'false'}")
print('jobs={"x":true}')
sys.exit(1 if data.get("fail") else 0)
"""

SUITES = [
    {"name": "dashboard", "lanes": ["python_suites"], "typical_s": 600, "run": "echo dashboard"},
    {
        "name": "scripts",
        "lanes": ["python_suites"],
        "typical_s": 700,
        "paths": ["scripts/*"],
        "reach": "scripts/tests/*",
        "run": "echo scripts",
    },
    {"name": "vitest", "lanes": ["frontend"], "typical_s": 100, "run": "echo vitest"},
]


class SizedSuitesTest(TempDirTest):
    def setUp(self) -> None:
        super().setUp()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        files = {
            "scope.py": SCOPE,
            "lanes.json": "{}",
            "rt/__init__.py": "",
            "rt/used.py": "VALUE = 1\n",
            "rt/unused.py": "VALUE = 2\n",
            "scripts/tool.py": "VALUE = 3\n",
            "scripts/tests/test_tool.py": "from rt import used\n",
            "plugin-a/package.json": "{}\n",
            "plugin-b/package.json": "{}\n",
        }
        for name, text in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        # The scope stand-in reads lanes.json; keep it out of every diff.
        (self.repo / ".git" / "info" / "exclude").write_text("lanes.json\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "--no-verify", "-m", "base")
        self.profile: dict[str, Any] = {
            "suites": {"scope_command": ["scope.py"], "known_lanes": ["python"], "commands": SUITES}
        }

    def lanes(self, fail: bool = False, **lanes: bool) -> None:
        (self.repo / "lanes.json").write_text(
            json.dumps({"lanes": lanes, "fail": fail}), encoding="utf-8"
        )

    def change(self, name: str, text: str = "VALUE = 9\n") -> None:
        commit(self.repo, name, text, f"change {name}")

    def plan(self) -> tuple[dict[str, sized_suites.Decision], dict[str, Any]]:
        decisions, context = sized_suites.plan(self.repo, "HEAD~1", self.profile)
        return {d.name: d for d in decisions}, context

    def test_a_builder_runs_scripts_when_a_frontend_proof_disappears(self) -> None:
        proof = "frontend/src/api/retired-proof.test.ts"
        groups = ("parts", "surfaces", "routes", "reader_state", "storage")
        inventory: dict[str, list[dict[str, list[str]]]] = {key: [] for key in groups}
        inventory["parts"] = [{"oracles": [proof]}]
        inventory["native_fields"] = [{"oracles": ["frontend/ui/unrelated.tsx"]}]
        self.change("scripts/frontend-migration.json", json.dumps(inventory))
        self.change(
            "scripts/tests/test_frontend_inventory.py", 'inventory = "frontend-migration.json"'
        )
        self.change(proof, "test()")
        self.lanes(python_suites=True, frontend=True, python=True)
        for path in ("frontend/src/other/retired-proof.test.ts", "frontend/ui/unrelated.tsx"):
            with self.subTest(path=path):
                self.change(path)
                found, _ = self.plan()
                self.assertFalse(found["scripts"].run, found["scripts"].reason)
        git(self.repo, "rm", proof)
        git(self.repo, "commit", "-qm", "remove proof")
        found, _ = self.plan()
        self.assertTrue(found["scripts"].run, found["scripts"].reason)

    def test_a_suite_whose_lane_is_off_is_skipped_and_named_with_the_reason(self) -> None:
        self.change("rt/used.py")
        self.lanes(python_suites=True, frontend=False, python=True)
        found, context = self.plan()
        self.assertTrue(found["dashboard"].run)
        self.assertFalse(found["vitest"].run)
        self.assertEqual(found["vitest"].reason, "lane frontend is off")
        self.assertEqual(context["lanes_on"], ["python", "python_suites"])
        self.assertEqual(context["lanes_off"], ["frontend"])
        self.assertEqual(context["fail_open"], "")

    def test_a_narrowed_suite_runs_only_when_its_paths_or_its_tests_reach_the_change(
        self,
    ) -> None:
        self.lanes(python_suites=True, frontend=False)
        self.change("rt/unused.py")
        found, _ = self.plan()
        self.assertFalse(found["scripts"].run)
        self.assertIn("no changed path or test", found["scripts"].reason)
        self.change("rt/used.py")
        found, _ = self.plan()
        self.assertTrue(found["scripts"].run)
        self.assertIn("1 of its tests reach the change", found["scripts"].reason)
        self.change("scripts/tool.py")
        found, _ = self.plan()
        self.assertIn("scripts/tool.py matches", found["scripts"].reason)

    def test_it_fails_open_when_the_scope_command_fails(self) -> None:
        self.change("rt/unused.py")
        self.lanes(fail=True, python_suites=False, frontend=False)
        found, context = self.plan()
        self.assertTrue(all(d.run for d in found.values()))
        self.assertIn("scope command exited 1", context["fail_open"])

    def test_it_fails_open_when_the_scope_command_drops_a_lane_a_suite_names(self) -> None:
        self.change("rt/unused.py")
        self.lanes(python_suites=False)
        found, context = self.plan()
        self.assertTrue(all(d.run for d in found.values()))
        self.assertEqual(context["fail_open"], "the scope command prints no frontend lane")

    def test_it_fails_open_when_the_scope_command_turns_on_a_lane_it_does_not_know(self) -> None:
        self.change("rt/unused.py")
        self.lanes(python_suites=False, frontend=False, python=True, new_lane=False)
        found, context = self.plan()
        self.assertEqual(context["fail_open"], "")
        self.lanes(python_suites=False, frontend=False, python=True, new_lane=True)
        found, context = self.plan()
        self.assertTrue(all(d.run for d in found.values()))
        self.assertEqual(context["fail_open"], "the scope command turns on unknown lane new_lane")

    def test_i_only_pay_for_the_full_scripts_suite_when_scripts_change(self) -> None:
        with mock.patch.dict(os.environ, {"BURNDOWN_PROFILE": "compass"}):
            profile = bdlib.load_profile()
        for path, expected in (
            (".claude/tool.py", False),
            (".github/check.yml", False),
            ("runtime.py", False),
            ("scripts/tests/test_x.py", True),
        ):
            with (
                self.subTest(path=path),
                mock.patch("affected_tests.affected", return_value=["x"]),
                mock.patch("surface_lock.stamp_files", return_value=["other.py"]),
            ):
                decisions = sized_suites.decide(
                    self.repo, [path], profile, {"python_suites": True}, ""
                )
                scripts = next(d for d in decisions if d.name == "scripts")
                self.assertEqual(scripts.run, expected)
                if not expected:
                    self.assertEqual(scripts.reason, "no changed path matched scripts/*")

    def test_my_fingerprint_edit_runs_both_stamp_checks_by_name(self) -> None:
        source = "compass/skills/compass/compass_runtime/io.py"
        with (
            mock.patch.dict(os.environ, {"BURNDOWN_PROFILE": "compass"}),
            mock.patch("affected_tests.changed_files", return_value=[source]) as changed,
            mock.patch("affected_tests.affected") as scan,
            contextlib.redirect_stdout(io.StringIO()) as out,
        ):
            # One real scope run, which takes seconds: both changes below turn on the same lanes.
            answers: list[tuple[dict[str, bool], str]] = []
            real = sized_suites.ask_scope

            def once(*args: Any) -> tuple[dict[str, bool], str]:
                answers[:] = answers or [real(*args)]
                return answers[0]

            self.enterContext(mock.patch.object(sized_suites, "ask_scope", once))
            argv = ["run", str(REPO_ROOT), "--base", "main", "--dry-run"]
            self.assertEqual(sized_suites.main(argv), 0)
            self.assertIn("run   scripts: fingerprint", out.getvalue())
            self.assertIn(
                "python3 -m unittest scripts.tests.test_codex_case_sources scripts.tests.test_codex_parser_stamp",
                out.getvalue(),
            )
            self.assertNotIn("-s scripts/tests", out.getvalue())
            scan.assert_not_called()
            out.seek(0)
            out.truncate()
            changed.return_value = [source, "scripts/tool.py"]
            self.assertEqual(sized_suites.main(argv), 0)
            self.assertIn("-s scripts/tests", out.getvalue())
            self.assertNotIn("test_codex_case_sources", out.getvalue())

    def test_a_failed_fingerprint_read_keeps_the_full_scripts_suite(self) -> None:
        self.profile = bdlib.load_profile(bdlib.profile_path("compass"))
        self.profile["suites"]["scope_command"] = ["scope.py"]
        self.change("rt/used.py")
        self.lanes(python_suites=True, frontend=False, contract=False, frontend_docs=False)
        found, _ = self.plan()
        self.assertIn("fail open", found["scripts"].reason)
        self.assertIn("-s scripts/tests", found["scripts"].commands[0])

    def test_compass_knows_every_lane_pre_pr_knows(self) -> None:
        # Read without importing: pre_pr imports ci_scope from its own folder.
        tree = ast.parse((REPO_ROOT / "scripts" / "pre_pr.py").read_text(encoding="utf-8"))
        node = next(
            n.value
            for n in tree.body
            if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "KNOWN_OUTPUTS" for t in n.targets)
        )
        assert isinstance(node, ast.Call)
        pre_pr_known = set(ast.literal_eval(node.args[0]))
        with mock.patch.dict(os.environ, {"BURNDOWN_PROFILE": "compass"}):
            config = bdlib.load_profile()["suites"]
        named = {lane for suite in config["commands"] for lane in suite.get("lanes", [])}
        known = named | set(config["known_lanes"]) | {"frontend_docs_tests"}
        self.assertEqual(known, pre_pr_known)

    def test_it_fails_open_with_no_changed_paths_or_no_scope_command(self) -> None:
        self.lanes(python_suites=False, frontend=False)
        git(self.repo, "commit", "-q", "--no-verify", "--allow-empty", "-m", "empty")
        found, context = self.plan()
        self.assertEqual(context["fail_open"], "no changed paths")
        self.assertTrue(all(d.run for d in found.values()))
        self.change("rt/unused.py")
        self.profile["suites"]["scope_command"] = []
        found, context = self.plan()
        self.assertEqual(context["fail_open"], "this profile names no scope command")
        self.assertTrue(all(d.run for d in found.values()))

    def test_a_folder_suite_runs_once_per_changed_package_folder(self) -> None:
        self.profile = {
            "suites": {"commands": [{"name": "install", "paths": ["*/*"], "run": "install {dir}"}]}
        }
        self.change("plugin-b/index.js", "x\n")
        found, _ = self.plan()
        self.assertEqual(found["install"].commands, ["install plugin-b"])
        self.change("README.md", "x\n")
        found, _ = self.plan()
        self.assertFalse(found["install"].run)
        self.assertEqual(found["install"].reason, "no changed path matched */*")
        self.change(".github/ci.yml", "x\n")
        found, _ = self.plan()
        self.assertEqual(found["install"].reason, "no changed folder holds a package")

    def test_paseo_plugins_installs_every_plugin_when_github_changes(self) -> None:
        with mock.patch.dict(os.environ, {"BURNDOWN_PROFILE": "paseo-plugins"}):
            suites = bdlib.load_profile()["suites"]["commands"]
        install = dict(next(s for s in suites if s["name"] == "install"), run="install {dir}")
        self.profile = {"suites": {"commands": [install]}}
        self.change(".github/scripts/ci.mjs", "x\n")
        found, _ = self.plan()
        self.assertEqual(found["install"].commands, ["install plugin-a", "install plugin-b"])
        self.change("plugin-a/index.js", "x\n")
        found, _ = self.plan()
        self.assertEqual(found["install"].commands, ["install plugin-a"])

    def test_a_run_records_lanes_skips_wall_time_and_the_summary_counts_the_saving(self) -> None:
        run_dir = make_run(self.root)
        self.change("rt/used.py")
        self.lanes(python_suites=True, frontend=False)
        ran: list[list[str]] = []

        def fake_run(command: list[str], *_: Any, **__: Any) -> tuple[int, float]:
            ran.append(command)
            return (1 if "scripts" in command[-1] else 0), 120.0

        env = {"BURNDOWN_PROFILE": str(self.write_profile())}
        out = io.StringIO()
        with (
            mock.patch.object(suite_lock, "run_locked", side_effect=fake_run),
            mock.patch.dict(os.environ, env),
            contextlib.redirect_stdout(out),
        ):
            code = sized_suites.main(
                [
                    "run",
                    str(self.repo),
                    "--base",
                    "HEAD~1",
                    "--run-dir",
                    str(run_dir),
                    "--group",
                    "g1",
                ]
            )
        self.assertEqual(code, 1)
        self.assertEqual([c[-1] for c in ran], ["echo dashboard", "echo scripts"])
        self.assertIn("skip  vitest: lane frontend is off", out.getvalue())
        events = [e for e in bdlib.read_jsonl(run_dir / bdlib.EVENTS) if e["type"] == "suite_run"]
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(event["group"], "g1")
        self.assertEqual(event["lanes_on"], ["python_suites"])
        self.assertEqual(event["saved_s"], 100.0)
        by_name = {s["name"]: s for s in event["suites"]}
        self.assertEqual(by_name["dashboard"]["wall_s"], 120.0)
        self.assertEqual(by_name["scripts"]["exit"], 1)
        self.assertEqual(by_name["vitest"]["estimate_s"], 100.0)

        with contextlib.redirect_stdout(io.StringIO()):
            sized_suites.main(
                ["miss", str(run_dir), "--group", "g1", "--missed", "vitest", "--found-by", "CI"]
            )
        summary = sized_suites.summary_text(run_dir)
        self.assertIn("Suite runs: 1 (0 failed open), 4m run, about 1m skipped", summary)
        self.assertIn("skipped vitest", summary)
        self.assertIn("g1: vitest (found by CI)", summary)

    def test_a_skipped_suite_is_estimated_from_its_last_clean_run_in_this_run(self) -> None:
        run_dir = make_run(self.root)
        bdlib.append_event(
            run_dir,
            "suite_run",
            suites=[{"name": "vitest", "ran": True, "exit": 0, "wall_s": 42.0}],
        )
        self.assertEqual(sized_suites.measured_estimates(run_dir), {"vitest": 42.0})

    def write_profile(self) -> Path:
        path = self.root / "profile.md"
        path.write_text(f"```json\n{json.dumps(self.profile)}\n```\n", encoding="utf-8")
        return path


if __name__ == "__main__":
    import unittest

    unittest.main()
