"""The quality gate's lane detector: what each kind of change runs, and that it fails open."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ci_scope
import run_tests

ROOT = Path(__file__).resolve().parents[2]


_REPOSITORY_DOCUMENTS = (ci_scope.python_documents(ROOT), ci_scope.frontend_documents(ROOT))
# Read once, like the documents: the import graph takes a couple of seconds to build.
ci_scope.group_inputs(ROOT, ci_scope.STUDY)


def write_builder(root: Path) -> None:
    """The one file the detector needs in a temporary root: the bundle's own source list."""
    builder = root / "frontend/build/package.mjs"
    builder.parent.mkdir(parents=True, exist_ok=True)
    builder.write_text(
        "const WEB = 'web';\nasync function authoredSources(root) {\n"
        "  const files = [\n    '.gitattributes',\n    `${WEB}/page.py`,\n  ];\n}\n",
        encoding="utf-8",
    )


def lanes_of(*paths: str, root: Path = ROOT) -> dict[str, str]:
    # The repository's own scan is read once; a temporary root is scanned on every call.
    documents = _REPOSITORY_DOCUMENTS if root == ROOT else None
    found = ci_scope.scope(list(paths), root, documents).outputs()
    for group in ci_scope.OPTIONAL_TESTS:
        del found[group.name]  # not a lane; TheSlowTestsRunOnlyWhenTheyCanBeAffectedTest owns it
    return found


def answer_of(group: str, path: str) -> str:
    return ci_scope.scope([path], ROOT, _REPOSITORY_DOCUMENTS).outputs()[group]


ALL_OFF = {
    "python": "false",
    "lint": "false",
    "frontend": "false",
    "contract": "false",
    "python_suites": "false",
    "frontend_docs": "false",
    "frontend_docs_tests": "",
    "platform": "false",
    "workflows": "false",
}
CHECK = "frontend/test/docCitations.test.ts"


class EachKindOfChangeRunsItsLaneTest(unittest.TestCase):
    def test_a_frontend_source_runs_the_frontend_lane_and_the_python_suites_once(self) -> None:
        # The Python suites read nearly every frontend file, so they run, but ruff, mypy, coverage
        # and the macOS legs do not.
        for path in ("frontend/src/main.tsx", "frontend/test/setup.ts", "frontend/vite.config.mts"):
            with self.subTest(path=path):
                self.assertEqual(
                    {**ALL_OFF, "frontend": "true", "python_suites": "true"}, lanes_of(path)
                )

    def test_the_frontend_toolchain_runs_the_frontend_lane(self) -> None:
        for path in (
            "pnpm-lock.yaml",
            "package.json",
            ".node-version",
            "biome.json",
            "tsconfig.json",
        ):
            with self.subTest(path=path):
                self.assertEqual("true", lanes_of(path)["frontend"])
                self.assertEqual("false", lanes_of(path)["python"])

    def test_a_runtime_change_runs_python_and_only_the_frontend_tests_that_read_it(self) -> None:
        for path in (
            "compass/skills/compass/server.py",
            "compass/skills/compass/compass_runtime/reading.py",
        ):
            with self.subTest(path=path):
                self.assertEqual(
                    {
                        **ALL_OFF,
                        "python": "true",
                        "lint": "true",
                        "contract": "true",
                        "python_suites": "true",
                    },
                    lanes_of(path),
                )

    def test_a_python_change_the_frontend_never_reads_runs_python_alone(self) -> None:
        for path in (
            "compass/skills/compass/tests/test_sessions.py",
            "compass/skills/compass/notify_hook.py",
            "compass-gemini/hooks/event_hook.py",
            "scripts/owned_observer.py",
            "pyproject.toml",
            "requirements-dev.txt",
        ):
            with self.subTest(path=path):
                self.assertEqual(
                    {**ALL_OFF, "python": "true", "lint": "true", "python_suites": "true"},
                    lanes_of(path),
                )

    def test_the_built_page_and_the_gates_own_wiring_run_both_lanes(self) -> None:
        for path in (
            "compass/skills/compass/compass_runtime/web/react.html",
            "compass/skills/compass/compass_runtime/web/page.py",
            ".github/workflows/quality-gate.yml",
            ".github/workflows/validate.yml",
            ".github/workflows/release.yml",
            ".github/workflows/frontend-build.yaml",
            ".github/actions/frontend-toolchain/action.yml",
            "scripts/ci_scope.py",
            "scripts/coverage_exception.py",
            "scripts/test_guard.py",
            "scripts/fitness/vitest.json",
            "frontend/test/terminal_backend.py",
        ):
            with self.subTest(path=path):
                found = lanes_of(path)
                self.assertEqual(("true", "true"), (found["python"], found["frontend"]))

    def test_a_runtime_change_beside_a_frontend_one_needs_no_separate_contract_run(self) -> None:
        found = lanes_of(
            "compass/skills/compass/compass_runtime/reading.py", "frontend/src/main.tsx"
        )
        self.assertEqual(
            ("true", "true", "false"), (found["python"], found["frontend"], found["contract"])
        )

    def test_prose_no_test_reads_runs_nothing(self) -> None:
        for path in (
            "docs/" + "design-harness-registry.md",
            ".github/ISSUE_TEMPLATE/bug_report.yml",
        ):
            with self.subTest(path=path):
                self.assertEqual(ALL_OFF, lanes_of(path))

    def test_every_workflow_runs_the_python_suites_and_actionlint(self) -> None:
        # The script and dashboard suites read the workflows (their shape tests, the release
        # rehearsals) and actionlint parses them. Neither ran on a workflow outside the gate's
        # wiring before, so an edit to one merged with validate.yml's dashboard suite alone.
        shipped = sorted(
            path.relative_to(ROOT).as_posix()
            for path in (ROOT / ".github/workflows").glob("*.y*ml")
        )
        self.assertIn(".github/workflows/requeue-after-ejection.yml", shipped)
        for path in (*shipped, ".github/workflows/new-canary.yml", ".github/workflows/x.yaml"):
            with self.subTest(path=path):
                found = lanes_of(path)
                self.assertEqual(("true", "true"), (found["python_suites"], found["workflows"]))

    def test_a_workflow_outside_the_gates_wiring_runs_only_the_suites_and_actionlint(self) -> None:
        for path in (
            ".github/workflows/version-guard.yml",
            ".github/workflows/requeue-after-ejection.yml",
            ".github/workflows/sast.yml",
        ):
            with self.subTest(path=path):
                self.assertEqual(
                    {**ALL_OFF, "python_suites": "true", "workflows": "true"}, lanes_of(path)
                )
        self.assertTrue((ROOT / "compass/skills/compass/tests/test_requeue_workflow.py").is_file())
        self.assertEqual("true", lanes_of("scripts/requeue_after_ejection.py")["python"])

    def test_actionlint_runs_only_for_a_workflow_an_action_or_every_lane(self) -> None:
        # actionlint checks a local composite action wherever a workflow `uses:` it.
        self.assertEqual(
            "true", lanes_of(".github/actions/frontend-toolchain/action.yml")["workflows"]
        )
        for path in (
            ".github/ISSUE_TEMPLATE/bug_report.yml",
            "scripts/ci_scope.py",
            "compass/skills/compass/server.py",
        ):
            with self.subTest(path=path):
                self.assertEqual("false", lanes_of(path)["workflows"])
        self.assertEqual("true", ci_scope.EVERYTHING.outputs()["workflows"])
        self.assertEqual("true", lanes_of("somewhere/new.file")["workflows"])

    def test_an_unknown_path_and_an_empty_diff_fail_open(self) -> None:
        for paths in (("somewhere/new.file",), ()):
            with self.subTest(paths=paths):
                found = lanes_of(*paths)
                self.assertEqual(("true", "true"), (found["python"], found["frontend"]))


class DocumentsTestsReadAreNotProseTest(unittest.TestCase):
    def test_documents_the_python_suites_open_run_those_suites_and_nothing_else(self) -> None:
        # A document can break an assertion, never a lint, a type, coverage or a platform.
        for path in (
            "docs/captures/README.md",
            "docs/promise-map.md",
            "README.md",
            "SECURITY.md",
            "docs/security/readings.md",
            "CONTRIBUTING.md",
        ):
            with self.subTest(path=path):
                self.assertEqual({**ALL_OFF, "python_suites": "true"}, lanes_of(path))

    def test_a_how_to_guide_the_tests_read_is_never_skipped_as_prose(self) -> None:
        # The guides and the page that redirects to them are read by name in the documentation
        # tests and the snippet test. Classing one as prose would skip the suites that read it.
        guides = sorted(
            path.relative_to(ROOT).as_posix() for path in (ROOT / "docs/how-to").glob("*.md")
        )
        self.assertGreater(len(guides), 27)
        for path in ("HOW_TO_USE.md", *guides):
            with self.subTest(path=path):
                self.assertEqual("true", lanes_of(path)["python_suites"])

    def test_data_the_python_tests_read_runs_only_those_suites(self) -> None:
        for path in (
            "compass/skills/compass/SKILL.md",
            "tests/README.md",
            "sample-session/README.md",
            ".claude/skills/sync-docs/SKILL.md",
            ".gitignore",
        ):
            with self.subTest(path=path):
                self.assertEqual({**ALL_OFF, "python_suites": "true"}, lanes_of(path))

    def test_every_document_a_runtime_citation_reaches_runs_the_python_lane(self) -> None:
        # Derived the way the detector derives it, so this holds for the citations that exist
        # rather than for one that happens to today.
        cited = ci_scope.python_documents(ROOT) - ci_scope.COMPOSED_PYTHON_READS
        runtime = {doc for doc in cited if doc.startswith("docs/")}
        self.assertTrue(runtime, "no citations found, so this asserts nothing")
        for path in sorted(runtime):
            with self.subTest(path=path):
                self.assertEqual("true", lanes_of(path)["python_suites"])

    def test_a_document_only_vitest_files_read_runs_those_files_not_the_lane(self) -> None:
        with tempfile.TemporaryDirectory(prefix="ci-scope-") as temp:
            root = Path(temp)
            write_builder(root)
            check = root / CHECK
            check.parent.mkdir(parents=True)
            check.write_text("// reads every citation below\n", encoding="utf-8")
            reader = root / "frontend/src/drift/reader.test.ts"
            reader.parent.mkdir(parents=True)
            root_doc = "CONTRIBUTING" + ".md"
            quoted = "docs/" + "frontend-reader" + ".md"
            relative = "docs/" + "frontend-citation" + ".md"
            reader.write_text(
                f"readFileSync('{root_doc}');\nreadFileSync(\"{quoted}\");\n",
                encoding="utf-8",
            )
            # A citation in a source is read by the citation check, not by the source.
            source = root / "frontend/src/drift/level.ts"
            source.write_text(f"// [why](../../../{relative}#reader-state)\n", encoding="utf-8")
            expected = {
                root_doc: "frontend/src/drift/reader.test.ts",
                quoted: "frontend/src/drift/reader.test.ts",
                relative: CHECK,
            }
            for path, tests in expected.items():
                with self.subTest(path=path):
                    self.assertEqual(
                        {**ALL_OFF, "frontend_docs": "true", "frontend_docs_tests": tests},
                        lanes_of(path, root=root),
                    )
            self.assertEqual(
                f"frontend/src/drift/reader.test.ts {CHECK}",
                lanes_of(quoted, relative, root=root)["frontend_docs_tests"],
            )
            # The whole lane already runs every Vitest file, so the narrow job stays off.
            found = lanes_of(quoted, "frontend/src/main.tsx", root=root)
            self.assertEqual(
                ("true", "false", ""),
                (found["frontend"], found["frontend_docs"], found["frontend_docs_tests"]),
            )
            reader.unlink()
            self.assertEqual(ALL_OFF, lanes_of(quoted, root=root))
            # A source the scan cannot read cannot authorize a skip.
            reader.write_bytes(b"\xff")
            out = io.StringIO()
            with redirect_stdout(out):
                ci_scope.main(["--root", str(root), "--paths", quoted])
            self.assertIn("python=true\nlint=true\nfrontend=true", out.getvalue())

    def test_a_document_a_file_vitest_does_not_run_reads_runs_the_whole_lane(self) -> None:
        # A story, an end-to-end proof, a build script: no one Vitest file stands for it.
        with tempfile.TemporaryDirectory(prefix="ci-scope-") as temp:
            root = Path(temp)
            write_builder(root)
            quoted = "docs/" + "frontend-reader" + ".md"
            for reader in (
                "frontend/stories/Reader.stories.tsx",
                "frontend/e2e/reader.mjs",
                "frontend/build/reader.test.mjs",
            ):
                with self.subTest(reader=reader):
                    target = root / reader
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(f"read('{quoted}');\n", encoding="utf-8")
                    found = lanes_of(quoted, root=root)
                    self.assertEqual(("true", "false"), (found["frontend"], found["frontend_docs"]))
                    target.unlink()

    def test_a_citation_with_no_citation_check_to_run_runs_the_whole_lane(self) -> None:
        with tempfile.TemporaryDirectory(prefix="ci-scope-") as temp:
            root = Path(temp)
            write_builder(root)
            relative = "docs/" + "frontend-citation" + ".md"
            source = root / "frontend/src/level.ts"
            source.parent.mkdir(parents=True)
            source.write_text(f"// [why]({relative}#reader-state)\n", encoding="utf-8")
            found = lanes_of(relative, root=root)
            self.assertEqual(("true", "false"), (found["frontend"], found["frontend_docs"]))

    def test_the_drift_record_runs_the_citation_check_and_the_python_suites(self) -> None:
        # Measured 2026-11-06: three drift PRs ran the whole frontend lane, macOS included, only
        # because they recorded a ruling in this document, which frontend comments cite.
        found = lanes_of("docs/design-reading-a-session.md")
        self.assertEqual(
            {
                **ALL_OFF,
                "python_suites": "true",
                "frontend_docs": "true",
                "frontend_docs_tests": CHECK,
            },
            found,
        )

    def test_the_citation_check_reads_every_citation_the_detector_sends_it(self) -> None:
        # The detector runs the check alone for any `(docs/x.md#`; a citation the check's stricter
        # pattern skips, such as `(docs/x.md#a "title")`, would then be checked by nothing.
        source = (ROOT / CHECK).read_text(encoding="utf-8")
        found = re.search(r"^const CITATION = /(.+)/g;$", source, re.MULTILINE)
        self.assertIsNotNone(found, f"{CHECK} no longer declares CITATION where expected")
        assert found is not None
        check = re.compile(found.group(1).replace(r"\/", "/"))
        skipped = '// (docs/x.md#a "title")\n'
        self.assertNotEqual(
            len(ci_scope.CITATION.findall(skipped)), len(check.findall(skipped)), "self-check"
        )
        unread = [
            path.relative_to(ROOT).as_posix()
            for path in ci_scope._sources(ROOT, "frontend")
            if len(ci_scope.CITATION.findall(text := path.read_text(encoding="utf-8")))
            != len(check.findall(text))
        ]
        self.assertEqual([], unread)

    def test_every_vitest_file_the_detector_names_is_one_vitest_runs(self) -> None:
        # The detector's notion of a Vitest file is vitest.config.mts's include globs.
        config = (ROOT / "vitest.config.mts").read_text(encoding="utf-8")
        for pattern in ci_scope.VITEST_FILES:
            with self.subTest(pattern=pattern):
                self.assertIn(f"include: ['{pattern}']", config)
        self.assertTrue((ROOT / CHECK).is_file())
        readers = ci_scope.frontend_documents(ROOT).tests
        self.assertTrue(readers, "no document is read by Vitest alone, so this asserts nothing")
        for document, tests in readers.items():
            for test in tests:
                with self.subTest(document=document, test=test):
                    self.assertTrue(ci_scope.is_vitest_file(test))
                    self.assertTrue((ROOT / test).is_file())


class TheBundlesOwnInputsRunTheFrontendLaneTest(unittest.TestCase):
    def test_every_file_the_bundle_hashes_runs_the_frontend_lane(self) -> None:
        # `.gitattributes` is the one no location rule sends there; the build records its hash.
        sources = ci_scope.bundle_sources(ROOT)
        self.assertIn(".gitattributes", sources)
        self.assertIn("compass/skills/compass/compass_runtime/web/page.py", sources)
        for path in sorted(sources):
            with self.subTest(path=path):
                self.assertEqual("true", lanes_of(path)["frontend"])

    def test_a_builder_whose_list_cannot_be_read_fails_open(self) -> None:
        with tempfile.TemporaryDirectory(prefix="ci-scope-") as temp:
            root = Path(temp)
            (root / "frontend/build").mkdir(parents=True)
            (root / "frontend/build/package.mjs").write_text("export {};\n", encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                ci_scope.main(["--root", str(root), "--paths", ".gitattributes"])
            self.assertIn("python=true\nlint=true\nfrontend=true", out.getvalue())


class PlatformSensitiveChangesRunTheMacosLegsTest(unittest.TestCase):
    def test_a_change_outside_the_platform_list_runs_no_macos_leg(self) -> None:
        for path in (
            "compass/skills/compass/compass_runtime/reading.py",
            "compass/skills/compass/compass_runtime/config.py",
            "compass/skills/compass/tests/test_sessions.py",
            "scripts/owned_observer.py",
            "frontend/src/main.tsx",
            "requirements-dev.txt",
            "docs/design-reading-a-session.md",
        ):
            with self.subTest(path=path):
                self.assertEqual("false", lanes_of(path)["platform"])

    def test_platform_sensitive_code_runs_the_macos_legs(self) -> None:
        for path in (
            "compass/skills/compass/compass_runtime/supervise.py",
            # reading_workdir_root picks a model call's private folder by operating system.
            "compass/skills/compass/compass_runtime/model_runners.py",
            "compass/skills/compass/compass_runtime/daemon_log.py",
            "compass/skills/compass/compass_runtime/daemon_start.py",
            "compass/skills/compass/compass_runtime/lifecycle.py",
            "compass/skills/compass/launch.py",
            "compass-gemini/hooks/launch.py",
            "compass/skills/compass/tests/test_supervise.py",
            "scripts/capture_terminal_identity.py",
            "frontend/dev/supervisor.mjs",
            "compass/skills/compass/compass_runtime/held_directories.py",
            "compass/skills/compass/compass_runtime/plan_files.py",
            "compass/skills/compass/compass_runtime/plan_checkouts.py",
            # Timing bounds that failed only on the slower macOS runners (#745, #787).
            "compass/skills/compass/compass_runtime/value_scrub.py",
            "compass/skills/compass/compass_runtime/link_hosts.py",
            "compass/skills/compass/compass_runtime/terminal_client.py",
            "compass/skills/compass/compass_runtime/terminal_footer.py",
            "compass/skills/compass/tests/test_records.py",
            "compass/skills/compass/tests/test_footer.py",
            # The shared test config takes sys.platform, so the macOS legs run every test as darwin.
            "compass/skills/compass/tests/support.py",
        ):
            with self.subTest(path=path):
                self.assertEqual("true", lanes_of(path)["platform"])

    def test_a_dependency_bump_runs_the_macos_legs_that_install_it(self) -> None:
        # The lockfile pins per-OS native bindings (esbuild, rolldown, biome, lightningcss) and the
        # macOS legs install requirements-release.txt, the hashed copy of requirements-validation.txt:
        # only a macOS runner loads their darwin builds.
        for path in (
            "pnpm-lock.yaml",
            "package.json",
            ".node-version",
            ".npmrc",
            "pnpm-workspace.yaml",
            "requirements-validation.txt",
            "requirements-release.txt",
            "requirements-build.txt",
        ):
            with self.subTest(path=path):
                self.assertEqual("true", lanes_of(path)["platform"])

    def test_a_requirements_source_runs_the_python_lane_alone(self) -> None:
        # The tests that hold a hashed file to its source's pins are Python tests.
        for path in ("requirements-dev.in", "requirements-cli.in"):
            with self.subTest(path=path):
                self.assertEqual(
                    {**ALL_OFF, "python": "true", "lint": "true", "python_suites": "true"},
                    lanes_of(path),
                )

    def test_an_exit_watch_change_runs_the_python_lane_on_macos(self) -> None:
        found = lanes_of("compass/skills/compass/compass_runtime/supervise.py")
        self.assertEqual(("true", "true"), (found["python"], found["platform"]))

    def test_every_platform_entry_names_a_file_that_exists(self) -> None:
        # A renamed module would otherwise leave its entry matching nothing, silently.
        for pattern in ci_scope.PLATFORM_PATHS:
            with self.subTest(pattern=pattern):
                self.assertTrue(
                    any(ROOT.glob(pattern)) or (ROOT / pattern).exists(),
                    f"{pattern} matches no file",
                )

    def test_the_gates_own_wiring_and_an_unknown_path_run_the_macos_legs(self) -> None:
        for path in (".github/workflows/quality-gate.yml", "scripts/ci_scope.py", "new/thing"):
            with self.subTest(path=path):
                self.assertEqual("true", lanes_of(path)["platform"])

    def test_main_nightly_and_a_manual_run_turn_on_every_lane(self) -> None:
        for event in ("push", "schedule", "workflow_dispatch"):
            with self.subTest(event=event):
                found = ci_scope.decide(event, "", "", ROOT).outputs()
                for lane in ("python", "lint", "frontend", "python_suites", "platform"):
                    self.assertEqual("true", found[lane], lane)


JOBS = tuple(ci_scope.EVERYTHING.jobs())
# The legs that check another interpreter or OS rather than the change itself.
PORTABILITY = {"runtime-floor", "platform-tests", "platform-tests-current", "frontend-macos"}
MACOS = {"platform-tests", "frontend-macos"}


def every_lane(mode: str, *, platform: bool = True) -> ci_scope.Scope:
    return replace(ci_scope.EVERYTHING, mode=mode, platform=platform)


class EachEventRunsItsModeTest(unittest.TestCase):
    def on(self, scope: ci_scope.Scope) -> set[str]:
        return {job for job, run in scope.jobs().items() if run}

    def test_a_pull_request_runs_every_job_its_lanes_turn_on_but_macos_and_the_newest_python(
        self,
    ) -> None:
        # Every lane but contract, which the whole frontend lane already covers.
        found = self.on(every_lane(ci_scope.PULL_REQUEST))
        after_the_merge = MACOS | {"platform-tests-current"}
        self.assertEqual(
            set(JOBS) - after_the_merge - {"frontend-contract", "frontend-docs"}, found
        )
        # Failing open turns every lane on, and a pull request still starts neither.
        unknown = ci_scope.decide("pull_request", "", "", ROOT)
        self.assertEqual("true", unknown.outputs()["python"])
        self.assertFalse(after_the_merge & self.on(unknown))
        # They run after the merge, nightly and on a manual run.
        for event in ("push", "schedule", "workflow_dispatch"):
            with self.subTest(event=event):
                run = self.on(ci_scope.decide(event, "", "", ROOT))
                self.assertLessEqual(after_the_merge, run)

    def test_the_contract_lane_on_platform_code_keeps_a_macos_run(self) -> None:
        # Its own job is required and runs on Linux.
        scope = replace(every_lane(ci_scope.FULL), frontend=False, contract=True)
        self.assertLessEqual({"frontend-contract", "frontend-macos"}, self.on(scope))
        self.assertNotIn("frontend-macos", self.on(replace(scope, platform=False)))

    def test_a_queue_entry_checks_integration_and_skips_every_portability_leg(self) -> None:
        queued = self.on(every_lane(ci_scope.QUEUE, platform=False))
        self.assertEqual(self.on(ci_scope.EVERYTHING) - PORTABILITY, queued)
        # Even a platform answer that reached it would run no macOS leg.
        self.assertEqual(queued, self.on(every_lane(ci_scope.QUEUE)))

    def test_a_queue_entry_runs_the_floor_when_it_is_the_only_suite_run(self) -> None:
        # A document a Python test reads turns on the suites and nothing else; `test` does not run.
        docs = ci_scope.Scope(
            python=False,
            frontend=False,
            contract=False,
            reasons=(),
            suites=True,
            mode=ci_scope.QUEUE,
        )
        self.assertEqual({"runtime-floor"}, self.on(docs))
        self.assertEqual(docs.outputs()["python_suites"], "true")

    def test_a_push_to_main_runs_only_the_portability_legs_with_macos(self) -> None:
        main = ci_scope.decide("push", "", "", ROOT)
        self.assertEqual(ci_scope.MAIN, main.mode)
        self.assertEqual(PORTABILITY, self.on(main))
        self.assertEqual("true", main.outputs()["platform"])

    def test_every_suite_run_the_gate_makes_is_reported_as_python_suites(self) -> None:
        # validate.yml skips its own suite copy on `python_suites`, so in every mode the gate must
        # really run a Python suite whenever that output is true, and never claim one it skips.
        suites = {"test", "runtime-floor", "platform-tests", "platform-tests-current"}
        for mode in (ci_scope.PULL_REQUEST, ci_scope.QUEUE, ci_scope.MAIN, ci_scope.FULL):
            for python, frontend, extra in (
                (True, False, False),
                (False, True, False),
                (False, False, True),
                (False, False, False),
            ):
                found = ci_scope.Scope(
                    python=python,
                    frontend=frontend,
                    contract=False,
                    reasons=(),
                    suites=extra,
                    mode=mode,
                )
                with self.subTest(mode=mode, python=python, frontend=frontend, suites=extra):
                    ran = bool(self.on(found) & suites)
                    self.assertEqual(found.python_suites, ran)


class TheSlowTestsRunOnlyWhenTheyCanBeAffectedTest(unittest.TestCase):
    def test_a_change_a_group_of_tests_can_see_runs_it_and_any_other_skips_it(self) -> None:
        runtime = "compass/skills/compass/compass_runtime/"
        study = (
            (runtime + "collectors/kilo.py", "false"),
            ("frontend/src/ui/icons.tsx", "false"),
            ("scripts/update_homebrew.py", "false"),
            ("scripts/tests/test_arc.py", "false"),
            ("docs/" + "design-harness-registry.md", "false"),
            ("scripts/mark_abstention.py", "true"),  # imported, and in the parser fingerprint
            (runtime + "collectors/codex.py", "true"),  # in the parser fingerprint
            (runtime + "collectors/pi.py", "true"),  # imported past the registry
            (runtime + "harness_registry.py", "true"),
            ("scripts/tests/test_tenth_replay.py", "true"),
            ("scripts/tests/fixtures/codex-qualification-tree-6370f3cc0.json", "true"),
            ("docs/abstention/claude-results.json", "true"),
            ("docs/security/goal-checks.md", "true"),  # only the data rule
            ("SECURITY.md", "true"),
            ("docs/drift-replay/ordinary-driver-preparation.md", "true"),  # only the data rule
            ("compass/skills/compass/launch.py", "true"),  # named, never imported
            ("scripts/gone.py", "true"),  # a deleted module: what imported it is unknown
            ("scripts/ci_scope.py", "true"),
            ("scripts/run_tests.py", "true"),
            (".claude/skills/burndown/scripts/affected_tests.py", "true"),
            (".github/workflows/sast.yml", "true"),
            ("requirements-dev.txt", "true"),
            ("pyproject.toml", "true"),
            (".claude/skills/burndown/scripts/bdlib.py", "true"),
            ("tests/annotated_sessions/14dc3d95-b694-4a8b-a913-1671cc2f17de/annotation.md", "true"),
            # Loaded only by `import_module("claude_route_verification")` and a child's program.
            ("scripts/claude_route_verification.py", "true"),
            (".gitattributes", "true"),  # changes the bytes a fixture is checked out with
            ("scripts/tests/.gitattributes", "true"),
            ("docs/how-to/.gitattributes", "true"),
            ("somewhere/new.file", "true"),
        )
        arc = (
            # A `from tests.x` import must not reach the dashboard suite's package and the runtime.
            (runtime + "quota.py", "false"),
            ("scripts/mark_abstention.py", "false"),
            (
                ".agents/skills/project-planning",
                "false",
            ),  # a link to a folder is not a deleted file
            (".claude/skills/arc/cards/git.md", "true"),
            (".agents/skills/arc", "true"),
            ("scripts/tests/test_arc_land.py", "true"),
            ("scripts/tests/arc_support.py", "true"),
            (".claude/skills/burndown/scripts/checkpoint.py", "true"),  # imported
            (runtime + "cli.py", "true"),  # named, never imported
            (runtime + "web/react.html", "true"),
            ("docs/" + "design-sample-session.md", "true"),
            ("sample-session/milestone-session.jsonl", "true"),
            ("docs/gone.md", "true"),  # the skill may name it
            ("scripts/ci_scope.py", "true"),
            ("somewhere/new.file", "true"),
        )
        for group, table in (("study", study), ("arc", arc)):
            for path, runs in table:
                with self.subTest(group=group, path=path):
                    self.assertEqual(runs, answer_of(group, path))
        # A new arc script nothing imports yet: the arc tests hold every one to a length limit.
        with (
            tempfile.TemporaryDirectory(prefix="ci-scope-") as temp,
            mock.patch.object(run_tests, "ARC_MODULES", frozenset({"test_s"})),
        ):
            root = Path(temp).resolve()
            new = ".claude/skills/arc/scripts/arc_new.py"
            for name in ("scripts/tests/test_s.py", new):
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text("", encoding="utf-8")
            self.assertTrue(ci_scope.optional_scope([new], root, ci_scope.ARC)[0])

    def test_a_study_dependency_after_an_unrelated_path_still_runs_them(self) -> None:
        # A merge queue entry's diff holds every pull request queued ahead of it.
        found = ci_scope.scope(
            ["scripts/update_homebrew.py", "scripts/mark_abstention.py"],
            ROOT,
            _REPOSITORY_DOCUMENTS,
        )
        self.assertEqual("true", found.outputs()["study"])

    def test_a_module_loaded_by_its_bare_name_is_followed_with_what_it_imports(self) -> None:
        for source in (
            'import importlib\nimportlib.import_module("loaded")\n',
            '__import__("loaded")\n',
            'CHILD = """\nimport os, loaded as other\n"""\n',
            'CHILD = "import sys; import loaded"\n',
            'CHILD = """\n    from loaded import name\n"""\n',
        ):
            with (
                self.subTest(source=source),
                tempfile.TemporaryDirectory(prefix="ci-scope-") as temp,
                mock.patch.object(run_tests, "STUDY_MODULES", frozenset({"test_s"})),
            ):
                root = Path(temp).resolve()
                (root / "scripts/tests").mkdir(parents=True)
                (root / "scripts/tests/test_s.py").write_text(source, encoding="utf-8")
                (root / "scripts/loaded.py").write_text("import deeper\n", encoding="utf-8")
                (root / "scripts/deeper.py").write_text("", encoding="utf-8")
                files, _ = ci_scope.group_inputs(root, ci_scope.STUDY)
                self.assertLessEqual({"scripts/loaded.py", "scripts/deeper.py"}, files)

    def test_a_file_in_the_parser_fingerprint_runs_them_though_nothing_else_reaches_it(
        self,
    ) -> None:
        path = "frontend/src/ui/icons.tsx"  # every file fingerprinted today is also imported
        with mock.patch.object(ci_scope, "parser_fingerprint", return_value=frozenset({path})):
            self.assertEqual("true", answer_of("study", path))

    def test_a_list_that_cannot_be_worked_out_runs_them_all(self) -> None:
        # A root with no study module in it, as when the list and the tree disagree.
        with tempfile.TemporaryDirectory(prefix="ci-scope-") as temp:
            write_builder(Path(temp))
            found = ci_scope.scope(["frontend/a.ts"], Path(temp))
        for group, why in (("study", found.study_why), ("arc", found.arc_why)):
            with self.subTest(group=group):
                self.assertEqual("true", found.outputs()[group])
                self.assertIn("could not be worked out", why)

    def test_a_detector_without_its_helpers_still_answers_the_lanes_and_runs_them(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="ci-scope-") as temp,
            mock.patch.dict(sys.modules, {"affected_tests": None, "run_tests": None}),
        ):
            write_builder(Path(temp))
            spec = importlib.util.spec_from_file_location("bare_scope", ci_scope.__file__)
            assert spec is not None
            assert spec.loader is not None
            bare = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = bare  # dataclasses looks its module up; patch.dict drops it
            spec.loader.exec_module(bare)
            found = bare.scope(["frontend/a.ts"], Path(temp)).outputs()
        self.assertEqual(
            {
                **ALL_OFF,
                "frontend": "true",
                "python_suites": "true",
                "study": "true",
                "arc": "true",
            },
            found,
        )

    def test_the_push_to_main_the_nightly_run_and_a_manual_run_include_them(self) -> None:
        for event in ("push", "schedule", "workflow_dispatch"):
            with self.subTest(event=event):
                found = ci_scope.decide(event, "", "", ROOT).outputs()
                self.assertEqual(("true", "true"), (found["study"], found["arc"]))


class RuffAndRenamesTest(unittest.TestCase):
    def test_python_in_a_data_directory_is_linted_and_typed(self) -> None:
        for path in ("tests/raw_sessions/helper.py", ".claude/skills/burndown/helper.py"):
            with self.subTest(path=path):
                self.assertEqual("true", lanes_of(path)["python"])

    def test_markdown_holding_python_the_formatter_checks_runs_ruff(self) -> None:
        with tempfile.TemporaryDirectory(prefix="ci-scope-") as temp:
            root = Path(temp)
            write_builder(root)
            (root / "docs/plans").mkdir(parents=True)
            fence = "```python\nx = 1\n```\n"
            (root / "docs/quoted.md").write_text(fence, encoding="utf-8")
            (root / "docs/plain.md").write_text("words\n", encoding="utf-8")
            (root / "docs/plans/fragment.md").write_text(fence, encoding="utf-8")
            self.assertEqual({**ALL_OFF, "lint": "true"}, lanes_of("docs/quoted.md", root=root))
            self.assertEqual(ALL_OFF, lanes_of("docs/plain.md", root=root))
            # pyproject.toml excludes plan docs from the formatter, and a deleted file has no block.
            self.assertEqual(ALL_OFF, lanes_of("docs/plans/fragment.md", root=root))
            self.assertEqual(ALL_OFF, lanes_of("docs/gone.md", root=root))


class TheWorkflowRunAsksGitTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ci-scope-git-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def git(self, *args: str) -> str:
        env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.com",
        }
        return subprocess.run(
            ["git", "-C", str(self.tmp), *args],  # noqa: S607
            check=True,
            capture_output=True,
            text=True,
            env=env,
        ).stdout.strip()

    def test_the_pull_requests_own_changes_decide_and_anything_else_fails_open(self) -> None:
        self.git("init", "-q", "-b", "main")
        write_builder(self.tmp)
        (self.tmp / "frontend").mkdir(exist_ok=True)
        (self.tmp / "frontend/a.ts").write_text("1\n", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        base = self.git("rev-parse", "HEAD")
        (self.tmp / "frontend/a.ts").write_text("2\n", encoding="utf-8")
        self.git("commit", "-qam", "head")
        head = self.git("rev-parse", "HEAD")
        cwd = Path.cwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, cwd)
        self.assertEqual(
            {
                **ALL_OFF,
                "frontend": "true",
                "python_suites": "true",
                "study": "true",
                "arc": "true",
            },
            ci_scope.decide("pull_request", base, head, self.tmp).outputs(),
        )
        # Real SHAs, so only the event can be what turns every lane on.
        self.assertIs(ci_scope.MAIN_RUN, ci_scope.decide("push", base, head, self.tmp))
        for event in ("schedule", "workflow_dispatch"):
            with self.subTest(event=event):
                self.assertIs(ci_scope.EVERYTHING, ci_scope.decide(event, base, head, self.tmp))
        unscoped = replace(ci_scope.EVERYTHING, mode=ci_scope.PULL_REQUEST)
        for b in ("", "nope"):
            with self.subTest(event="pull_request", base=b):
                self.assertEqual(unscoped, ci_scope.decide("pull_request", b, head, self.tmp))

    def test_a_merge_queue_entry_is_classified_against_its_base_branch(self) -> None:
        # Two entries queued one behind the other. The queue builds the second on the first's group
        # head, which is what `merge_group.base_sha` names (measured on a public queue: the second
        # entry's parent and the SHA in its ref were the first entry's head). Diffing from that SHA
        # would see the second pull request alone; the entry is measured on both, so it is diffed
        # against the base branch it will land on.
        self.git("init", "-q", "-b", "main")
        write_builder(self.tmp)
        (self.tmp / "frontend").mkdir(exist_ok=True)
        (self.tmp / "frontend/a.ts").write_text("1\n", encoding="utf-8")
        (self.tmp / "docs").mkdir()
        (self.tmp / "docs/notes.md").write_text("words\n", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        (self.tmp / "frontend/a.ts").write_text("2\n", encoding="utf-8")
        self.git("commit", "-qam", "first pull request (#1)")
        first = self.git("rev-parse", "HEAD")
        (self.tmp / "docs/notes.md").write_text("more words\n", encoding="utf-8")
        self.git("commit", "-qam", "second pull request (#2)")
        second = self.git("rev-parse", "HEAD")
        cwd = Path.cwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, cwd)
        for base_ref in ("refs/heads/main", "main"):
            with self.subTest(base_ref=base_ref):
                decided = ci_scope.decide("merge_group", first, second, self.tmp, base_ref)
                self.assertEqual(
                    {
                        **ALL_OFF,
                        "frontend": "true",
                        "python_suites": "true",
                        "study": "true",
                        "arc": "true",
                    },
                    decided.outputs(),
                )
                self.assertEqual(
                    ("docs/notes.md: prose", "frontend/a.ts: frontend"), decided.reasons
                )
        # A queue entry with no base branch, or no head, is as unknown as a pull request with none:
        # every lane, still without macOS.
        for unknown in (
            ci_scope.decide("merge_group", first, second, self.tmp),
            ci_scope.decide("merge_group", "", "", self.tmp, "refs/heads/main"),
        ):
            with self.subTest(reasons=unknown.reasons):
                self.assertEqual(
                    {**ci_scope.EVERYTHING.outputs(), "platform": "false"}, unknown.outputs()
                )
                self.assertEqual(ci_scope.QUEUE, unknown.mode)

    def test_a_merge_queue_entry_never_runs_macos_even_behind_platform_code(self) -> None:
        # The entry ahead touches platform-sensitive code, which turns `platform` on for its pull
        # request. In the queue it stays off: the push to main runs macOS on what lands.
        self.git("init", "-q", "-b", "main")
        write_builder(self.tmp)
        runtime = self.tmp / "compass/skills/compass/compass_runtime"
        runtime.mkdir(parents=True)
        (runtime / "io.py").write_text("X = 1\n", encoding="utf-8")
        (self.tmp / "docs").mkdir()
        (self.tmp / "docs/notes.md").write_text("words\n", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        base = self.git("rev-parse", "HEAD")
        (runtime / "io.py").write_text("X = 2\n", encoding="utf-8")
        self.git("commit", "-qam", "platform code (#1)")
        platform = self.git("rev-parse", "HEAD")
        (self.tmp / "docs/notes.md").write_text("more words\n", encoding="utf-8")
        self.git("commit", "-qam", "prose behind it (#2)")
        behind = self.git("rev-parse", "HEAD")
        cwd = Path.cwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, cwd)
        self.assertEqual(
            "true", ci_scope.decide("pull_request", base, platform, self.tmp).outputs()["platform"]
        )
        queued = ci_scope.decide("merge_group", platform, behind, self.tmp, "refs/heads/main")
        self.assertEqual(
            ("true", "false"), (queued.outputs()["python"], queued.outputs()["platform"])
        )
        runs = queued.jobs()
        for job in ("platform-tests", "frontend-macos", "platform-tests-current", "runtime-floor"):
            self.assertFalse(runs[job], job)
        for job in ("lint", "typecheck", "test", "coverage"):
            self.assertTrue(runs[job], job)

    def test_a_move_counts_where_the_file_left_as_well_as_where_it_went(self) -> None:
        self.git("init", "-q", "-b", "main")
        write_builder(self.tmp)
        (self.tmp / "frontend/build/LICENSE.txt").write_text("text\n", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        base = self.git("rev-parse", "HEAD")
        (self.tmp / "docs").mkdir()
        self.git("mv", "frontend/build/LICENSE.txt", "docs/license.md")
        self.git("commit", "-qm", "move")
        head = self.git("rev-parse", "HEAD")
        cwd = Path.cwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, cwd)
        paths = ci_scope.changed_paths(base, head)
        self.assertEqual(["docs/license.md", "frontend/build/LICENSE.txt"], sorted(paths or []))
        self.assertEqual(
            "true", ci_scope.decide("pull_request", base, head, self.tmp).outputs()["frontend"]
        )

    def test_the_answer_reaches_github_output(self) -> None:
        output = self.tmp / "output"
        out = io.StringIO()
        previous = os.environ.get("GITHUB_OUTPUT")
        os.environ["GITHUB_OUTPUT"] = str(output)
        self.addCleanup(
            lambda: (
                os.environ.pop("GITHUB_OUTPUT")
                if previous is None
                else os.environ.__setitem__("GITHUB_OUTPUT", previous)
            )
        )
        with redirect_stdout(out):
            ci_scope.main(["--root", str(ROOT), "--paths", "frontend/src/main.tsx"])
        self.assertIn("\nstudy tests run: frontend/src/main.tsx ", out.getvalue())
        self.assertIn("\narc tests skipped: ", out.getvalue())
        self.assertEqual(
            "python=false\nlint=false\nfrontend=true\ncontract=false\npython_suites=true\n"
            "frontend_docs=false\nfrontend_docs_tests=\nplatform=false\nworkflows=false\n"
            # The dev server's page names main.tsx, and the study code imports the dev server.
            "study=true\narc=false\n"
            'jobs={"actionlint":false,"lint":false,"typecheck":false,"test":false,'
            '"coverage":false,"runtime-floor":true,"platform-tests":false,'
            '"platform-tests-current":false,"frontend":true,"frontend-macos":false,'
            '"frontend-coverage":true,"frontend-production":true,"storybook":true,'
            '"frontend-contract":false,"frontend-docs":false}\n',
            output.read_text(encoding="utf-8"),
        )
        self.assertEqual(
            ci_scope.scope(["frontend/src/main.tsx"], ROOT, _REPOSITORY_DOCUMENTS).jobs(),
            json.loads(output.read_text(encoding="utf-8").splitlines()[-1].removeprefix("jobs=")),
        )
        self.assertIn("frontend/src/main.tsx: frontend", out.getvalue())


if __name__ == "__main__":
    unittest.main()
