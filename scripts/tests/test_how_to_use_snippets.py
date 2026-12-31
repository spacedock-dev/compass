"""Run the reader's installed-copy commands without reaching a real dashboard."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASH = shutil.which("bash")


# The guides cut from the old HOW_TO_USE.md, in the index's order. Each is named by a literal path so
# that scripts/ci_scope.py runs these tests when one changes; GuidesKeepTheirSnippetsTest holds the
# list to the folder.
GUIDES = (
    # The snippet that sets SKILL moved here from guide 1, which keeps a pointer. It stays first
    # because the tests below run skill_snippets()[0] as that snippet.
    "docs/how-to/26-troubleshooting.md",
    "docs/how-to/01-find-launcher.md",
    "docs/how-to/02-old-python.md",
    "docs/how-to/03-ask-from-a-session.md",
    "docs/how-to/04-ask-lane.md",
    "docs/how-to/05-live-board.md",
    "docs/how-to/06-codex-hooks.md",
    "docs/how-to/07-droid-hooks.md",
    "docs/how-to/08-pi-prompts.md",
    "docs/how-to/09-opencode-waits.md",
    "docs/how-to/10-missing-harness.md",
    "docs/how-to/11-nest-a-run.md",
    "docs/how-to/12-check-progress.md",
    "docs/how-to/13-managed-settings.md",
    "docs/how-to/14-project-checks.md",
    "docs/how-to/15-gitlab-pipeline.md",
    "docs/how-to/16-stage-alert.md",
    "docs/how-to/19-usage-quota.md",
    "docs/how-to/20-status-line.md",
    "docs/how-to/21-reach-nudges.md",
    "docs/how-to/22-quiet-hours.md",
    "docs/how-to/23-ports-and-state.md",
    "docs/how-to/24-stop-dashboard.md",
    "docs/how-to/25-turn-off.md",
    # Never part of that page, but its commands run a chosen copy too.
    "docs/how-to/29-qwen-code.md",
)
NEST_GUIDE = "docs/how-to/11-nest-a-run.md"
# A fence may sit inside a numbered step, so it is indented; textwrap.dedent in skill_snippets()
# gives bash the same text a column-0 fence would.
FENCED_BASH = re.compile(r"^[ ]*```bash\n(.*?)^[ ]*```", re.MULTILINE | re.DOTALL)


def skill_snippets() -> list[str]:
    commands: list[str] = []
    for guide in GUIDES:
        source = (ROOT / guide).read_text(encoding="utf-8")
        blocks = [textwrap.dedent(block) for block in FENCED_BASH.findall(source)]
        commands.extend(block for block in blocks if "$SKILL" in block or "SKILL=" in block)
        # The status example lives in a table rather than a fenced shell block.
        commands.extend(re.findall(r'`(python3 "\$SKILL/[^`]+)`', source))
    return commands


class GuidesKeepTheirSnippetsTest(unittest.TestCase):
    def test_every_guide_with_a_skill_snippet_is_run_here(self) -> None:
        for path in sorted((ROOT / "docs/how-to").glob("[0-9][0-9]-*.md")):
            relative = path.relative_to(ROOT).as_posix()
            source = path.read_text(encoding="utf-8")
            runs_skill = any("$SKILL" in block for block in FENCED_BASH.findall(source))
            if runs_skill:
                with self.subTest(guide=relative):
                    self.assertIn(relative, GUIDES, "A guide with a $SKILL snippet must be run")

    def test_a_reader_is_taught_to_choose_the_copy_before_the_first_snippet_runs(self) -> None:
        self.assertEqual("docs/how-to/26-troubleshooting.md", GUIDES[0])
        self.assertIn("unset SKILL", skill_snippets()[0])
        self.assertEqual(22, len(skill_snippets()), "Every snippet moved with its guide")

    def test_every_guide_that_runs_a_skill_snippet_links_the_section_that_sets_it(self) -> None:
        for guide in GUIDES[1:]:
            source = (ROOT / guide).read_text(encoding="utf-8")
            if not any("$SKILL" in block for block in FENCED_BASH.findall(source)):
                continue
            with self.subTest(guide=guide):
                self.assertIn("(26-troubleshooting.md#several-installed-copies)", source)
                self.assertNotIn("(01-find-launcher.md)", source)


@unittest.skipUnless(os.name == "posix" and BASH, "The documented snippets use POSIX Bash")
class AReaderChoosesTheInstalledCopyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="compass snippets ")
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.bin = self.home / "bin"
        self.bin.mkdir()
        self.calls = self.home / "calls.jsonl"
        self.parents = self.home / "parents.jsonl"
        # An allowlist of environment variables keeps inherited harness identities,
        # relocated stores and Python startup customizations out of these shells.
        self.env = {
            "COORDINATOR_SID": "abcdef12-3456-7890-abcd-ef1234567890",
            "CLAUDE_CODE_SESSION_ID": "abcdef12-3456-7890-abcd-ef1234567890",
            "CODEX_THREAD_ID": "fedcba98-3456-7890-abcd-ef1234567890",
            "PARENT_CALLS": str(self.parents),
            "HOME": str(self.home),
            "PATH": str(self.bin) + os.pathsep + os.defpath,
            "SNIPPET_CALLS": str(self.calls),
        }
        python = self.bin / "python3"
        python.symlink_to(sys.executable)
        for command in ("pi", "codex", "claude"):
            stub = self.bin / command
            stub.write_text(
                f"#!{sys.executable}\n"
                "import json, os, sys\n"
                "with open(os.environ['SNIPPET_CALLS'], 'a') as out:\n"
                "    out.write(json.dumps(sys.argv) + '\\n')\n"
                "with open(os.environ['PARENT_CALLS'], 'a') as out:\n"
                "    out.write(json.dumps({'parent': os.environ.get('COMPASS_PARENT_SESSION')}) + '\\n')\n",
                encoding="utf-8",
            )
            stub.chmod(0o755)

    def install(self, cache: str, version: str) -> Path:
        skill = self.home / cache / "example/compass" / version / "skills/compass"
        skill.mkdir(parents=True)
        (skill / "launch.py").write_text(
            "import json, os, sys\n"
            "with open(os.environ['SNIPPET_CALLS'], 'a') as out:\n"
            "    out.write(json.dumps(sys.argv) + '\\n')\n",
            encoding="utf-8",
        )
        (skill / "server.py").write_text("raise AssertionError('stub only')\n", encoding="utf-8")
        for filename in ("pi_extension.js", "opencode_plugin.js", "mcp_server.py"):
            (skill / filename).write_text("// selected copy\n", encoding="utf-8")
        return skill

    def run_snippet(self, snippet: str, answer: str = "") -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [BASH or "/bin/bash", "--noprofile", "--norc", "-c", snippet],
            cwd=self.home,
            env=self.env,
            input=answer,
            text=True,
            capture_output=True,
            check=False,
            timeout=10,
        )

    def recorded_calls(self) -> list[list[str]]:
        if not self.calls.exists():
            return []
        return [json.loads(line) for line in self.calls.read_text().splitlines()]

    def test_launcher_snippets_forward_the_measured_coordinators_identity(self) -> None:
        chosen = self.install(".codex/plugins/cache", "active build")
        source = (ROOT / NEST_GUIDE).read_text(encoding="utf-8")
        section = source.split("# Nest a launched run under its coordinator", 1)[1]
        blocks = FENCED_BASH.findall(section)
        for harness, variable in (
            ("claude", "CLAUDE_CODE_SESSION_ID"),
            ("codex", "CODEX_THREAD_ID"),
        ):
            examples = [
                block
                for block in blocks
                if 'COMPASS_PARENT_SESSION="' + harness + ":$" + variable + '"' in block
            ]
            self.assertTrue(examples, harness)
            for block in examples:
                self.env["SKILL"] = str(chosen)
                result = self.run_snippet(block)
                self.assertEqual(0, result.returncode, result.stderr)
                forwarded = [
                    json.loads(line)["parent"] for line in self.parents.read_text().splitlines()
                ]
                self.assertTrue(forwarded)
                self.assertEqual({harness + ":" + self.env[variable]}, set(forwarded))
                self.parents.unlink()

    def test_a_reader_runs_the_chosen_copy_regardless_of_cache_discovery_order(self) -> None:
        # A return to find | head -1 launches the wrong version in one of the orders.
        for cache in (".claude/plugins/cache", ".codex/plugins/cache", ".gemini/config/plugins"):
            for versions in (("old build", "new build"), ("new build", "old build")):
                with self.subTest(cache=cache, versions=versions):
                    for version in versions:
                        self.install(cache, version)
                    chosen = self.home / cache / "example/compass/old build/skills/compass"
                    result = self.run_snippet(skill_snippets()[0], str(chosen) + "\n")
                    calls = self.recorded_calls()
                    self.calls.unlink(missing_ok=True)
                    shutil.rmtree(self.home / cache)
                    self.assertEqual(0, result.returncode, result.stderr)
                    self.assertEqual(
                        [[str(chosen / "launch.py"), str(chosen / "server.py"), "--diagnose"]],
                        calls,
                        "The reader's choice must beat cache discovery order and version age",
                    )

    def test_a_reader_sees_candidates_without_launching_one_when_no_choice_is_made(self) -> None:
        candidates = [self.install(".claude/plugins/cache", v) for v in ("old", "new")]
        # A stale choice from an earlier shell session must not survive a refused selection.
        self.env["SKILL"] = str(candidates[0])
        for answer in ("", "\n"):
            with self.subTest(answer=answer):
                result = self.run_snippet(
                    skill_snippets()[0] + '\nprintf "remaining=%s" "${SKILL-unset}"\n', answer
                )
                self.assertEqual(
                    [], self.recorded_calls(), "Listing candidates must never launch a copy"
                )
                for candidate in candidates:
                    self.assertIn(str(candidate), result.stdout)
                self.assertIn("remaining=unset", result.stdout)
                self.assertIn("choose", (result.stdout + result.stderr).lower())

    def test_a_reader_sees_and_can_choose_a_symlinked_install(self) -> None:
        real_skill = self.install("linked checkout", "active build")
        linked_install = self.home / ".codex/plugins/cache/example/compass/linked build"
        linked_install.parent.mkdir(parents=True)
        linked_install.symlink_to(real_skill.parents[1], target_is_directory=True)
        chosen = linked_install / "skills/compass"
        for answer in ("", str(chosen) + "\n"):
            with self.subTest(answer=answer):
                result = self.run_snippet(skill_snippets()[0], answer)
                self.assertIn(str(chosen), result.stdout)
                self.assertEqual(
                    [[str(chosen / "launch.py"), str(chosen / "server.py"), "--diagnose"]]
                    if answer
                    else [],
                    self.recorded_calls(),
                )
                if answer:
                    self.assertEqual(0, result.returncode, result.stderr)

    def test_a_reader_cannot_run_a_copy_missing_either_neighboring_launcher(self) -> None:
        for missing in ("launch.py", "server.py"):
            with self.subTest(missing=missing):
                chosen = self.install(".claude/plugins/cache", missing)
                (chosen / missing).unlink()
                self.env["SKILL"] = str(chosen)
                result = self.run_snippet(skill_snippets()[0], str(chosen) + "\n")
                self.assertEqual([], self.recorded_calls(), "An incomplete copy must not run")
                self.assertNotEqual(0, result.returncode)
                self.assertIn("launch.py", result.stderr)
                self.assertIn("server.py", result.stderr)

    def test_a_reader_cannot_use_a_directory_named_like_a_launcher(self) -> None:
        chosen = self.install(".claude/plugins/cache", "broken")
        (chosen / "server.py").unlink()
        (chosen / "server.py").mkdir()
        result = self.run_snippet(skill_snippets()[0], str(chosen) + "\n")
        self.assertEqual([], self.recorded_calls())
        self.assertNotEqual(0, result.returncode)

    def test_a_reader_runs_every_skill_snippet_with_spaces_in_the_selected_path(self) -> None:
        chosen = self.install(".codex/plugins/cache", "active build")
        snippets = skill_snippets()
        self.assertGreaterEqual(len(snippets), 8, "Exercise fenced snippets and the table command")
        for snippet in snippets:
            with self.subTest(snippet=snippet):
                # Each example gets the same validated selection, never a real launcher.
                # Guide 05 sets PORT once on its own line, so a reader's shell has it by the
                # time the check commands run. Guide 29 sets PY and ID the same way.
                script = (
                    snippets[0]
                    if snippet == snippets[0]
                    else snippets[0] + '\nPORT=4553\nPY="$(command -v python3)"\n' + snippet
                )
                result = self.run_snippet(script, str(chosen) + "\n")
                self.assertEqual(0, result.returncode, result.stderr)
                calls = self.recorded_calls()
                self.assertTrue(calls, "The selection must diagnose the chosen copy")
                for call in calls:
                    if Path(call[0]).name == "pi":
                        self.assertEqual(["-e", str(chosen / "pi_extension.js")], call[1:])
                    elif Path(call[0]).name == "claude":
                        self.assertEqual(["-p", "Review the parser documentation"], call[1:])
                    elif Path(call[0]).name == "codex" and call[1:2] == ["exec"]:
                        self.assertEqual(["exec", "Review the parser tests"], call[1:])
                    elif Path(call[0]).name == "codex":
                        self.assertEqual(
                            [
                                "mcp",
                                "add",
                                "compass",
                                "--env",
                                f"COMPASS_HOME={self.home}/.compass",
                                "--",
                                "python3",
                                str(chosen / "launch.py"),
                                str(chosen / "mcp_server.py"),
                            ],
                            call[1:],
                        )
                    elif len(call) > 1 and Path(call[1]).name == "event_hook.py":
                        # The check steps feed the board a hook event the way a harness would.
                        self.assertEqual(str(chosen / "launch.py"), call[0])
                        self.assertEqual(str(chosen / "event_hook.py"), call[1])
                        self.assertIn(
                            call[2:],
                            [
                                ["claude"],
                                ["codex"],
                                ["claude", "4871"],
                                ["claude", "4553"],
                                ["qwen", "4553"],
                            ],
                        )
                    elif len(call) > 1 and Path(call[1]).name == "notify_hook.py":
                        # Guide 05's Notification check names the board by URL, not by port.
                        self.assertEqual(str(chosen / "launch.py"), call[0])
                        self.assertEqual(["http://127.0.0.1:4553/api/notify"], call[2:])
                    else:
                        self.assertEqual(str(chosen / "launch.py"), call[0])
                        self.assertEqual(str(chosen / "server.py"), call[1])
                        self.assertIn(
                            call[2:],
                            [
                                ["--diagnose"],
                                ["--sessions", "waiting"],
                                ["--sessions", "--port", "4553"],
                                ["--port", "4601", "--status"],
                                ["--port", "4553", "--stop"],
                                [
                                    "--set-group",
                                    "Parser team",
                                    "--session",
                                    "claude:" + self.env["COORDINATOR_SID"],
                                ],
                                [
                                    "--set-group",
                                    "Parser team",
                                    "--session",
                                    "codex:" + self.env["CODEX_THREAD_ID"],
                                ],
                                [
                                    "--set-group",
                                    "",
                                    "--session",
                                    "claude:" + self.env["COORDINATOR_SID"],
                                ],
                            ],
                        )
                if "opencode_plugin.js" in snippet:
                    self.assertEqual(
                        "// selected copy\n",
                        (self.home / ".opencode/plugin/compass.js").read_text(encoding="utf-8"),
                    )
                self.calls.unlink()


if __name__ == "__main__":
    unittest.main()
