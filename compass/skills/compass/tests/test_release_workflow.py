"""The release workflow keeps its credentials away from dependency code.

The job that holds the deploy key can push to main and move release tags past both
rulesets, so these tests pin the boundary rather than the steps: which job has which
permission, what each checkout persists, and that nothing which runs `node`, `pnpm`
or a package script shares a job with the key.
"""

from __future__ import annotations

import copy
import json
import os
import re
import shlex
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, cast
from unittest import mock

import yaml

if TYPE_CHECKING:
    from collections.abc import Callable

from .test_quality_gate import BASH, _ci_scope, runs_if
from .test_workflow_caches import (
    BOOTSTRAP_RUN,
    assert_locked_pnpm,
    holds_write_credential,
    names_a_secret,
    parse_yaml,
    restores_a_cache,
    workflow_documents,
    workflow_nodes,
)

ROOT = Path(__file__).resolve().parents[4]
RELEASE = ROOT / ".github/workflows/release.yml"
GATE = ROOT / ".github/workflows/quality-gate.yml"
SHA = re.compile(r"^[0-9a-f]{40}$")
FRONTEND_TOOLS = ("setup-node", "pnpm/setup", "pnpm/action-setup")
NODE_COMMAND = re.compile(
    r"(?<![\w./-])(node|nodejs|pnpm|npm|npx|corepack|yarn|bun|deno)(?![\w-])", re.IGNORECASE
)


def load(path: Path) -> dict[str, Any]:
    return cast("dict[str, Any]", parse_yaml(path.read_text(encoding="utf-8")))


def jobs() -> dict[str, Any]:
    return cast("dict[str, Any]", load(RELEASE)["jobs"])


def steps(job: str) -> list[dict[str, Any]]:
    return cast("list[dict[str, Any]]", jobs()[job]["steps"])


def commands(job: str) -> list[str]:
    return [step["run"] for step in steps(job) if "run" in step]


def code(command: str) -> str:
    """The command without its comment lines, which explain a rule by naming it."""
    return "\n".join(line for line in command.splitlines() if not line.lstrip().startswith("#"))


def uses(job: str, action: str) -> list[dict[str, Any]]:
    return [step for step in steps(job) if step.get("uses", "").startswith(f"{action}@")]


def serialized(value: Any) -> str:
    return str(yaml.safe_dump(value, sort_keys=True))


class JobGraphTest(unittest.TestCase):
    def test_a_completed_release_skips_verification_and_build_before_they_start(self) -> None:
        for name in ("verify-frontend", "verify-tree", "build-cli"):
            with self.subTest(job=name):
                self.assertEqual(
                    "needs.resolve.outputs.mode == 'fresh' || needs.resolve.outputs.mode == 'resume'",
                    jobs()[name].get("if"),
                )
        for name in ("attest-cli", "release", "attach-cli", "marketplace", "homebrew"):
            with self.subTest(job=name):
                self.assertNotIn("if", jobs()[name])

    def test_the_release_is_resolve_then_verify_and_build_then_publish_then_attach(self) -> None:
        self.assertEqual(
            {
                "resolve",
                "verify-frontend",
                "verify-tree",
                "build-cli",
                "attest-cli",
                "release",
                "attach-cli",
                "marketplace",
                "homebrew",
            },
            set(jobs()),
        )
        # The listing follows the release alone: it must see `stable` already advanced, and a
        # failed archive attach is no reason to hold it back.
        self.assertEqual({"resolve", "release"}, set(jobs()["marketplace"]["needs"]))
        # The formula names the archives and their checksums, so it waits for them to be
        # attached; it does not need the marketplace.
        self.assertEqual({"resolve", "attach-cli"}, set(jobs()["homebrew"]["needs"]))
        self.assertEqual("resolve", jobs()["verify-frontend"]["needs"])
        self.assertEqual("resolve", jobs()["verify-tree"]["needs"])
        self.assertEqual("resolve", jobs()["build-cli"]["needs"])
        self.assertEqual(
            {
                "resolve",
                "verify-frontend",
                "verify-tree",
                "build-cli",
                "attest-cli",
            },
            set(jobs()["release"]["needs"]),
        )
        self.assertEqual(
            {"resolve", "build-cli", "attest-cli", "release"}, set(jobs()["attach-cli"]["needs"])
        )
        self.assertEqual({"resolve", "build-cli"}, set(jobs()["attest-cli"]["needs"]))
        self.assertNotIn("needs", jobs()["resolve"])

    def test_only_a_tag_push_triggers_it_and_it_never_cancels_a_running_release(self) -> None:
        workflow = load(RELEASE)
        triggers = (
            cast("dict[Any, Any]", workflow).get(True) or workflow["on"]
        )  # PyYAML reads a bare `on` as True
        self.assertEqual({"push"}, set(triggers))
        self.assertEqual({"tags"}, set(triggers["push"]))
        self.assertEqual("release", workflow["concurrency"]["group"])
        self.assertFalse(workflow["concurrency"]["cancel-in-progress"])
        self.assertNotIn("pull_request_target", serialized(workflow))

    def test_every_action_is_pinned_to_an_immutable_sha(self) -> None:
        for name, job in jobs().items():
            for step in job["steps"]:
                if "uses" in step:
                    with self.subTest(job=name, action=step["uses"]):
                        self.assertRegex(step["uses"].split("@", 1)[1], SHA)

    def test_every_job_and_run_step_has_a_timeout(self) -> None:
        for name, job in jobs().items():
            self.assertGreater(job["timeout-minutes"], 0, name)
            for step in job["steps"]:
                if "run" in step and name != "release":
                    with self.subTest(job=name, step=step.get("name")):
                        self.assertGreater(step.get("timeout-minutes", 0), 0)

    def test_workflow_default_token_is_read_only(self) -> None:
        self.assertEqual({"contents": "read"}, load(RELEASE)["permissions"])


TREE_JOBS = ("verify-tree",)


def tree_shards(release_jobs: dict[str, Any]) -> list[str]:
    """Each dashboard command the matrix legs run, with the leg's shard filled in."""
    job = release_jobs["verify-tree"]
    return [
        command.replace('"$SHARD/', f"{shard}/").replace('" -s', " -s")
        for command in dashboard_commands(release_jobs)
        for shard in job["strategy"]["matrix"]["shard"]
    ]


def dashboard_commands(release_jobs: dict[str, Any]) -> list[str]:
    """Each dashboard suite command of the release, in job order."""
    return [
        line.strip()
        for job in release_jobs.values()
        for step in job["steps"]
        for line in code(step.get("run", "")).splitlines()
        if "scripts/run_tests.py" in line
    ]


def unproven(release_jobs: dict[str, Any]) -> set[str]:
    """The verifier jobs `release` could publish without: not waited for, or not compared."""
    release = release_jobs["release"]
    asserted = " ".join(
        code(step["run"]) for step in release["steps"] if "assert-checkout" in step.get("run", "")
    )
    missing = set()
    for name in release_jobs:
        if not name.startswith("verify-"):
            continue
        output = f"${{{{ needs.{name}.outputs.verified }}}}"
        compared = [
            variable
            for variable, value in release["env"].items()
            if value == output and f'--verified "${variable}"' in asserted
        ]
        if name not in release["needs"] or not compared:
            missing.add(name)
    return missing


class EveryReleaseVerifierIsRequiredTest(unittest.TestCase):
    def test_a_release_cannot_start_without_every_verifier_and_its_commit(self) -> None:
        self.assertEqual(set(), unproven(jobs()))
        # A condition of its own would let `release` run after a failed or skipped need.
        self.assertNotIn("if", jobs()["release"])

    def test_dropping_a_part_from_what_release_needs_is_caught(self) -> None:
        for name in ("verify-frontend", *TREE_JOBS):
            with self.subTest(job=name):
                changed = jobs()
                changed["release"]["needs"].remove(name)
                self.assertEqual({name}, unproven(changed))

    def test_a_part_whose_commit_is_not_compared_is_caught(self) -> None:
        changed = jobs()
        # One part's output answering for another.
        changed["release"]["env"]["VERIFIED_TREE"] = changed["release"]["env"]["VERIFIED_FRONTEND"]
        self.assertEqual({"verify-tree"}, unproven(changed))
        changed = jobs()
        for step in changed["release"]["steps"]:
            if "assert-checkout" in step.get("run", ""):
                step["run"] = step["run"].replace('--verified "$VERIFIED_TREE"', "")
        self.assertEqual({"verify-tree"}, unproven(changed))

    def test_the_parts_together_run_every_dashboard_test_once(self) -> None:
        shards = []
        for command in tree_shards(jobs()):
            words = shlex.split(command)
            index, count = words[words.index("--shard") + 1].split("/")
            shards.append((int(index), int(count)))
        # A clean interpreter, as the release runs it: discovery imports every test module.
        script = (
            "import json, sys; sys.path.insert(0, 'scripts'); import run_tests\n"
            "def ids(shard):\n"
            "    units = run_tests.discover('compass/skills/compass/tests', '.', 'test*.py', shard)\n"
            "    return [test.id() for tests in units.values() for test in tests]\n"
            f"print(json.dumps([ids(shard) for shard in [None, *{shards}]]))\n"
        )
        done = subprocess.run(
            [sys.executable, "-c", script],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=True,
        )
        whole, *parts = json.loads(done.stdout.splitlines()[-1])
        self.assertGreater(len(whole), 10_000)
        self.assertEqual(len(jobs()["verify-tree"]["strategy"]["matrix"]["shard"]), len(parts))
        self.assertEqual(sorted(whole), sorted(test for part in parts for test in part))


class CiLimitsTest(unittest.TestCase):
    """A release step that runs a command CI runs gets the limit CI gives it.

    The first release run to use the shared frontend suite timed out at 3 minutes on a suite that
    had passed, because the gate gave the same command 6. Nothing ties the two files together,
    so a limit raised in one is forgotten in the other: this does.
    """

    @staticmethod
    def command(step: dict[str, Any]) -> str:
        return " ".join(code(step["run"]).split())

    def ci_limits(self) -> dict[str, set[int]]:
        found: dict[str, set[int]] = {}
        for path in sorted((ROOT / ".github/workflows").glob("*.yml")):
            if path == RELEASE:
                continue
            for job in (load(path).get("jobs") or {}).values():
                for step in job.get("steps", []):
                    if "run" in step and "timeout-minutes" in step:
                        found.setdefault(self.command(step), set()).add(step["timeout-minutes"])
        return found

    def test_a_release_step_has_the_limit_ci_gives_the_same_command(self) -> None:
        ci = self.ci_limits()
        shared = 0
        for name, job in jobs().items():
            for step in job["steps"]:
                if "run" not in step or "timeout-minutes" not in step:
                    continue
                twin = ci.get(self.command(step))
                if not twin:
                    continue
                shared += 1
                with self.subTest(job=name, step=step.get("name")):
                    self.assertEqual(
                        max(twin),
                        step["timeout-minutes"],
                        f"release.yml gives '{step.get('name')}' {step['timeout-minutes']} "
                        f"minutes and CI gives the same command {max(twin)}. Keep them equal: "
                        "when a limit rises in one workflow, raise it in the other.",
                    )
        # A guard on the guard: the frontend suite is shared, so some steps must match.
        self.assertGreaterEqual(shared, 5)

    def test_the_shared_frontend_suite_is_among_the_steps_held_equal(self) -> None:
        ci = self.ci_limits()
        self.assertIn("pnpm test", ci)
        suite = [s for s in steps("verify-frontend") if s.get("run") == "pnpm test"]
        self.assertEqual(1, len(suite))
        self.assertEqual(max(ci["pnpm test"]), suite[0]["timeout-minutes"])

    def test_the_chromium_install_runs_the_gates_split_steps_held_to_its_limits(self) -> None:
        """The release installs the browser and its host packages as the Storybook job does.

        `--with-deps` timed out on the Ubuntu mirror's font downloads in the gate, and the release ran
        the same single step with the same 5 minutes. Each split step must have a twin in CI, so the
        limit test above holds them equal.
        """
        ci = self.ci_limits()
        release = [s for s in steps("verify-frontend") if "run" in s]
        self.assertFalse(any("--with-deps" in s["run"] for s in release))
        self.assertFalse(any("install-deps" in s["run"] for s in release))
        for fragment in ("pnpm exec playwright install chromium",):
            (step,) = [s for s in release if fragment in s["run"]]
            with self.subTest(fragment=fragment):
                self.assertIn(self.command(step), ci, "no CI twin, so no limit is held equal")


SHELL_TOKEN = re.compile(
    r"""(?P<comment>\#[^\n]*)|(?P<boundary>\n|&&|\|\||[;&|])"""
    r"""|(?P<redirect><<<|<<-?|[<>]+)"""
    r"""|(?P<word>(?:\$\{\{.*?\}\}|'[^']*'|"(?:\\.|[^"\\])*"|\\[^\n]|[^\s'";&|<>\\])+)""",
    re.DOTALL,
)
SHELL_PREFIXES = {"if", "then", "elif", "else", "do", "!", "{"}
SHELL_ASSIGNMENT = re.compile(r"([a-zA-Z_]\w*)=(.*)", re.DOTALL)
PR_WORKFLOWS = ("quality-gate.yml", "validate.yml")


def after_heredocs(run: str, cursor: int, heredocs: list[tuple[str, bool]]) -> int:
    for delimiter, strip_tabs in heredocs:
        for line in run[cursor:].splitlines(keepends=True):
            cursor += len(line)
            candidate = line.lstrip("\t") if strip_tabs else line
            if candidate.rstrip("\n") == delimiter:
                break
    return cursor


def shell_commands(run: str) -> list[list[str]]:
    """Read simple shell commands without treating quoted text or heredoc bodies as commands."""
    run = run.replace("\\\n", "")
    commands = []
    words: list[str] = []
    heredocs: list[tuple[str, bool]] = []
    cursor = 0
    while match := SHELL_TOKEN.search(run, cursor):
        cursor = match.end()
        raw = match.group()
        if match.lastgroup == "boundary":
            if words:
                commands.append(words)
                words = []
            if raw == "\n":
                cursor = after_heredocs(run, cursor, heredocs)
                heredocs.clear()
        elif raw in {"<<", "<<-"} and (delimiter_match := SHELL_TOKEN.search(run, cursor)):
            cursor = delimiter_match.end()
            (delimiter,) = shlex.split(delimiter_match.group())
            heredocs.append((delimiter, raw == "<<-"))
        elif match.lastgroup == "word":
            # GitHub expands an unquoted expression before the shell would split its source.
            if "${{" in raw and not raw.startswith(("'", '"')):
                words.append(raw)
            else:
                words.extend(shlex.split(raw))
    if words:
        commands.append(words)
    return commands


def step_commands(step: dict[str, Any], *, include_env: bool = True) -> set[str]:
    commands = set()
    for words in shell_commands(step.get("run", "")):
        while words and words[0] in SHELL_PREFIXES:
            words.pop(0)
        env = {name: str(value) for name, value in step.get("env", {}).items()}
        while words and (assignment := SHELL_ASSIGNMENT.fullmatch(words[0])):
            name, value = assignment.groups()
            env[name] = value
            words.pop(0)
        if not words or words[0] in {"set", "echo", "printf", "fi", "done", "exit"}:
            continue
        if words[:2] == ["pnpm", "run"]:
            words.pop(1)
        settings = [f"{key}={env[key]}" for key in sorted(env)] if include_env else []
        commands.add(shlex.join([*settings, *words]))
    return commands


def _pr_atom(atom: str) -> str:
    atom = atom.strip().lower()
    negate = False
    while atom.startswith("!"):
        negate = not negate
        atom = atom[1:].strip()
    if comparison := re.fullmatch(r"(.*?)\s*(==|!=)\s*(.*?)", atom):
        left, operator, right = comparison.groups()
        if right == "github.event_name":
            left, right = right, left
        if left == "github.event_name" and (event := re.fullmatch(r"""(['"])([\w-]+)\1""", right)):
            is_pr = event[2] == "pull_request"
            atom = "true" if is_pr == (operator == "==") else "false"
    if atom not in {"true", "false"}:
        return "unknown"
    return "true" if (atom == "true") != negate else "false"


def _pr_expression(expression: str) -> str:
    branches = []
    for branch in expression.split("||"):
        terms = {_pr_atom(atom) for atom in branch.split("&&")}
        branches.append(
            "false" if "false" in terms else "unknown" if "unknown" in terms else "true"
        )
    return "true" if "true" in branches else "unknown" if "unknown" in branches else "false"


def can_run_on_pull_request(condition: str | bool) -> bool:
    if isinstance(condition, bool):
        return condition
    expression = condition.strip().removeprefix("${{").removesuffix("}}").strip()
    # A lane, runner, or status function can still allow the job to run on some PR.
    expression = re.sub(r"\b[\w-]+\([^()]*\)", "unknown", expression)
    while group := re.search(r"\(([^()]*)\)", expression):
        expression = (
            expression[: group.start()] + _pr_expression(group[1]) + expression[group.end() :]
        )
    return _pr_expression(expression) != "false"


class CiVerifyCommandsTest(unittest.TestCase):
    RELEASE_ONLY: ClassVar[dict[str, str]] = {
        'python3 scripts/release_transition.py assert-head --expected "$TARGET"': "Release verifies the checkout of an earlier job's resolved SHA.",
        """set -euo pipefail
if [ -n "$(git status --porcelain)" ]; then
echo "::error::verification changed the tracked tree, so it did not verify the target"
git status --porcelain
exit 1
fi""": "Release attests that the verified checkout stayed clean for publication.",
        """set -euo pipefail
SHA=$(git rev-parse HEAD)
if [ "$SHA" != "$TARGET" ]; then
echo "::error::verified $SHA but the target is $TARGET"
exit 1
fi
echo "sha=$SHA" >> "$GITHUB_OUTPUT"
""".strip(): "The frontend verifier hands its proven SHA to the publisher.",
        """set -euo pipefail
SHA=$(git rev-parse HEAD)
if [ "$SHA" != "$TARGET" ]; then
echo "::error::validated $SHA but the target is $TARGET"
exit 1
fi
echo "sha=$SHA" >> "$GITHUB_OUTPUT"
""".strip(): "The tree verifier hands its proven SHA to the publisher.",
        "python3 -m pip install --disable-pip-version-check --only-binary=:all: "
        "--require-hashes --requirement requirements-release.txt": "Validate installs the same hashed requirements and wheels with equivalent pip flags.",
        "'SHARD=${{ matrix.shard }}' python3 scripts/run_tests.py --shard '$SHARD/5' "
        "-s compass/skills/compass/tests -t .": (
            "The gate's runtime-floor runs these shards through its matrix variable; "
            "test_the_release_runs_the_dashboard_suite_the_way_pull_requests_do holds them equal."
        ),
    }

    @staticmethod
    def run_lines(run: str) -> list[str]:
        return [line.strip() for line in code(run).replace("\\\n", "").splitlines() if line.strip()]

    @staticmethod
    def covered_pr_commands() -> set[str]:
        commands = set()
        for name in PR_WORKFLOWS:
            workflow = load(WORKFLOWS / name)
            triggers = cast("dict[Any, Any]", workflow).get(True, workflow.get("on", {}))
            events = [triggers] if isinstance(triggers, str) else triggers or ()
            if "pull_request" not in events:
                continue
            for job in workflow["jobs"].values():
                if can_run_on_pull_request(job.get("if", True)):
                    for step in job.get("steps", []):
                        if can_run_on_pull_request(step.get("if", True)):
                            commands.update(step_commands(step))
        return commands

    def missing_pr_commands(self, release_jobs: dict[str, Any]) -> set[str]:
        ci = self.covered_pr_commands()
        missing = set()
        exceptions = {
            command
            for rule in self.RELEASE_ONLY
            if "\n" not in rule
            for command in step_commands({"run": rule})
        }
        for name in ("verify-frontend", *TREE_JOBS):
            for step in release_jobs[name]["steps"]:
                run = "\n".join(self.run_lines(step.get("run", "")))
                if run in self.RELEASE_ONLY:
                    continue
                # The simple reader cannot tell which substitutions execute or how their output
                # is used. Keep reviewed steps exact so edits to them get another review.
                if any(token in run for token in ("$(", "`", "<(", ">(")):
                    missing.add(f"review command substitution in {name}:\n{run}")
                else:
                    missing.update(step_commands(step) - ci - exceptions)
        return missing

    def test_release_verification_commands_run_on_pull_requests(self) -> None:
        self.assertEqual(set(), self.missing_pr_commands(jobs()))

    def test_a_new_command_in_a_multiline_release_step_needs_pr_coverage(self) -> None:
        changed = jobs()
        verify = next(
            step
            for step in changed["verify-tree"]["steps"]
            if "scripts/validate_plugins.py" in step.get("run", "")
        )
        command = "python3 scripts/release_only_check.py"
        verify["run"] += f"\n{command}\n"
        self.assertEqual({command}, self.missing_pr_commands(changed))

    def test_a_release_command_substitution_requires_pr_coverage_or_explicit_review(self) -> None:
        for run in (
            'result="$(pnpm run test:release-example)"',
            "result=$(pnpm run test:release-example)",
            'result="`pnpm run test:release-example`"',
            "echo <(pnpm run test:release-example)",
            "printf '%s' >(pnpm run test:release-example)",
        ):
            with self.subTest(run=run):
                changed = jobs()
                changed["verify-tree"]["steps"].append({"run": run})
                self.assertEqual(
                    {f"review command substitution in verify-tree:\n{run}"},
                    self.missing_pr_commands(changed),
                )

    def missing_with_counterpart(
        self,
        release_step: dict[str, Any],
        ci_step: dict[str, Any],
        *,
        job_if: str | bool = True,
        workflow: str = "quality-gate.yml",
    ) -> set[str]:
        changed = jobs()
        changed["verify-tree"]["steps"].append(release_step)
        target = WORKFLOWS / workflow
        real_load = load

        def with_counterpart(path: Path) -> dict[str, Any]:
            document = real_load(path)
            if path == target:
                document["jobs"]["counterpart"] = {"if": job_if, "steps": [ci_step]}
            return document

        with mock.patch(f"{__name__}.load", side_effect=with_counterpart):
            return self.missing_pr_commands(changed)

    def test_push_only_or_disabled_jobs_and_steps_do_not_cover_a_release_command(self) -> None:
        command = "python3 scripts/only_on_push.py"
        for condition in (
            "github.event_name == 'push'",
            "'push' == github.event_name",
            "'pull_request' != github.event_name",
            "${{ github.event_name != 'pull_request' }}",
            False,
            "${{ false }}",
            "!!false",
            "!!('push' == github.event_name)",
            "success() && (github.event_name == 'push' || false)",
        ):
            with self.subTest(condition=condition):
                self.assertEqual(
                    {command},
                    self.missing_with_counterpart(
                        {"run": command}, {"run": command}, job_if=condition
                    ),
                )
                self.assertEqual(
                    {command},
                    self.missing_with_counterpart(
                        {"run": command}, {"run": command, "if": condition}
                    ),
                )

    def test_a_condition_with_a_pull_request_branch_can_cover_a_command(self) -> None:
        step = {"run": "python3 scripts/two_events.py"}
        self.assertEqual(
            set(),
            self.missing_with_counterpart(
                step,
                step,
                job_if="github.event_name == 'push' || github.event_name == 'pull_request'",
            ),
        )

    def test_only_required_pr_workflows_count_even_when_another_has_a_pr_trigger(self) -> None:
        step = {"run": "claude plugin validate ./compass --strict"}
        self.assertEqual(
            {step["run"]},
            self.missing_with_counterpart(step, step, workflow="plugin-compatibility.yml"),
        )

    def test_heredoc_and_echoed_mentions_do_not_cover_a_release_command(self) -> None:
        command = "python3 scripts/printed_only.py"
        for run in (
            f"cat <<'INSTRUCTIONS'\n{command}\nINSTRUCTIONS",
            f"cat <<-INSTRUCTIONS\n\t{command}\n\tINSTRUCTIONS",
            f'echo "{command}"',
            f"echo 'instructions:\n{command}\n'",
        ):
            with self.subTest(run=run):
                self.assertEqual(
                    {command}, self.missing_with_counterpart({"run": command}, {"run": run})
                )

    def test_pnpm_run_and_inline_env_match_the_equivalent_gate_command(self) -> None:
        self.assertEqual(
            set(),
            self.missing_with_counterpart(
                {"run": 'set -eu && COMPASS_PROOF_MODE="CI fixture" pnpm run test:new'},
                {"env": {"COMPASS_PROOF_MODE": "CI fixture"}, "run": "pnpm test:new"},
            ),
        )
        changed = jobs()
        changed["verify-frontend"]["steps"].append({"run": "pnpm run typecheck"})
        self.assertEqual(set(), self.missing_pr_commands(changed))


class CiBrowserProofTest(unittest.TestCase):
    def test_a_retired_browser_proof_is_rejected_through_the_pnpm_run_alias(self) -> None:
        gate = load(GATE)
        gate["jobs"]["storybook"]["steps"].append({"run": "pnpm run test:css:browser"})
        with (
            mock.patch(f"{__name__}.load", return_value=gate),
            self.assertRaisesRegex(AssertionError, "retired browser proof"),
        ):
            self.test_storybook_runs_the_two_release_proofs_on_either_lane()

    def test_storybook_runs_the_two_release_proofs_on_either_lane(self) -> None:
        job = load(GATE)["jobs"]["storybook"]
        frontend = "needs.changes.outputs.frontend == 'true'"
        # Which lanes run the job is the detector's answer; the test below holds it to either lane.
        self.assertEqual(runs_if("storybook"), job.get("if"))
        run_steps = {step["run"]: step for step in job["steps"] if "run" in step}
        proofs = "matrix.part == 'proofs'"
        for script in ("pnpm build:storybook", "pnpm test:stories --offline"):
            self.assertEqual(f"{proofs} && {frontend}", run_steps[script].get("if"))
        for script in ("pnpm test:parser", "pnpm test:installed"):
            with self.subTest(script=script):
                step = run_steps.get(script, {})
                self.assertTrue(step, script)
                self.assertEqual(proofs, step.get("if"))
                self.assertNotIn("continue-on-error", step)
        # Every batch the runner splits the stories into has a leg, and the proofs have theirs.
        runner = (ROOT / "frontend/storybook/parts.mjs").read_text(encoding="utf-8")
        found = re.search(r"^export const SHARDS = (\d+);", runner, re.MULTILINE)
        assert found is not None
        shards = int(found[1])
        legs = ["proofs", *(str(index) for index in range(1, shards + 1))]
        # The legs each kind of change gets: the detector says whether the job runs and what
        # `frontend` is, and the shipped expression says which legs that answer starts.
        expression = job["strategy"]["matrix"]["part"].removeprefix("${{ ").removesuffix(" }}")
        python_form = expression.replace("needs.changes.outputs.frontend", "frontend")
        python_form = python_form.replace("&&", "and").replace("||", "or")
        ci_scope = _ci_scope()
        for change, (on, contract, expected) in {
            "frontend": (True, False, legs),
            "contract only": (False, True, ["proofs"]),
            "neither": (False, False, []),
        }.items():
            scope = ci_scope.Scope(
                python=False,
                frontend=on,
                contract=contract,
                reasons=(),
                mode=ci_scope.PULL_REQUEST,
            )
            names = {"fromJSON": json.loads, "false": False, "true": True}
            names["frontend"] = "true" if on else "false"
            with self.subTest(change=change):
                started = (
                    eval(python_form, {"__builtins__": {}}, names)  # noqa: S307 - our workflow
                    if scope.jobs()["storybook"]
                    else []
                )
                self.assertEqual(expected, started)
        stories = run_steps[f'pnpm test:stories --shard="$PART/{shards}"']
        self.assertEqual("matrix.part != 'proofs'", stories["if"])
        python = next(step for step in job["steps"] if step.get("id") == "python")
        self.assertEqual("3.12", python["with"]["python-version"])
        self.assertEqual(
            "${{ steps.python.outputs.python-path }}",
            run_steps["pnpm test:installed"]["env"]["COMPASS_TEST_PYTHON"],
        )
        ci_commands = {
            command
            for name in PR_WORKFLOWS
            for job in load(WORKFLOWS / name)["jobs"].values()
            for step in job.get("steps", [])
            for command in step_commands(step, include_env=False)
        }
        self.assertFalse(
            {
                command
                for command in ci_commands
                if re.match(r"pnpm test:(?:[\w-]+:)*browser(?: |$)", command)
            },
            "retired browser proof in a required PR workflow",
        )

    def test_the_detector_requires_storybook_whenever_either_lane_is_on(self) -> None:
        # The aggregate fails a job the detector said to run and that skipped
        # (test_frontend_quality_gate), so this answer is what makes the proofs required.
        ci_scope = _ci_scope()
        for mode in (ci_scope.PULL_REQUEST, ci_scope.QUEUE):
            for frontend, contract, expected in (
                (False, False, False),
                (True, False, True),
                (False, True, True),
            ):
                found = ci_scope.Scope(
                    python=False, frontend=frontend, contract=contract, reasons=(), mode=mode
                )
                with self.subTest(mode=mode, frontend=frontend, contract=contract):
                    self.assertIs(expected, found.jobs()["storybook"])


class NoCacheTest(unittest.TestCase):
    """No release job restores or saves a cache, including setup actions' post steps.

    actions/cache extracts an entry with `tar -xf ARCHIVE -P -C WORKSPACE`, and `-P` keeps `../` and
    absolute member names, so an entry writes wherever the runner user can before any later step can
    check it: over `node_modules/.bin/playwright`, say. Main's gate saves pip entries after running
    third-party code. A release build dependency could also shape a tag's entry if saving were
    allowed, so a re-run must not restore one. Checking the intended files after extraction cannot
    detect every write the archive already made. No release job restores or saves an entry.
    """

    def test_a_release_builder_never_restores_or_saves_a_cache(self) -> None:
        for name, job in jobs().items():
            for step in job["steps"]:
                with self.subTest(job=name, step=step.get("uses")):
                    self.assertFalse(restores_a_cache(step))

    def test_no_job_uses_a_cache_action(self) -> None:
        for name, job in jobs().items():
            for step in job["steps"]:
                with self.subTest(job=name, step=step.get("name")):
                    self.assertFalse(step.get("uses", "").startswith("actions/cache"))

    def test_the_browser_install_is_the_gates_step_word_for_word(self) -> None:
        (install,) = [
            s for s in steps("verify-frontend") if "playwright install chromium" in s.get("run", "")
        ]
        gate = load(GATE)["jobs"]["storybook"]["steps"]
        (twin,) = [s for s in gate if "playwright install chromium" in s.get("run", "")]
        self.assertEqual(twin["run"], install["run"])
        self.assertEqual(twin["timeout-minutes"], install["timeout-minutes"])


WORKFLOWS = ROOT / ".github/workflows"
# `pip`, `pip3`, `pip3.12`, `python -m pip` and `uv pip`, with any global options before `install`.
PIP_INSTALL = re.compile(r"\bpip[0-9.]*(?:\s+-\S+)*\s+install\b")
# Installers with no `--require-hashes` of their own spelling, so none may run beside a credential.
OTHER_INSTALLER = re.compile(r"(?<![\w.-])(?:uvx|pipx|uv\s+(?:sync|add|run|tool))(?![\w-])")
COMMAND_SEPARATOR = re.compile(r"&&|\|\||;|\|")
INLINE_COMMENT = re.compile(r"(?:^|\s)#.*$")
REQUIREMENT_FILE = re.compile(r"(?:--requirement|-r)[\s=]+(\S+)")
HASH = re.compile(r"--hash=sha256:[0-9a-f]{64}\b")
# Each hashed file a workflow installs, by the source it is generated from.
HASHED_FROM = {
    "requirements-validation.txt": "requirements-release.txt",
    "requirements-dev.in": "requirements-dev.txt",
    "requirements-cli.in": "requirements-cli.txt",
    "requirements-build.in": "requirements-build.txt",
}
# PyYAML published no CPython 3.15 wheel before 6.0.4, so that leg may build its hashed sdist, with
# build tools it installed hashed first: an isolated build would fetch setuptools and Cython unhashed.
SDIST_ALLOWED = frozenset({("quality-gate.yml", "platform-tests-current")})


def privileged(workflow: dict[str, Any], job: dict[str, Any]) -> bool:
    """Whether a job holds a write token or a secret, such as a deploy key."""
    return holds_write_credential(workflow, job)


def pip_installs(job: dict[str, Any]) -> list[str]:
    """Each pip install command on its own, so one command's flags cannot vouch for another's."""
    found = []
    for step in job.get("steps", []):
        joined = code(step.get("run", "")).replace("\\\n", " ")
        for line in joined.splitlines():
            commands = COMMAND_SEPARATOR.split(INLINE_COMMENT.sub("", line))
            found += [command.strip() for command in commands if PIP_INSTALL.search(command)]
    return found


def requirements(path: Path) -> dict[str, str]:
    """`name==version` pins by normalized name, whatever hashes or markers follow them."""
    text = path.read_text(encoding="utf-8").replace("\\\n", " ")
    pins = {}
    for line in text.splitlines():
        match = re.match(r"^([A-Za-z0-9_.-]+)==([0-9][0-9A-Za-z.]*)", line.strip())
        if match:
            pins[re.sub(r"[-_.]+", "-", match.group(1)).lower()] = match.group(2)
    return pins


class HashPinnedInstallTest(unittest.TestCase):
    """No pip install beside a write token or a deploy key admits a file by version alone.

    PyPI lets a maintainer add files to an existing release, though never replace one, so a
    version pin admits a more specific wheel uploaded later with a stolen credential. Pip prefers
    it, and its code runs beside the credential. `--require-hashes` against a file listing every
    file the version published when the pin was made admits none that came after.
    """

    def privileged_installs(self) -> dict[tuple[str, str], list[str]]:
        found = {}
        for path in sorted(WORKFLOWS.glob("*.y*ml")):
            workflow = load(path)
            for name, job in workflow["jobs"].items():
                installs = pip_installs(job)
                if installs and privileged(workflow, job):
                    found[path.name, name] = installs
        return found

    def test_every_install_beside_a_write_token_or_key_requires_hashes(self) -> None:
        found = self.privileged_installs()
        # The one that must always be found, so a parser that stopped finding it cannot pass
        # vacuously.
        self.assertIn(("release.yml", "release"), found)
        for (workflow, job), lines in found.items():
            for line in lines:
                with self.subTest(workflow=workflow, job=job, line=line):
                    self.assertIn("--require-hashes", line)
                    self.assertIn("--only-binary=:all:", line)
                    files = REQUIREMENT_FILE.findall(line)
                    self.assertTrue(files, "a hash pin lives in a requirements file")
                    for name in files:
                        self.assert_hashed(ROOT / name)

    def assert_hashed(self, path: Path) -> None:
        text = path.read_text(encoding="utf-8")
        entries = [
            entry
            for entry in re.split(r"(?<!\\)\n", text)
            if entry.strip() and not entry.lstrip().startswith("#")
        ]
        self.assertTrue(entries, path.name)
        for entry in entries:
            with self.subTest(file=path.name, entry=entry.split()[0]):
                self.assertRegex(entry.strip(), r"^[A-Za-z0-9_.-]+==[0-9][0-9A-Za-z.]*[ ;\\]")
                self.assertTrue(HASH.search(entry), "every requirement carries its hashes")
                for option in re.findall(r"--[a-z-]+", entry):
                    self.assertEqual("--hash", option, "no index, link or editable option")

    def test_the_hashed_file_pins_what_its_source_pins(self) -> None:
        # Each is generated from its source (the command is in its header); a bump to the source
        # that skipped regenerating would test one version and install another. A subset, not
        # equality: a pin with dependencies brings their hashed pins into the generated file.
        for source, generated in HASHED_FROM.items():
            want = requirements(ROOT / source)
            got = requirements(ROOT / generated)
            self.assertTrue(want, source)
            self.assert_hashed(ROOT / generated)
            for name, version in want.items():
                with self.subTest(file=generated, name=name):
                    self.assertEqual(version, got.get(name))

    def test_an_sdist_build_uses_only_build_tools_installed_by_hash_first(self) -> None:
        for workflow, job in sorted(SDIST_ALLOWED):
            lines = pip_installs(load(WORKFLOWS / workflow)["jobs"][job])
            with self.subTest(workflow=workflow, job=job):
                self.assertEqual(2, len(lines), lines)
                tools, sdist = lines
                self.assertIn("--only-binary=:all:", tools)
                self.assertIn("--require-hashes", tools)
                self.assertEqual(["requirements-build.txt"], REQUIREMENT_FILE.findall(tools))
                self.assertIn("--no-build-isolation", sdist)
                self.assertEqual(["requirements-release.txt"], REQUIREMENT_FILE.findall(sdist))
        self.assertEqual(
            {"setuptools", "cython"}, set(requirements(ROOT / "requirements-build.in"))
        )

    def test_every_workflow_install_admits_only_hashed_files(self) -> None:
        # Not only beside a credential: a read-only job's result is what the required gate trusts,
        # and the build jobs make the binary users install.
        seen = set()
        for path in sorted(WORKFLOWS.glob("*.y*ml")):
            for name, job in load(path)["jobs"].items():
                for line in pip_installs(job):
                    seen.add((path.name, name))
                    with self.subTest(workflow=path.name, job=name, line=line):
                        self.assertIn("--require-hashes", line)
                        if "--only-binary=:all:" not in line:
                            self.assertIn((path.name, name), SDIST_ALLOWED)
                            self.assertIn("--no-build-isolation", line)
                        files = REQUIREMENT_FILE.findall(line)
                        self.assertTrue(files, "a hash pin lives in a requirements file")
                        for file in files:
                            self.assertIn(file, set(HASHED_FROM.values()))
        for job in (
            ("release.yml", "verify-tree"),
            ("release.yml", "build-cli"),
            ("cli-package.yml", "package"),
            ("plugin-compatibility.yml", "latest-client-smoke"),
            ("quality-gate.yml", "lint"),
            ("quality-gate.yml", "coverage"),
            ("quality-gate.yml", "platform-tests-current"),
        ):
            self.assertIn(job, seen)

    def test_local_actions_cannot_hide_an_unhashed_pip_install(self) -> None:
        for name, document in workflow_documents().items():
            job = {
                "steps": [
                    node for node in workflow_nodes(document) if isinstance(node.get("run"), str)
                ]
            }
            for line in pip_installs(job):
                with self.subTest(document=name, line=line):
                    self.assertIn("--require-hashes", line)
                    files = REQUIREMENT_FILE.findall(line)
                    self.assertTrue(files)
                    for file in files:
                        self.assertIn(file, set(HASHED_FROM.values()))
                        self.assert_hashed(ROOT / file)

    def test_the_binary_build_installs_exactly_the_hashed_toolchain(self) -> None:
        # `--no-deps`: the file is the whole toolchain, so nothing it does not list is resolved.
        for workflow, job in (("release.yml", "build-cli"), ("cli-package.yml", "package")):
            (line,) = pip_installs(load(WORKFLOWS / workflow)["jobs"][job])
            with self.subTest(workflow=workflow):
                for flag in ("--only-binary=:all:", "--require-hashes", "--no-deps"):
                    self.assertIn(flag, line)
                self.assertEqual(["requirements-cli.txt"], REQUIREMENT_FILE.findall(line))

    def test_a_pull_request_check_installs_the_release_file_as_the_release_does(self) -> None:
        # Otherwise only a release ever installs requirements-release.txt, and stale hashes would
        # fail it at that point, after the verifiers and builds, with the deploy key on disk.
        validate = load(WORKFLOWS / "validate.yml")
        keys = cast("dict[Any, Any]", validate)
        triggers = keys["on"] if "on" in keys else keys[True]  # YAML 1.1 reads a bare `on` as true
        self.assertNotIn("paths", triggers["pull_request"] or {}, "it runs on every PR")
        (line,) = [
            command
            for command in pip_installs(validate["jobs"]["validate"])
            if "requirements-release.txt" in command
        ]
        self.assertIn("--require-hashes", line)
        self.assertIn("--only-binary=:all:", line)
        (step,) = [
            s for s in validate["jobs"]["validate"]["steps"] if "setup-python" in s.get("uses", "")
        ]
        # The release job's interpreter: ubuntu-24.04's system Python.
        self.assertEqual("3.12", step["with"]["python-version"])

    def test_no_other_installer_runs_beside_a_write_token_or_key(self) -> None:
        for path in sorted(WORKFLOWS.glob("*.y*ml")):
            workflow = load(path)
            for name, job in workflow["jobs"].items():
                if not privileged(workflow, job):
                    continue
                for step in job.get("steps", []):
                    with self.subTest(workflow=path.name, job=name, step=step.get("name")):
                        self.assertIsNone(OTHER_INSTALLER.search(code(step.get("run", ""))))

    def test_a_job_with_a_write_permission_or_a_secret_is_privileged(self) -> None:
        read: dict[str, Any] = {"permissions": {"contents": "read"}}
        self.assertFalse(privileged(read, {"steps": []}))
        self.assertFalse(privileged({"permissions": "read-all"}, {"steps": []}))
        self.assertTrue(privileged(read, {"permissions": {"pull-requests": "write"}}))
        self.assertTrue(privileged(read, {"steps": [{"with": {"key": "${{ secrets.KEY }}"}}]}))
        self.assertTrue(privileged({}, {"steps": []}), "the default token can be write")
        self.assertTrue(privileged({"permissions": "write-all"}, {"steps": []}))
        # A secret set for the whole workflow reaches every job in it.
        self.assertTrue(privileged({**read, "env": {"T": "${{ secrets.X }}"}}, {"steps": []}))
        self.assertTrue(
            privileged(read, {"uses": "./.github/workflows/x.yml", "secrets": "inherit"})
        )

    def test_every_pip_install_is_found_and_judged_alone(self) -> None:
        def found(run: str) -> list[str]:
            return pip_installs({"steps": [{"run": run}]})

        run = "# pip install x\npython -m pip install \\\n  --require-hashes -r a.txt"
        (line,) = found(run)
        self.assertIn("--require-hashes -r a.txt", line, "a continued line is one command")
        for spelling in (
            "pip install x",
            "pip3 install x",
            "pip3.12 install x",
            "python -m pip install x",
            "python -m pip --disable-pip-version-check install x",
            "python -m pip -q install x",
            "uv pip install x",
        ):
            with self.subTest(spelling=spelling):
                self.assertEqual([spelling], found(spelling))
        hashed = "pip install --only-binary=:all: --require-hashes -r requirements-release.txt"
        for chained in ("&&", "||", ";", "|"):
            with self.subTest(chained=chained):
                self.assertEqual(
                    [hashed, "pip install x"], found(f"{hashed} {chained} pip install x")
                )
        # A comment cannot vouch for the command it follows.
        self.assertEqual(["pip install x"], found("pip install x  # --require-hashes -r a.txt"))
        for other in ("uv sync", "uv add x", "uv run --with x y", "uv tool install x", "uvx x"):
            with self.subTest(other=other):
                self.assertIsNotNone(OTHER_INSTALLER.search(other))
        for fine in ("uv pip compile a.txt", "echo uvicorn", "python -m venv v"):
            with self.subTest(fine=fine):
                self.assertIsNone(OTHER_INSTALLER.search(fine))
        self.assertIsNotNone(OTHER_INSTALLER.search("pipx run x"))


class CredentialBoundaryTest(unittest.TestCase):
    def test_each_deploy_key_belongs_to_its_one_job(self) -> None:
        keys = {
            "release": "RELEASE_DEPLOY_KEY",
            "marketplace": "MARKETPLACE_DEPLOY_KEY",
            "homebrew": "HOMEBREW_TAP_DEPLOY_KEY",
        }
        for name, job in jobs().items():
            text = serialized(job)
            with self.subTest(job=name):
                if name in keys:
                    self.assertIn(keys[name], text)
                    for other in set(keys.values()) - {keys[name]}:
                        self.assertNotIn(other, text)
                else:
                    self.assertNotIn("secrets.", text)
                    self.assertNotIn("ssh-key", text)
                if name == "release":
                    self.assertEqual({"contents": "write"}, job["permissions"])
                elif name in keys:
                    # A different key, on a different repository. It never stands in for the
                    # release key, and it comes with no write access to this repository.
                    self.assertNotIn("ssh-key", text)
                    self.assertEqual({"contents": "read"}, job["permissions"])

    def test_the_write_token_belongs_to_the_two_jobs_that_write_to_the_release(self) -> None:
        # attach-cli is the second: it holds the token and never the key, so it can add
        # files to a release and cannot push to main or move a tag past the rulesets.
        for name, job in jobs().items():
            text = serialized(job)
            with self.subTest(job=name):
                if name in {"release", "attach-cli"}:
                    self.assertEqual({"contents": "write"}, job["permissions"])
                elif name == "attest-cli":
                    self.assertEqual("read", job["permissions"]["contents"])
                elif name == "resolve":
                    self.assertEqual({"contents": "read"}, job["permissions"])
                elif name in {"marketplace", "homebrew"}:
                    self.assertEqual({"contents": "read"}, job["permissions"])
                    self.assertEqual(1, text.count("github.token"))
                    self.assertEqual(1, text.count("GITHUB_TOKEN"))
                    self.assertNotIn("GH_TOKEN", text)
                else:
                    self.assertNotIn("github.token", text)
                    self.assertNotIn("GITHUB_TOKEN", text)
                    self.assertNotIn("GH_TOKEN", text)
                    self.assertEqual({"contents": "read"}, job["permissions"])

    def test_each_secret_is_named_once_in_the_whole_workflow(self) -> None:
        text = RELEASE.read_text()
        self.assertEqual(1, text.count("secrets.RELEASE_DEPLOY_KEY"))
        self.assertEqual(1, text.count("secrets.MARKETPLACE_DEPLOY_KEY"))
        self.assertEqual(1, text.count("secrets.HOMEBREW_TAP_DEPLOY_KEY"))
        self.assertEqual(3, len(re.findall(r"secrets\.", text)), "no fourth secret")

    def test_credential_free_jobs_never_persist_credentials(self) -> None:
        # The marketplace and homebrew jobs are on the list: each key authenticates a different
        # repository by environment variable, so nothing here needs the checkout's own credentials.
        for name in (
            "resolve",
            "verify-frontend",
            "verify-tree",
            "build-cli",
            "attest-cli",
            "attach-cli",
            "marketplace",
            "homebrew",
        ):
            checkouts = uses(name, "actions/checkout")
            self.assertEqual(1, len(checkouts), name)
            self.assertIs(False, checkouts[0]["with"]["persist-credentials"], name)

    def test_the_publishing_checkout_is_main_with_history_and_the_key(self) -> None:
        (checkout,) = uses("release", "actions/checkout")
        self.assertEqual("main", checkout["with"]["ref"])
        self.assertEqual(0, checkout["with"]["fetch-depth"])
        self.assertEqual("${{ secrets.RELEASE_DEPLOY_KEY }}", checkout["with"]["ssh-key"])
        self.assertIs(True, checkout["with"]["persist-credentials"])
        self.assertEqual(checkout, steps("release")[0], "nothing may run before the checkout")

    def test_only_the_publishing_job_can_push(self) -> None:
        for name in ("resolve", "verify-frontend", *TREE_JOBS, "build-cli"):
            for command in commands(name):
                with self.subTest(job=name):
                    self.assertNotRegex(command, r"git\s+(-\S+\s+)*push|gh\s+(release|api)")
        for command in commands("attach-cli"):
            with self.subTest(job="attach-cli"):
                self.assertNotRegex(command, r"git\s+(-\S+\s+)*push")

    def test_no_untrusted_context_is_interpolated_into_a_shell_command(self) -> None:
        # Tag names, branch names and needs outputs reach commands through env: and
        # are quoted there. A `${{ }}` inside `run:` is textual substitution.
        for name, job in jobs().items():
            for step in job["steps"]:
                with self.subTest(job=name, step=step.get("name")):
                    self.assertNotIn("${{", step.get("run", ""))


class PublishingJobRunsNoFrontendCodeTest(unittest.TestCase):
    def test_it_installs_and_runs_no_node_tooling(self) -> None:
        for step in steps("release"):
            for tool in FRONTEND_TOOLS:
                self.assertNotIn(tool, step.get("uses", ""))
        for command in commands("release"):
            with self.subTest(command=command[:60]):
                self.assertIsNone(NODE_COMMAND.search(command))
        self.assertEqual([], uses("release", "actions/setup-node"))
        self.assertEqual([], uses("release", "pnpm/setup"))

    def test_the_full_validation_suite_moved_out_with_the_node_tests_it_contains(self) -> None:
        # validate_plugins.py and several dashboard tests start `node` when it is on
        # PATH, and a hosted runner has it there. The suite therefore runs where no
        # credential does.
        for command in commands("release"):
            self.assertNotIn("unittest discover", command)
            self.assertNotIn("run_tests.py", command)
            self.assertNotRegex(
                command, r"validate_plugins\.py(?!\s+--(public-text|runtime-files))", command
            )
        for name in TREE_JOBS:
            self.assertTrue(any("scripts/run_tests.py" in c for c in commands(name)), name)
        self.assertTrue(any("validate_plugins.py" in c for c in commands("verify-tree")))

    def test_the_python_entry_points_it_keeps_never_start_node(self) -> None:
        # `--public-text` and `--runtime-files` return before the adapter check that
        # shells out to node; a planted `node` on PATH must therefore never run.
        with tempfile.TemporaryDirectory() as scratch:
            marker = Path(scratch) / "node-ran"
            fake = Path(scratch) / "bin" / "node"
            fake.parent.mkdir()
            fake.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            env = {**os.environ, "PATH": f"{fake.parent}{os.pathsep}{os.environ['PATH']}"}
            note = Path(scratch) / "notes.md"
            note.write_text("Plain release notes.\n")
            for args in (
                ["--public-text", str(note)],
                ["--runtime-files", str(ROOT / "compass")],
            ):
                with self.subTest(args=args[0]):
                    subprocess.run(
                        [sys.executable, str(ROOT / "scripts/validate_plugins.py"), *args],
                        env=env,
                        capture_output=True,
                        check=False,
                        timeout=120,
                    )
                    self.assertFalse(marker.exists(), "node was started")


class VerificationJobTest(unittest.TestCase):
    def test_a_reader_gets_the_same_credential_boundary_from_both_workflow_checks(self) -> None:
        cases: tuple[tuple[dict[str, Any], dict[str, Any], bool], ...] = (
            ({"permissions": "read-all", "env": {"KEY": "${{ secrets.KEY }}"}}, {}, True),
            (
                {"permissions": "read-all", "defaults": {"run": {"shell": "${{ secrets.SHELL }}"}}},
                {"permissions": {}},
                True,
            ),
            ({"permissions": "write-all"}, {"permissions": {}}, False),
            (
                {"permissions": "read-all", "env": {"KEY": "${{ secrets.KEY }}"}},
                {"env": {"KEY": "public"}},
                False,
            ),
            (
                {
                    "permissions": "read-all",
                    "jobs": {"publisher": {"env": {"KEY": "${{ secrets.KEY }}"}}},
                },
                {},
                False,
            ),
        )
        for workflow, job, expected in cases:
            with self.subTest(workflow=workflow, job=job):
                self.assertIs(expected, holds_write_credential(workflow, job))
                self.assertIs(expected, privileged(workflow, job))

    def test_it_checks_out_exactly_the_resolved_target(self) -> None:
        for name in ("verify-frontend", *TREE_JOBS):
            (checkout,) = uses(name, "actions/checkout")
            self.assertEqual("${{ needs.resolve.outputs.target }}", checkout["with"]["ref"], name)
            self.assertNotIn("ref: main", serialized(checkout))

    def test_it_pins_the_gates_toolchain(self) -> None:
        gate = {step["uses"] for step in load(GATE)["jobs"]["frontend"]["steps"] if "uses" in step}
        for step in steps("verify-frontend"):
            if "uses" in step:
                with self.subTest(action=step["uses"]):
                    self.assertIn(step["uses"], gate)
        (node,) = uses("verify-frontend", "actions/setup-node")
        self.assertEqual(".node-version", node["with"]["node-version-file"])
        self.assertIs(False, node["with"]["check-latest"])
        bootstrap = BOOTSTRAP_RUN
        assert_locked_pnpm(self, jobs()["verify-frontend"])
        self.assertIn(
            bootstrap, [s.get("run", "") for s in load(GATE)["jobs"]["frontend"]["steps"]]
        )

    def test_it_installs_without_scripts_and_never_with_corepack(self) -> None:
        run = commands("verify-frontend")
        self.assertIn("pnpm install --frozen-lockfile --ignore-scripts", run)
        self.assertFalse(any("corepack" in command.lower() for command in run))

    def test_it_rebuilds_and_compares_before_the_installed_python_only_proof(self) -> None:
        run = commands("verify-frontend")
        for command in (
            "pnpm lint",
            "pnpm typecheck",
            "pnpm test",
            "pnpm build:check",
            "pnpm test:installed",
        ):
            self.assertIn(command, run)
        self.assertLess(run.index("pnpm build:check"), run.index("pnpm test:installed"))
        self.assertLess(
            run.index("pnpm install --frozen-lockfile --ignore-scripts"), run.index("pnpm lint")
        )

    def test_it_records_the_commit_it_verified_and_leaves_the_tree_untouched(self) -> None:
        job = jobs()["verify-frontend"]
        self.assertEqual("${{ steps.verified.outputs.sha }}", job["outputs"]["verified"])
        recording = [s for s in steps("verify-frontend") if s.get("id") == "verified"]
        self.assertEqual(1, len(recording))
        self.assertIn("git rev-parse HEAD", recording[0]["run"])
        dirty = [c for c in commands("verify-frontend") if "git status --porcelain" in c]
        self.assertTrue(dirty, "a verification that rewrote the tree verified a different tree")

    @unittest.skipUnless(BASH, "the shipped step uses Bash")
    def test_each_tree_job_records_its_own_commit_the_same_way(self) -> None:
        for name in TREE_JOBS:
            with self.subTest(job=name), tempfile.TemporaryDirectory() as tmp:
                job = jobs()[name]
                self.assertEqual("${{ steps.verified.outputs.sha }}", job["outputs"]["verified"])
                (recording,) = [s for s in steps(name) if s.get("id") == "verified"]
                self.assertIn("git rev-parse HEAD", recording["run"])
                self.assertIn("assert-head", commands(name)[0])
                self.assertEqual(recording, steps(name)[-1], "the commit is read after the run")
                # A matrix job has one output, so each leg must refuse any commit but the target.
                self.assertNotIn("if", recording)
                self.assertNotIn("continue-on-error", job)
                git = Path(tmp) / "git"
                git.write_text("#!/bin/sh\necho checked-out\n")
                git.chmod(0o755)
                for target, passes in (("checked-out", True), ("another-commit", False)):
                    output = Path(tmp) / target
                    done = subprocess.run(
                        [BASH or "bash", "-c", recording["run"]],
                        env={
                            **os.environ,
                            "PATH": f"{tmp}{os.pathsep}{os.environ['PATH']}",
                            "TARGET": target,
                            "GITHUB_OUTPUT": str(output),
                        },
                        capture_output=True,
                        check=False,
                        timeout=30,
                    )
                    self.assertEqual(passes, done.returncode == 0, target)
                    self.assertEqual(passes, output.exists(), target)

    def test_it_asserts_it_is_looking_at_the_target_before_building_anything(self) -> None:
        run = commands("verify-frontend")
        first = next(i for i, c in enumerate(run) if "assert-head" in c)
        self.assertLess(first, run.index("pnpm install --frozen-lockfile --ignore-scripts"))


class PublishingOrderTest(unittest.TestCase):
    ORDER = (
        "release_transition.py assert-checkout",
        "validate_plugins.py --public-text",
        "release_transition.py bump",
        "release_transition.py commit-bump",
        "verify_release_archive.py",
        "release_transition.py push-bump",
        "release_transition.py move-tag",
        "release_transition.py advance-stable",
        "gh release create",
    )

    def positions(self) -> list[int]:
        run = commands("release")
        return [next(i for i, c in enumerate(run) if needle in c) for needle in self.ORDER]

    def test_the_archive_is_proven_and_the_notes_checked_before_any_mutation(self) -> None:
        found = self.positions()
        self.assertEqual(sorted(found), found)

    def test_plain_shell_pins_head_before_any_repository_code_runs(self) -> None:
        run = commands("release")
        first = code(run[0])
        self.assertIn("git rev-parse HEAD", first)
        self.assertIn('"$TARGET"', first)
        self.assertIn('git checkout --detach "$TARGET"', first)
        self.assertRegex(first, r'\[ "\$\(git rev-parse HEAD\)" != "\$TARGET" \]')
        self.assertNotIn("python", first)
        self.assertNotIn("scripts/", first)
        self.assertIn("Re-run all jobs", first)
        # The assertion is the second check, and the first repository script to run.
        self.assertIn("assert-checkout", run[1])
        for command in run[:1]:
            self.assertNotRegex(code(command), r"python3?\s|\./scripts|scripts/")

    def test_the_resume_detach_cannot_be_skipped_or_conditional(self) -> None:
        first = steps("release")[1]
        self.assertNotIn("if", first)
        self.assertNotIn("continue-on-error", first)
        self.assertIn('elif [ "$MODE" = "resume" ]', first["run"])

    def test_the_target_is_validated_as_a_sha_in_shell_before_git_sees_it(self) -> None:
        self.assertIn("[0-9a-f]{40}", commands("release")[0])

    def test_the_assertion_binds_the_verified_commit_and_the_resolved_target(self) -> None:
        step = next(s for s in steps("release") if "assert-checkout" in s.get("run", ""))
        text = step["run"]
        self.assertIn('--mode "$MODE"', text)
        self.assertIn('--target "$TARGET"', text)
        self.assertIn('--tag "$TAG"', text)
        self.assertIn('--verified "$VERIFIED_FRONTEND"', text)
        self.assertIn('--verified "$VERIFIED_TREE"', text)
        env = jobs()["release"]["env"]
        self.assertEqual("${{ needs.resolve.outputs.target }}", env["TARGET"])
        self.assertEqual("${{ needs.verify-frontend.outputs.verified }}", env["VERIFIED_FRONTEND"])
        self.assertEqual("${{ needs.verify-tree.outputs.verified }}", env["VERIFIED_TREE"])
        self.assertEqual("${{ needs.resolve.outputs.mode }}", env["MODE"])

    def test_the_archive_proof_checks_the_final_commit_against_the_target(self) -> None:
        step = next(s for s in steps("release") if "verify_release_archive.py" in s.get("run", ""))
        for flag in ('--commit "$FINAL"', '--verified "$TARGET"', '--version "$VERSION"'):
            self.assertIn(flag, step["run"])

    def test_nothing_forces_the_bump_push_and_main_is_only_pushed_by_the_script(self) -> None:
        for command in map(code, commands("release")):
            self.assertNotIn("git push", command)
            for line in command.splitlines():
                if line != "git fetch --tags --force origin":
                    self.assertNotIn("--force", line)

    def test_a_resumed_release_runs_no_bump_and_pushes_no_bump(self) -> None:
        for fragment in (
            "release_transition.py bump",
            "release_transition.py commit-bump",
            "release_transition.py push-bump",
        ):
            step = next(s for s in steps("release") if fragment in s.get("run", ""))
            self.assertEqual("env.MODE == 'fresh'", step["if"], fragment)


class KeyJobWiringTest(unittest.TestCase):
    """Wiring a mutation can break without any Python test noticing."""

    def release_steps(self) -> list[dict[str, Any]]:
        return steps("release")

    def test_no_release_step_can_swallow_a_failure(self) -> None:
        job = jobs()["release"]
        self.assertNotIn("if", job, "an always() or cancelled() job would run past a failure")
        self.assertNotIn("continue-on-error", job)
        for step in self.release_steps():
            with self.subTest(step=step.get("name")):
                self.assertNotIn("continue-on-error", step)
                self.assertNotRegex(code(step.get("run", "")), r"\|\|\s*(true|:)\b|;\s*true\b")
                self.assertNotIn("set +e", step.get("run", ""))
                self.assertNotIn("always()", str(step.get("if", "")))
                self.assertNotIn("failure()", str(step.get("if", "")))
                if "run" in step:
                    self.assertTrue(step["run"].lstrip().startswith("set -euo pipefail"))

    def test_the_only_conditions_are_the_mode_gates(self) -> None:
        conditions = {step.get("name"): step["if"] for step in self.release_steps() if "if" in step}
        self.assertEqual(
            {
                "Write the version bump commit": "env.MODE == 'fresh'",
                "Push the release commit to main": "env.MODE == 'fresh'",
            },
            conditions,
        )

    def test_the_job_uses_one_action_and_no_cross_job_channel(self) -> None:
        self.assertEqual(
            ["actions/checkout"],
            [step["uses"].split("@")[0] for step in self.release_steps() if "uses" in step],
        )
        text = serialized(jobs()["release"])
        for channel in ("actions/cache", "download-artifact", "upload-artifact", "setup-"):
            self.assertNotIn(channel, text)

    def test_the_environment_is_exactly_the_six_resolved_values(self) -> None:
        verified = {"VERIFIED_FRONTEND", "VERIFIED_TREE"}
        self.assertEqual(
            {"TAG", "MODE", "VERSION", "TARGET", *verified},
            set(jobs()["release"]["env"]),
        )
        for step in self.release_steps():
            for name in step.get("env", {}):
                with self.subTest(step=step.get("name"), name=name):
                    self.assertIn(name, {"GH_TOKEN"})
        text = "\n".join(code(c) for c in commands("release"))
        for hazard in ("BASH_ENV", "GITHUB_PATH", "PYTHONPATH", "LD_PRELOAD", "NODE_OPTIONS"):
            self.assertNotIn(hazard, text)

    def test_the_python_install_is_wheels_only_from_the_default_index(self) -> None:
        installs = [c for c in commands("release") if "pip install" in c]
        self.assertEqual(1, len(installs))
        line = next(part for part in installs[0].splitlines() if "pip install" in part)
        self.assertIn("--only-binary=:all:", line)
        self.assertIn("--require-hashes", line)
        self.assertIn("--requirement requirements-release.txt", line)
        for forbidden in ("--index-url", "--extra-index-url", "--find-links", "--user", "-i "):
            self.assertNotIn(forbidden, line)
        self.assertIn('"$RUNNER_TEMP/release-venv/bin/python" -m pip', line)

    def test_the_requirements_are_exact_pins(self) -> None:
        lines = [
            line.strip()
            for line in (ROOT / "requirements-validation.txt").read_text().splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        self.assertTrue(lines)
        for line in lines:
            self.assertRegex(line, r"^[A-Za-z0-9_.-]+==[0-9][0-9A-Za-z.]*$")

    def test_scripts_that_need_yaml_run_on_the_venv_interpreter_by_explicit_path(self) -> None:
        interpreter = '"$RUNNER_TEMP/release-venv/bin/python"'
        for fragment in ("validate_plugins.py --public-text", "verify_release_archive.py"):
            command = next(c for c in commands("release") if fragment in c)
            self.assertIn(f"{interpreter} scripts/{fragment}", command)

    def test_notes_are_checked_with_their_token_before_the_first_mutation(self) -> None:
        run = commands("release")
        notes = next(i for i, c in enumerate(run) if "--public-text" in c)
        mutation = min(
            i
            for i, c in enumerate(run)
            if re.search(
                r"release_transition\.py (bump|commit-bump|push-bump|move-tag|advance-stable)", c
            )
            or "gh release create" in c
        )
        self.assertLess(notes, mutation)
        step = next(s for s in self.release_steps() if "--public-text" in s.get("run", ""))
        self.assertEqual("${{ github.token }}", step["env"]["GH_TOKEN"])

    def test_publication_binds_the_tag_and_the_token(self) -> None:
        step = next(s for s in self.release_steps() if "gh release create" in s.get("run", ""))
        self.assertEqual("${{ github.token }}", step["env"]["GH_TOKEN"])
        self.assertIn("--verify-tag", step["run"])
        self.assertIn('--notes-file "$NOTES_FILE"', step["run"])

    def test_an_older_release_never_takes_the_latest_badge(self) -> None:
        self.assertNotIn("latest", jobs()["resolve"]["outputs"])
        self.assertNotIn("LATEST", jobs()["release"]["env"])
        step = next(s for s in self.release_steps() if "gh release create" in s.get("run", ""))
        body = code(step["run"])
        fetch = body.index("git fetch --tags --force origin")
        decision = body.index('LATEST=$(python3 scripts/release_transition.py latest --tag "$TAG")')
        self.assertLess(fetch, decision)
        self.assertLess(decision, body.index('gh release create "$TAG"'))
        self.assertIn('--latest="$LATEST"', body)

    def test_the_commit_that_publishes_is_the_one_that_was_proven(self) -> None:
        final = next(c for c in commands("release") if "release_transition.py final" in c)
        self.assertIn('--mode "$MODE" --target "$TARGET"', final)
        self.assertIn("FINAL=$(", final)
        for name in ("push-bump", "advance-stable"):
            command = next(c for c in commands("release") if f"release_transition.py {name}" in c)
            self.assertIn('--final "$FINAL"', command)
            self.assertNotIn('--final "$TARGET"', command)
        move = next(c for c in commands("release") if "release_transition.py move-tag" in c)
        self.assertIn('--tag "$TAG" --final "$FINAL"', move)


CLI_TARGETS = {
    "darwin_arm64": "macos-15",
    "darwin_amd64": "macos-15-intel",
    "linux_arm64": "ubuntu-22.04-arm",
    "linux_amd64": "ubuntu-22.04",
}


class ArtifactRecoveryTest(unittest.TestCase):
    def assert_recoverable_uploads(self, workflow: dict[str, Any]) -> None:
        uploads = 0
        for job_id, job in workflow["jobs"].items():
            for step in job.get("steps", []):
                if not step.get("uses", "").startswith("actions/upload-artifact@"):
                    continue
                uploads += 1
                options = step.get("with", {})
                if re.search(r"\$\{\{\s*github\.run_attempt\s*\}\}", options.get("name", "")):
                    continue
                self.assertIs(
                    options.get("overwrite"),
                    True,
                    f"{job_id}: a maintainer re-running all jobs must replace the prior archive",
                )
                self.assertEqual(
                    options.get("if-no-files-found"),
                    "error",
                    f"{job_id}: a maintainer must see missing archives fail",
                )
        self.assertGreater(uploads, 0)

    def test_a_maintainer_can_rerun_every_release_archive_upload(self) -> None:
        self.assert_recoverable_uploads(load(RELEASE))

    def test_a_contributor_keeps_coverage_from_each_attempt_separate(self) -> None:
        self.assert_recoverable_uploads(load(GATE))

    def test_a_maintainer_cannot_lose_either_archive_recovery_guarantee(self) -> None:
        for option, message in (
            ("overwrite", "replace the prior archive"),
            ("if-no-files-found", "missing archives fail"),
        ):
            workflow = copy.deepcopy(load(RELEASE))
            upload = next(
                s
                for s in workflow["jobs"]["build-cli"]["steps"]
                if s.get("uses", "").startswith("actions/upload-artifact@")
            )
            upload["with"].update({"overwrite": True, "if-no-files-found": "error"})
            del upload["with"][option]
            with self.subTest(option=option), self.assertRaisesRegex(AssertionError, message):
                self.assert_recoverable_uploads(workflow)


class BuildCliJobTest(unittest.TestCase):
    """The standalone binary: built where no credential is, attached where only the token is."""

    CLI_JOBS = (("release.yml", "build-cli"), ("cli-package.yml", "package"))

    def test_it_builds_one_archive_per_target_on_a_host_of_that_target(self) -> None:
        matrix = jobs()["build-cli"]["strategy"]["matrix"]["include"]
        self.assertEqual(CLI_TARGETS, {row["target"]: row["runner"] for row in matrix})
        self.assertEqual("${{ matrix.runner }}", jobs()["build-cli"]["runs-on"])

    def test_a_cli_installer_gets_the_same_hash_verified_python_for_each_target(self) -> None:
        package = load(WORKFLOWS / "cli-package.yml")["jobs"]["package"]
        release = jobs()["build-cli"]
        rows = release["strategy"]["matrix"]["include"]
        self.assertEqual(rows, package["strategy"]["matrix"]["include"])
        # Astral's 20261201 SHA256SUMS for the four install_only_stripped assets.
        self.assertEqual(
            {
                "darwin_arm64": (
                    "aarch64-apple-darwin",
                    "36a3944fac60849b70a557f7b3ae6bbe71ffd8776a903b836e9517067de83f65",
                ),
                "darwin_amd64": (
                    "x86_64-apple-darwin",
                    "67787e702e1deee0e5b718668371b122ae3df669298890c47a5a1b03874b1607",
                ),
                "linux_arm64": (
                    "aarch64-unknown-linux-gnu",
                    "75e8448caee1ad84d8ed3b923e7f48046da746b5f944acc9ff0834b5d27d4f67",
                ),
                "linux_amd64": (
                    "x86_64-unknown-linux-gnu",
                    "9c494efad4224aa6f6ed2e0083ff26abd2a743c6698451fd99758974b453a617",
                ),
            },
            {row["target"]: (row["python_target"], row["python_sha256"]) for row in rows},
        )

        (setup,) = [s for s in release["steps"] if s.get("id") == "python"]
        self.assertIn(setup, package["steps"])
        self.assertNotIn("continue-on-error", setup)
        self.assertNotIn("if", setup)
        self.assertEqual(
            {
                "PYTHON_TARGET": "${{ matrix.python_target }}",
                "PYTHON_SHA256": "${{ matrix.python_sha256 }}",
            },
            setup["env"],
        )
        command = code(setup["run"])
        self.assertIn(
            "https://github.com/astral-sh/python-build-standalone/releases/download/20261201/",
            command,
        )
        self.assertIn("cpython-3.12.16%2B20261201-${PYTHON_TARGET}-install_only_stripped", command)
        self.assertIn("--proto '=https' --proto-redir '=https' --tlsv1.2", command)
        (curl,) = [words for words in shell_commands(command) if words[0] == "curl"]
        self.assertEqual("--disable", curl[1])
        self.assertIn("--fail", curl)
        self.assertTrue(command.startswith("set -euo pipefail\n"))
        self.assertIn(
            r"""printf '%s  %s\n' "$PYTHON_SHA256" "$archive" | shasum -a 256 -c""",
            command.splitlines(),
        )
        self.assertLess(command.index("shasum -a 256 -c"), command.index("tar -xzf"))
        self.assertLess(command.index("tar -xzf"), command.index("python-path="))
        for job in (release, package):
            self.assertFalse(
                any("actions/setup-python@" in s.get("uses", "") for s in job["steps"])
            )
            for needle in ("pip install", "scripts/package-cli.sh"):
                step = next(s for s in job["steps"] if needle in s.get("run", ""))
                self.assertEqual("${{ steps.python.outputs.python-path }}", step["env"]["PYTHON"])
                self.assertLess(job["steps"].index(setup), job["steps"].index(step))
            (install,) = pip_installs(job)
            self.assertIn("--no-cache-dir", shlex.split(install))

    @unittest.skipUnless(os.name == "posix", "CLI build steps run on macOS and Linux")
    def test_a_cli_builder_can_only_extract_a_download_with_a_verified_digest(self) -> None:
        import hashlib  # noqa: PLC0415
        import shutil  # noqa: PLC0415
        import tarfile  # noqa: PLC0415

        tools = {}
        for program in ("bash", "cp", "gzip", "mktemp", "shasum", "tar"):
            executable = shutil.which(program)
            if executable is None:
                self.skipTest(f"{program} is required to run the installer step")
            tools[program] = executable

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            payload = root / "python3"
            payload.write_text("interpreter fixture\n", encoding="utf-8")
            archive = root / "python.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                tar.add(payload, arcname="python/bin/python3")
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            curl = root / "curl"
            curl.write_text(
                '#!/bin/sh\nwhile [ "$#" -gt 1 ]; do\n'
                '    if [ "$1" = --output ]; then exec cp "$ARCHIVE_FIXTURE" "$2"; fi\n'
                "    shift\ndone\nexit 2\n",
                encoding="utf-8",
            )
            curl.chmod(0o755)

            for workflow, job in self.CLI_JOBS:
                listed = load(WORKFLOWS / workflow)["jobs"][job]["steps"]
                (setup,) = [step for step in listed if step.get("id") == "python"]
                for case, want_digest, status in (
                    ("match", digest, 0),
                    ("mismatch", "0" * 64, 1),
                    ("missing-checker", digest, 127),
                ):
                    with self.subTest(workflow=workflow, case=case):
                        work = root / f"{workflow}-{case}"
                        bin_dir = work / "bin"
                        bin_dir.mkdir(parents=True)
                        (bin_dir / "curl").symlink_to(curl)
                        for program in ("cp", "gzip", "mktemp", "tar"):
                            (bin_dir / program).symlink_to(tools[program])
                        if case != "missing-checker":
                            (bin_dir / "shasum").symlink_to(tools["shasum"])
                        output = work / "step-output"
                        result = subprocess.run(
                            [tools["bash"], "--noprofile", "--norc", "-c", setup["run"]],
                            cwd=work,
                            env={
                                "PATH": str(bin_dir),
                                "ARCHIVE_FIXTURE": str(archive),
                                "RUNNER_TEMP": str(work),
                                "GITHUB_OUTPUT": str(output),
                                "PYTHON_SHA256": want_digest,
                                "PYTHON_TARGET": "aarch64-apple-darwin",
                            },
                            capture_output=True,
                            text=True,
                            check=False,
                            timeout=10,
                        )
                        self.assertEqual(status, result.returncode, result.stdout + result.stderr)
                        extracted = list(work.glob("cli-python.*/python"))
                        if status:
                            self.assertEqual([], extracted)
                            self.assertFalse(output.exists())
                        else:
                            (installation,) = extracted
                            interpreter = installation / "bin/python3"
                            self.assertEqual(payload.read_bytes(), interpreter.read_bytes())
                            self.assertEqual(
                                f"python-path={interpreter}\n", output.read_text(encoding="utf-8")
                            )

    def test_a_cli_installer_gets_an_archive_only_after_both_workflows_check_embedded_openssl(
        self,
    ) -> None:
        for workflow, job in self.CLI_JOBS:
            with self.subTest(workflow=workflow):
                listed = load(WORKFLOWS / workflow)["jobs"][job]["steps"]
                (guard,) = [
                    s
                    for s in listed
                    if s.get("name") == "Check embedded OpenSSL and run the packed archive"
                ]
                self.assertIn(
                    'scripts/smoke-cli.sh "$RUNNER_TEMP/cli/compass_${VERSION}_${ARCHIVE_TARGET}.tar.gz"',
                    code(guard["run"]),
                )
                self.assertNotIn("continue-on-error", guard)
                self.assertNotIn("if", guard)
                build = next(s for s in listed if "scripts/package-cli.sh" in s.get("run", ""))
                self.assertLess(listed.index(build), listed.index(guard))

    @unittest.skipUnless(os.name == "posix", "CLI build steps run on macOS and Linux")
    def test_a_release_builder_sees_a_failed_workflow_step_when_archive_smoke_fails(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            smoke = root / "scripts/smoke-cli.sh"
            smoke.parent.mkdir()
            smoke.write_text(
                '#!/bin/sh\nprintf "smoke rejected %s\\n" "$1" >&2\nexit 19\n',
                encoding="utf-8",
            )
            smoke.chmod(0o755)
            for workflow, job in self.CLI_JOBS:
                with self.subTest(workflow=workflow):
                    listed = load(WORKFLOWS / workflow)["jobs"][job]["steps"]
                    (step,) = [s for s in listed if "scripts/smoke-cli.sh" in s.get("run", "")]
                    result = subprocess.run(
                        ["/bin/bash", "--noprofile", "--norc", "-c", step["run"]],
                        cwd=root,
                        env={
                            "PATH": os.defpath,
                            "RUNNER_TEMP": str(root),
                            "VERSION": "0.0.0",
                            "ARCHIVE_TARGET": "darwin_arm64",
                        },
                        capture_output=True,
                        text=True,
                        check=False,
                        timeout=10,
                    )
                    self.assertEqual(19, result.returncode, result.stderr)
                    self.assertEqual(
                        f"smoke rejected {root}/cli/compass_0.0.0_darwin_arm64.tar.gz\n",
                        result.stderr,
                    )

    def test_the_toolchain_is_pinned_exactly(self) -> None:
        # The source pins; HashPinnedInstallTest holds the generated, hashed file to them.
        lines = [
            line.split(";")[0].strip()
            for line in (ROOT / "requirements-cli.in").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("#")
        ]
        self.assertTrue(lines)
        for line in lines:
            with self.subTest(requirement=line):
                self.assertRegex(line, r"^[A-Za-z0-9._-]+==[0-9][0-9A-Za-z.]*$")
        self.assertTrue(any(line.startswith("pyinstaller==") for line in lines))

    def test_it_runs_the_packed_archive_before_it_hands_it_on(self) -> None:
        listed = steps("build-cli")
        build = next(i for i, s in enumerate(listed) if "package-cli.sh" in s.get("run", ""))
        smoke = next(i for i, s in enumerate(listed) if "smoke-cli.sh" in s.get("run", ""))
        (upload,) = [
            i
            for i, s in enumerate(listed)
            if s.get("uses", "").startswith("actions/upload-artifact@")
        ]
        self.assertLess(build, smoke)
        self.assertLess(smoke, upload)
        self.assertEqual("compass-cli-${{ matrix.target }}", listed[upload]["with"]["name"])
        self.assertEqual("error", listed[upload]["with"]["if-no-files-found"])

    def test_it_builds_exactly_the_commit_both_verifiers_saw(self) -> None:
        (checkout,) = uses("build-cli", "actions/checkout")
        self.assertEqual("${{ needs.resolve.outputs.target }}", checkout["with"]["ref"])
        self.assertTrue(any("assert-head" in c for c in commands("build-cli")))

    def test_it_runs_no_node_tooling(self) -> None:
        for step in steps("build-cli"):
            for tool in FRONTEND_TOOLS:
                self.assertNotIn(tool, step.get("uses", ""))
        for command in commands("build-cli"):
            self.assertIsNone(NODE_COMMAND.search(command))

    def test_the_key_job_neither_builds_nor_receives_an_archive(self) -> None:
        text = serialized(jobs()["release"])
        for fragment in ("package-cli", "publish-cli", "requirements-cli", "download-artifact"):
            self.assertNotIn(fragment, text)

    def test_attaching_takes_the_archives_as_data_and_never_runs_one(self) -> None:
        (download,) = uses("attach-cli", "actions/download-artifact")
        self.assertEqual(AttestCliJobTest.ARTIFACT_PATTERN, download["with"]["pattern"])
        self.assertIs(True, download["with"]["merge-multiple"])
        attach = [c for c in commands("attach-cli") if "publish-cli.sh" in c]
        self.assertEqual(1, len(attach))
        self.assertIn('scripts/publish-cli.sh "$TAG" "$RUNNER_TEMP/cli"', attach[0])
        text = "\n".join(code(c) for c in commands("attach-cli"))
        for hazard in ("tar ", "package-cli", "smoke-cli", "pip ", "compass/compass"):
            self.assertNotIn(hazard, text)
        self.assertEqual([], uses("attach-cli", "actions/setup-python"))

    def test_the_attaching_job_reports_the_digest_of_the_published_checksums(self) -> None:
        job = jobs()["attach-cli"]
        self.assertEqual(
            {"checksums_sha256": "${{ steps.attach.outputs.checksums_sha256 }}"}, job["outputs"]
        )
        step = next(s for s in steps("attach-cli") if s.get("id") == "attach")
        body = code(step["run"])
        upload = body.index('scripts/publish-cli.sh "$TAG" "$RUNNER_TEMP/cli"')
        digest = body.index('sha256sum "$RUNNER_TEMP/cli/checksums.txt"')
        self.assertLess(upload, digest, "the digest is of the published file")
        self.assertIn('"checksums_sha256=$DIGEST" >> "$GITHUB_OUTPUT"', body)
        self.assertIn("[0-9a-f]{64}", body)

    def test_no_job_output_carries_a_secret_or_a_token(self) -> None:
        for name, job in jobs().items():
            for key, value in job.get("outputs", {}).items():
                with self.subTest(job=name, output=key):
                    self.assertRegex(value, r"^\$\{\{ steps\.[a-z-]+\.outputs\.[a-z0-9_]+ \}\}$")
                    self.assertNotRegex(value.lower(), r"secret|token|key")

    def test_the_attaching_job_has_no_key_and_binds_the_token_at_its_one_step(self) -> None:
        self.assertNotIn("RELEASE_DEPLOY_KEY", serialized(jobs()["attach-cli"]))
        step = next(s for s in steps("attach-cli") if "publish-cli.sh" in s.get("run", ""))
        self.assertEqual(
            {
                "GH_TOKEN": "${{ github.token }}",
                "ATTESTED_CHECKSUMS_SHA256": "${{ needs.attest-cli.outputs.checksums_sha256 }}",
            },
            step["env"],
        )

    def test_the_pull_request_workflow_builds_the_same_targets_read_only(self) -> None:
        workflow = load(ROOT / ".github/workflows/cli-package.yml")
        self.assertEqual({"contents": "read"}, workflow["permissions"])
        job = workflow["jobs"]["package"]
        self.assertEqual(
            CLI_TARGETS,
            {row["target"]: row["runner"] for row in job["strategy"]["matrix"]["include"]},
        )
        text = serialized(workflow)
        for fragment in ("secrets.", "github.token", "GH_TOKEN", "ssh-key", "pull_request_target"):
            self.assertNotIn(fragment, text)
        for step in job["steps"]:
            if "uses" in step:
                self.assertRegex(step["uses"].split("@", 1)[1], SHA)
        (checkout,) = [s for s in job["steps"] if s.get("uses", "").startswith("actions/checkout@")]
        self.assertIs(False, checkout["with"]["persist-credentials"])


class AttestCliJobTest(unittest.TestCase):
    ARTIFACT_PATTERN = "compass-cli-{darwin_arm64,darwin_amd64,linux_arm64,linux_amd64}"
    ACTION = "actions/attest-build-provenance"

    def test_a_reader_gets_provenance_from_the_only_job_with_signing_permissions(self) -> None:
        workflow = load(RELEASE)
        self.assertEqual({"contents": "read"}, workflow["permissions"])
        self.assertIn("attest-cli", workflow["jobs"])
        for name, job in workflow["jobs"].items():
            with self.subTest(job=name):
                permissions = job["permissions"]
                if name == "attest-cli":
                    self.assertEqual(
                        {"contents": "read", "id-token": "write", "attestations": "write"},
                        permissions,
                    )
                    self.assertFalse(names_a_secret({"env": workflow.get("env"), "job": job}))
                else:
                    self.assertNotIn("id-token", permissions)
                    self.assertNotIn("attestations", permissions)
                    self.assertFalse(uses(name, self.ACTION))

    def test_a_reader_gets_the_five_release_subjects_from_a_pinned_signer(self) -> None:
        self.assertIn("attest-cli", jobs())
        (sign,) = uses("attest-cli", self.ACTION)
        self.assertRegex(sign["uses"].split("@", 1)[1], SHA)
        self.assertEqual(
            {"subject-checksums": "${{ runner.temp }}/cli-attestation-subjects.txt"}, sign["with"]
        )
        self.assertEqual(
            {"checksums_sha256": "${{ steps.prepare.outputs.checksums_sha256 }}"},
            jobs()["attest-cli"]["outputs"],
        )

    def test_a_reader_gets_provenance_from_this_runs_archives_only(self) -> None:
        self.assertIn("attest-cli", jobs())
        (checkout,) = uses("attest-cli", "actions/checkout")
        (download,) = uses("attest-cli", "actions/download-artifact")
        (prepare,) = [step for step in steps("attest-cli") if step.get("id") == "prepare"]
        (sign,) = uses("attest-cli", self.ACTION)
        self.assertEqual([checkout, download, prepare, sign], steps("attest-cli"))
        self.assertEqual(
            {"ref": "${{ needs.resolve.outputs.target }}", "persist-credentials": False},
            checkout["with"],
        )
        self.assertEqual(
            {"TAG": "${{ github.ref_name }}", "TARGET": "${{ needs.resolve.outputs.target }}"},
            jobs()["attest-cli"]["env"],
        )
        self.assertEqual(
            {
                "pattern": self.ARTIFACT_PATTERN,
                "merge-multiple": True,
                "path": "${{ runner.temp }}/cli",
            },
            download["with"],
        )

    def test_signing_preparation_only_checks_the_checkout_and_hashes_the_assets(self) -> None:
        (prepare,) = [step for step in steps("attest-cli") if step.get("id") == "prepare"]
        self.assertNotIn("env", prepare)
        self.assertEqual(
            [
                "set -euo pipefail",
                'python3 scripts/release_transition.py assert-head --expected "$TARGET"',
                'scripts/publish-cli.sh "$TAG" "$RUNNER_TEMP/cli" --dry-run',
                'manifest="$RUNNER_TEMP/cli/checksums.txt"',
                """digest=$(sha256sum < "$manifest" | cut -d ' ' -f 1)""",
                (
                    r"""{ cat "$manifest"; printf '%s  checksums.txt\n' "$digest"; }"""
                    ' > "$RUNNER_TEMP/cli-attestation-subjects.txt"'
                ),
                'printf \'checksums_sha256=%s\\n\' "$digest" >> "$GITHUB_OUTPUT"',
            ],
            code(prepare["run"]).splitlines(),
        )

    def test_a_reader_waits_for_successful_attestation_before_publication(self) -> None:
        self.assertIn("attest-cli", jobs())
        self.assertIn("attest-cli", jobs()["release"]["needs"])
        for job in ("attest-cli", "release", "attach-cli", "homebrew"):
            self.assertNotIn("if", jobs()[job], job)
            self.assertNotIn("continue-on-error", jobs()[job], job)
        for step in steps("attest-cli"):
            self.assertNotIn("if", step)
            self.assertNotIn("continue-on-error", step)

    def test_a_homebrew_reader_gets_the_digest_of_the_same_attested_checksum_file(self) -> None:
        self.assertIn("attest-cli", jobs()["attach-cli"]["needs"])
        self.assertIn("attach-cli", jobs()["homebrew"]["needs"])
        (attach,) = [step for step in steps("attach-cli") if step.get("id") == "attach"]
        self.assertEqual(
            "${{ needs.attest-cli.outputs.checksums_sha256 }}",
            attach["env"]["ATTESTED_CHECKSUMS_SHA256"],
        )
        self.assertEqual(
            "${{ needs.attach-cli.outputs.checksums_sha256 }}",
            jobs()["homebrew"]["env"]["CHECKSUMS_SHA256"],
        )


def assert_host_key_lookup_boundary(test: unittest.TestCase, publisher: str) -> None:
    token_lines = [line.strip() for line in code(publisher).splitlines() if "GITHUB_TOKEN" in line]
    test.assertEqual(["unset GITHUB_TOKEN"], token_lines)
    helper = (ROOT / "scripts/fetch-github-host-keys.sh").read_text(encoding="utf-8")
    for hazard in (
        "GH_TOKEN",
        "RELEASE_DEPLOY_KEY",
        "MARKETPLACE_DEPLOY_KEY",
        "HOMEBREW_TAP_DEPLOY_KEY",
        "--force",
        "git tag",
    ):
        test.assertNotIn(hazard, helper)


class MarketplaceJobTest(unittest.TestCase):
    """The listing is stamped by a job that holds a key to another repository."""

    def test_it_checks_out_exactly_the_target_before_anything_runs(self) -> None:
        (checkout,) = uses("marketplace", "actions/checkout")
        self.assertEqual("${{ needs.resolve.outputs.target }}", checkout["with"]["ref"])
        self.assertEqual(checkout, steps("marketplace")[0], "nothing may run before the checkout")
        self.assertIn("assert-head", commands("marketplace")[0])

    def test_credentials_are_bound_at_the_one_step_that_runs_the_script(self) -> None:
        holders = [s for s in steps("marketplace") if "env" in s]
        self.assertEqual(1, len(holders))
        self.assertEqual(
            {
                "MARKETPLACE_DEPLOY_KEY": "${{ secrets.MARKETPLACE_DEPLOY_KEY }}",
                "GITHUB_TOKEN": "${{ github.token }}",
            },
            holders[0]["env"],
        )
        script = [line for line in code(holders[0]["run"]).splitlines() if "publish" in line]
        self.assertEqual(['scripts/publish-marketplace.sh "$VERSION"'], script)
        self.assertEqual(
            {
                "TARGET": "${{ needs.resolve.outputs.target }}",
                "VERSION": "${{ needs.resolve.outputs.version }}",
            },
            jobs()["marketplace"]["env"],
        )

    def test_it_runs_no_dependency_code_beside_the_key(self) -> None:
        for step in steps("marketplace"):
            for tool in (*FRONTEND_TOOLS, "setup-python", "download-artifact"):
                self.assertNotIn(tool, step.get("uses", ""))
        for command in commands("marketplace"):
            body = code(command)
            with self.subTest(command=body[:60]):
                self.assertIsNone(NODE_COMMAND.search(body))
                self.assertNotRegex(body, r"\bpip\b|git\s+(-\S+\s+)*push|\bgh\b|\bcurl\b")

    def test_the_script_it_runs_cannot_reach_this_repository_or_move_a_release(self) -> None:
        text = (ROOT / "scripts/publish-marketplace.sh").read_text(encoding="utf-8")
        self.assertIn("spacedock-dev/marketplace.git", text)
        for hazard in ("GH_TOKEN", "RELEASE_DEPLOY_KEY", "--force", "git tag"):
            self.assertNotIn(hazard, text)
        assert_host_key_lookup_boundary(self, text)


class HomebrewJobTest(unittest.TestCase):
    """The tap is written by a job that holds a key to another repository."""

    def test_it_checks_out_exactly_the_target_before_anything_runs(self) -> None:
        (checkout,) = uses("homebrew", "actions/checkout")
        self.assertEqual("${{ needs.resolve.outputs.target }}", checkout["with"]["ref"])
        self.assertEqual(checkout, steps("homebrew")[0], "nothing may run before the checkout")
        self.assertIn("assert-head", commands("homebrew")[0])

    def test_credentials_are_bound_at_the_one_step_that_runs_the_script(self) -> None:
        holders = [s for s in steps("homebrew") if "env" in s]
        self.assertEqual(1, len(holders))
        self.assertEqual(
            {
                "HOMEBREW_TAP_DEPLOY_KEY": "${{ secrets.HOMEBREW_TAP_DEPLOY_KEY }}",
                "GITHUB_TOKEN": "${{ github.token }}",
            },
            holders[0]["env"],
        )
        script = [line for line in code(holders[0]["run"]).splitlines() if "publish" in line]
        self.assertEqual(['scripts/publish-homebrew.sh "$TAG" "$CHECKSUMS_SHA256"'], script)
        self.assertEqual(
            {
                "TAG": "${{ github.ref_name }}",
                "TARGET": "${{ needs.resolve.outputs.target }}",
                # The digest of the checksums.txt attach-cli uploaded; the script refuses any
                # other file it is served under that name.
                "CHECKSUMS_SHA256": "${{ needs.attach-cli.outputs.checksums_sha256 }}",
            },
            jobs()["homebrew"]["env"],
        )

    def test_it_runs_no_dependency_code_beside_the_key(self) -> None:
        for step in steps("homebrew"):
            for tool in (*FRONTEND_TOOLS, "setup-python", "download-artifact"):
                self.assertNotIn(tool, step.get("uses", ""))
        for command in commands("homebrew"):
            body = code(command)
            with self.subTest(command=body[:60]):
                self.assertIsNone(NODE_COMMAND.search(body))
                self.assertNotRegex(body, r"\bpip\b|git\s+(-\S+\s+)*push|\bgh\b|\bcurl\b")

    def test_the_script_it_runs_cannot_reach_this_repository_or_move_a_release(self) -> None:
        text = (ROOT / "scripts/publish-homebrew.sh").read_text(encoding="utf-8")
        self.assertIn("spacedock-dev/homebrew-tap.git", text)
        for hazard in (
            "GH_TOKEN",
            "RELEASE_DEPLOY_KEY",
            "MARKETPLACE_DEPLOY_KEY",
            "--force",
            "git tag",
        ):
            self.assertNotIn(hazard, text)
        assert_host_key_lookup_boundary(self, text)


class PublisherScriptBoundaryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.checks = (
            ("publish-marketplace.sh", MarketplaceJobTest()),
            ("publish-homebrew.sh", HomebrewJobTest()),
        )

    def assert_marker_is_rejected(
        self, script: str, marker: str, check: Callable[[], None], expected: str
    ) -> None:
        changed = ROOT / "scripts" / script
        original_read = Path.read_text
        mutated = changed.read_text(encoding="utf-8") + f"\n{marker}\n"

        def read_with_marker(path: Path, *, encoding: str) -> str:
            return mutated if path == changed else original_read(path, encoding=encoding)

        with (
            mock.patch.object(Path, "read_text", autospec=True, side_effect=read_with_marker),
            self.assertRaisesRegex(AssertionError, re.escape(expected)),
        ):
            check()

    def test_both_workflow_checks_reject_forbidden_markers_in_the_helper(self) -> None:
        for publisher, case in self.checks:
            for hazard in (
                "--force",
                "git tag",
                "GH_TOKEN",
                "RELEASE_DEPLOY_KEY",
                "MARKETPLACE_DEPLOY_KEY",
                "HOMEBREW_TAP_DEPLOY_KEY",
            ):
                with self.subTest(publisher=publisher, hazard=hazard):
                    self.assert_marker_is_rejected(
                        "fetch-github-host-keys.sh",
                        f": '{hazard}'",
                        case.test_the_script_it_runs_cannot_reach_this_repository_or_move_a_release,
                        hazard,
                    )

    def test_each_workflow_check_rejects_an_extra_executable_token_reference(self) -> None:
        for publisher, case in self.checks:
            with self.subTest(publisher=publisher):
                self.assert_marker_is_rejected(
                    publisher,
                    ': "${GITHUB_TOKEN:-}"',
                    case.test_the_script_it_runs_cannot_reach_this_repository_or_move_a_release,
                    "GITHUB_TOKEN",
                )


class WeeklyTestReportJobTest(unittest.TestCase):
    """The weekly report's issue token never shares a job with a test or an installed package."""

    def test_only_the_report_job_can_write_and_it_still_runs_when_a_leg_breaks(self) -> None:
        with self.subTest("the job that follows every scheduled run"):
            # YAML reads the key `on` as true.
            every: list[dict[Any, Any]] = [load(path) for path in WORKFLOWS.glob("*.yml")]
            scheduled = {w["name"] for w in every if "schedule" in (w[True] or {})}
            (follower,) = [w for w in every if "workflow_run" in (w[True] or {})]
            self.assertEqual(scheduled, set(follower[True]["workflow_run"]["workflows"]))
            self.assertEqual(["completed"], follower[True]["workflow_run"]["types"])
            # Two at once could each open an issue, and one cut short could leave half a change.
            self.assertIs(False, follower["concurrency"]["cancel-in-progress"])
            self.assertEqual({}, follower["permissions"])
            (job,) = follower["jobs"].values()
            self.assertEqual("github.event.workflow_run.event == 'schedule'", job["if"])
            self.assertEqual(
                {"contents": "read", "actions": "read", "issues": "write"}, job["permissions"]
            )
            # The default branch, which a checkout with no `ref` is on this event.
            checkout, tell = job["steps"]
            self.assertEqual({"persist-credentials": False}, checkout["with"])
            self.assertEqual("${{ github.event.workflow_run.id }}", tell["env"]["RUN"])
            self.assertEqual("${{ github.token }}", tell["env"]["GH_TOKEN"])
            self.assertRegex(tell["run"], r"\Apython3 scripts/scheduled_failure\.py [^;&|\n]+\Z")
        workflow = load(WORKFLOWS / "weekly-tests.yml")
        self.assertEqual({"contents": "read"}, workflow["permissions"])
        writers = [
            name for name, job in workflow["jobs"].items() if holds_write_credential(workflow, job)
        ]
        self.assertEqual(["report"], writers)
        report = workflow["jobs"]["report"]
        self.assertEqual({"contents": "read", "issues": "write"}, report["permissions"])
        self.assertEqual(
            ["actions/checkout", "actions/download-artifact"],
            [step["uses"].split("@")[0] for step in report["steps"] if "uses" in step],
        )
        (step,) = [step for step in report["steps"] if "run" in step]
        self.assertIn("python3 scripts/fitness_weekly.py publish", step["run"])
        self.assertNotRegex(step["run"], r"\b(?:pip|pnpm|npm|node|run_tests)\b")
        # A broken measuring leg still reaches the report, and a branch run writes nothing.
        self.assertEqual(set(workflow["jobs"]) - {"report", "coverage-legs"}, set(report["needs"]))
        self.assertEqual("${{ !cancelled() }}", report["if"])
        self.assertEqual(
            "${{ inputs.dry_run || github.ref != 'refs/heads/main' }}", step["env"]["DRY_RUN"]
        )
        self.assertIn("--dry-run", step["run"])
        # The shipped shell with a `gh` that only records. Actions compares strings without
        # regard to case, so a branch named `Main` gets DRY_RUN=false.
        self.assertEqual("${{ github.ref }}", step["env"]["REF"])
        # The last row's `gh` fails, which the step must not hide behind `tee`.
        for ref, dry, answer, writes in (
            ("refs/heads/main", "false", 0, True),
            ("refs/heads/topic", "true", 0, False),
            ("refs/heads/Main", "false", 0, False),
            ("refs/heads/main", "true", 0, False),
            ("refs/heads/main", "false", 1, False),
        ):
            with self.subTest(ref=ref, dry=dry, gh=answer), tempfile.TemporaryDirectory() as folder:
                fake = Path(folder) / "gh"
                fake.write_text(
                    '#!/bin/sh\necho "$*" >>"$CALLS"\necho "[[]]"\nexit "$ANSWER"\n',
                    encoding="utf-8",
                )
                fake.chmod(0o755)
                calls = Path(folder) / "calls"
                (Path(folder) / "scripts").symlink_to(ROOT / "scripts")
                env = {
                    **os.environ,
                    "PATH": f"{folder}{os.pathsep}{os.environ['PATH']}",
                    "CALLS": str(calls),
                    "ANSWER": str(answer),
                    "REPO": "o/r",
                    "RUN_URL": "",
                    "REF": ref,
                    "DRY_RUN": dry,
                    "GITHUB_STEP_SUMMARY": str(Path(folder) / "summary"),
                }
                done = subprocess.run(
                    ["bash", "-c", step["run"]],  # noqa: S607 - the system's bash
                    cwd=folder,
                    env=env,
                    check=False,
                    capture_output=True,
                )
                self.assertEqual(answer, done.returncode, done.stderr)
                self.assertEqual(writes, "--method" in calls.read_text(encoding="utf-8"))


class GateParityTest(unittest.TestCase):
    """What the credential-free jobs run, pinned beyond the `uses:` lines."""

    def test_triggers_and_runner_are_exact(self) -> None:
        workflow = load(RELEASE)
        triggers = cast("dict[Any, Any]", workflow).get(True) or workflow["on"]
        self.assertEqual(
            ["v[0-9]+.[0-9]+.[0-9]+", "[0-9]+.[0-9]+.[0-9]+"], triggers["push"]["tags"]
        )
        for name, job in jobs().items():
            if name != "build-cli":  # one host per release target; BuildCliJobTest pins them
                self.assertEqual("ubuntu-24.04", job["runs-on"], name)

    def test_the_frontend_verifier_runs_the_gates_commands_in_order(self) -> None:
        run = commands("verify-frontend")
        expected = [
            "assert-head",
            BOOTSTRAP_RUN,
            "node -e",
            "pnpm install --frozen-lockfile --ignore-scripts",
            "pnpm lint",
            "pnpm typecheck",
            "pnpm test",
            "pnpm build:check",
            "pnpm exec playwright install chromium",
            "pnpm test:parser",
            "pnpm test:installed",
            "git status --porcelain",
            "git rev-parse HEAD",
        ]
        self.assertEqual(len(expected), len(run), run)
        for fragment, command in zip(expected, run, strict=True):
            self.assertIn(fragment, command)
        for command in run:
            self.assertNotIn("|| true", command)
        for step in steps("verify-frontend"):
            self.assertNotIn("continue-on-error", step)
            self.assertNotIn("if", step)
        recording = next(s for s in steps("verify-frontend") if s.get("id") == "verified")
        self.assertIn('[ "$SHA" != "$TARGET" ]', recording["run"])
        self.assertIn("exit 1", recording["run"])

    def test_the_installed_proof_gets_the_setup_python_interpreter(self) -> None:
        step = next(s for s in steps("verify-frontend") if s.get("run") == "pnpm test:installed")
        self.assertEqual(
            "${{ steps.python.outputs.python-path }}", step["env"]["COMPASS_TEST_PYTHON"]
        )
        python = next(s for s in steps("verify-frontend") if s.get("id") == "python")
        self.assertEqual("3.12", python["with"]["python-version"])

    def test_each_tree_verifier_installs_before_it_validates_on_the_same_python(self) -> None:
        for name in TREE_JOBS:
            with self.subTest(job=name):
                listed = steps(name)
                names = [s.get("name") or s.get("uses") for s in listed]
                install = next(i for i, s in enumerate(listed) if "pip install" in s.get("run", ""))
                setup = next(i for i, s in enumerate(listed) if "setup-python" in s.get("uses", ""))
                suite = next(
                    i for i, s in enumerate(listed) if "scripts/run_tests.py" in s.get("run", "")
                )
                self.assertLess(setup, install, names)
                self.assertLess(install, suite, names)
                self.assertEqual("3.12", listed[setup]["with"]["python-version"])
                # The hashed copy of requirements-validation.txt, installed as the release job
                # installs it.
                self.assertIn(
                    "--only-binary=:all: --require-hashes --requirement requirements-release.txt",
                    listed[install]["run"],
                )
                for step in listed:
                    self.assertNotIn("continue-on-error", step)

    def test_the_validator_and_its_two_test_files_run_once(self) -> None:
        everything = "\n".join(c for name in jobs() if name != "release" for c in commands(name))
        for command in (
            "python3 scripts/validate_plugins.py",
            "python3 -m unittest scripts/tests/test_validate_plugins.py",
            "python3 -m unittest scripts/tests/test_bump_version.py",
        ):
            with self.subTest(command=command):
                self.assertEqual(1, everything.splitlines().count(command))
                self.assertIn(command, "\n".join(commands("verify-tree")).splitlines())

    def test_the_release_runs_the_dashboard_suite_the_way_pull_requests_do(self) -> None:
        # v3.6.0 was stopped twice by a flake every gate run had passed on its retry, because the
        # release alone ran plain `unittest discover`. The same runner gives the same verdict.
        legs = load(GATE)["jobs"]["runtime-floor"]
        (gate,) = [
            step["run"]
            for step in legs["steps"]
            if step.get("name") == "Run dashboard test discovery on the floor"
        ]
        matrix = legs["strategy"]["matrix"]
        excluded = {e["shard"] for e in matrix["exclude"] if e["suite"] == "dashboard"}
        gate_shards = [shard for shard in matrix["shard"] if shard not in excluded]
        expected = gate.replace("python ", "python3 ", 1).replace("--slowest 10 ", "")
        expected = expected.replace("$DASHBOARD_SHARD/", "$SHARD/")
        self.assertEqual([expected], dashboard_commands(jobs()))
        # As many legs as the gate has dashboard shards, and the command names that many. With no
        # other key, no `exclude` can drop a leg, the validator's among them.
        self.assertEqual({"shard": gate_shards}, jobs()["verify-tree"]["strategy"]["matrix"])
        self.assertIn(f'"$SHARD/{len(gate_shards)}"', expected)

    def test_the_tree_is_validated_on_a_resume_as_well(self) -> None:
        # A resumed release publishes a commit this run did not build, so its tree is
        # validated again rather than trusted from the run that first pushed it.
        for name in TREE_JOBS:
            for step in steps(name):
                with self.subTest(job=name, step=step.get("name") or step.get("uses")):
                    # The validator runs in one leg; no other step of the job may be left out.
                    if "validate_plugins.py" in step.get("run", ""):
                        self.assertEqual("matrix.shard == 1", step["if"])
                    else:
                        self.assertNotIn("if", step)
            self.assertNotIn("MODE", jobs()[name].get("env", {}))

    def test_resolve_hands_only_validated_values_to_later_jobs(self) -> None:
        resolve = next(s for s in steps("resolve") if s.get("id") == "resolve")
        self.assertIn('--tag "$TAG"', resolve["run"])
        self.assertIn('--run-attempt "$GITHUB_RUN_ATTEMPT"', resolve["run"])
        self.assertIn('--github-output "$GITHUB_OUTPUT"', resolve["run"])
        self.assertEqual(
            {"TAG": "${{ github.ref_name }}", "GH_TOKEN": "${{ github.token }}"}, resolve["env"]
        )


if __name__ == "__main__":
    unittest.main()
