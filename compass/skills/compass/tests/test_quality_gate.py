"""Exercise the shipped detector step with controlled Git diff inputs."""

from __future__ import annotations

import functools
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from .test_workflow_caches import parse_yaml

ROOT = Path(__file__).resolve().parents[4]
BASH = shutil.which("bash")
SCOPE = Path("scripts/ci_scope.py")

# Git's two read results are the only fixtures; the step and the classification are the shipped
# ones, so a change to either reaches these tests.
FAKE_GIT = """#!/bin/sh
case "$1" in
  merge-base) echo fixture-base ;;
  diff) printf '%s\\n' "$CHANGED" ;;
  *) exit 1 ;;
esac
"""


@functools.cache
def _ci_scope() -> Any:
    """The shipped detector module, loaded from the repository as the workflow runs it."""
    spec = importlib.util.spec_from_file_location("ci_scope_under_test", ROOT / SCOPE)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # its dataclass resolves annotations through sys.modules
    spec.loader.exec_module(module)
    return module


@functools.cache
def _repository_documents() -> Any:
    """The document scan of this repository, read once for every in-process case."""
    module = _ci_scope()
    return (module.python_documents(ROOT), module.frontend_documents(ROOT))


def detect_in_process(changed: str) -> dict[str, str]:
    """The lanes `scripts/ci_scope.py` decides for these paths, without starting Bash or Python.

    Each shell round trip costs about 0.9 s, so the many-path cases call the same `scope`
    function the script's entry point calls; `detect` keeps one real run of the shipped step per
    class, and the test beside it compares the two.
    """
    paths = changed.splitlines()
    found = _ci_scope().scope(paths, ROOT, documents=_repository_documents())
    return {**found.outputs(), "jobs": jobs_line(found.jobs())}


def jobs_line(runs: dict[str, bool]) -> str:
    """The `jobs` output as `scripts/ci_scope.py` writes it."""
    return json.dumps(runs, separators=(",", ":"))


def runs_if(job: str) -> str:
    """The `if:` every gate job carries: the detector's own answer for that job."""
    return f"fromJSON(needs.changes.outputs.jobs)['{job}']"


def detect_step() -> str:
    workflow = parse_yaml((ROOT / ".github/workflows/quality-gate.yml").read_text())
    return str(
        next(
            step["run"]
            for step in workflow["jobs"]["changes"]["steps"]
            if step.get("id") == "detect"
        )
    )


@unittest.skipUnless(BASH, "the Actions detector needs bash")
class QualityGateDetectorTest(unittest.TestCase):
    def detect(
        self,
        changed: str,
        *,
        root: Path = ROOT,
        python: str | None = None,
        event: str = "pull_request",
    ) -> dict[str, str]:
        """The lanes the shipped step writes to `$GITHUB_OUTPUT` for one changed-path list."""
        with tempfile.TemporaryDirectory(prefix="bld-hyg-gate-") as tmp:
            bin_dir = Path(tmp) / "bin"
            bin_dir.mkdir()
            git = bin_dir / "git"
            git.write_text(FAKE_GIT)
            git.chmod(0o755)
            if python is not None:
                fake = bin_dir / "python3"
                fake.write_text(python)
                fake.chmod(0o755)
            if root != ROOT:
                (root / SCOPE).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(ROOT / SCOPE, root / SCOPE)
            output = Path(tmp) / "output"
            subprocess.run(
                [BASH or "bash", "-c", detect_step()],
                cwd=root,
                env={
                    **os.environ,
                    "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
                    "EVENT": event,
                    "BASE_SHA": "base",
                    "HEAD_SHA": "head",
                    "CHANGED": changed,
                    "GITHUB_OUTPUT": str(output),
                },
                capture_output=True,
                text=True,
                check=True,
                timeout=30,
            )
            # Line by line: `frontend_docs_tests` holds a space-separated list.
            return dict(line.split("=", 1) for line in output.read_text().splitlines())

    def test_content_dependencies_run_the_python_suites(self) -> None:
        for name in (
            "captures/README.md",
            "design-event-driven-observation.md",
            "design-reader-state.md",
            "promise-map.md",
        ):
            with self.subTest(name=name):
                self.assertEqual("true", detect_in_process("docs/" + name)["python_suites"])
        for name in ("README.md", "SECURITY.md"):
            with self.subTest(name=name):
                self.assertEqual("true", detect_in_process(name)["python_suites"])

    def test_the_shipped_step_agrees_with_the_in_process_call(self) -> None:
        """The one real run of the workflow step the in-process cases stand in for."""
        for changed in (
            "docs/promise-map.md",
            "docs/" + "design-harness-registry.md",
            "README.md",
            # Only the frontend lane claims it, so a fail-open answer would differ.
            "frontend/src/main.tsx",
        ):
            with self.subTest(changed=changed):
                self.assertEqual(detect_in_process(changed), self.detect(changed))

    def test_documents_only_the_citation_checker_reads_run_the_python_suites(self) -> None:
        """A doc reached only through a runtime citation link is still a dependency.

        Separate from the case above because these arrive by a different route
        and the first arm cannot fail on them: none of its five names is
        cited-only, so dropping the citation derivation from the detector left
        that test green. Measured when the checker landed: nine documents were
        reachable this way and absent from the deny list.

        The names are derived here for the same reason the detector derives
        them. Hard-coding `design-daemon.md` would pass for as long as that one
        citation happens to exist, which is a property of today's comments
        rather than of the rule.
        """
        runtime = Path("compass/skills/compass/compass_runtime")
        cited = {
            match.group(1)
            for path in runtime.rglob("*")
            if path.is_file() and path.suffix in {".py", ".js", ".css", ".html"}
            for match in re.finditer(
                r"\((docs/[^)]+\.md)#", path.read_text(encoding="utf-8", errors="replace")
            )
        }
        self.assertTrue(cited, "no runtime citation links found, so this asserts nothing")
        for name in sorted(cited):
            with self.subTest(name=name):
                self.assertEqual("true", detect_in_process(name)["python_suites"])

    def test_unasserted_prose_runs_no_lane(self) -> None:
        self.assertEqual(
            {
                "python": "false",
                "lint": "false",
                "frontend": "false",
                "contract": "false",
                "python_suites": "false",
                "frontend_docs": "false",
                "frontend_docs_tests": "",
                "platform": "false",
                "workflows": "false",
                "study": "false",
                "arc": "false",
                "jobs": jobs_line(dict.fromkeys(_ci_scope().EVERYTHING.jobs(), False)),
            },
            self.detect("docs/" + "design-harness-registry.md"),
        )

    def test_a_workflow_runs_the_python_suites_and_actionlint_through_the_shipped_step(
        self,
    ) -> None:
        found = self.detect(".github/workflows/sast.yml")
        self.assertEqual(
            ("true", "true", "false", "false"),
            (found["python_suites"], found["workflows"], found["python"], found["frontend"]),
        )

    def test_a_document_frontend_comments_cite_runs_the_citation_check_alone(self) -> None:
        """The shipped step, not the in-process call: the test list has to reach the job intact."""
        found = self.detect("docs/design-reading-a-session.md")
        self.assertEqual(
            ("false", "true", "frontend/test/docCitations.test.ts", "true", "false"),
            (
                found["frontend"],
                found["frontend_docs"],
                found["frontend_docs_tests"],
                found["python_suites"],
                found["platform"],
            ),
        )

    def test_unknown_diff_fails_open(self) -> None:
        found = self.detect("")
        self.assertEqual(("true", "true"), (found["python"], found["frontend"]))

    def test_a_detector_that_cannot_run_turns_every_lane_on_and_none_of_portability_in_the_queue(
        self,
    ) -> None:
        # The shell fallback writes what the script decides for a run it cannot scope.
        for event in ("pull_request", "schedule", "merge_group"):
            with self.subTest(event=event):
                found = self.detect(
                    "docs/" + "design-harness-registry.md",
                    python="#!/bin/sh\nexit 1\n",
                    event=event,
                )
                decided = _ci_scope().decide(event, "", "", ROOT)
                jobs = jobs_line(decided.jobs())
                self.assertEqual({**decided.outputs(), "jobs": jobs}, found)
                self.assertEqual("false" if event == "merge_group" else "true", found["platform"])


class ActionlintInTheGateTest(unittest.TestCase):
    """actionlint runs inside the required gate, from a pinned and checksummed release."""

    def test_it_runs_on_the_workflows_lane_and_the_aggregate_requires_it(self) -> None:
        jobs = gate_jobs()
        job = jobs["actionlint"]
        self.assertEqual("changes", job["needs"])
        self.assertEqual(runs_if("actionlint"), job["if"])
        self.assertIn("actionlint", jobs["quality-gate"]["needs"])
        detect = jobs["changes"]
        self.assertEqual("${{ steps.detect.outputs.workflows }}", detect["outputs"]["workflows"])
        # The detector's own fallback, when it cannot run at all, turns the lane on.
        self.assertIn("workflows=true", detect_step())

    def assert_checksum_fails_the_step(self, script: str) -> None:
        (line,) = [line for line in script.splitlines() if "sha256sum -c" in line]
        self.assertTrue(line.rstrip().endswith("| sha256sum -c -"), line)
        self.assertIn("set -euo pipefail", script)

    def test_the_binary_is_pinned_and_verified_before_it_runs(self) -> None:
        steps = gate_jobs()["actionlint"]["steps"]
        script = "\n".join(step.get("run", "") for step in steps)
        self.assertRegex(script, r'VERSION="\d+\.\d+\.\d+"')
        self.assertRegex(script, r'EXPECTED_SHA256="[0-9a-f]{64}"')
        self.assert_checksum_fails_the_step(script)
        # A swallowed mismatch is no check: the same script with `|| true` must be refused.
        with self.assertRaises(AssertionError):
            self.assert_checksum_fails_the_step(
                script.replace("| sha256sum -c -", "| sha256sum -c - || true")
            )
        check = script.index("sha256sum -c")
        self.assertLess(check, script.index("tar -xzf"))
        self.assertLess(check, script.index("./actionlint"))
        for step in steps:
            if "actions/checkout" in step.get("uses", ""):
                self.assertIs(False, step["with"]["persist-credentials"])

    def test_no_path_filtered_copy_is_left_beside_it(self) -> None:
        # A second, path-filtered workflow would lint the same files twice and is not required.
        for path in (ROOT / ".github/workflows").glob("*.y*ml"):
            if path.name == "quality-gate.yml":
                continue
            with self.subTest(workflow=path.name):
                self.assertNotIn("actionlint", path.read_text(encoding="utf-8"))


def gate_jobs() -> dict[str, Any]:
    return dict(parse_yaml((ROOT / ".github/workflows/quality-gate.yml").read_text())["jobs"])


class CoverageShardsTest(unittest.TestCase):
    """The coverage run is split into parallel legs and its threshold is enforced once, after them.

    In one job it was the longest in every gate run on 2026-11-06: 574 s on #803, the dashboard
    suite 166 s and the script suite 367 s of it, serially.
    """

    def leg_steps(self) -> dict[str, dict[str, Any]]:
        return {step["name"]: step for step in gate_jobs()["test"]["steps"] if "name" in step}

    def test_the_legs_split_the_suites_as_the_runtime_floor_does(self) -> None:
        legs, floor = gate_jobs()["test"], gate_jobs()["runtime-floor"]
        self.assertEqual(floor["strategy"]["matrix"], legs["strategy"]["matrix"])
        self.assertFalse(legs["strategy"]["fail-fast"], "a red leg must not hide the others")
        steps = self.leg_steps()
        dashboard = steps["Dashboard suite under coverage"]
        scripts = steps["Script suite shard under coverage"]
        self.assertEqual("matrix.suite == 'dashboard'", dashboard["if"])
        self.assertEqual("matrix.suite == 'scripts'", scripts["if"])
        for step in (dashboard, scripts):
            self.assertIn("python3 scripts/run_tests.py --coverage", step["run"])
            self.assertEqual("sysmon", step["env"]["COVERAGE_CORE"])
            self.assertNotIn("coverage report", step["run"], "the threshold is enforced once")
        self.assertIn("-s compass/skills/compass/tests -t .", dashboard["run"])
        self.assertIn('--shard "$DASHBOARD_SHARD/', dashboard["run"])
        self.assertEqual("${{ matrix.shard }}", dashboard["env"]["DASHBOARD_SHARD"])
        self.assertIn("-s scripts/tests -t scripts/tests", scripts["run"])
        self.assertIn('--shard "$SCRIPT_SHARD/', scripts["run"])
        self.assertEqual("${{ matrix.shard }}", scripts["env"]["SCRIPT_SHARD"])
        # The shard count in each command is the count of that suite's legs, or a shard never runs.
        matrix = legs["strategy"]["matrix"]
        for job in (floor, legs):
            commands = " ".join(step.get("run", "") for step in job["steps"])
            for suite, variable in (("dashboard", "DASHBOARD"), ("scripts", "SCRIPT")):
                left_out = {e["shard"] for e in matrix["exclude"] if e["suite"] == suite}
                shards = [shard for shard in matrix["shard"] if shard not in left_out]
                count = int(commands.split(f"${variable}_SHARD/")[1].split('"')[0])
                with self.subTest(job=job["name"], suite=suite):
                    self.assertEqual(list(range(1, count + 1)), shards)
        python = next(s for s in legs["steps"] if "setup-python" in s.get("uses", ""))
        self.assertEqual("3.14", python["with"]["python-version"], "sysmon needs 3.14")
        self.assertNotIn("permissions", legs, "the legs run tests with the read-only token")

    def test_each_leg_uploads_its_own_coverage_data(self) -> None:
        upload = next(
            s for s in gate_jobs()["test"]["steps"] if "upload-artifact" in s.get("uses", "")
        )
        release = (ROOT / ".github/workflows/release.yml").read_text()
        self.assertIn(upload["uses"], release, "the same pinned SHA release.yml uses")
        options = upload["with"]
        self.assertEqual("coverage-data-${{ matrix.suite }}-${{ matrix.shard }}", options["name"])
        self.assertEqual(".coverage.*", options["path"])
        self.assertTrue(options["include-hidden-files"], "the data files are dot files")
        self.assertEqual("error", options["if-no-files-found"], "a leg that measured nothing")
        self.assertTrue(options["overwrite"], "a re-run leg replaces its own data")

    def test_one_job_combines_the_legs_and_enforces_the_threshold(self) -> None:
        job = gate_jobs()["coverage"]
        self.assertEqual("Tests + coverage threshold", job["name"])
        self.assertEqual(["changes", "test"], job["needs"])
        self.assertEqual(runs_if("coverage"), job["if"])
        # Read-only: the job restores the pip cache and runs what it installs (test_workflow_caches).
        self.assertEqual({"contents": "read", "pull-requests": "read"}, job["permissions"])
        steps = job["steps"]
        download = next(s for s in steps if "download-artifact" in s.get("uses", ""))
        self.assertRegex(download["uses"], r"@[0-9a-f]{40}$")
        self.assertEqual("coverage-data-*", download["with"]["pattern"])
        self.assertTrue(download["with"]["merge-multiple"])
        combine = next(s for s in steps if "coverage combine" in s.get("run", ""))
        self.assertIn(download["with"]["path"], combine["run"])
        label = next(s for s in steps if s.get("id") == "exception")
        report = next(s for s in steps if "coverage report" in s.get("run", ""))
        # The comment body is uploaded for `coverage-comment`, so it is written before the upload.
        body = next(s for s in steps if "coverage-comment.md" in s.get("run", ""))
        upload = next(s for s in steps if "upload-artifact" in s.get("uses", ""))
        self.assertIn("coverage-comment.md", upload["with"]["path"])
        order = [steps.index(s) for s in (download, combine, label, report, body, upload)]
        self.assertEqual(sorted(order), order)
        self.assertEqual(
            "${{ steps.exception.outputs.has_exception || '0' }}", report["env"]["EXCEPTION"]
        )

    @unittest.skipUnless(BASH, "the shipped step uses Bash")
    def test_the_threshold_blocks_unless_the_label_is_present(self) -> None:
        report = next(
            s for s in gate_jobs()["coverage"]["steps"] if "coverage report" in s.get("run", "")
        )
        with tempfile.TemporaryDirectory(prefix="bld-hyg-cov-") as tmp:
            bin_dir = Path(tmp) / "bin"
            bin_dir.mkdir()
            # Below the threshold. coverage applies fail_under to `json` as well as `report`
            # (measured on 7.15.2: `coverage json` exited 2), so every call fails without the override.
            fake = bin_dir / "coverage"
            fake.write_text(
                '#!/bin/sh\ncase " $* " in\n  *" --fail-under=0 "*) echo TOTAL 1% ;;\n'
                "  *) echo 'Coverage failure: total of 1 is less than fail-under=73'; exit 2 ;;\n"
                "esac\n"
            )
            fake.chmod(0o755)
            for exception, blocked in (("0", True), ("1", False)):
                with self.subTest(exception=exception):
                    result = subprocess.run(
                        [BASH or "bash", "-c", report["run"]],
                        cwd=tmp,
                        env={
                            **os.environ,
                            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
                            "EXCEPTION": exception,
                            "GITHUB_STEP_SUMMARY": str(Path(tmp) / "summary"),
                        },
                        capture_output=True,
                        text=True,
                        check=False,
                        timeout=30,
                    )
                    self.assertEqual(blocked, result.returncode != 0, result.stdout)

    def test_every_script_suite_the_gate_runs_takes_the_detectors_answers_on_slow_tests(
        self,
    ) -> None:
        running = [
            (name, step)
            for name, job in gate_jobs().items()
            for step in job["steps"]
            if "-s scripts/tests" in step.get("run", "")
        ]
        self.assertEqual({"runtime-floor", "test", "platform-tests"}, {name for name, _ in running})
        for group, variable in (("study", "STUDY"), ("arc", "ARC")):
            answer = f"needs.changes.outputs.{group}"
            for name, step in running:
                with self.subTest(group=group, job=name):
                    self.assertIn(f'--{group} "${variable}"', step["run"])
                    self.assertEqual(f"${{{{ {answer} }}}}", step["env"][variable])
            self.assertEqual(
                f"${{{{ steps.detect.outputs.{group} }}}}",
                gate_jobs()["changes"]["outputs"][group],
            )

    @unittest.skipUnless(BASH, "the shipped step uses Bash")
    def test_the_coverage_comment_says_when_the_study_tests_were_left_out(self) -> None:
        body = next(
            s
            for s in gate_jobs()["coverage"]["steps"]
            if "> coverage-comment.md" in s.get("run", "")
        )
        self.assertEqual("${{ needs.changes.outputs.study }}", body["env"]["STUDY"])
        with tempfile.TemporaryDirectory(prefix="bld-hyg-cov-") as tmp:
            Path(tmp, "coverage-report.txt").write_text("TOTAL 80%\n")
            for study, said in (("false", True), ("true", False)):
                with self.subTest(study=study):
                    subprocess.run(
                        [BASH or "bash", "-c", body["run"]],
                        cwd=tmp,
                        env={**os.environ, "STUDY": study},
                        check=True,
                        timeout=30,
                    )
                    comment = Path(tmp, "coverage-comment.md").read_text(encoding="utf-8")
                    self.assertEqual(said, "study tests were left out" in comment, comment)
                    self.assertEqual(said, "`scripts/ci_scope.py`" in comment, comment)


class ArtifactRerunTest(unittest.TestCase):
    """A job re-run in the same workflow run can upload its artifact, and no consumer reads an older one.

    Artifacts belong to the run, not to an attempt. At the pinned actions/upload-artifact (v7,
    src/upload/upload-artifact.ts) a name already in the run fails the upload unless `overwrite` is
    true, and `overwrite` deletes the old artifact only when the new upload found files: a step that
    finds none leaves the earlier attempt's artifact where a consumer can read it.
    """

    @staticmethod
    def uploads() -> list[tuple[str, dict[str, Any]]]:
        return [
            (job_id, step)
            for job_id, job in gate_jobs().items()
            for step in job.get("steps", [])
            if "upload-artifact" in step.get("uses", "")
        ]

    def test_every_upload_a_rerun_repeats_replaces_its_own_artifact(self) -> None:
        uploads = self.uploads()
        self.assertGreaterEqual(len(uploads), 3)
        for job_id, step in uploads:
            options = step["with"]
            with self.subTest(job=job_id, artifact=options["name"]):
                # A name carrying the attempt is new on every re-run; any other name is repeated, and
                # only an upload that cannot find nothing and still pass replaces the earlier one.
                if "${{ github.run_attempt }}" not in options["name"]:
                    self.assertIs(True, options.get("overwrite"))
                    self.assertEqual("error", options.get("if-no-files-found"))

    def test_the_combine_job_reads_leg_data_only_after_every_leg_passed(self) -> None:
        """A leg that goes red on a re-run uploads nothing, so its earlier data is still in the run.

        That data is never combined: the leg's upload runs only after its suite passed, and the
        combine job carries no status function, so a red leg skips it and the gate reads that red.
        `continue-on-error` anywhere in a leg would let a red suite reach the upload as a success.
        """
        legs = gate_jobs()["test"]
        self.assertNotIn("continue-on-error", legs)
        for step in legs["steps"]:
            with self.subTest(step=step.get("name") or step.get("uses")):
                self.assertNotIn("continue-on-error", step)
        upload = next(s for s in legs["steps"] if "upload-artifact" in s.get("uses", ""))
        self.assertNotIn("if", upload, "a red leg must not upload")
        self.assertIs(legs["steps"][-1], upload, "nothing after the upload can turn a leg red")
        combine = gate_jobs()["coverage"]
        self.assertIn("test", combine["needs"])
        for function in ("always()", "failure()", "cancelled()"):
            self.assertNotIn(function, combine["if"])

    def test_the_combined_report_is_named_for_its_attempt(self) -> None:
        upload = next(
            s for s in gate_jobs()["coverage"]["steps"] if "upload-artifact" in s.get("uses", "")
        )
        # It uploads after a red threshold too, and a re-run that fails before writing the report
        # finds no files, so a shared name would leave the earlier attempt's report for a reader.
        self.assertEqual("always()", upload["if"])
        self.assertEqual(
            "coverage-${{ github.run_id }}-${{ github.run_attempt }}", upload["with"]["name"]
        )
        self.assertNotIn("overwrite", upload["with"], "the name is new on every attempt")


WORKFLOWS = ROOT / ".github/workflows"
REQUIRED = ("quality-gate.yml", "validate.yml", "version-guard.yml")
PR_BASE = "${{ github.event.pull_request.base.sha }}"
QUEUE_BASE_REF = "${{ github.event.merge_group.base_ref }}"
GROUP_HEAD = "${{ github.event.pull_request.head.sha || github.event.merge_group.head_sha }}"

# Answers `gh pr view` from $LABELLED (space-separated numbers); any other read fails.
FAKE_GH = """#!/bin/sh
if [ "$1" != pr ]; then exit 1; fi
for n in $LABELLED; do
  if [ "$3" = "$n" ]; then echo '["coverage-exception"]'; exit 0; fi
done
echo '[]'
"""


def _workflow(name: str) -> dict[Any, Any]:
    loaded = parse_yaml((WORKFLOWS / name).read_text())
    assert isinstance(loaded, dict)
    return loaded


def _triggers(workflow: dict[Any, Any]) -> dict[str, Any]:
    # PyYAML reads the bare key `on` as the boolean True.
    found = workflow.get(True) or workflow["on"]
    assert isinstance(found, dict)
    return found


def _exception_step(job: str) -> dict[str, Any]:
    steps = _workflow("quality-gate.yml")["jobs"][job]["steps"]
    return next(step for step in steps if step.get("id") == "exception")


class MergeQueueReadyTest(unittest.TestCase):
    """A merge queue reports every required check and measures the group as its pull requests."""

    def test_every_required_workflow_runs_on_a_merge_queue_entry(self) -> None:
        # A required check that never reports on `merge_group` holds every queue entry forever.
        for name in REQUIRED:
            with self.subTest(workflow=name):
                triggers = _triggers(_workflow(name))
                self.assertIn("merge_group", triggers)
                self.assertIn("pull_request", triggers)

    def test_the_lane_detector_reads_the_entrys_base_branch_and_head(self) -> None:
        detect = next(
            step
            for step in _workflow("quality-gate.yml")["jobs"]["changes"]["steps"]
            if step.get("id") == "detect"
        )
        scope = next(
            step
            for step in _workflow("validate.yml")["jobs"]["validate"]["steps"]
            if step.get("id") == "scope"
        )
        for step in (detect, scope):
            with self.subTest(step=step["name"]):
                self.assertEqual("${{ github.event_name }}", step["env"]["EVENT"])
                self.assertEqual(PR_BASE, step["env"]["BASE_SHA"])
                # Not merge_group.base_sha, which is the head of the entry queued ahead.
                self.assertEqual(QUEUE_BASE_REF, step["env"]["BASE_REF"])
                self.assertEqual(GROUP_HEAD, step["env"]["HEAD_SHA"])

    def test_both_label_checks_run_in_the_queue_and_read_the_entry(self) -> None:
        for job in ("coverage", "frontend-coverage"):
            step = _exception_step(job)
            with self.subTest(job=job):
                self.assertIn("github.event_name == 'merge_group'", step["if"])
                self.assertIn("github.event_name == 'pull_request'", step["if"])
                self.assertEqual("python3 scripts/coverage_exception.py", step["run"].strip())
                self.assertEqual("${{ github.token }}", step["env"]["GH_TOKEN"])
                self.assertEqual(
                    "${{ github.event.merge_group.head_ref }}", step["env"]["QUEUE_REF"]
                )
                self.assertEqual("${{ github.event.pull_request.number }}", step["env"]["PR"])
                # The group's range is not read: only the entry's own pull request counts.
                self.assertNotIn("BASE_SHA", step["env"])
                self.assertNotIn("HEAD_SHA", step["env"])

    @unittest.skipUnless(BASH, "the shipped step uses Bash")
    def test_only_the_entrys_own_label_lets_a_queue_entry_through(self) -> None:
        """The shipped step, run as Actions runs it, against a fake `gh`."""
        queue_ref = f"refs/heads/gh-readonly-queue/main/pr-12-{'a' * 40}"
        cases = (
            # #9 is labelled and queued ahead of #12: #12 still needs its own label.
            ("merge_group", "", "9", "0"),
            ("merge_group", "", "12", "1"),
            ("pull_request", "7", "7", "1"),
            ("pull_request", "7", "", "0"),
        )
        for job in ("coverage", "frontend-coverage"):
            for event, pr, labelled, expected in cases:
                with (
                    self.subTest(job=job, event=event, labelled=labelled),
                    tempfile.TemporaryDirectory(prefix="coverage-exception-") as tmp,
                ):
                    bin_dir = Path(tmp) / "bin"
                    bin_dir.mkdir()
                    gh = bin_dir / "gh"
                    gh.write_text(FAKE_GH)
                    gh.chmod(0o755)
                    output = Path(tmp) / "output"
                    subprocess.run(
                        [BASH or "bash", "-c", _exception_step(job)["run"]],
                        cwd=ROOT,
                        env={
                            **os.environ,
                            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
                            "EVENT": event,
                            "PR": pr,
                            "QUEUE_REF": queue_ref,
                            "REPO": "o/r",
                            "LABELLED": labelled,
                            "GITHUB_OUTPUT": str(output),
                        },
                        capture_output=True,
                        text=True,
                        check=True,
                        timeout=30,
                    )
                    self.assertEqual(f"has_exception={expected}\n", output.read_text())


class RedactionRunsTest(unittest.TestCase):
    def test_readers_get_a_fixed_check_on_changes_and_a_replayable_full_check_each_night(
        self,
    ) -> None:
        command = "python3 -m compass.skills.compass.tests.test_redaction_corpus"
        validate = _workflow("validate.yml")["jobs"]["validate"]["steps"]
        sample = next(step for step in validate if command in step.get("run", ""))
        self.assertEqual("github.event_name != 'push'", sample["if"])
        self.assertEqual(PR_BASE, sample["env"]["BASE_SHA"])
        self.assertEqual(QUEUE_BASE_REF, sample["env"]["BASE_REF"])
        self.assertEqual(GROUP_HEAD, sample["env"]["HEAD_SHA"])
        self.assertIn(command + " --compare-base", sample["run"])
        beside = "python3 -m compass.skills.compass.tests.test_redaction_compositions"
        self.assertIn(beside + " --compare-base", sample["run"])
        self.assertIn(
            "python3 -m compass.skills.compass.tests.test_redaction_prose --compare-base",
            sample["run"],
        )
        floor = _workflow("quality-gate.yml")["jobs"]["runtime-floor"]["steps"]
        nightly = next(step for step in floor if command in step.get("run", ""))
        self.assertEqual(
            "github.event_name == 'schedule' && matrix.suite == 'dashboard' && matrix.shard == 1",
            nightly["if"],
        )
        self.assertEqual("${{ github.run_id }}", nightly["env"]["SEED"])
        self.assertEqual(command + ' --seed "$SEED"', nightly["run"])
        every = next(step for step in floor if beside in step.get("run", ""))
        self.assertEqual(
            "github.event_name == 'schedule' && matrix.suite == 'scripts' && matrix.shard == 2",
            every["if"],
        )
        self.assertEqual("${{ github.run_id }}", every["env"]["SEED"])
        self.assertEqual(beside + ' --seed "$SEED"', every["run"])
