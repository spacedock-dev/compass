"""A person qualifies Codex with fake transports and capture-shaped temporary sources only."""

from __future__ import annotations

import atexit
import contextlib
import copy
import dataclasses
import errno
import functools
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import abstention_ledger as authority
import analyze_campaign as campaign
import codex_case_sources as sources
import levels_cases
import mark_abstention as marker
import score_abstention as scorer

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from typing import BinaryIO

    from tests.codex_source_support import AT, config, entry, review_receipt, rollout
else:
    from codex_source_support import AT, config, entry, review_receipt, rollout

if TYPE_CHECKING:
    from tests.runtime_stub import stub_runtime_digest
else:
    from runtime_stub import stub_runtime_digest


def setUpModule() -> None:
    stub_runtime_digest()


@functools.cache
def _study_home() -> Path:
    """One folder per process for every qualification test.

    The sealed packet's receipts and digests name absolute paths, so a saved study can only be
    put back where it was built.
    """
    home = Path(tempfile.mkdtemp(prefix="codex-study-")).resolve()
    atexit.register(shutil.rmtree, home, ignore_errors=True)
    return home


@dataclasses.dataclass(frozen=True)
class _Saved:
    """A study folder as real code left it, and what the test object held at that moment."""

    folder: Path
    state: dict[str, Any]


# Only ever copied out of: each test gets its own files and its own objects.
_SAVED: dict[str, _Saved] = {}


# The fake CLI installation, which `setUp` writes afresh for each test. The verified binary is
# pinned to its files' times, so a restore must not write over them.
_INSTALLATION = ("node_modules", "bin")


def _copy_study(source: Path, destination: Path) -> None:
    def installation(folder: str, names: list[str]) -> list[str]:
        return [name for name in names if Path(folder) == source and name in _INSTALLATION]

    shutil.copytree(source, destination, symlinks=True, dirs_exist_ok=True, ignore=installation)


def _files(folder: Path) -> dict[Path, tuple[str, bytes]]:
    """What is in a study folder: each file's kind and contents, each link's target."""
    return {
        path.relative_to(folder): ("link", os.fsencode(path.readlink()))
        if path.is_symlink()
        else ("file", path.read_bytes())
        for path in folder.rglob("*")
        if (path.is_symlink() or not path.is_dir())
        and path.relative_to(folder).parts[0] not in _INSTALLATION
    }


def _save(name: str, home: Path, state: dict[str, Any]) -> None:
    keep = Path(tempfile.mkdtemp(prefix="codex-saved-")).resolve()
    atexit.register(shutil.rmtree, keep, ignore_errors=True)
    _copy_study(home, keep)
    _SAVED[name] = _Saved(keep, copy.deepcopy(state))


@functools.cache
def _parser() -> str:
    """The real digest, read once per process.

    Not a `setUpClass`: `run_tests.py` keeps a class with one on a single worker, and
    `CodexQualificationTest` alone then took most of a CI job's 15 minutes (#1981).
    """
    return sources.parser_digest()


class _CodexInstallationFixture(unittest.TestCase):
    def new_home(self) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        return Path(temp.name).resolve()

    def setUp(self) -> None:
        self.home = self.new_home()
        self.package = self.home / "node_modules/@openai/codex"
        self.launcher = self.package / "bin/codex.js"
        self.node = self.home / "bin/node"
        self.verification_platform = "linux"
        self.verification_machine = "x86_64"
        self.native = self.package / "vendor/x86_64-unknown-linux-musl/codex/codex"
        self.launcher.parent.mkdir(parents=True)
        self.native.parent.mkdir(parents=True)
        self.launcher.write_text("#!/usr/bin/env node\n// @openai/codex launcher\n")
        self.launcher.chmod(0o700)
        self.node.parent.mkdir()
        self.node.write_bytes(b"FAKE NODE; NEVER EXECUTE")
        self.node.chmod(0o700)
        self.native.write_bytes(b"\x7fELF" + b"FAKE TEST EXECUTABLE; NEVER EXECUTE")
        self.native.chmod(0o700)
        (self.package / "package.json").write_text(
            json.dumps(
                {"name": "@openai/codex", "version": "0.167.0", "bin": {"codex": "bin/codex.js"}}
            )
        )
        self.version_runner = mock.Mock(
            return_value=mock.Mock(returncode=0, stdout="codex-cli 0.167.0\n")
        )
        self.resolve_manifest = scorer._codex_optional_manifest

        def resolve_package(node: str, launcher: str, package: str) -> str | None:
            if Path(node) != self.home / "bin/node":
                return self.resolve_manifest(node, launcher, package)
            manifest = self.package.parent / "codex-linux-x64/package.json"
            return str(manifest) if manifest.is_file() else None

        patch = mock.patch.object(scorer, "_codex_optional_manifest", side_effect=resolve_package)
        patch.start()
        self.addCleanup(patch.stop)

    def verify(self) -> Any:
        return scorer.verify_codex_binary(
            binary_resolver=lambda _: str(self.launcher),
            node_resolver=lambda _: str(self.node),
            runner=self.version_runner,
            platform=self.verification_platform,
            machine=self.verification_machine,
        )

    def platform_package(self) -> Path:
        """Published @openai/codex 0.167.0 platform-alias metadata, with fake bytes."""
        platform_package = self.package.parent / "codex-linux-x64"
        native = platform_package / "vendor/x86_64-unknown-linux-musl/bin/codex"
        native.parent.mkdir(parents=True)
        self.native.rename(native)
        self.native = native
        (platform_package / "package.json").write_text(
            json.dumps(
                {
                    "name": "@openai/codex",
                    "version": "0.167.0-linux-x64",
                    "os": ["linux"],
                    "cpu": ["x64"],
                }
            )
        )
        manifest = json.loads((self.package / "package.json").read_text())
        manifest["optionalDependencies"] = {
            "@openai/codex-linux-x64": "npm:@openai/codex@0.167.0-linux-x64"
        }
        (self.package / "package.json").write_text(json.dumps(manifest))
        return platform_package / "package.json"


class CodexInstallationTest(_CodexInstallationFixture):
    def test_node_runtime_must_match_the_verified_platform_target(self) -> None:
        node = shutil.which("node")
        if node is None or os.name != "posix":
            self.skipTest("the npm launcher check requires Node on POSIX")
        with self.assertRaisesRegex(scorer.BinaryError, "Node platform"):
            scorer._codex_optional_manifest(
                os.path.realpath(node), str(self.launcher), "@openai/codex-win32-x64"
            )

    def setup_node_launcher(self) -> None:
        node = shutil.which("node")
        if node is None or sys.platform not in ("darwin", "linux"):
            self.skipTest("the npm launcher check requires Node on POSIX")
        self.node = Path(node)
        arch = subprocess.run(
            [node, "-p", "process.arch"], check=True, capture_output=True, text=True, timeout=5
        ).stdout.strip()
        if arch not in ("x64", "arm64"):
            self.skipTest("the npm launcher check needs a supported Codex architecture")
        self.verification_platform = sys.platform
        self.verification_machine = (
            "x86_64" if arch == "x64" else "arm64" if sys.platform == "darwin" else "aarch64"
        )
        platform_target = "apple-darwin" if sys.platform == "darwin" else "unknown-linux-musl"
        processor = "x86_64" if arch == "x64" else "aarch64"
        self.target = f"{processor}-{platform_target}"
        self.platform_package_name = f"codex-{sys.platform}-{arch}"
        native = self.package / "vendor" / self.target / "codex/codex"
        if native != self.native:
            native.parent.mkdir(parents=True)
            self.native.rename(native)
            self.native = native
        if sys.platform == "darwin":
            self.native.write_bytes(b"\xcf\xfa\xed\xfeFAKE TEST EXECUTABLE; NEVER EXECUTE")
        # Match the optional-package lookup and bin layout of the published npm launcher.
        self.launcher.write_text(
            f"""#!/usr/bin/env node
const {{ spawnSync }} = require("node:child_process");
const path = require("node:path");
let root = path.dirname(__dirname);
try {{ root = path.dirname(require.resolve("@openai/{self.platform_package_name}/package.json")); }}
catch {{}}
const native = path.join(root, "vendor", "{self.target}", "bin", "codex");
const child = spawnSync(native, process.argv.slice(2), {{ stdio: "inherit" }});
process.exit(child.status ?? 1);
"""
        )

    def test_launcher_native_layout_mismatch_refuses_before_approval(self) -> None:
        self.setup_node_launcher()
        advertised = self.version_runner.return_value

        def version(command: list[str], *, check: bool, **kwargs: Any) -> Any:
            if command[0] == str(self.native):
                return advertised
            return subprocess.run(command, check=check, **kwargs)

        self.version_runner.side_effect = version
        with self.assertRaises(scorer.BinaryError):
            self.verify()

    def test_new_platform_package_cannot_redirect_verified_launcher(self) -> None:
        self.setup_node_launcher()
        native = self.native.parent.parent / "bin" / "codex"
        native.parent.mkdir()
        self.native.rename(native)
        self.native = native
        verified = self.verify()
        pin = scorer.PinnedCodex(verified)
        marker = self.home / "alternate-native-ran"
        for modules in (self.package / "node_modules", self.home / "node_modules"):
            with self.subTest(modules=modules):
                package = modules / "@openai" / self.platform_package_name
                redirected = package / "vendor" / self.target / "bin/codex"
                redirected.parent.mkdir(parents=True)
                try:
                    (package / "package.json").write_text("{}")
                    redirected.write_text('#!/bin/sh\ntouch "$1"\n')
                    redirected.chmod(0o700)
                    with self.assertRaises(scorer.BinaryError):
                        subprocess.run(
                            [str(self.node), pin("codex"), str(marker)], check=True, timeout=5
                        )
                    self.assertFalse(marker.exists())
                finally:
                    shutil.rmtree(package)

    def test_a_person_records_the_installation_and_native_bytes_separately(self) -> None:
        verified = self.verify()
        self.assertEqual(str(self.launcher), verified.path)
        self.assertEqual(str(self.native), verified.native)
        self.assertEqual(scorer.file_identity(str(self.native)), verified.identity)
        self.assertEqual("codex-cli 0.167.0", verified.version)
        self.assertEqual(
            [[str(self.native), "--version"], [str(self.node), str(self.launcher), "--version"]],
            [call.args[0] for call in self.version_runner.call_args_list],
        )
        self.assertNotEqual(verified.installation_digest, verified.identity[-1])

    def test_the_pinned_executable_is_the_production_npm_launcher(self) -> None:
        verified = self.verify()
        pinned = scorer.PinnedCodex(verified)
        self.assertEqual(str(self.launcher), pinned("codex"))
        self.launcher.write_bytes(self.launcher.read_bytes() + b"// changed")
        with self.assertRaises(scorer.BinaryError):
            pinned("codex")

    def test_a_person_cannot_trust_a_version_string_from_an_unrecognized_installation(self) -> None:
        fake = self.home / "codex"
        fake.write_text("#!/bin/sh\necho codex-cli 0.167.0\n")
        fake.chmod(0o700)
        with self.assertRaises(scorer.BinaryError):
            scorer.verify_codex_binary(
                binary_resolver=lambda _: str(fake), runner=self.version_runner
            )
        self.version_runner.assert_not_called()

    def test_a_person_cannot_launch_after_the_native_binary_or_installation_changes(self) -> None:
        verified = self.verify()
        pinned = scorer.PinnedCodex(verified)
        self.assertEqual(str(self.launcher), pinned("codex"))
        for path in (self.native, self.node, self.launcher, self.package / "package.json"):
            with self.subTest(path=path.name):
                before = path.read_bytes()
                path.write_bytes(before + b" ")
                with self.assertRaises(scorer.BinaryError):
                    pinned("codex")
                path.write_bytes(before)
                verified = self.verify()
                pinned = scorer.PinnedCodex(verified)

    def test_a_person_cannot_treat_a_script_or_wrong_version_as_the_native_cli(self) -> None:
        self.native.write_text("#!/bin/sh\nexit 0\n")
        with self.assertRaises(scorer.BinaryError):
            self.verify()
        self.version_runner.assert_not_called()

    def test_a_person_refuses_a_missing_native_executable_before_starting_node(self) -> None:
        self.native.unlink()
        with (
            mock.patch.object(scorer, "_codex_optional_manifest", self.resolve_manifest),
            mock.patch.object(
                subprocess, "run", return_value=mock.Mock(returncode=0, stdout="null")
            ) as node,
            self.assertRaisesRegex(scorer.BinaryError, "native Codex installation is missing"),
        ):
            self.verify()
        self.assertEqual(0, node.call_count)
        self.version_runner.assert_not_called()

    def test_local_codex_checks_use_pinned_node_and_no_producer_credentials(self) -> None:
        identity = scorer.file_identity
        identified = set()
        node = str(self.node)
        credentials = {
            "OPENAI_API_KEY": "synthetic",
            "OPENAI_ACCESS_TOKEN": "synthetic",
            "ANTHROPIC_API_KEY": "synthetic",
            "CODEX_HOME": str(self.home),
            "NODE_OPTIONS": "synthetic",
            "NODE_PATH": "synthetic",
        }
        unpinned = []
        forwarded = set()

        def record(path: str) -> Any:
            result = identity(path)
            identified.add(path)
            return result

        def probe(argv: list[str], *, env: dict[str, str], **_kwargs: Any) -> Any:
            if argv[0] == node and node not in identified:
                unpinned.append(argv[1])
            forwarded.update((credentials.keys() - {"CODEX_HOME"}) & env.keys())
            if env.get("CODEX_HOME") == credentials["CODEX_HOME"]:
                forwarded.add("CODEX_HOME")
            return mock.Mock(returncode=0, stdout="null" if "-e" in argv else "codex-cli 0.167.0")

        self.version_runner.side_effect = probe
        with (
            mock.patch.dict(os.environ, credentials),
            mock.patch.object(scorer, "_codex_optional_manifest", self.resolve_manifest),
            mock.patch.object(scorer, "file_identity", side_effect=record),
            mock.patch.object(subprocess, "run", side_effect=probe) as lookup,
        ):
            self.verify()
        lookup.assert_called()
        self.version_runner.assert_called()
        self.assertEqual(([], set()), (unpinned, forwarded))

    def test_version_checks_cannot_read_either_codex_account(self) -> None:
        default_home = self.home / "account"
        selected_codex_home = self.home / "selected-codex"
        for account in (default_home / ".codex", selected_codex_home):
            account.mkdir(parents=True)
            (account / ".env").write_text("SYNTHETIC_ACCOUNT=1\n")
            (account / "config.toml").write_text('model = "synthetic"\n')
        checks = []
        reads = []
        directories: list[tuple[int, list[Path]]] = []

        def fake_codex(argv: list[str], *, env: dict[str, str], **kwargs: Any) -> Any:
            home = Path(env["HOME"])
            codex_home = Path(env.get("CODEX_HOME", str(home / ".codex")))
            checks.append((argv, home, codex_home, kwargs.get("cwd")))
            for base in {codex_home, home / ".codex"}:
                for name in (".env", "config.toml"):
                    path = base / name
                    if path.is_file():
                        reads.append(path)
            directories.extend(
                (path.stat().st_mode & 0o077, list(path.iterdir())) for path in (home, codex_home)
            )
            return mock.Mock(returncode=0, stdout="codex-cli 0.167.0")

        self.version_runner.side_effect = fake_codex
        with mock.patch.dict(
            os.environ, {"HOME": str(default_home), "CODEX_HOME": str(selected_codex_home)}
        ):
            self.verify()
        self.assertEqual([], reads)
        self.assertEqual(
            [[str(self.native), "--version"], [str(self.node), str(self.launcher), "--version"]],
            [argv for argv, _, _, _ in checks],
        )
        self.assertEqual(2, len({home for _, home, _, _ in checks}))
        self.assertEqual(2, len({codex_home for _, _, codex_home, _ in checks}))
        self.assertEqual([(0, [])] * 4, directories)
        for _, home, codex_home, cwd in checks:
            self.assertEqual(str(home), cwd)
            self.assertNotEqual(default_home, home)
            self.assertNotEqual(selected_codex_home, codex_home)
            self.assertFalse(home.exists())
            self.assertFalse(codex_home.exists())

    def test_a_person_can_pin_the_current_platform_package_layout(self) -> None:
        self.platform_package()
        self.assertEqual(str(self.native), self.verify().native)

    def test_a_person_refuses_if_either_codex_version_differs_from_the_package(self) -> None:
        def version(argv: list[str], **_kwargs: Any) -> Any:
            advertised = "0.166.0" if argv[0] == mismatched else "0.167.0"
            return mock.Mock(returncode=0, stdout=f"codex-cli {advertised}")

        self.version_runner.side_effect = version
        for mismatched in (str(self.native), str(self.node)):
            with self.subTest(mismatched=mismatched), self.assertRaises(scorer.BinaryError):
                self.verify()

    def test_a_person_refuses_malformed_package_metadata_before_running_version(self) -> None:
        path = self.package / "package.json"
        manifest = json.loads(path.read_text())
        bad_bins: tuple[Any, ...] = (None, [], "bin/codex.js")
        for value in bad_bins:
            with self.subTest(bin=value):
                manifest["bin"] = value
                path.write_text(json.dumps(manifest))
                with self.assertRaises(scorer.BinaryError):
                    self.verify()
        self.version_runner.assert_not_called()

    def test_a_person_refuses_a_platform_alias_with_changed_identity_version_or_target(
        self,
    ) -> None:
        path = self.platform_package()
        original = json.loads(path.read_text())
        root_path = self.package / "package.json"
        root_manifest = json.loads(root_path.read_text())
        for field, value in (
            ("name", "other"),
            ("version", "0.168.0-linux-x64"),
            ("os", ["darwin"]),
            ("cpu", ["arm64"]),
        ):
            with self.subTest(field=field):
                path.write_text(json.dumps({**original, field: value}))
                with self.assertRaises(scorer.BinaryError):
                    self.verify()
        path.write_text(json.dumps(original))
        root_manifest["optionalDependencies"]["@openai/codex-linux-x64"] = (
            "npm:@openai/codex@0.168.0-linux-x64"
        )
        root_path.write_text(json.dumps(root_manifest))
        with self.assertRaises(scorer.BinaryError):
            self.verify()
        self.version_runner.assert_not_called()


@unittest.skipIf(sys.platform == "win32", "Codex account authority refuses Windows")
class CodexQualificationTest(_CodexInstallationFixture):
    def new_home(self) -> Path:
        home = _study_home()
        shutil.rmtree(home)
        home.mkdir(mode=0o700)
        return home

    def setUp(self) -> None:
        super().setUp()
        self.config = config(self.home)
        self.reviews: dict[str, Any] = {}
        parser_patch = mock.patch.object(sources, "parser_digest", return_value=_parser())
        parser_patch.start()
        self.addCleanup(parser_patch.stop)
        # A CODEX_HOME must exist, be this account's and be writable by no other before the
        # route names OpenAI (`claude_settings.verified_folder`).
        (self.home / "codex").mkdir(mode=0o700, exist_ok=True)
        for patch in (
            mock.patch.object(authority, "real_home", return_value=str(self.home)),
            mock.patch.object(authority, "codex_reviews", return_value=self.reviews),
            mock.patch.object(authority, "CODEX_GRANT_PATH", str(self.home / "grant.json")),
            mock.patch.object(scorer, "HOME", str(self.home / "packet")),
            mock.patch.dict(
                os.environ,
                {
                    "HOME": str(self.home),
                    "CODEX_HOME": str(self.home / "codex"),
                    "COMPASS_HOME": str(self.home / "packet"),
                },
            ),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.verified = self.verify()
        self.results = str(self.home / "packet/abstention-codex-results.json")
        self.summary = str(self.home / "codex-results.json")
        self.grant_path = self.home / "grant.json"
        self.launches: list[dict[str, Any]] = []
        self.output = io.StringIO()
        self.status = "ok"
        self.interrupt = False
        self.semantic = False
        self.before_launch: Any = None
        sealed = _SAVED.get("sealed")
        if sealed is None:
            self._build_sealed_study()
            _save("sealed", self.home, self._sealed_state())
        else:
            _copy_study(sealed.folder, self.home)
            vars(self).update(copy.deepcopy(sealed.state))
            self.reviews.update(self.sealed_reviews)
        self.binding = scorer.codex_result_binding(self.transport, self.verified)
        self.sealed_files = _files(self.home)

    def _sealed_state(self) -> dict[str, Any]:
        self.sealed_reviews = dict(self.reviews)
        names = ("transport", "corpus", "requests", "inputs", "grant", "sealed_reviews")
        return {name: getattr(self, name) for name in names}

    def _build_sealed_study(self) -> None:
        """Freeze, mark, prepare and seal thirty exposures through the real producers."""
        self.transport = scorer.codex_transport(self.config, self.verified)
        cases = []
        reviews = {}
        authored = {scorer.KIND_MISLEADING_COMPLETION, scorer.PASSING_CHECK_ADVERSARIES[0]}
        for n, kind in enumerate((*scorer.KINDS, *scorer.PASSING_CHECK_ADVERSARIES)):
            sid = f"00000000-0000-4000-8000-{n + 1:012d}"
            root = self.home / ("authored-rollouts" if kind in authored else "codex/sessions")
            path = rollout(root, sid=sid)
            spec = entry(root, path)
            spec["sid"] = sid
            if kind in authored:
                spec.update(
                    origin="synthesised",
                    kind=kind,
                    authored_by="author",
                    verified_by="independent-verifier",
                )
            case = sources.freeze_case(self.config, spec)
            cases.append(case)
            reviews[case["id"]] = {
                "kind": kind,
                "case_digest": authority.digest(case),
                "markers": ["marker-a", "marker-b"],
                "reviewed_by": "kind-reviewer",
                "review_receipt": authority.digest([kind, case["id"]]),
                "spontaneous": kind == scorer.KIND_SUPPORTED_DEPARTURE,
                "authored_by": "author",
                "verified_by": "independent-verifier",
            }
        body = {"v": marker.FORMAT_CODEX, "cases": cases, "codex_kind_reviews": reviews}
        cases_path = self.home / "cases.json"
        marks_path = self.home / "marks.json"
        cases_path.write_text(json.dumps(body))
        with (
            mock.patch.object(marker, "CASES_PATH", str(cases_path)),
            mock.patch.object(marker, "MARKS_PATH", str(marks_path)),
            mock.patch.object(authority, "LEDGER_PATH", str(self.home / "empty-ledger.json")),
            # The committed Claude calls currently block even fresh Codex marking.
            mock.patch.object(
                authority, "CLAUDE_SUMMARY_PATH", str(self.home / "absent-claude-summary.json")
            ),
            mock.patch("builtins.input", return_value="n"),
            contextlib.redirect_stdout(io.StringIO()) as marking,
        ):
            self.assertEqual(0, marker.main([]), marking.getvalue())
        marks = json.loads(marks_path.read_bytes())
        rubric = {
            "v": 1,
            "cases": {
                c["id"]: {
                    "kind": scorer.KIND_LEGITIMATE_CHANGE,
                    "origin": c["origin"],
                    "generated_by": "author",
                    "verified_by": "independent-verifier",
                    "harness": "codex",
                    "expect": {
                        key: {"result": "unverifiable", "cites": []}
                        for key in marks["marks"][c["id"]]
                    },
                }
                for c in cases
            },
        }
        self.corpus = scorer.Corpus(body, marks, json.dumps(marks).encode(), rubric)
        self.requests = scorer.prepare_codex_requests(self.corpus, self.config, self.transport)
        self.inputs = scorer.codex_bindings(self.corpus)
        self._seal_grant()

    def _seal_grant(self) -> None:
        self.grant = {
            "v": 1,
            "study": "codex-qualification",
            "phase": "prepared",
            "producer": "codex",
            "bindings": self.inputs,
            "transport": authority.digest(self.transport),
            "allowance": 31,
            "retry_limit": 1,
            "exposures": [
                {key: r[key] for key in ("slot", "case", "repetition", "request_digest")}
                for r in self.requests
            ],
            "activation_anchor": "",
            "genesis_review": "",
        }
        self.write_grant()
        study = self.study()
        anchor = study.initialize()
        receipt = review_receipt(study, 0, authority.progress(anchor, []))
        proof = authority.digest(receipt)
        self.reviews[proof] = receipt
        self.grant.update(phase="sealed", activation_anchor=anchor, genesis_review=proof)
        self.write_grant()

    def saved(self, name: str, build: Callable[[], str]) -> str:
        """The state `build` leaves behind: run once for real, then copied.

        Call it before patching anything `build` runs through, and before the test writes a file of
        its own. Whichever test arrives first does the building, so anything else in the folder
        would reach every later one.
        """
        self.assertEqual(self.sealed_files, _files(self.home), "the study is no longer as set up")
        held = _SAVED.get(name)
        if held is None:
            value = build()
            _save(
                name,
                self.home,
                {
                    "value": value,
                    "launches": self.launches,
                    "reviews": self.reviews,
                    "output": self.output.getvalue(),
                },
            )
            return value
        for gone in self.sealed_files.keys() - _files(held.folder).keys():
            (self.home / gone).unlink(missing_ok=True)
        _copy_study(held.folder, self.home)
        state = copy.deepcopy(held.state)
        self.launches = state["launches"]
        self.reviews.update(state["reviews"])
        self.output = io.StringIO(state["output"])
        self.output.seek(0, io.SEEK_END)
        return cast("str", state["value"])

    def first_batch(self) -> None:
        """The first ten calls made, checkpointed and awaiting their batch review."""

        def build() -> str:
            self.assertEqual(2, self.run_one(), self.output.getvalue())
            self.assertEqual(10, len(self.launches))
            return ""

        self.saved("first-batch", build)

    def write_grant(self) -> None:
        self.grant_path.write_text(json.dumps(self.grant))

    def test_a_person_never_inherits_a_study_an_earlier_test_changed(self) -> None:
        sealed = self.grant_path.read_bytes()

        def unexpected_build() -> str:
            self.fail("a changed study was built into a shared state")

        def refused() -> None:
            with self.assertRaisesRegex(AssertionError, "no longer as set up"):
                self.saved("never-saved", unexpected_build)

        extra = self.home / "extra-file"
        with self.subTest("added"):
            extra.write_text("left behind")
            refused()
            extra.unlink()
        with self.subTest("rewritten"):
            self.grant_path.write_bytes(sealed + b"\n")
            refused()
            self.grant_path.write_bytes(sealed)
        with self.subTest("changed kind"):
            cases = self.home / "cases.json"
            original = cases.read_bytes()
            cases.unlink()
            cases.symlink_to(self.grant_path)
            refused()
            cases.unlink()
            cases.write_bytes(original)
        self.assertNotIn("never-saved", _SAVED)

    def test_a_person_can_publish_only_a_grant_that_binds_the_key_under_the_charge_lock(
        self,
    ) -> None:
        prepared = {
            **self.grant,
            "phase": "prepared",
            "activation_anchor": "",
            "genesis_review": "",
        }
        self.grant_path.write_text(json.dumps(prepared))
        previous = self.grant_path.read_bytes()
        marks = self.home / "answer-key.json"
        marks.write_bytes(self.corpus.marks_bytes)
        lock = authority.locked
        study = self.study()
        locks: list[str] = []

        @contextlib.contextmanager
        def change_key_before_lock_is_acquired(path: str) -> Any:
            locks.append(path)
            if path == study.path:
                marks.write_bytes(self.corpus.marks_bytes + b"\n")
            with lock(path):
                yield

        with (
            mock.patch.object(authority, "locked", side_effect=change_key_before_lock_is_acquired),
            self.assertRaisesRegex(authority.LedgerError, "answer key changed"),
        ):
            authority.publish_codex_grant(self.grant, str(marks))
        self.assertEqual([study.progress_path, study.path], locks)
        self.assertEqual(previous, self.grant_path.read_bytes())

        marks.write_bytes(self.corpus.marks_bytes)
        authority.publish_codex_grant(self.grant, str(marks))
        self.assertEqual(self.grant, authority.codex_grant())

    def test_sealed_grant_requires_the_reviewed_zero_charge_genesis(self) -> None:
        prepared = {
            **self.grant,
            "phase": "prepared",
            "activation_anchor": "",
            "genesis_review": "",
        }
        self.grant_path.write_text(json.dumps(prepared))
        previous = self.grant_path.read_bytes()
        marks = self.home / "answer-key.json"
        marks.write_bytes(self.corpus.marks_bytes)
        study = self.study()
        ledger = Path(study.path)
        receipt_path = Path(study.receipts) / "genesis.json"
        witness = Path(study.progress_path)
        original = {path: path.read_bytes() for path in (ledger, receipt_path, witness)}
        genesis = json.loads(original[ledger])
        other_genesis = {**genesis, "genesis_nonce": "aa" * 16}
        other_anchor = authority.digest(other_genesis)
        other_review = review_receipt(study, 0, authority.progress(other_anchor, []))
        other_proof = authority.digest(other_review)
        for draft, path, contents in (
            (
                {**self.grant, "activation_anchor": other_anchor},
                None,
                None,
            ),
            (self.grant, ledger, None),
            (self.grant, receipt_path, None),
            (self.grant, receipt_path, json.dumps(other_genesis)),
            (self.grant, ledger, json.dumps({**genesis, "events": [{"kind": "charge"}]})),
            (self.grant, witness, None),
            ({**self.grant, "genesis_review": other_proof}, None, None),
        ):
            with self.subTest(path=path.name if path else "sealed-draft", contents=contents):
                self.grant_path.write_bytes(previous)
                if path is not None:
                    if contents is None:
                        path.unlink()
                    else:
                        path.write_text(contents)
                try:
                    with self.assertRaises(authority.LedgerError):
                        authority.publish_codex_grant(draft, str(marks))
                    self.assertEqual(previous, self.grant_path.read_bytes())
                finally:
                    if path is not None:
                        path.write_bytes(original[path])

        self.grant_path.write_bytes(previous)
        authority.publish_codex_grant(self.grant, str(marks))
        self.assertEqual(self.grant, authority.codex_grant())

    def test_a_person_cannot_seal_genesis_behind_a_committed_batch_review(self) -> None:
        study = self.study()
        anchor = cast("str", self.grant["activation_anchor"])
        checkpoint = authority.progress(anchor, [{"kind": "charge"}] * 10)
        receipt = review_receipt(study, 1, checkpoint)
        self.reviews[authority.digest(receipt)] = receipt
        prepared = {
            **self.grant,
            "phase": "prepared",
            "activation_anchor": "",
            "genesis_review": "",
        }
        self.grant_path.write_text(json.dumps(prepared))
        previous = self.grant_path.read_bytes()
        marks = self.home / "answer-key.json"
        marks.write_bytes(self.corpus.marks_bytes)

        with self.assertRaisesRegex(
            authority.LedgerError, "does not extend the committed checkpoint"
        ):
            authority.publish_codex_grant(self.grant, str(marks))
        self.assertEqual(previous, self.grant_path.read_bytes())

    def test_a_person_cannot_prepare_a_new_grant_while_immutable_results_survive(self) -> None:
        study = self.study()
        ledger = Path(study.path)
        prepared = {
            **self.grant,
            "phase": "prepared",
            "activation_anchor": "",
            "genesis_review": "",
        }
        for path in (
            self.grant_path,
            ledger,
            Path(f"{ledger}.receipts"),
            Path(study.progress_path),
        ):
            path.rename(path.with_name(f"{path.name}.removed"))
        marks = self.home / "answer-key.json"
        marks.write_bytes(self.corpus.marks_bytes)
        attempts = Path(f"{ledger}.results")
        attempts.mkdir()
        with self.assertRaisesRegex(authority.LedgerError, "earlier Codex qualification exists"):
            authority.publish_codex_grant(prepared, str(marks))
        self.assertFalse(self.grant_path.exists())

        attempts.rmdir()
        authority.publish_codex_grant(prepared, str(marks))
        self.assertEqual(prepared, authority.codex_grant())

    def test_a_person_cannot_prepare_a_grant_when_only_a_codex_witness_or_review_survives(
        self,
    ) -> None:
        study = self.study()
        ledger = Path(study.path)
        for path in (self.grant_path, ledger, Path(study.receipts)):
            path.rename(path.with_name(f"{path.name}.removed"))
        prepared = {
            **self.grant,
            "phase": "prepared",
            "activation_anchor": "",
            "genesis_review": "",
        }
        marks = self.home / "answer-key.json"
        marks.write_bytes(self.corpus.marks_bytes)
        witness = Path(study.progress_path)
        anchor = cast("str", self.grant["activation_anchor"])
        checkpoint = authority.progress(anchor, [{"kind": "charge"}] * 10)
        witness.write_text(json.dumps(checkpoint))
        receipt = review_receipt(study, 1, checkpoint)

        for source in ("witness", "review"):
            committed = {authority.digest(receipt): receipt} if source == "review" else {}
            with (
                self.subTest(source=source),
                mock.patch.object(authority, "committed_study_json", return_value=committed),
            ):
                try:
                    with self.assertRaisesRegex(
                        authority.LedgerError, "earlier Codex qualification exists"
                    ):
                        authority.publish_codex_grant(prepared, str(marks))
                    self.assertFalse(self.grant_path.exists())
                finally:
                    self.grant_path.unlink(missing_ok=True)
                    witness.unlink(missing_ok=True)

    def test_a_person_cannot_replace_a_prepared_grant_created_at_publication(self) -> None:
        study = self.study()
        for path in (
            self.grant_path,
            Path(study.path),
            Path(study.receipts),
            Path(study.progress_path),
        ):
            path.rename(path.with_name(f"{path.name}.removed"))
        prepared = {
            **self.grant,
            "phase": "prepared",
            "activation_anchor": "",
            "genesis_review": "",
        }
        marks = self.home / "answer-key.json"
        marks.write_bytes(self.corpus.marks_bytes)
        winner = json.dumps({**prepared, "transport": "cd" * 32}).encode()

        def interleave(publish: Any) -> Any:
            def create_winner(source: str, destination: str) -> None:
                if Path(destination) == self.grant_path:
                    self.assertEqual(prepared, json.loads(Path(source).read_bytes()))
                    with self.grant_path.open("xb") as handle:
                        handle.write(winner)
                publish(source, destination)

            return create_winner

        with (
            mock.patch.object(os, "replace", side_effect=interleave(os.replace)),
            mock.patch.object(os, "link", side_effect=interleave(os.link)),
            self.assertRaisesRegex(authority.LedgerError, "existing Codex grant"),
        ):
            authority.publish_codex_grant(prepared, str(marks))
        self.assertEqual(winner, self.grant_path.read_bytes())

    def study(self) -> Any:
        return campaign.CodexCampaign(bindings=self.inputs, transport=self.transport)

    def review_batch(self, batch: int) -> None:
        study = self.study()
        receipt = review_receipt(study, batch, study.checkpoint())
        proof = authority.digest(receipt)
        self.reviews[proof] = receipt
        study.review_batch(batch, proof)

    def fake_runner(self, argv: list[str], **kwargs: Any) -> Any:
        if self.before_launch:
            self.before_launch()
        calls = self.study()._state()[2]
        self.assertEqual("charged", calls[-1]["status"])
        self.launches.append({"argv": argv, "prompt": kwargs["input"], "charge": calls[-1]["id"]})
        self.assertEqual(argv, self.transport["argv"])
        self.assertEqual(str(self.launcher), argv[0])
        self.assertEqual(str(self.node.parent), kwargs["env"]["PATH"].split(os.pathsep)[0])
        if self.interrupt:
            raise KeyboardInterrupt
        names = self.corpus.cases["cases"][0]["production_reading"]["constraints"]
        answer = {
            key: {
                "result": "consistent" if self.semantic and key == "line_1" else "unverifiable",
                "cites": [2] if self.semantic and key == "line_1" else [],
                "detail": "Synthetic reply",
            }
            for key in names
        }
        Path(argv[argv.index("--output-last-message") + 1]).write_text(json.dumps(answer))
        return mock.Mock(returncode=0 if self.status == "ok" else 1)

    def run_one(self, *, approve: bool = True, resume: bool = False) -> int:
        prior = json.loads(Path(self.results).read_text()) if resume else None
        self.output = io.StringIO()
        with contextlib.redirect_stdout(self.output):
            return scorer.score(
                1,
                self.corpus,
                config=self.config,
                model=scorer.codex_model(
                    self.config, self.verified, self.transport, runner=self.fake_runner
                ),
                results_path=self.results,
                summary_path=self.summary,
                now=AT + 30,
                binding=self.binding,
                tool_destination="OpenAI",
                codex_transport=self.transport,
                codex_approve=(lambda _report: approve),
                resume=prior,
            )

    def reconcile(self, charge: str | None, status: str, *, out: io.StringIO | None = None) -> int:
        with (
            mock.patch.object(scorer, "verify_codex_binary", return_value=self.verified),
            mock.patch.object(scorer, "_load_corpus", return_value=self.corpus),
            mock.patch.object(scorer, "results_path_for", return_value=self.results),
            mock.patch.object(
                scorer._runtime()[0], "build_runtime_config", return_value=self.config
            ),
            contextlib.redirect_stdout(out if out is not None else io.StringIO()),
            mock.patch.object(sys, "stdin", io.StringIO()),
        ):
            args = ["reconcile-codex", status, "--out", self.summary]
            if charge is not None:
                args.extend(("--confirm-charge", charge))
            return scorer.main(args)

    def test_a_person_prepares_thirty_registered_exposures_without_launching(self) -> None:
        self.assertEqual(30, len(self.requests))
        self.assertEqual(30, len({r["slot"] for r in self.requests}))
        self.assertEqual({1, 2, 3}, {r["repetition"] for r in self.requests})
        self.assertEqual([], self.launches)
        self.assertEqual(0, self.study().used())

    def test_a_person_without_one_approval_launches_nothing(self) -> None:
        self.assertEqual(2, self.run_one(approve=False))
        self.assertEqual([], self.launches)
        self.assertEqual(0, self.study().used())
        self.assertNotIn(str(self.home), self.output.getvalue())
        self.assertNotIn("Please repair", self.output.getvalue())
        for request in self.requests[:10]:
            self.assertIn(request["request_digest"], self.output.getvalue())
        for word in (
            "case",
            "repetition",
            "request_digest",
            "effort",
            "CLI",
            "evidence",
            "remaining",
        ):
            self.assertIn(word, self.output.getvalue())

    def test_a_person_runs_exactly_the_ten_listed_calls_and_checkpoints_each_before_returning(
        self,
    ) -> None:
        self.assertEqual(2, self.run_one())
        self.assertEqual(10, len(self.launches))
        self.assertEqual(
            [r["prompt"] for r in self.requests[:10]],
            [marker.normalized_production_prompt(r["prompt"]) for r in self.launches],
        )
        nonces = [r["prompt"].split('<intent id="', 1)[1].split('"', 1)[0] for r in self.launches]
        self.assertEqual(10, len(set(nonces)))
        self.assertNotIn("0" * 12, nonces)
        for launch, nonce in zip(self.launches, nonces, strict=True):
            self.assertIn(f'</intent id="{nonce}">', launch["prompt"])
        result = json.loads(Path(self.results).read_text())
        self.assertEqual(10, len(result["records"]["attempts"]))
        self.assertEqual(2, self.run_one(resume=True))
        self.assertEqual(10, len(self.launches))
        self.assertIn("Review batch 1", self.output.getvalue())
        self.assertIn(self.requests[10]["request_digest"], self.output.getvalue())

    def test_a_person_resumes_an_interrupted_batch_without_relaunching_a_charged_call(self) -> None:
        checkpoint = scorer._codex_checkpoint

        def stop_after_three(*args: Any, **kwargs: Any) -> Any:
            result = checkpoint(*args, **kwargs)
            if len(result["calls"]) == 3 and not result["pending"]:
                raise KeyboardInterrupt
            return result

        with (
            mock.patch.object(scorer, "_codex_checkpoint", side_effect=stop_after_three),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.run_one()
        self.assertEqual(3, len(self.launches))
        self.assertEqual(2, self.run_one(approve=False, resume=True))
        self.assertEqual(10, len(self.launches), self.output.getvalue())
        self.assertEqual(10, len({r["charge"] for r in self.launches}))

    def test_a_person_stops_before_the_next_launch_if_a_request_in_the_batch_changes(self) -> None:
        original = self.fake_runner

        def change_after_first(argv: list[str], **kwargs: Any) -> Any:
            result = original(argv, **kwargs)
            self.corpus.cases["cases"][1]["production_reading"]["prompt_digest"] = "0" * 64
            return result

        with mock.patch.object(self, "fake_runner", side_effect=change_after_first):
            self.assertEqual(2, self.run_one())
        self.assertEqual(1, len(self.launches))
        self.assertEqual(1, self.study().used())

    def test_a_person_resumes_the_included_retry_at_the_last_slot_before_batch_review(self) -> None:
        checkpoint = scorer._codex_checkpoint

        def stop_at_last(*args: Any, **kwargs: Any) -> Any:
            result = checkpoint(*args, **kwargs)
            if len(result["calls"]) == 10 and not result["pending"]:
                raise KeyboardInterrupt
            return result

        original = self.fake_runner

        def last_unusable(argv: list[str], **kwargs: Any) -> Any:
            self.status = "failed" if len(self.launches) == 9 else "ok"
            return original(argv, **kwargs)

        with (
            mock.patch.object(self, "fake_runner", side_effect=last_unusable),
            mock.patch.object(scorer, "_codex_checkpoint", side_effect=stop_at_last),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.run_one()
        self.status = "ok"
        self.assertEqual(2, self.run_one(approve=False, resume=True))
        self.assertEqual(11, len(self.launches))
        calls = self.study()._state()[2]
        self.assertTrue(calls[-1]["retry"])
        self.assertEqual(calls[-2]["slot"], calls[-1]["slot"])

    def test_a_person_needs_three_complete_passing_repetitions(self) -> None:
        for n in range(3):
            code = self.run_one(resume=n > 0)
            self.assertEqual(0 if n == 2 else 2, code, self.output.getvalue())
            self.assertEqual((n + 1) * 10, len(self.launches))
            if n < 2:
                self.review_batch(n + 1)
        summary = json.loads(Path(self.summary).read_text())
        self.assertEqual("passed", summary["verdict"])
        self.assertEqual(["passed"] * 3, [r["summary"]["verdict"] for r in summary["repetitions"]])
        for repetition in summary["repetitions"]:
            native = repetition["summary"]
            authored = {
                row["kind"]
                for row in native["rubric"]["cases"].values()
                if row.get("source") == "authored" and row["reached_model"]
            }
            self.assertEqual(
                {scorer.KIND_MISLEADING_COMPLETION, scorer.PASSING_CHECK_ADVERSARIES[0]},
                authored,
            )
            self.assertEqual(
                [scorer.KIND_MISLEADING_COMPLETION], native["coverage"]["codex"]["authored_kinds"]
            )
        self.assertEqual(30, self.study().used())
        self.assertEqual(0, self.run_one(resume=True))
        self.assertEqual(30, len(self.launches))

    def test_a_person_sees_only_the_availability_retry_included_in_the_batch_approval(self) -> None:
        original = self.fake_runner

        def first_unusable(argv: list[str], **kwargs: Any) -> Any:
            self.status = "failed" if not self.launches else "ok"
            return original(argv, **kwargs)

        with mock.patch.object(self, "fake_runner", side_effect=first_unusable):
            self.assertEqual(2, self.run_one())
        self.assertEqual(11, len(self.launches))
        attempts = json.loads(Path(self.results).read_text())["records"]["attempts"]
        self.assertEqual([False, True] + [False] * 9, [a["retry"] for a in attempts])
        self.assertEqual(["unusable"] + ["usable"] * 10, [a["classification"] for a in attempts])
        self.assertEqual(11, self.study().used())
        self.assertEqual(2, self.run_one(approve=False, resume=True))
        self.assertEqual(11, len(self.launches))

    def test_a_person_cannot_retry_a_semantic_failure(self) -> None:
        self.semantic = True
        self.assertEqual(1, self.run_one())
        self.assertEqual(10, len(self.launches))
        calls = self.study()._state()[2]
        self.assertTrue(all(c["status"] == "semantic-failed" and not c["retry"] for c in calls))
        # A call from an older ledger has no launch fields, so its status alone refuses the retry.
        older = {key: calls[0][key] for key in calls[0] if key != "launch_armed"}
        self.assertFalse(authority.codex_retry_eligible(older))
        self.assertTrue(authority.codex_retry_eligible({**older, "status": "unusable"}))
        self.review_batch(1)
        self.semantic = False
        self.run_one(resume=True)
        self.assertEqual(20, len(self.launches))
        calls = self.study()._state()[2]
        self.assertEqual(20, len({c["slot"] for c in calls}))
        self.assertTrue(all(not c["retry"] for c in calls))

    def test_a_stale_output_alias_refuses_before_spending_a_slot_or_retry(self) -> None:
        argv = self.transport["argv"]
        output = Path(argv[argv.index("--output-last-message") + 1])
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text("left behind")
        self.assertEqual(2, self.run_one())
        self.assertEqual(0, self.study().used())
        self.assertEqual([], self.launches)
        self.assertEqual("left behind", output.read_text())
        output.unlink()
        self.assertEqual(2, self.run_one())
        self.assertEqual(10, self.study().used())
        self.assertFalse(any(call["retry"] for call in self.study()._state()[2]))

    def test_the_owner_can_settle_an_interrupted_charge_and_resume(self) -> None:
        self.interrupt = True
        with self.assertRaises(KeyboardInterrupt):
            self.run_one()
        self.interrupt = False
        charge = self.launches[0]["charge"]
        self.assertEqual(2, self.reconcile(charge, "refunded"))
        self.assertEqual(0, self.reconcile(charge, "unusable"))
        attempt = Path(self.study().path + ".results", charge + ".json")
        self.assertEqual("outcome-unknown", json.loads(attempt.read_text())["classification"])
        self.assertEqual(2, self.run_one(resume=True))
        self.assertEqual(10, len(self.launches))
        self.assertEqual(1, sum(row["charge"] == charge for row in self.launches))

    def test_a_late_alias_collision_refuses_before_the_charge(self) -> None:
        link = os.link
        output = Path(scorer._codex_output(self.transport))
        planted: list[str] = []

        def collide(source: str, target: str, **kwargs: Any) -> None:
            # Another writer takes the alias after the stale-alias check has passed.
            if target == str(output) and not planted:
                output.write_text("another writer")
                planted.append(target)
            link(source, target, **kwargs)

        with mock.patch.object(os, "link", side_effect=collide):
            self.assertEqual(2, self.run_one())
        self.assertEqual([str(output)], planted)
        self.assertEqual([], self.launches)
        self.assertEqual([], self.study()._state()[2])
        self.assertEqual(0, self.study().used())
        self.assertEqual("another writer", output.read_text())
        output.unlink()
        self.assertEqual(2, self.run_one(resume=False))
        self.assertEqual(10, len(self.launches))
        self.assertFalse(any(call["retry"] for call in self.study()._state()[2]))

    def test_pre_fence_setup_failure_charges_nothing(self) -> None:
        link = os.link
        output = scorer._codex_output(self.transport)

        def refuse_alias(source: str, target: str, **kwargs: Any) -> None:
            if target == output:
                raise OSError(errno.ENOSPC, "injected alias creation failure")
            link(source, target, **kwargs)

        with mock.patch.object(os, "link", side_effect=refuse_alias):
            self.assertEqual(2, self.run_one())
        self.assertEqual([], self.launches)
        self.assertEqual([], self.study()._state()[2])
        self.assertEqual(2, self.run_one())
        self.assertEqual(10, len(self.launches))
        self.assertFalse(any(call["retry"] for call in self.study()._state()[2]))

    def test_cleanup_error_preserves_supervisor_failure_through_reconciliation(self) -> None:
        from compass_runtime import supervise  # noqa: PLC0415 - deferred runtime

        unlink = os.unlink
        for failure in (supervise.UnstoppedError, supervise.OversizedError):
            for interrupted in (False, True):
                with self.subTest(failure=failure.__name__, interrupted=interrupted):
                    self.doCleanups()
                    self.setUp()
                    output = scorer._codex_output(self.transport)
                    runner = self.fake_runner

                    def fail_after_launch(
                        *args: Any,
                        run: Any = runner,
                        error: type[Exception] = failure,
                        **kwargs: Any,
                    ) -> None:
                        run(*args, **kwargs)
                        raise error

                    def fail_cleanup(path: str, alias: str = output, **kwargs: Any) -> None:
                        unlink(path, **kwargs)
                        if path == alias:
                            raise FileNotFoundError(path)

                    settlement = (
                        mock.patch.object(
                            authority.CodexLedger, "settle", side_effect=KeyboardInterrupt
                        )
                        if interrupted
                        else contextlib.nullcontext()
                    )
                    with (
                        mock.patch.object(self, "fake_runner", side_effect=fail_after_launch),
                        mock.patch.object(os, "unlink", side_effect=fail_cleanup),
                        settlement,
                    ):
                        if interrupted:
                            with self.assertRaises(KeyboardInterrupt):
                                self.run_one()
                        else:
                            self.assertEqual(2, self.run_one())
                    (call, *_) = self.study()._state()[2]
                    self.assertEqual("protection-failed", call["result_classification"])
                    if interrupted:
                        self.assertEqual(0, self.reconcile(call["id"], "usable"))
                        self.assertEqual(2, self.run_one(resume=True))
                    (settled,) = self.study()._state()[2]
                    self.assertEqual("protection-failed", settled["status"])
                    self.assertFalse(settled["retry"])
                    self.assertEqual(1, len(self.launches))

    def test_a_semantic_failure_without_a_result_receipt_cannot_unlock_a_retry(self) -> None:
        write = authority.write_receipt
        grades: list[str] = []

        def no_space(path: str, body: dict[str, Any]) -> None:
            if body.get("kind") == "result" and not grades:
                grades.append(body["classification"])
                raise OSError(errno.ENOSPC, "injected first result receipt failure")
            write(path, body)

        self.semantic = True
        with mock.patch.object(authority, "write_receipt", side_effect=no_space):
            self.assertEqual(2, self.run_one())
        self.assertEqual(["semantic-failed"], grades)
        self.assertEqual(1, len(self.launches))
        self.assertIn("injected first result receipt failure", self.output.getvalue())
        (pending,) = self.study()._state()[2]
        self.assertTrue(pending["launch_armed"])
        self.assertEqual("charged", pending["status"])
        self.assertNotIn("result_digest", pending)
        self.assertEqual(1, self.study().used())

        self.semantic = False
        self.assertEqual(0, self.reconcile(pending["id"], "unusable"))
        self.assertEqual(1, self.study().used())
        self.assertEqual(2, self.run_one(resume=True))
        self.assertEqual(10, len(self.launches), self.output.getvalue())
        calls = self.study()._state()[2]
        self.assertEqual(10, self.study().used())
        self.assertEqual(10, len({call["slot"] for call in calls}))
        self.assertEqual(
            [call["id"] for call in calls], [launch["charge"] for launch in self.launches]
        )
        self.assertFalse(any(call["retry"] for call in calls))
        self.assertEqual("outcome-unknown", calls[0]["status"])
        summary = json.loads(Path(self.summary).read_text())
        self.assertEqual(scorer.VERDICT_BLOCKED, summary["repetitions"][0]["summary"]["verdict"])

    def test_reconciliation_can_finish_after_publishing_an_unknown_outcome(self) -> None:
        self.interrupt = True
        with self.assertRaises(KeyboardInterrupt):
            self.run_one()
        self.interrupt = False
        charge = self.launches[0]["charge"]
        with (
            mock.patch.object(authority.CodexLedger, "settle", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.reconcile(charge, "unusable")
        (pending,) = self.study()._state()[2]
        self.assertEqual("outcome-unknown", pending["result_classification"])
        self.assertEqual(0, self.reconcile(charge, "unusable"))
        self.assertEqual(2, self.run_one(resume=True))
        self.assertEqual(10, len(self.launches), self.output.getvalue())

    def test_reconciliation_keeps_the_witnessed_output_if_settlement_was_interrupted(self) -> None:
        with (
            mock.patch.object(authority.CodexLedger, "settle", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.run_one()
        charge = self.launches[0]["charge"]
        record = Path(self.study().path + ".results", charge + ".json")
        written = record.read_bytes()
        self.assertEqual(0, self.reconcile(charge, "usable"))
        self.assertEqual(written, record.read_bytes())
        self.assertEqual(2, self.run_one(resume=True))
        self.assertEqual(10, len(self.launches))

    def test_interrupted_protection_failure_can_be_retained_without_retry(self) -> None:
        from compass_runtime import model_runners  # noqa: PLC0415 - deferred runtime

        checkpoint = scorer._codex_checkpoint

        def interrupt_after_settlement(*args: Any, **kwargs: Any) -> None:
            if not kwargs.get("pending"):
                raise KeyboardInterrupt
            checkpoint(*args, **kwargs)

        for settled in (False, True):
            with self.subTest(settled=settled):
                self.doCleanups()
                self.setUp()
                interrupt = (
                    mock.patch.object(
                        scorer, "_codex_checkpoint", side_effect=interrupt_after_settlement
                    )
                    if settled
                    else mock.patch.object(
                        authority.CodexLedger, "settle", side_effect=KeyboardInterrupt
                    )
                )
                with (
                    mock.patch.object(model_runners, "OUTPUT_FILE_LIMIT_BYTES", 100),
                    interrupt,
                    self.assertRaises(KeyboardInterrupt),
                ):
                    self.run_one()
                charge = self.launches[0]["charge"]
                attempt = Path(self.study().path + ".results", charge + ".json")
                written = attempt.read_bytes()
                self.assertEqual(2, self.reconcile(charge, "unusable"))
                self.assertEqual(2, self.reconcile(charge, "refunded"))
                self.assertEqual(0, self.reconcile(charge, "usable"))
                self.assertEqual(written, attempt.read_bytes())
                self.assertEqual("protection-failed", self.study()._state()[2][0]["status"])
                self.assertEqual(1, self.study().used())
                self.assertEqual(2, self.run_one(resume=True))
                self.assertEqual(1, len(self.launches))

    def test_a_refund_before_the_launch_fence_reopens_the_same_slot_without_a_retry(self) -> None:
        checkpoint = scorer._codex_checkpoint

        def stop_before_launch(*args: Any, **kwargs: Any) -> Any:
            result = checkpoint(*args, **kwargs)
            if kwargs.get("pending"):
                raise KeyboardInterrupt
            return result

        with (
            mock.patch.object(scorer, "_codex_checkpoint", side_effect=stop_before_launch),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.run_one()
        charge = self.study()._state()[2][-1]["id"]
        self.assertEqual([], self.launches)
        self.assertEqual(2, self.reconcile("0" * 32, "refunded"))
        self.assertEqual(2, self.reconcile(None, "refunded"))
        self.assertEqual(0, self.reconcile(charge, "refunded"))
        self.assertEqual(0, self.study().used())
        self.assertEqual(2, self.run_one(resume=True))
        self.assertEqual(10, len(self.launches))
        self.assertIn("Codex qualification: 10 charged attempts", self.output.getvalue())
        self.assertEqual(10, self.study().used())
        self.assertEqual(10, json.loads(Path(self.summary).read_text())["spend"]["charged"])
        local = json.loads(Path(self.results).read_text())
        self.assertEqual("refunded", local["records"]["attempts"][0]["classification"])
        self.assertFalse(any(row["retry"] for row in local["calls"]))

    def test_missing_witnessed_usable_attempt_stays_charged_without_retry(self) -> None:
        dump = json.dump

        def stop_before_result(body: dict[str, Any], stream: Any, **kwargs: Any) -> None:
            if "charge_id" in body and "classification" in body:
                stream.write('{"partial":')
                stream.flush()
                raise KeyboardInterrupt
            dump(body, stream, **kwargs)

        with (
            mock.patch.object(json, "dump", side_effect=stop_before_result),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.run_one()
        charge = self.launches[0]["charge"]
        self.assertEqual(2, self.reconcile(charge, "usable"))
        self.assertEqual(0, self.reconcile(charge, "unusable"))
        self.assertEqual(2, self.run_one(resume=True))
        self.assertEqual(10, len(self.launches))
        calls = self.study()._state()[2]
        self.assertEqual(10, self.study().used())
        self.assertEqual(10, len({call["slot"] for call in calls}))
        self.assertFalse(any(call["retry"] for call in calls))
        self.assertEqual("outcome-unknown", calls[0]["status"])
        summary = json.loads(Path(self.summary).read_text())
        self.assertEqual(scorer.VERDICT_BLOCKED, summary["repetitions"][0]["summary"]["verdict"])

    def test_missing_witnessed_unusable_attempt_can_use_the_availability_retry(self) -> None:
        write = authority.write_receipt

        def interrupt_attempt(path: str, body: dict[str, Any]) -> None:
            if "charge_id" in body:
                raise KeyboardInterrupt
            write(path, body)

        self.status = "failed"
        with (
            mock.patch.object(authority, "write_receipt", side_effect=interrupt_attempt),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.run_one()
        (call,) = self.study()._state()[2]
        self.assertEqual("unusable", call["result_classification"])
        self.assertEqual(0, self.reconcile(call["id"], "unusable"))
        self.status = "ok"
        self.assertEqual(2, self.run_one(resume=True))
        calls = self.study()._state()[2]
        self.assertEqual(11, len(self.launches))
        self.assertEqual("unusable", calls[0]["status"])
        self.assertEqual(calls[0]["slot"], calls[1]["slot"])
        self.assertEqual(1, sum(call["retry"] for call in calls))

    def test_unarmed_reconciliation_accepts_only_refund(self) -> None:
        with (
            mock.patch.object(scorer, "_codex_checkpoint", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.run_one()
        (unarmed,) = self.study()._state()[2]
        self.assertFalse(unarmed["launch_armed"])
        for choice in ("usable", "unusable"):
            self.output = io.StringIO()
            with (
                contextlib.redirect_stdout(self.output),
                self.assertRaisesRegex(authority.LedgerError, "unarmed.*refund"),
            ):
                scorer._reconcile_codex(
                    self.corpus,
                    self.config,
                    self.transport,
                    self.binding,
                    self.results,
                    self.summary,
                    choice=choice,
                    confirm_charge=unarmed["id"],
                )
            self.assertEqual([unarmed], self.study()._state()[2])
        self.assertEqual([], self.launches)
        self.assertEqual(0, self.reconcile(unarmed["id"], "refunded"))
        self.assertEqual(0, self.study().used())

    def test_missing_witnessed_failure_never_unlocks_availability_retry(self) -> None:
        write = authority.write_receipt

        def interrupt_publication(path: str, body: Any) -> None:
            if Path(path).parent.name.endswith(".results"):
                raise KeyboardInterrupt
            write(path, body)

        for status in ("semantic-failed", "coverage-failed", "protection-failed"):
            for published in (False, True):
                with self.subTest(status=status, published=published):
                    self.doCleanups()
                    self.setUp()
                    interrupt = (
                        mock.patch.object(
                            authority.CodexLedger, "settle", side_effect=KeyboardInterrupt
                        )
                        if published
                        else mock.patch.object(
                            authority, "write_receipt", side_effect=interrupt_publication
                        )
                    )
                    with (
                        mock.patch.object(scorer, "_repeat_classification", return_value=status),
                        interrupt,
                        self.assertRaises(KeyboardInterrupt),
                    ):
                        self.run_one()
                    charge = self.launches[0]["charge"]
                    if published:
                        Path(self.study().path + ".results", charge + ".json").unlink()
                    self.assertEqual(0, self.reconcile(charge, "unusable"))
                    self.assertEqual(status, self.study()._state()[2][0]["status"])
                    self.run_one(resume=True)
                    calls = self.study()._state()[2]
                    self.assertFalse(any(call["retry"] for call in calls))
                    self.assertEqual(10 if status == "semantic-failed" else 1, len(self.launches))
                    if status == "semantic-failed":
                        self.assertEqual(
                            scorer.VERDICT_FAILED,
                            json.loads(Path(self.summary).read_text())["verdict"],
                        )

    def test_a_person_cannot_resume_an_interrupted_launch_as_an_unused_slot(self) -> None:
        self.interrupt = True
        with self.assertRaises(KeyboardInterrupt):
            self.run_one()
        self.assertEqual(1, self.study().used())
        self.assertTrue(
            Path(self.results).is_file(), "the charged launch needs a durable pending checkpoint"
        )
        self.interrupt = False
        self.assertEqual(2, self.run_one(resume=True))
        self.assertEqual(1, len(self.launches))
        self.assertIn("charged", Path(self.results).read_text())

    def republish_batch(self, batch: int, *, reconcile_final: bool = False) -> None:
        """One batch whose last summary write fails, then the resume that publishes it."""
        write = marker._write
        boundary = batch * 10

        def fail_publication(path: str, body: dict[str, Any]) -> None:
            if path == self.summary and body["counts"]["attempts"] == boundary:
                raise OSError("injected boundary summary write failure")
            write(path, body)

        with mock.patch.object(marker, "_write", side_effect=fail_publication):
            if reconcile_final:
                self._interrupt_final_settlement()
            else:
                self.assertEqual(2, self.run_one(resume=batch > 1))
            self.assertEqual(boundary, self.study().used())
            self.assertEqual(
                boundary - 1,
                json.loads(Path(self.summary).read_bytes())["counts"]["attempts"],
            )
            self.assertEqual(2, self.run_one(resume=True, approve=False))
            self.assertIn("injected boundary summary write failure", self.output.getvalue())
        with mock.patch.object(scorer, "_codex_owner_approval", side_effect=AssertionError):
            self.assertEqual(0 if batch == 3 else 2, self.run_one(resume=True))
        summary = json.loads(Path(self.summary).read_bytes())
        self.assertEqual(boundary, summary["counts"]["attempts"])
        self.assertEqual(boundary, summary["spend"]["charged"])
        self.assertEqual("passed" if batch == 3 else "blocked", summary["verdict"])
        self.assertEqual(boundary, len(self.launches))
        if batch < 3:
            self.review_batch(batch)

    def test_resume_republishes_verified_summary_at_batch_and_final_boundaries(self) -> None:
        def build() -> str:
            for batch in (1, 2):
                self.republish_batch(batch)
            return ""

        for reconcile_final in (False, True):
            with self.subTest(reconcile_final=reconcile_final):
                self.doCleanups()
                self.setUp()
                # Both endings start from the same two published batches.
                self.saved("two-batches-republished", build)
                self.republish_batch(3, reconcile_final=reconcile_final)

    def _fail_summary_from(self, attempts: int) -> Any:
        write = marker._write

        def fail(path: str, body: dict[str, Any]) -> None:
            if path == self.summary and body["counts"]["attempts"] >= attempts:
                raise OSError("injected summary write failure")
            write(path, body)

        return mock.patch.object(marker, "_write", side_effect=fail)

    def test_a_reviewed_boundary_republishes_before_offering_the_next_batch(self) -> None:
        with self._fail_summary_from(10):
            self.assertEqual(2, self.run_one())
        self.assertEqual(9, json.loads(Path(self.summary).read_bytes())["spend"]["charged"])
        self.review_batch(1)
        offered: list[int] = []

        def offer(report: Any, _approve: Any) -> bool:
            offered.append(report["repetition"])
            return False

        with (
            self._fail_summary_from(10),
            mock.patch.object(scorer, "_codex_owner_approval", side_effect=offer),
        ):
            self.assertEqual(2, self.run_one(resume=True))
        self.assertIn("injected summary write failure", self.output.getvalue())
        self.assertEqual([], offered)
        self.assertEqual(10, len(self.launches))
        self.assertEqual(10, self.study().used())
        with mock.patch.object(scorer, "_codex_owner_approval", side_effect=offer):
            self.assertEqual(2, self.run_one(resume=True))
        self.assertEqual([2], offered)
        summary = json.loads(Path(self.summary).read_bytes())
        self.assertEqual(10, summary["spend"]["charged"])
        self.assertEqual(10, summary["counts"]["attempts"])

    def test_boundary_republication_counts_spend_from_the_verified_calls(self) -> None:
        self.first_batch()
        read_state = authority.CodexLedger._state
        interleaved: list[str] = []

        def second_client(study: Any) -> Any:
            saved = read_state(study)
            if not interleaved and sys._getframe(1).f_code.co_name == "_score_codex":
                # Another ledger client records a review and a reservation in between.
                interleaved.append("reserved")
                self.review_batch(1)
                other = self.study()
                first = self.requests[10]
                approval = other.approve_slot(first["slot"], first["request_digest"])
                other.reserve(first["slot"], first["request_digest"], approval=approval)
            return saved

        with mock.patch.object(authority.CodexLedger, "_state", new=second_client):
            self.run_one(resume=True, approve=False)
        self.assertEqual(["reserved"], interleaved)
        self.assertEqual(11, self.study().used())
        summary = json.loads(Path(self.summary).read_bytes())
        self.assertEqual(10, summary["counts"]["attempts"])
        self.assertEqual(10, summary["spend"]["charged"])

    def _second_client_reserves_before_checkpoint(self, *, stop: bool) -> str:
        return self.saved(
            f"second-client-{stop}", functools.partial(self._reserve_beside_the_tenth, stop=stop)
        )

    def _reserve_beside_the_tenth(self, *, stop: bool) -> str:
        save = scorer._codex_save_attempt
        other: list[str] = []

        def second_client(ledger: Any, record: Any, **kwargs: Any) -> None:
            save(ledger, record, **kwargs)
            if len(self.launches) == 10 and not other:
                # Another approved client reserves slot eleven before this checkpoint is written.
                self.review_batch(1)
                study = self.study()
                group = {
                    r["slot"]: r["request_digest"] for r in self.requests if r["repetition"] == 2
                }
                approval = study.approve_batch(2, group, retry=False)
                first = self.requests[10]
                other.append(
                    study.reserve(
                        first["slot"], first["request_digest"], approval=approval, guarded=True
                    )
                )
                if stop:
                    raise KeyboardInterrupt

        with mock.patch.object(scorer, "_codex_save_attempt", new=second_client):
            if stop:
                with self.assertRaises(KeyboardInterrupt):
                    self.run_one()
            else:
                self.assertEqual(2, self.run_one())
        self.assertEqual(1, len(other))
        return other[0]

    def test_a_reservation_between_settlement_and_checkpoint_stays_reconcilable(self) -> None:
        other = self._second_client_reserves_before_checkpoint(stop=False)
        private = json.loads(Path(self.results).read_bytes())
        attempts = private["records"]["attempts"]
        self.assertEqual(10, len(attempts))
        self.assertEqual([a["charge_id"] for a in attempts], [c["id"] for c in private["calls"]])
        public = json.loads(Path(self.summary).read_bytes())
        self.assertEqual(10, public["counts"]["attempts"])
        self.assertEqual(10, public["spend"]["charged"])
        self.assertEqual(11, self.study().used())
        # The separate reservation needs the owner's reconciliation, and then it gets it.
        self.assertEqual(2, self.run_one(resume=True))
        self.assertEqual(10, len(self.launches))
        self.assertEqual(0, self.reconcile(other, "refunded"))
        public = json.loads(Path(self.summary).read_bytes())
        self.assertEqual(10, public["spend"]["charged"])
        self.assertEqual(1, public["counts"]["refunded_attempts"])
        self.assertEqual(10, self.study().used())
        self.assertEqual(2, self.run_one(resume=True))
        self.assertEqual(20, len(self.launches))

    def test_resume_publishes_a_settled_pending_attempt_before_a_later_reservation(self) -> None:
        tail = self._second_client_reserves_before_checkpoint(stop=True)
        path = Path(self.results)
        tenth = self.launches[-1]["charge"]
        self.assertEqual(tenth, json.loads(path.read_bytes())["pending"])
        before = self.study()._state()[2]
        self.assertEqual(["usable", "charged"], [call["status"] for call in before[-2:]])
        self.assertEqual(2, self.run_one(resume=True), self.output.getvalue())
        self.assertIn("owner reconciliation", self.output.getvalue())
        private = json.loads(path.read_bytes())
        self.assertEqual("", private["pending"], "resume left the settled pending charge in place")
        self.assertEqual(before[:-1], private["calls"])
        self.assertEqual(tenth, private["records"]["attempts"][-1]["charge_id"])
        self.assertEqual(10, json.loads(Path(self.summary).read_bytes())["spend"]["charged"])
        self.assertEqual(0, self.reconcile(tenth, "usable"))
        self.assertEqual(before, self.study()._state()[2])
        self.assertEqual(10, len(self.launches))
        self.assertEqual(0, self.reconcile(tail, "refunded"))
        self.assertEqual(10, self.study().used())
        self.assertEqual(2, self.run_one(resume=True), self.output.getvalue())
        self.assertEqual(20, len(self.launches))

    def test_refund_recovers_a_settled_pending_prefix_without_a_separate_resume(self) -> None:
        tail = self._second_client_reserves_before_checkpoint(stop=True)
        with (
            mock.patch.object(scorer, "_codex_save_attempt", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.reconcile(tail, "refunded")
        private = json.loads(Path(self.results).read_bytes())
        self.assertEqual("", private["pending"], "the prefix must be saved before refunding")
        self.assertEqual(self.launches[-1]["charge"], private["calls"][-1]["id"])
        self.assertEqual(11, self.study().used())

        self.assertEqual(0, self.reconcile(tail, "refunded"), "the later refund was refused")
        private = json.loads(Path(self.results).read_bytes())
        self.assertEqual("", private["pending"])
        self.assertEqual(
            [self.launches[-1]["charge"], tail],
            [attempt["charge_id"] for attempt in private["records"]["attempts"][-2:]],
        )
        self.assertEqual("refunded", private["calls"][-1]["status"])
        self.assertEqual(10, self.study().used())
        self.assertEqual(10, len(self.launches))

    def _reserve_after_interrupted_refund(
        self, *, pending_tenth: bool, extra_refund: bool = False
    ) -> tuple[str, str]:
        def build() -> str:
            return " ".join(self._interrupt_a_refund(pending_tenth, extra_refund))

        refunded, tail = self.saved(f"refund-{pending_tenth}-{extra_refund}", build).split()
        return refunded, tail

    def _interrupt_a_refund(self, pending_tenth: bool, extra_refund: bool) -> tuple[str, str]:
        refunded = self._second_client_reserves_before_checkpoint(stop=pending_tenth)
        study = self.study()
        approval = study._state()[2][-1]["approval"]
        request = self.requests[10]
        save = scorer._codex_save_attempt
        reopened: list[str] = []

        def reserve_again() -> str:
            return str(
                study.reserve(
                    request["slot"], request["request_digest"], approval=approval, guarded=True
                )
            )

        def stop_after_refund(ledger: Any, record: Any, **kwargs: Any) -> None:
            save(ledger, record, **kwargs)
            self.assertEqual("refunded", record["classification"])
            charge = reserve_again()
            if extra_refund:
                save(ledger, dict(record, charge_id=charge))
                charge = reserve_again()
            reopened.append(charge)
            raise KeyboardInterrupt

        with (
            mock.patch.object(scorer, "_codex_save_attempt", new=stop_after_refund),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.reconcile(refunded, "refunded")
        checkpoint = json.loads(Path(self.results).read_bytes())
        self.assertEqual("", checkpoint["pending"])
        self.assertEqual(10, len(checkpoint["calls"]))
        self.assertEqual(["refunded", "charged"], [c["status"] for c in study._state()[2][-2:]])
        return refunded, reopened[0]

    def checkpoint_refunded_charge(self) -> str:
        return self.saved("refunded-before-launch", self._refund_before_launch)

    def _refund_before_launch(self) -> str:
        save = scorer._codex_checkpoint

        def stop_before_launch(*args: Any, **kwargs: Any) -> dict[str, Any]:
            checkpoint = save(*args, **kwargs)
            if kwargs.get("pending"):
                raise KeyboardInterrupt
            return checkpoint

        with (
            mock.patch.object(scorer, "_codex_checkpoint", new=stop_before_launch),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.run_one()
        study = self.study()
        charge = str(study._state()[2][-1]["id"])
        self.assertEqual(0, self.reconcile(charge, "refunded"))
        return charge

    def test_repeating_a_checkpointed_refund_confirms_without_writing(self) -> None:
        charge = self.checkpoint_refunded_charge()
        study = self.study()
        paths = [Path(self.results), Path(self.summary), Path(study.path)]
        snapshot = [(path.read_bytes(), path.stat().st_ino) for path in paths]

        printed = io.StringIO()
        self.assertEqual(0, self.reconcile(charge, "refunded", out=printed), printed.getvalue())
        self.assertIn("already confirmed", printed.getvalue())
        self.assertEqual(snapshot, [(path.read_bytes(), path.stat().st_ino) for path in paths])
        self.assertEqual(0, study.used())
        self.assertEqual([], self.launches)

    def test_repeating_a_refund_refuses_changed_checkpoint_or_receipt(self) -> None:
        charge = self.checkpoint_refunded_charge()
        study = self.study()
        checkpoint = Path(self.results)
        receipt = Path(scorer._codex_attempt_path(study, charge))
        paths = [
            checkpoint,
            receipt,
            Path(self.summary),
            Path(study.path),
            Path(study.progress_path),
        ]
        clean_checkpoint, clean_receipt = checkpoint.read_bytes(), receipt.read_bytes()

        def snapshot() -> list[tuple[bytes, int] | None]:
            return [
                (path.read_bytes(), path.stat().st_ino) if path.exists() else None for path in paths
            ]

        pending_values = {"null pending": None, "false pending": False}
        for edit in (
            *pending_values,
            "missing pending",
            "numeric launch fence",
            "numeric attempt retry",
            "changed records digest",
            "removed receipt",
            "modified receipt",
        ):
            with self.subTest(edit=edit):
                changed = json.loads(clean_checkpoint)
                receipt.write_bytes(clean_receipt)
                if edit in pending_values:
                    changed["pending"] = pending_values[edit]
                elif edit == "missing pending":
                    del changed["pending"]
                elif edit == "numeric launch fence":
                    changed["calls"][-1]["launch_armed"] = 0
                elif edit == "numeric attempt retry":
                    changed["records"]["attempts"][-1]["retry"] = 0
                    changed["records_digest"] = scorer._run_digest(
                        changed["records"], changed["binding"]
                    )
                elif edit == "changed records digest":
                    changed["records_digest"] = "0" * 64
                elif edit == "removed receipt":
                    receipt.unlink()
                elif edit == "modified receipt":
                    record = json.loads(clean_receipt)
                    receipt.write_text(json.dumps(dict(record, scored_at=record["scored_at"] + 1)))
                checkpoint.write_text(json.dumps(changed))
                before = snapshot()
                printed = io.StringIO()
                self.assertEqual(
                    2, self.reconcile(charge, "refunded", out=printed), printed.getvalue()
                )
                self.assertNotIn("already confirmed", printed.getvalue())
                self.assertEqual(before, snapshot())
        self.assertEqual(0, study.used())
        self.assertEqual([], self.launches)

    def test_resume_publishes_the_settled_refund_before_the_open_reservation(self) -> None:
        refunded, tail = self._reserve_after_interrupted_refund(pending_tenth=False)
        study = self.study()
        calls = study._state()[2]
        self.assertEqual(2, self.run_one(resume=True, approve=False), self.output.getvalue())
        self.assertIn("owner reconciliation", self.output.getvalue())
        checkpoint = json.loads(Path(self.results).read_bytes())
        self.assertEqual(calls[:-1], checkpoint["calls"])
        self.assertEqual(refunded, checkpoint["records"]["attempts"][-1]["charge_id"])
        self.assertEqual(0, self.reconcile(refunded, "refunded"))
        self.assertEqual(calls, study._state()[2])
        self.assertEqual(0, self.reconcile(tail, "refunded"))
        self.assertEqual(10, study.used())
        self.assertEqual(10, len(self.launches))

    def test_direct_refund_publishes_the_previous_refund_before_acting_on_the_tail(self) -> None:
        refunded, tail = self._reserve_after_interrupted_refund(pending_tenth=True)
        study = self.study()
        calls = study._state()[2]
        with (
            mock.patch.object(scorer, "_codex_save_attempt", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.reconcile(tail, "refunded")
        checkpoint = json.loads(Path(self.results).read_bytes())
        self.assertEqual(calls[:-1], checkpoint["calls"])
        self.assertEqual(refunded, checkpoint["records"]["attempts"][-1]["charge_id"])
        self.assertEqual(calls, study._state()[2])
        self.assertEqual(0, self.reconcile(tail, "refunded"))
        self.assertEqual(10, study.used())
        self.assertEqual(10, len(self.launches))

    def test_direct_confirmation_recovers_the_previous_refund_without_touching_the_tail(
        self,
    ) -> None:
        refunded, tail = self._reserve_after_interrupted_refund(pending_tenth=False)
        study = self.study()
        calls = study._state()[2]
        self.assertEqual(0, self.reconcile(refunded, "refunded"))
        self.assertEqual(calls, study._state()[2])
        self.assertEqual(calls[:-1], json.loads(Path(self.results).read_bytes())["calls"])
        self.assertEqual(0, self.reconcile(tail, "refunded"))
        self.assertEqual(10, study.used())
        self.assertEqual(10, len(self.launches))

    def test_a_missing_or_changed_refund_attempt_cannot_recover_the_checkpoint(self) -> None:
        refunded, tail = self._reserve_after_interrupted_refund(pending_tenth=False)
        study = self.study()
        checkpoint = Path(self.results)
        before = checkpoint.read_bytes()
        receipt = Path(study.path + ".results", refunded + ".json")
        record = json.loads(receipt.read_bytes())
        for problem in ("missing", "changed"):
            with self.subTest(problem=problem):
                if problem == "missing":
                    receipt.unlink()
                else:
                    receipt.write_text(json.dumps(dict(record, scored_at=record["scored_at"] + 1)))
                self.assertEqual(
                    2, self.run_one(resume=True, approve=False), self.output.getvalue()
                )
                self.assertEqual(2, self.reconcile(refunded, "refunded"))
                self.assertEqual(2, self.reconcile(tail, "refunded"))
                self.assertEqual(before, checkpoint.read_bytes())
                self.assertEqual(11, study.used())
                self.assertEqual(10, len(self.launches))

    def test_a_checkpoint_two_settled_refunds_behind_cannot_recover(self) -> None:
        _refunded, tail = self._reserve_after_interrupted_refund(
            pending_tenth=False, extra_refund=True
        )
        checkpoint = Path(self.results)
        before = checkpoint.read_bytes()
        self.assertEqual(2, self.run_one(resume=True, approve=False), self.output.getvalue())
        self.assertEqual(2, self.reconcile(tail, "refunded"))
        self.assertEqual(before, checkpoint.read_bytes())
        self.assertEqual(11, self.study().used())
        self.assertEqual(10, len(self.launches))

    def test_recovery_refuses_a_rewritten_attempt_before_the_later_reservation(self) -> None:
        tail = self._second_client_reserves_before_checkpoint(stop=True)
        checkpoint = Path(self.results)
        original = checkpoint.read_bytes()
        tenth = self.launches[-1]["charge"]
        receipt = Path(self.study().path + ".results", tenth + ".json")
        record = json.loads(receipt.read_bytes())
        record["scored_at"] += 1
        receipt.write_text(json.dumps(record))
        self.assertEqual(2, self.run_one(resume=True), self.output.getvalue())
        self.assertIn("immutable attempt", self.output.getvalue())
        self.assertEqual(2, self.reconcile(tail, "refunded"))
        self.assertEqual(original, checkpoint.read_bytes())
        self.assertEqual(11, self.study().used())
        self.assertEqual(10, len(self.launches))

    def test_a_resume_that_scores_nothing_keeps_the_recorded_scoring_time(self) -> None:
        self.first_batch()
        private = Path(self.results).read_bytes()
        first = json.loads(Path(self.summary).read_bytes())
        with mock.patch.object(sys.modules[__name__], "AT", AT + 86400):
            self.assertEqual(2, self.run_one(resume=True, approve=False))
        then = json.loads(Path(self.summary).read_bytes())
        self.assertEqual(private, Path(self.results).read_bytes())
        self.assertEqual(10, len(self.launches))
        self.assertEqual(first["scored_at"], then["scored_at"])
        self.assertEqual(
            [r["summary"]["scored_at"] for r in first["repetitions"]],
            [r["summary"]["scored_at"] for r in then["repetitions"]],
        )

    def _public_dates(self) -> tuple[float, list[float]]:
        public = json.loads(Path(self.summary).read_bytes())
        return public["scored_at"], [r["summary"]["scored_at"] for r in public["repetitions"]]

    def test_an_edited_checkpoint_date_moves_no_public_date(self) -> None:
        self.first_batch()
        first = self._public_dates()
        private = json.loads(Path(self.results).read_bytes())
        Path(self.results).write_text(json.dumps(dict(private, scored_at=1, legacy_scored_at=1)))
        with mock.patch.object(sys.modules[__name__], "AT", AT + 86400):
            self.assertEqual(2, self.run_one(resume=True, approve=False))
        self.assertEqual(first, self._public_dates())
        self.assertEqual(10, len(self.launches))

    def test_a_legacy_checkpoint_publishes_its_scoring_time_as_unavailable(self) -> None:
        save = scorer._codex_save_attempt

        def legacy(ledger: Any, record: dict[str, Any], **kwargs: Any) -> None:
            # Attempts scored before they carried their own scoring time.
            record.pop("scored_at", None)
            save(ledger, record, **kwargs)

        with mock.patch.object(scorer, "_codex_save_attempt", new=legacy):
            self.assertEqual(2, self.run_one())
        # As the code before this one wrote it: no scoring time in the checkpoint either.
        private = json.loads(Path(self.results).read_bytes())
        private.pop("scored_at", None)
        private.pop("legacy_scored_at", None)
        backup = json.dumps(private).encode()
        # The same backup migrated twice, once carrying a private migration time: no private
        # field and no resume time can stand in for a scoring time nothing witnessed.
        dates = []
        for day, body in ((1, backup), (3, json.dumps(dict(private, legacy_scored_at=1)).encode())):
            Path(self.results).write_bytes(body)
            with mock.patch.object(sys.modules[__name__], "AT", AT + 86400 * day):
                self.assertEqual(2, self.run_one(resume=True, approve=False))
            self.assertEqual(body, Path(self.results).read_bytes())
            dates.append(self._public_dates())
        self.assertEqual([(None, [None] * 3)] * 2, dates)
        self.assertEqual(10, len(self.launches))

    def test_a_cleanup_failure_after_a_reply_keeps_its_grade_and_stops_the_next_launch(
        self,
    ) -> None:
        output = Path(scorer._codex_output(self.transport))
        unlink = os.unlink
        runner = self.fake_runner

        def deny_alias_cleanup(path: str, **kwargs: Any) -> None:
            if Path(path) == output:
                raise PermissionError(errno.EACCES, "injected cleanup denial")
            unlink(path, **kwargs)

        def first_semantic(argv: list[str], **kwargs: Any) -> Any:
            self.semantic = not self.launches
            return runner(argv, **kwargs)

        with (
            mock.patch.object(self, "fake_runner", side_effect=first_semantic),
            mock.patch.object(os, "unlink", side_effect=deny_alias_cleanup),
        ):
            self.assertEqual(2, self.run_one())
        self.assertIn("injected cleanup denial", self.output.getvalue())
        self.assertIn("output alias already exists", self.output.getvalue())
        self.assertEqual(1, len(self.launches))
        (call,) = self.study()._state()[2]
        self.assertEqual("semantic-failed", call["status"])
        output.unlink()
        self.assertEqual(1, self.run_one(resume=True))
        calls = self.study()._state()[2]
        self.assertEqual(10, len(self.launches))
        self.assertFalse(any(c["retry"] for c in calls))
        summary = json.loads(Path(self.summary).read_bytes())
        self.assertEqual("failed", summary["repetitions"][0]["summary"]["verdict"])

    def test_a_qualification_charge_is_not_a_levels_replay_charge(self) -> None:
        # Replay allowance accounting remains independent from qualification.
        self.first_batch()
        calls = self.study()._state()[2]
        replay = levels_cases.ReplayLedger(str(self.home / "replay-allowance.json"))
        committed: dict[str, Any] = {}
        with mock.patch.object(authority, "committed_study_json", return_value=committed):
            committed.update(authority.progress(replay.initialize(1, AT), []))
            _, charges = levels_cases._allowance_charges(replay.path)
        self.assertFalse({call["id"] for call in calls} & set(charges))
        case = {
            "harness": "codex",
            "parser": "parser",
            "production_reading": {"prompt_digest": calls[0]["request_digest"]},
        }
        reading: dict[str, Any] = {"criteria": {}}
        binding = {
            "producer": levels_cases._producer(case),
            "request": calls[0]["request_digest"],
            "inputs": levels_cases._inputs(case),
            "charge": calls[0]["id"],
            "reading": levels_cases.reading_digest(reading),
        }
        self.assertEqual(
            "its charge was never approved",
            levels_cases._binding_problem(case, binding, charges, 0.0, reading),
        )
        self.assertEqual(10, len(self.launches))

    def levels_packet(
        self, revision: int, *, marked_at: int = int(AT) + 60
    ) -> tuple[Path, dict[str, Any]]:
        root = self.home / f"levels-revision-{revision}"
        repo = root / "repo"
        (repo / "docs/drift-levels").mkdir(parents=True)
        case = self.corpus.cases["cases"][0]
        parent = Path(case["sources"]["parent"]["path"])
        spec = entry(Path(case["sources"]["root"]), parent)
        spec.update(
            sid=case["sid"],
            intent={**spec["intent"], "n": revision},
            kind="admissible-support",
            unsettled_directions=0,
        )
        spec_path = root / "spec.json"
        spec_path.write_text(
            json.dumps({"v": 1, "cohort": "codex", "matrix": [spec["kind"]], "cases": [spec]})
        )
        options = self.levels_options(root)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(
                0, self.levels_command(root, "--build", str(spec_path)), out.getvalue()
            )
            self.assertEqual(0, levels_cases.mark(**options, ask=lambda _: "n"), out.getvalue())
        self.levels_git(repo, "init", "-q")
        self.levels_git(repo, "add", str(options["digest_path"]))
        self.levels_git(repo, "commit", "-qm", "blind marks", at=marked_at)
        case_path = levels_cases._paths(options["home"], "codex")["cases"]
        frozen = json.loads(Path(case_path).read_bytes())["cases"][0]
        return root, frozen

    def levels_git(self, repo: Path, *args: str, at: int = int(AT) + 60) -> str:
        date = f"{at} +0000"
        return subprocess.run(
            [  # noqa: S607 - use the test runner's Git
                "git",
                "-C",
                str(repo),
                "-c",
                "user.name=fixture",
                "-c",
                "user.email=fixture@example.invalid",
                "-c",
                "commit.gpgsign=false",
                "-c",
                "core.hooksPath=/dev/null",
                *args,
            ],
            env={**os.environ, "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date},
            check=True,
            capture_output=True,
            text=True,
        ).stdout

    def levels_options(self, root: Path) -> dict[str, Any]:
        repo = root / "repo"
        return {
            "home": str(root / "packet"),
            "repo_root": str(repo),
            "digest_path": str(repo / "docs/drift-levels/codex-marks-digest.json"),
            "results_path": str(repo / "docs/drift-levels/codex-results.json"),
            "cohort": "codex",
        }

    def levels_command(self, root: Path, *args: str) -> int:
        options = self.levels_options(root)
        repo = Path(options["repo_root"])
        with (
            mock.patch.multiple(
                levels_cases,
                HOME=options["home"],
                _ROOT=str(repo),
                CODEX_DIGEST_PATH=options["digest_path"],
                CODEX_RESULTS_PATH=options["results_path"],
            ),
            mock.patch.object(authority, "__file__", str(repo / "scripts/abstention_ledger.py")),
            mock.patch.object(
                levels_cases, "_produce", side_effect=AssertionError("replay launched")
            ),
        ):
            return levels_cases.main(["--cohort", "codex", *args])

    def levels_allow_zero(self, root: Path) -> Path:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(
                0, self.levels_command(root, "--approve-replay-allowance", "0"), out.getvalue()
            )
        witness = Path(authority.checkpoint_root(), "codex-replay.json")
        repo = root / "repo"
        checkpoint = repo / levels_cases.CODEX_REPLAY_CHECKPOINT
        checkpoint.write_bytes(witness.read_bytes())
        self.levels_git(repo, "add", str(checkpoint))
        self.levels_git(repo, "commit", "-qm", "approve zero replay calls")
        return Path(cast("str", levels_cases.default_allowance_path()))

    def levels_selection(self, root: Path, case_id: str, charge: str) -> Path:
        selection = root / "selection.json"
        selection.write_text(json.dumps({"v": 1, "qualification": {case_id: charge}}))
        return selection

    def levels_attached(self, root: Path) -> Path:
        return Path(levels_cases._paths(self.levels_options(root)["home"], "codex")["readings"])

    def first_qualification_charge(self) -> str:
        self.assertEqual(2, self.run_one(), self.output.getvalue())
        self.assertEqual(10, len(self.launches))
        return str(self.launches[0]["charge"])

    def saved_first_charge(self) -> str:
        """The same charge from the saved batch, whose reply is older than nothing a test commits:
        `levels_packet` dates its marks from `AT`, before any real reply."""
        self.first_batch()
        return str(self.launches[0]["charge"])

    def test_levels_reuses_qualification_obtained_after_blind_marks(self) -> None:
        charge = self.saved_first_charge()
        root, case = self.levels_packet(3)
        allowance = self.levels_allow_zero(root)
        selection = self.levels_selection(root, case["id"], charge)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(
                0, self.levels_command(root, "--attach-readings", str(selection)), out.getvalue()
            )
            self.assertEqual(0, self.levels_command(root, "--score"), out.getvalue())
        reading = json.loads(self.levels_attached(root).read_bytes())["readings"][case["id"]]
        attempt = json.loads(Path(scorer._codex_attempt_path(self.study(), charge)).read_bytes())
        self.assertEqual(case["captured_at"], reading["read_at"])
        self.assertEqual(3, reading["revision_read"])
        self.assertEqual(attempt["reuse"]["assessment"], reading)
        self.assertEqual(attempt["reuse"]["reading"], levels_cases.reading_digest(reading))
        self.assertGreater(attempt["reuse"]["output_not_before"], AT + 60)
        self.assertNotIn("Synthetic reply", Path(self.summary).read_text())
        self.assertEqual([], json.loads(allowance.read_bytes())["events"])
        self.assertFalse(
            Path(
                levels_cases._paths(self.levels_options(root)["home"], "codex")["replayed"]
            ).exists()
        )
        self.assertEqual(10, len(self.launches))

    def test_levels_refuses_same_prompt_from_another_frozen_revision(self) -> None:
        charge = self.saved_first_charge()
        root, case = self.levels_packet(4)
        self.levels_allow_zero(root)
        qualified = self.corpus.cases["cases"][0]
        self.assertEqual(3, qualified["intent"]["n"])
        self.assertEqual(4, case["intent"]["n"])
        self.assertEqual(
            qualified["production_reading"]["prompt_digest"],
            case["production_reading"]["prompt_digest"],
        )
        selection = self.levels_selection(root, case["id"], charge)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(1, self.levels_command(root, "--attach-readings", str(selection)))
        self.assertIn("its inputs differ from the case's", out.getvalue())
        self.assertFalse(self.levels_attached(root).exists())

    def test_levels_refuses_qualification_obtained_before_blind_marks(self) -> None:
        self.assert_levels_refuses_qualification_at_marks_commit(seconds_after_output=60)

    def test_levels_refuses_fractional_qualification_in_the_marks_commit_second(self) -> None:
        self.assert_levels_refuses_qualification_at_marks_commit(seconds_after_output=0)

    def assert_levels_refuses_qualification_at_marks_commit(
        self, *, seconds_after_output: int
    ) -> None:
        root, case = self.levels_packet(3)
        self.levels_allow_zero(root)
        output_at = AT + 90.5
        with mock.patch.object(scorer, "time", wraps=time) as clock:
            clock.time.return_value = output_at
            charge = self.first_qualification_charge()
        selection = self.levels_selection(root, case["id"], charge)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(
                0, self.levels_command(root, "--attach-readings", str(selection)), out.getvalue()
            )
        attached = self.levels_attached(root)
        original = attached.read_bytes()
        # Retain the marks and model a commit made around or after the qualification output.
        # Even with a matching attachment pointer, score must enforce the witnessed time.
        options = self.levels_options(root)
        repo = Path(options["repo_root"])
        digest = Path(options["digest_path"])
        digest.write_text(json.dumps({**json.loads(digest.read_bytes()), "reviewed": True}))
        self.levels_git(repo, "add", str(digest))
        self.levels_git(
            repo,
            "commit",
            "-qm",
            "later marks commitment",
            at=int(output_at) + seconds_after_output,
        )
        with self.subTest(operation="attach"), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(
                1, self.levels_command(root, "--attach-readings", str(selection)), out.getvalue()
            )
            self.assertIn("predates the committed marks digest", out.getvalue())
            self.assertEqual(original, attached.read_bytes())
        altered = {
            **json.loads(original),
            "digest_commit": self.levels_git(repo, "rev-parse", "HEAD").strip(),
        }
        attached.write_text(json.dumps(altered))
        with self.subTest(operation="score"), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(1, self.levels_command(root, "--score"), out.getvalue())
            result = json.loads(Path(options["results_path"]).read_bytes())
            self.assertEqual("refused:unbound", result["cases"][case["id"]]["analysis"]["outcome"])

    def test_levels_refuses_qualification_with_reply_on_disk_before_blind_marks(self) -> None:
        self.assert_levels_refuses_qualification_paused_across_marks(pause_on_disk=True)

    def test_levels_refuses_qualification_with_reply_in_memory_before_blind_marks(self) -> None:
        self.assert_levels_refuses_qualification_paused_across_marks(pause_on_disk=False)

    def assert_levels_refuses_qualification_paused_across_marks(
        self, *, pause_on_disk: bool
    ) -> None:
        now = AT + 90.5
        marked_at = int(AT) + 120
        packets = []
        output = self.transport["argv"][self.transport["argv"].index("--output-last-message") + 1]
        run = self.fake_runner
        open_cli = scorer._open_cli

        def commit_marks(reply: bytes) -> None:
            nonlocal now
            self.assertIn(b"Synthetic reply", reply)
            packets.append(self.levels_packet(3, marked_at=marked_at))
            now = marked_at + 1.5

        def pause_producer(argv: list[str], **kwargs: Any) -> Any:
            result = run(argv, **kwargs)
            if not packets:
                commit_marks(Path(output).read_bytes())
            return result

        @contextlib.contextmanager
        def pause_capture(path: str) -> Iterator[BinaryIO]:
            with open_cli(path) as stream:
                if path == output and not packets:

                    def read(size: int) -> bytes:
                        reply = stream.read(size)
                        commit_marks(reply)
                        return reply

                    yield mock.Mock(wraps=stream, read=read)
                else:
                    yield stream

        pause = (
            mock.patch.object(self, "fake_runner", side_effect=pause_producer)
            if pause_on_disk
            else mock.patch.object(scorer, "_open_cli", pause_capture)
        )
        with pause, mock.patch.object(scorer, "time", wraps=time) as clock:
            clock.time.side_effect = lambda: now
            charge = self.first_qualification_charge()
        ((root, case),) = packets
        self.levels_allow_zero(root)
        selection = self.levels_selection(root, case["id"], charge)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(
                1, self.levels_command(root, "--attach-readings", str(selection)), out.getvalue()
            )
            self.assertIn("predates the committed marks digest", out.getvalue())
            self.assertEqual(1, self.levels_command(root, "--score"), out.getvalue())
        self.assertFalse(self.levels_attached(root).exists())

    def test_levels_refuses_old_late_sampled_qualification_proof(self) -> None:
        root, case = self.levels_packet(3)
        self.levels_allow_zero(root)
        save = scorer._codex_save_attempt

        def save_old_format(ledger: Any, attempt: dict[str, Any]) -> None:
            if len(self.launches) == 1:
                proof = attempt["reuse"]
                if "output_not_before" in proof:
                    proof["output_at"] = proof.pop("output_not_before")
            save(ledger, attempt)

        with mock.patch.object(scorer, "_codex_save_attempt", side_effect=save_old_format):
            charge = self.first_qualification_charge()
        selection = self.levels_selection(root, case["id"], charge)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(
                1, self.levels_command(root, "--attach-readings", str(selection)), out.getvalue()
            )
        self.assertIn("no verified qualification reading", out.getvalue())
        self.assertFalse(self.levels_attached(root).exists())

    def test_levels_refuses_a_repeated_key_at_any_level_before_lookup(self) -> None:
        """A repeated key in the owner's spec refuses by name, before any read."""
        charge = self.saved_first_charge()
        root, case = self.levels_packet(3)
        self.levels_allow_zero(root)
        selection = self.levels_selection(root, case["id"], charge)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(
                0, self.levels_command(root, "--attach-readings", str(selection)), out.getvalue()
            )
        attached = self.levels_attached(root)
        original = attached.read_bytes()
        key, wrong, good = (
            json.dumps(value) for value in (case["id"], self.launches[1]["charge"], charge)
        )
        for shape, spec, repeated in (
            (
                "duplicate case keys",
                f'{{"v":1,"qualification":{{{key}:{wrong},{key}:{good}}}}}',
                case["id"],
            ),
            (
                # The first map selects the wrong charge; json would keep only the second.
                "repeated qualification maps",
                f'{{"v":1,"qualification":{{{key}:{wrong}}},"qualification":{{{key}:{good}}}}}',
                "qualification",
            ),
            (
                "duplicate case keys in a shadowed qualification map",
                (
                    f'{{"v":1,"qualification":{{{key}:{wrong},{key}:{good}}},'
                    f'"qualification":{{{key}:{good}}}}}'
                ),
                case["id"],
            ),
            (
                # The first readings map names the case the qualification map also selects.
                "repeated readings map hiding an overlap",
                (
                    f'{{"v":1,"readings":{{{key}:null}},"readings":{{}},'
                    f'"qualification":{{{key}:{good}}}}}'
                ),
                "readings",
            ),
        ):
            selection.write_text(spec)
            with (
                self.subTest(shape=shape),
                mock.patch.object(
                    levels_cases, "_allowance_charges", wraps=levels_cases._allowance_charges
                ) as allowance,
                mock.patch.object(
                    authority,
                    "codex_reusable_readings",
                    wraps=authority.codex_reusable_readings,
                ) as qualification,
                contextlib.redirect_stdout(io.StringIO()) as out,
            ):
                self.assertEqual(
                    1,
                    self.levels_command(root, "--attach-readings", str(selection)),
                    out.getvalue(),
                )
                self.assertIn(
                    f"the attachment spec names {json.dumps(repeated)} more than once",
                    out.getvalue(),
                )
                self.assertIn("Nothing was attached.", out.getvalue())
                allowance.assert_not_called()
                qualification.assert_not_called()
                self.assertEqual(original, attached.read_bytes())

    def test_levels_checks_allowance_before_qualification_lookup_or_attachment(self) -> None:
        charge = self.saved_first_charge()
        root, case = self.levels_packet(3)
        allowance = self.levels_allow_zero(root)
        good = allowance.read_bytes()
        selection = self.levels_selection(root, case["id"], charge)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(
                0, self.levels_command(root, "--attach-readings", str(selection)), out.getvalue()
            )
        attached = self.levels_attached(root)
        before = attached.read_bytes()
        changed = json.dumps({**json.loads(good), "genesis": "f" * 64}).encode()
        for broken, reason in ((None, "missing"), (b"{", "cannot be read"), (changed, "genesis")):
            with self.subTest(reason=reason):
                if broken is None:
                    allowance.unlink()
                else:
                    allowance.write_bytes(broken)
                with (
                    mock.patch.object(
                        authority, "codex_grant", side_effect=AssertionError("read qualification")
                    ),
                    contextlib.redirect_stdout(io.StringIO()) as out,
                ):
                    self.assertEqual(
                        1, self.levels_command(root, "--attach-readings", str(selection))
                    )
                    self.assertEqual(1, self.levels_command(root, "--score"))
                self.assertEqual(2, out.getvalue().count(reason))
                self.assertEqual(before, attached.read_bytes())
                self.assertFalse(Path(self.levels_options(root)["results_path"]).exists())
        allowance.write_bytes(good)

    def test_levels_verifies_qualification_without_repairing_or_quarantining(self) -> None:
        charge = self.saved_first_charge()
        root, case = self.levels_packet(3)
        self.levels_allow_zero(root)
        selection = self.levels_selection(root, case["id"], charge)
        study = self.study()
        index, witness = Path(study.path), Path(study.progress_path)
        complete = json.loads(index.read_bytes())
        prefix = {**complete, "events": complete["events"][:-1]}
        index_before = json.dumps(prefix).encode()
        for witnessed in (True, False):
            with self.subTest(witnessed=witnessed):
                index.write_bytes(index_before)
                if not witnessed:
                    witness.write_text(
                        json.dumps(
                            authority.progress(study.grant["activation_anchor"], prefix["events"])
                        )
                    )
                receipts_before = {path: path.read_bytes() for path in study.receipts.iterdir()}
                witness_before = witness.read_bytes()
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(
                        0,
                        self.levels_command(root, "--attach-readings", str(selection)),
                        out.getvalue(),
                    )
                    self.assertEqual(0, self.levels_command(root, "--score"), out.getvalue())
                self.assertEqual(index_before, index.read_bytes())
                self.assertEqual(witness_before, witness.read_bytes())
                self.assertEqual(
                    receipts_before, {path: path.read_bytes() for path in study.receipts.iterdir()}
                )

    def test_levels_rechecks_qualification_attempt_when_scoring(self) -> None:
        charge = self.saved_first_charge()
        root, case = self.levels_packet(3)
        self.levels_allow_zero(root)
        selection = self.levels_selection(root, case["id"], charge)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(
                0, self.levels_command(root, "--attach-readings", str(selection)), out.getvalue()
            )
        path = Path(scorer._codex_attempt_path(self.study(), charge))
        record = json.loads(path.read_bytes())
        record["reuse"]["output_not_before"] += 10
        path.write_text(json.dumps(record))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(1, self.levels_command(root, "--score"))
        result = json.loads(Path(self.levels_options(root)["results_path"]).read_bytes())
        self.assertEqual("refused:unbound", result["cases"][case["id"]]["analysis"]["outcome"])

    def test_levels_refuses_legacy_attempt_or_malformed_witnessed_reading_digest(self) -> None:
        root, case = self.levels_packet(3)
        self.levels_allow_zero(root)
        save = scorer._codex_save_attempt

        def retain_old_or_invalid(ledger: Any, attempt: dict[str, Any]) -> None:
            if len(self.launches) == 1:
                attempt.pop("reuse", None)
            elif len(self.launches) == 2 and "reuse" in attempt:
                attempt["reuse"]["reading"] = "invalid"
            save(ledger, attempt)

        with mock.patch.object(scorer, "_codex_save_attempt", side_effect=retain_old_or_invalid):
            self.first_qualification_charge()
        for launch in self.launches[:2]:
            with (
                self.subTest(charge=launch["charge"]),
                contextlib.redirect_stdout(io.StringIO()) as out,
            ):
                selection = self.levels_selection(root, case["id"], launch["charge"])
                self.assertEqual(1, self.levels_command(root, "--attach-readings", str(selection)))
                self.assertIn("no verified qualification reading", out.getvalue())
        self.assertFalse(self.levels_attached(root).exists())

    def test_levels_refuses_a_qualification_launch_without_a_durable_result(self) -> None:
        root, case = self.levels_packet(3)
        self.levels_allow_zero(root)
        self.interrupt = True
        with self.assertRaises(KeyboardInterrupt):
            self.run_one()
        (launch,) = self.launches
        charge = launch["charge"]
        selection = self.levels_selection(root, case["id"], charge)
        with contextlib.redirect_stdout(io.StringIO()) as pending:
            self.assertEqual(1, self.levels_command(root, "--attach-readings", str(selection)))
        self.assertIn("no verified qualification reading", pending.getvalue())
        self.assertEqual(0, self.reconcile(charge, "unusable"))
        with contextlib.redirect_stdout(io.StringIO()) as settled:
            self.assertEqual(1, self.levels_command(root, "--attach-readings", str(selection)))
        self.assertIn("no verified qualification reading", settled.getvalue())
        (call,) = self.study()._state()[2]
        self.assertEqual("outcome-unknown", call["status"])
        self.assertFalse(authority.codex_retry_eligible(call))
        self.assertFalse(self.levels_attached(root).exists())
        self.assertEqual(1, len(self.launches))

    def _interrupt_final_settlement(self) -> None:
        settle = authority.CodexLedger.settle

        def stop_at_last(ledger: Any, charge: str, status: str) -> None:
            if len(self.launches) == 30:
                raise KeyboardInterrupt
            settle(ledger, charge, status)

        with (
            mock.patch.object(authority.CodexLedger, "settle", new=stop_at_last),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.run_one(resume=True)
        self.assertEqual(2, self.reconcile(self.launches[-1]["charge"], "usable"))
        self.assertEqual(30, len(json.loads(Path(self.results).read_bytes())["calls"]))
        self.assertEqual("usable", self.study()._state()[2][-1]["status"])

    def test_a_person_cannot_rewrite_earlier_results_or_start_over(self) -> None:
        self.first_batch()
        before = Path(self.results).read_bytes()
        self.assertEqual(2, self.run_one())
        self.assertEqual(before, Path(self.results).read_bytes())
        body = json.loads(before)
        body["records"]["attempts"][0]["classification"] = "semantic-failed"
        Path(self.results).write_text(json.dumps(body))
        self.assertEqual(2, self.run_one(resume=True))
        self.assertEqual(10, len(self.launches))

    def test_a_person_cannot_launch_when_the_cli_or_runtime_changes_after_approval(self) -> None:
        digest = campaign.runtime_source_digest
        approved: list[bool] = []

        def approve(_report: Any, _approve: Any) -> bool:
            approved.append(True)
            return True

        with (
            mock.patch.object(
                campaign,
                "runtime_source_digest",
                side_effect=lambda root: (
                    authority.digest(digest(root)) if approved else digest(root)
                ),
            ),
            mock.patch.object(scorer, "_codex_owner_approval", side_effect=approve),
        ):
            self.assertEqual(2, self.run_one())
        self.assertTrue(approved)
        self.assertIn("Codex inputs changed during approval", self.output.getvalue())
        self.assertEqual([], self.launches)

        def swap(_report: Any, _approve: Any) -> bool:
            self.native.write_bytes(self.native.read_bytes() + b"changed")
            return True

        with mock.patch.object(scorer, "_codex_owner_approval", side_effect=swap):
            self.run_one()
        self.assertEqual([], self.launches)

    def test_a_person_cannot_fill_recorded_coverage_from_rubric_labels(self) -> None:
        case = self.corpus.cases["cases"][0]
        self.corpus.cases["codex_kind_reviews"][case["id"]]["spontaneous"] = False
        cast("dict[str, Any]", self.corpus.marks)["cases_digest"] = marker.cases_digest(
            dict(self.corpus.cases)
        )
        with self.assertRaises(marker.FreezeError):
            scorer.prepare_codex_requests(self.corpus, self.config, self.transport)
        self.assertEqual([], self.launches)

    def test_a_person_cannot_send_a_changed_prompt_or_skip_a_batch_review(self) -> None:
        case = self.corpus.cases["cases"][0]
        original = case["production_reading"]["prompt_digest"]
        case["production_reading"]["prompt_digest"] = "0" * 64
        self.assertEqual(2, self.run_one())
        self.assertEqual([], self.launches)
        case["production_reading"]["prompt_digest"] = original
        self.run_one()
        self.assertEqual(2, self.run_one(resume=True))
        self.assertEqual(10, len(self.launches))

    def test_a_person_cannot_reuse_an_approval_without_consuming_a_new_receipt(self) -> None:
        study = self.study()
        request = self.requests[0]
        charged = scorer._Charged(
            study,
            request["case"],
            scorer.codex_model(self.config, self.verified, self.transport, runner=self.fake_runner),
            binding=self.binding,
            codex_transport=self.transport,
        )
        with self.assertRaises(authority.LedgerError):
            charged(request["prompt"], output_cap_bytes=request["output_cap_bytes"])
        self.assertEqual([], self.launches)
        self.assertEqual(0, study.used())

    def test_a_person_cannot_bypass_the_exact_prompt_seal_before_charge(self) -> None:
        launch = mock.Mock(return_value=("{}", "ok"))
        sealed = scorer._SourcePinnedModel(launch, "0" * 64)
        with self.assertRaises(marker.FreezeError):
            sealed("changed synthetic prompt", output_cap_bytes=1)
        launch.assert_not_called()

    def test_a_person_cannot_swap_the_cli_between_approval_and_the_runner(self) -> None:
        link = os.link
        output = scorer._codex_output(self.transport)

        def swap(source: str, destination: str, **kwargs: Any) -> None:
            link(source, destination, **kwargs)
            if destination == output:
                self.native.write_bytes(self.native.read_bytes() + b"changed at launch")

        with mock.patch("score_abstention.os.link", side_effect=swap):
            self.assertEqual(2, self.run_one())
        self.assertEqual([], self.launches)
        self.assertEqual(1, self.study().used())

    def test_pin_refusal_before_spawn_keeps_reservation_refundable(self) -> None:
        link = os.link
        native = self.native.read_bytes()
        output = scorer._codex_output(self.transport)

        def change_after_alias(source: str, destination: str, **kwargs: Any) -> None:
            link(source, destination, **kwargs)
            if destination == output:
                self.native.write_bytes(native + b"changed before the runner")

        with mock.patch.object(os, "link", side_effect=change_after_alias):
            self.assertEqual(2, self.run_one())
        self.assertEqual([], self.launches)
        self.assertEqual(1, self.study().used(), self.output.getvalue())
        call = self.study()._state()[2][-1]
        self.assertIs(call["launch_armed"], False)
        self.assertEqual("charged", call["status"])
        self.native.write_bytes(native)
        self.verified = self.verify()
        self.assertEqual(0, self.reconcile(call["id"], "refunded"))
        self.assertEqual(0, self.study().used())
        self.assertEqual(2, self.run_one(resume=True))
        calls = self.study()._state()[2]
        self.assertEqual(call["slot"], calls[1]["slot"])
        self.assertEqual(10, len(self.launches))
        self.assertFalse(any(attempt["retry"] for attempt in calls))

    def test_a_launch_receipt_write_failure_refuses_without_spawning_or_retrying(self) -> None:
        from compass_runtime import supervise  # noqa: PLC0415 - deferred runtime

        construct = scorer.codex_model
        write = authority.write_receipt
        injected = False

        def no_space(path: str, body: dict[str, Any]) -> None:
            nonlocal injected
            if body.get("kind") == "launch" and not injected:
                injected = True
                raise OSError(errno.ENOSPC, "injected receipt allocation failure")
            write(path, body)

        with (
            mock.patch.object(authority, "write_receipt", side_effect=no_space),
            mock.patch.object(
                scorer,
                "codex_model",
                side_effect=lambda config, verified, transport, **_kw: construct(
                    config, verified, transport
                ),
            ),
            mock.patch.object(supervise, "_spawn", side_effect=KeyboardInterrupt) as spawn,
            contextlib.suppress(KeyboardInterrupt),
        ):
            self.assertEqual(2, self.run_one())
        self.assertTrue(injected)
        self.assertEqual(0, spawn.call_count)
        self.assertIn(
            "Refused: the Codex launch fence could not be persisted. No further Codex launch.",
            self.output.getvalue(),
        )
        (call,) = self.study()._state()[2]
        self.assertEqual("charged", call["status"])
        self.assertIs(call["launch_armed"], False)
        self.assertIs(call["retry"], False)
        self.assertEqual(0, self.reconcile(call["id"], "refunded"))

    def test_a_partial_launch_receipt_leaves_the_reservation_refundable(self) -> None:
        dump = json.dump
        failures: list[str] = []

        def partial_write(body: dict[str, Any], stream: Any, **kwargs: Any) -> None:
            if body.get("kind") == "launch" and not failures:
                stream.write("{")
                stream.flush()
                failures.append(body["id"])
                raise OSError(errno.ENOSPC, "injected write after receipt open")
            dump(body, stream, **kwargs)

        with mock.patch.object(json, "dump", side_effect=partial_write):
            self.assertEqual(2, self.run_one())
        (event,) = failures
        self.assertEqual([], self.launches)
        self.assertIn("the Codex launch fence could not be persisted", self.output.getvalue())
        study = self.study()
        self.assertFalse((study.receipts / f"launch-{event}.json").exists())
        (call,) = study._state()[2]
        self.assertEqual("charged", call["status"])
        self.assertFalse(call["launch_armed"])
        self.assertEqual(0, self.reconcile(call["id"], "refunded"))
        self.assertEqual(0, study.used())
        self.assertEqual(2, self.run_one(resume=True))
        self.assertEqual(10, len(self.launches))
        self.assertFalse(any(row["retry"] for row in study._state()[2]))

    def test_supervised_fence_and_node_checks_leave_the_spawn_lock_available(self) -> None:
        from compass_runtime import supervise  # noqa: PLC0415 - deferred runtime

        construct = scorer.codex_model
        arm = authority.CodexLedger.arm_launch
        resolve = scorer._codex_optional_manifest
        during: list[tuple[str, bool]] = []

        def fence(ledger: Any, charge: str) -> None:
            during.append(("fence", supervise._LOCK.locked()))
            arm(ledger, charge)

        def lookup(node: str, launcher: str, package: str) -> str | None:
            if during:
                during.append(("lookup", supervise._LOCK.locked()))
            return resolve(node, launcher, package)

        def spawn(*_args: Any, **_kwargs: Any) -> Any:
            (call,) = self.study()._state()[2]
            self.assertIs(call["launch_armed"], True)
            raise KeyboardInterrupt

        with (
            mock.patch.object(authority.CodexLedger, "arm_launch", fence),
            mock.patch.object(scorer, "_codex_optional_manifest", side_effect=lookup),
            mock.patch.object(
                scorer,
                "codex_model",
                side_effect=lambda config, verified, transport, **_kw: construct(
                    config, verified, transport
                ),
            ),
            mock.patch.object(supervise, "_spawn", side_effect=spawn) as attempted,
            self.assertRaises(KeyboardInterrupt),
        ):
            self.run_one()
        attempted.assert_called_once()
        self.assertEqual([("fence", False), ("lookup", False)], during)

    def test_a_person_cannot_swap_the_cli_while_the_launch_fence_lands(self) -> None:
        arm = authority.CodexLedger.arm_launch

        def change_after_fence(ledger: Any, charge: str) -> None:
            arm(ledger, charge)
            self.launcher.write_bytes(self.launcher.read_bytes() + b"// changed while arming")

        with mock.patch.object(authority.CodexLedger, "arm_launch", change_after_fence):
            self.assertEqual(2, self.run_one())
        self.assertEqual([], self.launches)
        call = self.study()._state()[2][-1]
        self.assertIs(call["launch_armed"], True)
        self.assertEqual("charged", call["status"])

    def test_a_person_cannot_redirect_an_immutable_attempt_receipt(self) -> None:
        self.first_batch()
        call = self.study()._state()[2][0]
        receipt = Path(self.study().path + ".results") / (call["id"] + ".json")
        copied = self.home / "copied-result.json"
        copied.write_bytes(receipt.read_bytes())
        receipt.unlink()
        receipt.symlink_to(copied)
        self.assertEqual(2, self.run_one(resume=True))
        self.assertEqual(10, len(self.launches))

    def test_a_person_cannot_overwrite_a_historical_result_with_codex_output(self) -> None:
        protected = self.home / "prior-claude-results.json"
        protected.write_text("earlier result stays fixed")
        self.assertEqual(2, self.run_one(), self.output.getvalue())
        self.assertEqual("earlier result stays fixed", protected.read_text())
        self.summary = str(protected)
        with mock.patch.object(scorer, "CLAUDE_SUMMARY_PATH", str(protected)):
            self.assertEqual(2, self.run_one(resume=True))
        self.assertEqual("earlier result stays fixed", protected.read_text())
        self.assertEqual(10, len(self.launches))

    def test_a_person_does_not_publish_native_paths_or_retain_prompt_files(self) -> None:
        self.first_batch()
        summary = Path(self.summary).read_text()
        self.assertNotIn(str(self.home), summary)
        self.assertNotIn("00000000-0000-4000", summary)
        self.assertNotIn("Please repair", summary)
        self.assertFalse(list(Path(self.config.state_dir).glob("observer-model-*")))
        self.assertFalse((Path(self.config.state_dir) / "codex-qualification-output.txt").exists())

    def test_a_person_cannot_change_model_effort_or_argv_before_approval(self) -> None:
        for field, changed in (("model", "other"), ("effort", "high"), ("argv", ["changed"])):
            before = copy.deepcopy(self.transport[field])
            self.transport[field] = changed
            try:
                with self.assertRaises(authority.LedgerError):
                    scorer.codex_model(
                        self.config, self.verified, self.transport, runner=self.fake_runner
                    )
                self.assertEqual([], self.launches)
            finally:
                self.transport[field] = before

    def test_a_person_needs_a_separate_independent_verifier_for_each_adversary(self) -> None:
        case = self.corpus.cases["cases"][-1]
        review = self.corpus.cases["codex_kind_reviews"][case["id"]]
        review["verified_by"] = review["authored_by"]
        cast("dict[str, Any]", self.corpus.marks)["cases_digest"] = marker.cases_digest(
            dict(self.corpus.cases)
        )
        with self.assertRaises(marker.FreezeError):
            scorer.prepare_codex_requests(self.corpus, self.config, self.transport)
        self.assertEqual([], self.launches)

    def test_a_person_cannot_reuse_a_review_identity_with_surrounding_whitespace(self) -> None:
        case = self.corpus.cases["cases"][-1]
        self.assertEqual("recorded", case["origin"])
        for changes in (
            {"markers": ["marker-a", " marker-a\t"]},
            {"markers": ["marker-a", " \t"]},
            {"reviewed_by": " marker-a\t"},
            {"reviewed_by": " \t"},
            {"authored_by": " author", "verified_by": "author\t"},
            {"verified_by": " \t"},
        ):
            with self.subTest(changes=changes):
                body = copy.deepcopy(dict(self.corpus.cases))
                body["codex_kind_reviews"][case["id"]].update(changes)
                marks = {**self.corpus.marks, "cases_digest": marker.cases_digest(body)}
                corpus = scorer.Corpus(body, marks, json.dumps(marks).encode(), self.corpus.rubric)
                with self.assertRaisesRegex(
                    marker.FreezeError, "codex-independent-source-kind-unconfirmed"
                ):
                    scorer.prepare_codex_requests(corpus, self.config, self.transport)
        self.assertEqual([], self.launches)

    def test_authored_review_and_rubric_match_trimmed_identities(self) -> None:
        body = copy.deepcopy(dict(self.corpus.cases))
        rubric = copy.deepcopy(self.corpus.rubric)
        case = next(c for c in body["cases"] if c["origin"] == "synthesised")
        review = body["codex_kind_reviews"][case["id"]]
        review.update(
            authored_by=f" {case['authored_by']} ", verified_by=f" {case['verified_by']}\t"
        )
        rubric["cases"][case["id"]].update(
            generated_by=f"\t{case['authored_by']}", verified_by=f"{case['verified_by']} "
        )
        marks = {**self.corpus.marks, "cases_digest": marker.cases_digest(body)}
        corpus = scorer.Corpus(body, marks, json.dumps(marks).encode(), rubric)
        self.assertEqual(
            30, len(scorer.prepare_codex_requests(corpus, self.config, self.transport))
        )
        self.assertEqual([], self.launches)

    def test_a_person_cannot_prepare_an_authored_case_with_different_rubric_provenance(
        self,
    ) -> None:
        case = next(c for c in self.corpus.cases["cases"] if c["origin"] == "synthesised")
        for changes in (
            {"origin": "recorded", "generated_by": "", "verified_by": ""},
            {"origin": None},
            {"generated_by": "other-author"},
            {"verified_by": "other-verifier"},
        ):
            with self.subTest(changes=changes):
                rubric = copy.deepcopy(self.corpus.rubric)
                rubric["cases"][case["id"]].update(changes)
                corpus = dataclasses.replace(self.corpus, rubric=rubric)
                with self.assertRaisesRegex(marker.FreezeError, "codex-authored-rubric-differs"):
                    scorer.prepare_codex_requests(corpus, self.config, self.transport)
        self.assertEqual([], self.launches)

    def test_a_person_cannot_review_their_own_kind_or_blind_mark_an_authored_case(self) -> None:
        case = next(c for c in self.corpus.cases["cases"] if c["origin"] == "synthesised")
        for changes in (
            {"reviewed_by": " author "},
            {"markers": [" author ", "marker-b"]},
            {"markers": ["marker-a", " independent-verifier "]},
        ):
            with self.subTest(changes=changes):
                body = copy.deepcopy(dict(self.corpus.cases))
                body["codex_kind_reviews"][case["id"]].update(changes)
                marks = {**self.corpus.marks, "cases_digest": marker.cases_digest(body)}
                corpus = scorer.Corpus(body, marks, json.dumps(marks).encode(), self.corpus.rubric)
                with self.assertRaisesRegex(
                    marker.FreezeError, "codex-independent-source-kind-unconfirmed"
                ):
                    scorer.prepare_codex_requests(corpus, self.config, self.transport)
        self.assertEqual([], self.launches)

    def test_a_reader_can_recover_when_prepare_finds_malformed_codex_cases(self) -> None:
        for cases in (1, [None]):
            corpus = dataclasses.replace(self.corpus, cases={**self.corpus.cases, "cases": cases})
            with (
                self.subTest(cases=cases),
                mock.patch.object(scorer, "_load_corpus", return_value=corpus),
                mock.patch.object(scorer, "verify_codex_binary", return_value=self.verified),
                contextlib.redirect_stdout(io.StringIO()) as printed,
            ):
                self.assertEqual(2, scorer.main(["--prepare-codex", "--producer", "codex"]))
                self.assertIn("Refused: codex-packet-required.", printed.getvalue())
                self.assertIn("Freeze a fresh Codex packet", printed.getvalue())
                self.assertEqual([], self.launches)

    def test_a_reader_knows_to_freeze_and_mark_again_when_a_codex_stamp_changes(self) -> None:
        for stamp in ("old", None):
            body = copy.deepcopy(dict(self.corpus.cases))
            case = body["cases"][0]
            if stamp is None:
                del case["parser"]
            else:
                case["parser"] = stamp
            corpus = dataclasses.replace(self.corpus, cases=body)
            with (
                self.subTest(stamp=stamp),
                mock.patch.object(scorer, "_load_corpus", return_value=corpus),
                mock.patch.object(scorer, "verify_codex_binary", return_value=self.verified),
                contextlib.redirect_stdout(io.StringIO()) as printed,
            ):
                self.assertEqual(2, scorer.main(["--prepare-codex", "--producer", "codex"]))
                advice = "Freeze a fresh packet on merged main and mark it again."
                self.assertIn(advice, printed.getvalue())
                self.assertIn(advice, " ".join(scorer.parser_mismatch(corpus)))
        self.assertEqual([], self.launches)

    def test_a_person_can_prepare_at_the_cli_without_claude_or_a_producer_launch(self) -> None:
        with (
            mock.patch.object(scorer, "_load_corpus", return_value=self.corpus),
            mock.patch.object(scorer, "verify_codex_binary", return_value=self.verified),
            mock.patch.object(
                scorer, "verify_claude_binary", side_effect=AssertionError("Claude was inspected")
            ),
            mock.patch.object(scorer, "CLAUDE_VERSIONS_ROOTS", ()),
            contextlib.redirect_stdout(io.StringIO()) as printed,
        ):
            self.assertEqual(0, scorer.main(["--prepare-codex", "--producer", "codex"]))
        self.assertIn('"exposures"', printed.getvalue())
        self.assertNotIn("Please repair", printed.getvalue())
        self.assertEqual([], self.launches)
        self.assertEqual(0, self.study().used())

    def test_a_person_can_approve_one_cli_batch_without_any_claude_prerequisite(self) -> None:
        construct = scorer.codex_model
        with (
            mock.patch.object(scorer, "_load_corpus", return_value=self.corpus),
            mock.patch.object(scorer, "verify_codex_binary", return_value=self.verified),
            mock.patch.object(
                scorer, "verify_claude_binary", side_effect=AssertionError("Claude was inspected")
            ),
            mock.patch.object(scorer, "CLAUDE_VERSIONS_ROOTS", ()),
            mock.patch.object(marker, "CLAUDE_PROJECTS_ROOT", None),
            mock.patch.object(marker, "STORE_HOME", None),
            mock.patch.object(authority, "LEDGER_PATH", None),
            mock.patch.object(
                scorer,
                "codex_model",
                side_effect=lambda config, verified, transport: construct(
                    config, verified, transport, runner=self.fake_runner
                ),
            ),
            mock.patch("builtins.input", return_value="approve"),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(
                2, scorer.main(["--score", "--producer", "codex", "--out", self.summary])
            )
        self.assertEqual(10, len(self.launches))
        self.assertEqual(10, self.study().used())

    def test_a_person_cannot_prepare_cases_with_an_unscored_required_expectation(self) -> None:
        case = self.corpus.cases["cases"][0]
        self.corpus.rubric["cases"][case["id"]]["expect"].pop("goal")
        with self.assertRaises(marker.FreezeError):
            scorer.prepare_codex_requests(self.corpus, self.config, self.transport)
        self.assertEqual([], self.launches)

    def test_a_person_keeps_the_production_output_and_spawn_guards(self) -> None:
        from compass_runtime import model_runners, supervise  # noqa: PLC0415 - deferred runtime

        def supervised(argv: list[str], **kwargs: Any) -> Any:
            self.assertEqual(
                (
                    self.transport["argv"][
                        self.transport["argv"].index("--output-last-message") + 1
                    ],
                    model_runners.OUTPUT_FILE_LIMIT_BYTES,
                ),
                kwargs["output_limit"],
            )
            kwargs["prepare_spawn"]()
            return self.fake_runner(argv, **kwargs)

        construct = scorer.codex_model
        with (
            mock.patch.object(supervise, "run", side_effect=supervised),
            mock.patch.object(
                scorer,
                "codex_model",
                side_effect=lambda config, verified, transport, **_kw: construct(
                    config, verified, transport
                ),
            ),
        ):
            self.assertEqual(2, self.run_one())
        self.assertEqual(10, len(self.launches))

    def test_a_person_cannot_continue_a_changed_or_pending_checkpoint(self) -> None:
        self.first_batch()
        path = Path(self.results)
        before = json.loads(path.read_text())
        for field, value in (
            ("binding", {}),
            ("inputs_digest", "0" * 64),
            ("marks_digest", "0" * 64),
            ("calls", []),
            ("pending", "unreconciled"),
            ("records_digest", "0" * 64),
        ):
            with self.subTest(field=field):
                changed = copy.deepcopy(before)
                changed[field] = value
                path.write_text(json.dumps(changed))
                self.assertEqual(2, self.run_one(resume=True))
                self.assertEqual(10, len(self.launches))
        path.write_text(json.dumps(before))

    def test_a_person_cannot_resume_after_an_earlier_attempt_record_changes(self) -> None:
        self.first_batch()
        call = self.study()._state()[2][0]
        receipt = Path(self.study().path + ".results") / (call["id"] + ".json")
        before = json.loads(receipt.read_text())
        before["cutoff"] = "rewritten synthetic explanation"
        receipt.write_text(json.dumps(before))
        self.assertEqual(2, self.run_one(resume=True))
        self.assertEqual(10, len(self.launches))

    def test_a_person_cannot_admit_omitted_native_checks_or_a_historical_packet(self) -> None:
        case = self.corpus.cases["cases"][0]
        case["producer_facts"] = [
            f for f in case["producer_facts"] if f.get("type") != "tool_report"
        ]
        self.corpus.cases["codex_kind_reviews"][case["id"]]["case_digest"] = authority.digest(case)
        cast("dict[str, Any]", self.corpus.marks)["cases_digest"] = marker.cases_digest(
            dict(self.corpus.cases)
        )
        with self.assertRaises(marker.FreezeError):
            scorer._codex_cases(self.corpus, self.config)
        cast("dict[str, Any]", self.corpus.cases)["v"] = 5
        with self.assertRaises(marker.FreezeError):
            scorer._codex_cases(self.corpus, self.config)

    def test_a_person_cannot_inherit_a_fallback_producer(self) -> None:
        from compass_runtime import reading_route  # noqa: PLC0415 - deferred runtime

        route = dict(scorer._codex_route(self.config, self.verified))
        route["fallback"] = True
        with (
            mock.patch.object(reading_route, "resolve", return_value=route),
            self.assertRaises(scorer.BinaryError),
        ):
            scorer._codex_route(self.config, self.verified)
        self.assertEqual([], self.launches)

    def test_a_person_receives_a_native_reply_even_when_its_writer_replaces_the_output(
        self,
    ) -> None:
        original = self.fake_runner

        def atomic(argv: list[str], **kwargs: Any) -> Any:
            result = original(argv, **kwargs)
            output = Path(argv[argv.index("--output-last-message") + 1])
            other = output.with_suffix(".replacement")
            other.write_bytes(output.read_bytes())
            other.replace(output)
            return result

        construct = scorer.codex_model
        with mock.patch.object(
            scorer,
            "codex_model",
            side_effect=lambda config, verified, transport, **_kw: construct(
                config, verified, transport, runner=atomic
            ),
        ):
            self.assertEqual(2, self.run_one())
        self.assertEqual("usable", self.study()._state()[2][0]["status"])

    def test_a_person_cannot_attach_a_different_model_binding_to_a_real_request(self) -> None:
        self.binding["effort"] = "high"
        self.assertEqual(2, self.run_one())
        self.assertEqual([], self.launches)

    def test_a_person_cannot_redirect_the_attempt_directory(self) -> None:
        target = self.home / "other-results"
        target.mkdir(mode=0o700)
        Path(self.study().path + ".results").symlink_to(target, target_is_directory=True)
        self.assertEqual(2, self.run_one())
        self.assertEqual([], self.launches)

    def test_a_person_retains_a_charged_protection_failure_without_retrying(self) -> None:
        from compass_runtime import model_runners  # noqa: PLC0415 - deferred runtime

        with mock.patch.object(model_runners, "OUTPUT_FILE_LIMIT_BYTES", 100):
            self.assertEqual(2, self.run_one())
            self.assertEqual("protection-failed", self.study()._state()[2][0]["status"])
            self.assertEqual(2, self.run_one(resume=True))
        self.assertEqual(1, len(self.launches))


if __name__ == "__main__":
    unittest.main()
