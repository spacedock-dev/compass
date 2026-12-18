"""The burndown skill stays small, keeps its incident stories out of what a run loads, and every
link, script and template it names exists."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".claude/skills/burndown/scripts"))
# `python3 -m unittest scripts.tests.<module>` from the repository root needs the support module.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bdlib
import checkpoint
import validate_plugins
import yaml

if TYPE_CHECKING:
    from tests.burndown_support import REPO_ROOT, SCRIPTS, SKILL_DIR
else:
    from burndown_support import REPO_ROOT, SCRIPTS, SKILL_DIR

HISTORY = SKILL_DIR / "HISTORY.md"
LOADED = sorted(p for p in SKILL_DIR.rglob("*.md") if p != HISTORY)
NARRATIVE = [
    # "Measured Invariants" is an AGENTS.md heading the delegate rules point to.
    (re.compile(r"\bmeasured\b(?! invariants)", re.IGNORECASE), "an incident measurement"),
    (re.compile(r"\b20\d\d-\d\d-\d\d\b"), "a dated incident"),
    (re.compile(r"(?<![\w/])#\d{3,}\b"), "a pull request or issue number"),
    (re.compile(r"\b(?:on|in|at) (?:slice|run) \d\b", re.IGNORECASE), "a run anecdote"),
]


class SkillSizeTest(unittest.TestCase):
    def test_every_loaded_file_has_a_byte_budget_and_stays_within_it(self) -> None:
        for path in LOADED:
            relative = path.relative_to(SKILL_DIR).as_posix()
            limit = checkpoint.budget_for(relative)
            with self.subTest(file=relative):
                self.assertIsNotNone(limit, f"{relative} has no byte budget")
                assert limit is not None
                self.assertLessEqual(path.stat().st_size, limit)

    def test_the_entry_file_is_the_smallest_budget(self) -> None:
        self.assertEqual(checkpoint.budget_for("SKILL.md"), 5000)
        self.assertEqual(checkpoint.budget_for("cards/plan.md"), 5000)

    def test_a_full_run_and_each_stage_load_well_under_the_old_skill(self) -> None:
        # The coordinator loads the entry file, the profile, one adapter and the cards; delegates
        # read the templates. The skill this replaced loaded about 90 KB in a full run and about
        # 61 KB for its planning stage alone.
        cards = sorted((SKILL_DIR / "cards").glob("*.md"))
        adapter = max(p.stat().st_size for p in (SKILL_DIR / "adapters").glob("*.md"))
        base = sum((SKILL_DIR / n).stat().st_size for n in ("SKILL.md", "profile/compass.md"))
        full = base + adapter + sum(p.stat().st_size for p in cards)
        self.assertLess(full, 55_000)
        for card in cards:
            with self.subTest(stage=card.name):
                self.assertLess(base + adapter + card.stat().st_size, 25_000)

    def test_loaded_files_carry_no_incident_narrative(self) -> None:
        for path in LOADED:
            text = path.read_text(encoding="utf-8")
            for pattern, what in NARRATIVE:
                with self.subTest(file=path.name, pattern=what):
                    self.assertIsNone(
                        pattern.search(text),
                        f"{path.relative_to(SKILL_DIR)} holds {what}; move it to HISTORY.md",
                    )

    def test_loaded_files_use_no_em_dashes(self) -> None:
        for path in LOADED:
            with self.subTest(file=path.name):
                self.assertNotIn("—", path.read_text(encoding="utf-8").replace(" — <", ""))


class SkillLinksTest(unittest.TestCase):
    def test_every_relative_link_and_anchor_in_the_skill_resolves(self) -> None:
        validation = validate_plugins.Validation()
        for path in [*LOADED, HISTORY]:
            validate_plugins.validate_markdown_links(path, validation)
        self.assertEqual(validation.errors, [])

    def test_every_history_entry_names_the_rule_it_justifies(self) -> None:
        text = HISTORY.read_text(encoding="utf-8")
        headings = re.findall(r"^## (.+)$", text, re.MULTILINE)
        self.assertGreater(len(headings), 10)
        for heading in headings[1:]:
            with self.subTest(heading=heading):
                links = re.findall(r"\]\(([^)]+)\)", heading)
                self.assertTrue(links, "a history entry links to the rule it justifies")
                for link in links:
                    self.assertNotIn("HISTORY.md", link)

    def test_only_the_entry_file_links_to_history_and_it_says_not_to_load_it(self) -> None:
        for path in LOADED:
            text = path.read_text(encoding="utf-8")
            with self.subTest(file=path.name):
                if path.name == "SKILL.md":
                    self.assertIn("never load it during a run", text)
                else:
                    self.assertNotRegex(text, r"\]\([^)]*HISTORY\.md")

    def test_every_script_the_skill_names_exists(self) -> None:
        names = set()
        for path in [*LOADED, SKILL_DIR / "agents" / "openai.yaml"]:
            text = path.read_text(encoding="utf-8")
            names.update(re.findall(r"\$S/([\w.-]+\.(?:py|sh))", text))
            names.update(re.findall(r"burndown/scripts/([\w.-]+\.(?:py|sh))", text))
            names.update(
                re.findall(
                    r"`((?:run_state|dispatch|supervise|checkpoint|wt|watch_pr|"
                    r"surface_lock|suite_lock|check_handback|sized_suites|affected_tests)\.py)",
                    text,
                )
            )
        self.assertTrue(names)
        for name in sorted(names):
            with self.subTest(script=name):
                self.assertTrue((SCRIPTS / name).is_file(), f"{name} is named but missing")

    def test_every_script_has_a_test_module(self) -> None:
        tests = {p.name for p in Path(__file__).resolve().parent.glob("test_burndown_*.py")}
        self.assertTrue(
            {
                "test_burndown_run_state.py",
                "test_burndown_dispatch.py",
                "test_burndown_supervise.py",
                "test_burndown_worktree.py",
                "test_burndown_handback.py",
                "test_burndown_watch_pr.py",
                "test_burndown_surface_lock.py",
                "test_burndown_shell.py",
                "test_burndown_replay.py",
                "test_burndown_sized_suites.py",
                "test_burndown_affected_tests.py",
                "test_burndown_resolve_page.py",
            }
            <= tests
        )


class SkillShapeTest(unittest.TestCase):
    def test_the_codex_alias_is_a_relative_symlink_to_the_canonical_skill(self) -> None:
        alias = REPO_ROOT / ".agents" / "skills" / "burndown"
        self.assertTrue(alias.is_symlink())
        self.assertFalse(Path(alias.readlink()).is_absolute())
        self.assertEqual(alias.resolve(), SKILL_DIR.resolve())

    def test_the_frontmatter_names_the_skill_and_says_when_to_use_it(self) -> None:
        text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        front = yaml.safe_load(text.split("---", 2)[1])
        self.assertEqual(front["name"], "burndown")
        self.assertTrue(front["description"].startswith("Use when"))
        self.assertLessEqual(len(front["description"]), 300)

    def test_the_codex_metadata_still_points_at_the_skill(self) -> None:
        data = yaml.safe_load((SKILL_DIR / "agents" / "openai.yaml").read_text(encoding="utf-8"))
        interface = data["interface"]
        self.assertIn("$burndown", interface["default_prompt"])
        self.assertTrue(25 <= len(interface["short_description"]) <= 64)

    def test_every_stage_of_the_state_machine_appears_in_the_entry_file(self) -> None:
        text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        for stage in bdlib.STAGES:
            with self.subTest(stage=stage):
                self.assertIn(stage, text)

    def test_every_template_takes_the_run_directory(self) -> None:
        for path in sorted((SKILL_DIR / "templates").glob("*.md")):
            with self.subTest(template=path.name):
                self.assertIn("{{RUN_DIR}}", path.read_text(encoding="utf-8"))

    def test_the_builder_template_asks_for_the_section_the_hand_back_check_reads(self) -> None:
        for name in ("builder.md", "fix-round.md"):
            text = (SKILL_DIR / "templates" / name).read_text(encoding="utf-8")
            with self.subTest(template=name):
                self.assertIn("Unexplained failures", text)
                self.assertIn("{{RUN_DIR}}", text)

    def test_every_profile_holds_every_key_the_scripts_read(self) -> None:
        for name in ("compass", "paseo-plugins"):
            with self.subTest(profile=name):
                self.assert_profile_keys(bdlib.load_profile(bdlib.profile_path(name)))

    def assert_profile_keys(self, data: dict[str, Any]) -> None:
        for key in (
            "seed_minutes",
            "weights",
            "admission",
            "rss_ceiling_mb",
            "hang_minutes",
            "failure_strings",
            "codex_args",
            "codex_resume_args",
            "agy_args",
            "claude_args",
            "strip_env",
            "push_hosts",
            "surfaces",
        ):
            with self.subTest(key=key):
                self.assertIn(key, data)
        self.assertNotIn("extends", data)
        self.assertNotIn("danger-full-access", json.dumps(data))
        self.assertIn("GH_TOKEN", data["strip_env"])
        self.assertIn("SSH_AUTH_SOCK", data["strip_env"])


class ProfileLoadTest(unittest.TestCase):
    def test_the_default_is_compass_and_the_environment_names_another_by_name_or_path(self) -> None:
        compass = bdlib.load_profile(SKILL_DIR / "profile" / "compass.md")
        paseo = bdlib.load_profile(SKILL_DIR / "profile" / "paseo-plugins.md")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("BURNDOWN_PROFILE", None)
            self.assertEqual(bdlib.load_profile(), compass)
            os.environ["BURNDOWN_PROFILE"] = "paseo-plugins"
            self.assertEqual(bdlib.load_profile(), paseo)
            os.environ["BURNDOWN_PROFILE"] = str(SKILL_DIR / "profile" / "paseo-plugins.md")
            self.assertEqual(bdlib.load_profile(), paseo)

    def test_an_extending_profile_keeps_the_machine_settings_and_replaces_surfaces_whole(
        self,
    ) -> None:
        compass = bdlib.load_profile(bdlib.profile_path("compass"))
        paseo = bdlib.load_profile(bdlib.profile_path("paseo-plugins"))
        for key in ("admission", "weights", "codex_args", "strip_env", "failure_strings"):
            with self.subTest(key=key):
                self.assertEqual(paseo[key], compass[key])
        self.assertEqual(paseo["surfaces"]["serial"], ["ci_config", "release_config"])
        self.assertNotIn("web", paseo["surfaces"]["globs"])
        self.assertEqual(paseo["surfaces"]["fingerprint_command"], [])

    def test_a_profile_that_extends_itself_or_names_nothing_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            loop = Path(tmp) / "loop.md"
            loop.write_text('```json\n{"extends": "loop"}\n```\n', encoding="utf-8")
            with self.assertRaisesRegex(bdlib.BurndownError, "extends itself"):
                bdlib.load_profile(loop)
            blank = Path(tmp) / "blank.md"
            blank.write_text('```json\n{"extends": ""}\n```\n', encoding="utf-8")
            with self.assertRaisesRegex(bdlib.BurndownError, "must name a profile"):
                bdlib.load_profile(blank)


if __name__ == "__main__":
    unittest.main()
