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


def section(file: str, heading: str) -> str:
    text = (SKILL_DIR / file).read_text(encoding="utf-8")
    body = text.partition(f"\n## {heading}\n")[2].split("\n## ", 1)[0]
    return " ".join(body.split())


class CoordinatorInstructionsTest(unittest.TestCase):
    def test_i_check_the_five_recurring_defects_before_either_hand_back(self) -> None:
        for role in ("builder", "fix-round"):
            checks = section(f"templates/{role}.md", "Check against the base")
            for phrase in (
                "One table row per new rule",
                "goes red when the rule is removed",
                "inside every other kind of hidden value",
                "each caller's finished output",
                "terminal, the board",
                "Every spelling and entry point",
                "Ordering and late replies",
                "hand-back",
            ):
                with self.subTest(role=role, phrase=phrase):
                    self.assertIn(phrase, checks)

    def test_i_run_only_the_needed_scripts_checks_and_leave_stamps_to_the_coordinator(self) -> None:
        for role in ("builder", "fix-round"):
            prompt = " ".join((SKILL_DIR / f"templates/{role}.md").read_text().split())
            for phrase in (
                "scripts suite only if you touched `scripts/`",
                "python3 scripts/codex_parser_stamp.py --files",
                "python3 -m unittest scripts.tests.test_codex_case_sources scripts.tests.test_codex_parser_stamp",
                "raw-stamp",
                "Do not commit Codex parser stamps",
                "Codex derivation path",
            ):
                with self.subTest(role=role, phrase=phrase):
                    self.assertIn(phrase, prompt)
            self.assertNotIn("affected_tests.py", prompt)
        self.assertNotIn("affected_tests.py", section("cards/review.md", "Fix rounds"))

    def test_i_refresh_final_heads_and_queue_only_one_fingerprint_or_stack(self) -> None:
        final = section("cards/land.md", "Final heads")
        self.assertIn("coordinator refreshes stamps once after the final rebase", final)
        self.assertIn("bottom-up per affected head", final)
        self.assertIn("wait for any other armed or queued fingerprint stack or PR to land", final)
        self.assertIn(
            "If the fingerprint read fails, the old claim stands. Retry with `--repo <checkout>`.",
            section("cards/land.md", "Before opening"),
        )
        watch = section("cards/land.md", "Watch and land")
        self.assertIn("at most one fingerprinted PR per merge group", watch)
        self.assertIn("one stack", watch)
        self.assertIn("before arming", watch)

    def test_i_reset_the_fixture_and_check_each_head_before_landing(self) -> None:
        restack = section("profile/compass.md", "Restack values")
        self.assertIn(
            "start from the parent's stamp table and qualification fixture. Recheck callers.",
            restack,
        )
        self.assertIn(
            "If derivation reaches the change, refresh only the fixture and require re-freeze.",
            restack,
        )
        self.assertIn("Otherwise follow the compatibility proof above.", restack)
        self.assertIn("Test each head on 3.12 to 3.15.", restack)
        self.assertIn(
            "Leave parser stamps and qualification fixture refreshes to the coordinator after final rebase.",
            section("templates/agent-rules.md", "Git"),
        )
        self.assertIn(
            "Will fingerprinted PRs land apart or in one stack?",
            (SKILL_DIR / "templates/checkpoint.md").read_text(),
        )

    def test_the_history_explains_which_check_compares_the_frozen_packet(self) -> None:
        self.assertIn(
            "The case-source module checks the frozen packet against the current stamp.",
            " ".join(HISTORY.read_text().split()),
        )

    def test_i_keep_the_dashboard_workdir_out_of_shared_mac_temporary_storage(self) -> None:
        build = section("cards/build.md", "What the builder does")
        self.assertIn("macOS", build)
        self.assertIn("`TMPDIR` outside `/private/tmp`", build)

    def test_my_active_upper_draft_stays_off_trunk_after_partial_landing(self) -> None:
        stacks = section("cards/land.md", "Stacks")
        self.assertIn("Open parallel drafts separately", stacks)
        self.assertIn("Only for permitted restacks use `gh stack rebase --no-trunk`", stacks)
        self.assertNotIn("`gh stack rebase`", stacks)
        final = section("cards/land.md", "Final heads")
        self.assertIn("Every sync must wait for review and fixes on all branches it touches", final)
        watch = section("cards/land.md", "Watch and land")
        self.assertIn("After partial landing defer `gh stack sync` to Final heads", watch)
        self.assertIn("Only after the whole stack lands run `gh stack sync --prune`", watch)

    def test_each_issue_links_to_the_layer_that_finishes_it(self) -> None:
        body = section("cards/land.md", "Titles and bodies")
        self.assertIn("finishing links only on the layer finishing each issue", body)

    def test_i_never_count_an_unavailable_scope_read_as_empty(self) -> None:
        self.assertIn(
            "Never count unavailable reads as empty.", section("cards/plan.md", "Load the scope")
        )

    def test_a_failed_replay_blocks_ready_even_without_a_diff(self) -> None:
        self.assertIn(
            "Failed replay or unintended diff blocks ready.",
            section("cards/land.md", "Before opening"),
        )

    def test_my_ready_dependent_pair_lands_together(self) -> None:
        stacks = section("cards/land.md", "Stacks")
        self.assertIn("Keep dependent drafts together across hand-backs", stacks)
        self.assertIn("never queue the base first within a slice of up to five", stacks)
        self.assertIn("Never link onto a queued PR", stacks)
        land = section("cards/land.md", "Watch and land")
        self.assertIn("whole ready stack once with `gh stack merge --squash --yes`", land)
        self.assertIn("at most five consecutive entries", land)

    def test_i_get_every_lens_on_the_same_draft_after_a_sibling_lands(self) -> None:
        lenses = section("cards/review.md", "Lenses")
        for phrase in (
            "Pin the draft head and base SHAs once",
            "contained lower tip",
            "git merge-base origin/main <head>",
            "wt.py new <run-dir> rv-<g>-a --detach --base <head> --group <g>",
            "--detach --base <base>",
            "--base-ref <base>",
            "{{BASE}}",
            "{{HEAD}}",
        ):
            self.assertIn(phrase, lenses)
        self.assertNotRegex(lenses, r"--stale-ok|rebase first|--base-ref origin/main")
        prompt = (SKILL_DIR / "templates/lens.md").read_text(encoding="utf-8")
        self.assertIn("draft", prompt.split("## What", 1)[0])
        self.assertIn("git diff {{BASE}}..{{HEAD}}", prompt)

    def test_i_see_only_final_verified_heads_enter_the_queue(self) -> None:
        submit = section("cards/land.md", "Final heads")
        for phrase in (
            "Wait for all layers in the slice to finish review and fixes.",
            "No main sync or rebase through REVIEW and FIX",
            "At SUBMIT before ready or arming",
            "once if needed",
            "gh stack sync",
            "rebase an independent branch",
            "reassess stamps and claims, rerun checks, probes and replay",
            "Push updated heads.",
            "headRefOid` matches local tip before waiting on CI.",
            "Only then `gh pr ready <n>`.",
        ):
            self.assertIn(phrase, submit)
            submit = submit.split(phrase, 1)[1]
        self.assertIn("current-head checks green", section("cards/land.md", "Watch and land"))

    def test_i_can_decide_packet_impact_for_each_group_before_approval(self) -> None:
        plan = section("cards/plan.md", "Print the plan")
        for phrase in (
            "Intersect each group's predicted paths",
            "scripts/codex_parser_stamp.py --files",
            "exact matches or none",
            "unknown on failed or incomplete reads",
            "inapplicable without the command",
            "Trace Codex callers.",
            "For each hit show reachability and packet decision.",
            "Changed derivation code requires re-freeze and fresh marks on merged `main`",
            "compatibility proof (no derivation path, PR explanation, case-source tests on 3.12 to 3.15)",
        ):
            self.assertIn(phrase, plan)
        review = (SKILL_DIR / "cards/review.md").read_text(encoding="utf-8")
        self.assertIn(
            "Recheck packet impact on each fix before pushing.", review.split("## Lenses")[0]
        )
        self.assertIn("including fixes", section("cards/land.md", "Before opening"))
        self.assertIn("ask again if impact changes", section("cards/land.md", "Before opening"))

    def test_i_see_expected_fix_time_before_review_begins(self) -> None:
        estimate = section("cards/plan.md", "Estimate and models")
        self.assertIn("both estimates", estimate)
        self.assertIn(
            "For standard and full adversarial include one fix round per group (assume 60 min given",
            estimate,
        )
        self.assertIn("lens time separately", estimate)
        self.assertIn("once on the critical path", estimate)
        approved = section("cards/plan.md", "After approval")
        self.assertIn("review_minutes=90 fix_minutes=60", approved)
        self.assertIn("estimate_hours", approved)

    def test_i_can_answer_in_plain_text_while_events_keep_flowing(self) -> None:
        start = section("SKILL.md", "Start or resume")
        self.assertIn("Always ask the owner in plain text", start)
        self.assertIn("Never use blocking question dialogs", start)
        self.assertIn("Re-arm the watcher", start)
        self.assertIn("wait <run-dir> start|stop", start)
        self.assertIn("Hold dependent work", start)

    def test_i_can_exclude_only_the_worktree_folder_before_a_macos_batch(self) -> None:
        setup = section(str(REPO_ROOT / "CONTRIBUTING.md"), "Development setup")
        self.assertIn("On macOS", setup)
        self.assertIn("only this checkout's hidden `.claude/worktrees` folder", setup)
        self.assertIn("Spotlight", setup)
        self.assertIn("won't index", setup)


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
                "test_burndown_guards.py",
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
