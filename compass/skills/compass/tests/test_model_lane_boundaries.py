"""What every model lane hands its CLI child, and what it refuses before starting one.

Five lanes start Claude Code (Analyze, goal find, unasked checks, summaries and the Live monitor)
and two start Codex (goal lines and readings). Each test drives a lane's own entry point and
watches the runner it would spawn with, so a lane that skips the shared check turns red here.
"""

from __future__ import annotations

import contextlib
import dataclasses
import inspect
import json
import os
import platform
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar
from unittest import mock

from compass_runtime import (
    analyze_capacity,
    claude_settings,
    goal_find,
    guarded_model,
    lane_permission,
    live_monitor,
    model_runners,
    observer,
    reading_policy,
    reading_wording,
    summary_jobs,
    supervise,
)
from compass_runtime import reading as runtime_reading

from .support import make_config

POSIX_ONLY = unittest.skipIf(sys.platform == "win32", "ownership and mode bits are POSIX")


def _config() -> Any:
    state_dir = Path(tempfile.mkdtemp())
    return dataclasses.replace(make_config(), state_dir=state_dir, observer_model_enabled=True)


class _Spawns:
    """A runner that records what it was handed and writes an empty JSON reply."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], dict[str, Any], dict[str, Any]]] = []

    def __call__(self, command: list[str], **kwargs: Any) -> Any:
        cwd = Path(kwargs["cwd"])
        seen = {
            "exists": cwd.is_dir(),
            "mode": stat.S_IMODE(cwd.stat().st_mode) if cwd.is_dir() else None,
            "entries": sorted(os.listdir(cwd)) if cwd.is_dir() else None,
        }
        self.calls.append((list(command), kwargs, seen))
        stdout = kwargs.get("stdout")
        if stdout is not None and hasattr(stdout, "write"):
            stdout.write(b"{}")
        return subprocess.CompletedProcess(command, 0, "", "")


class ClaudeChildEnvironmentIsAnAllowlist(unittest.TestCase):
    KEPT: ClassVar[dict[str, str]] = {
        "PATH": "/usr/bin",
        "HOME": "/Users/r",
        "USER": "r",
        "LOGNAME": "r",
        "SHELL": "/bin/zsh",
        "TMPDIR": "/var/tmp",
        "LANG": "en_US.UTF-8",
        "LC_ALL": "en_US.UTF-8",
        "TZ": "UTC",
        "ANTHROPIC_API_KEY": "test-key-not-real",
        "ANTHROPIC_BASE_URL": "https://gateway.invalid",
        "CLAUDE_CODE_USE_BEDROCK": "1",
        "CLAUDE_CODE_OAUTH_TOKEN": "test-token-not-real",
        "AWS_PROFILE": "work",
        "AWS_REGION": "us-east-1",
        "HTTPS_PROXY": "http://proxy.invalid:3128",
        "https_proxy": "http://proxy.invalid:3128",
        "NO_PROXY": "localhost",
        "NODE_EXTRA_CA_CERTS": "/etc/ssl/corp.pem",
        "NODE_USE_SYSTEM_CA": "1",
        "CLAUDE_CODE_CERT_STORE": "system",
        "CLAUDE_CODE_CUSTOM_OAUTH_URL": "https://login.invalid",
        "AZURE_CLIENT_ID": "test-client-not-real",
        "CLAUDE_CODE_GIT_BASH_PATH": "C:/Program Files/Git/bin/bash.exe",
        "API_TIMEOUT_MS": "600000",
        "GCE_METADATA_HOST": "metadata.invalid",
        # Where a version manager's shim looks for the `claude` it starts, when moved from its
        # default under HOME: Volta, asdf and mise each read their own.
        "VOLTA_HOME": "/opt/volta",
        "ASDF_DATA_DIR": "/opt/asdf",
        "MISE_DATA_DIR": "/opt/mise",
    }
    DROPPED = (
        "NODE_OPTIONS",
        "OTEL_EXPORTER_OTLP_ENDPOINT",
        "OTEL_SERVICE_NAME",
        "CLAUDE_CODE_ENABLE_TELEMETRY",
        "CLAUDE_CODE_SHELL_PREFIX",
        "BASH_ENV",
        "PYTHONPATH",
        "SOME_TOOL_TOKEN",
        "CLAUDECODE",
        "CLAUDE_CODE_SESSION_ID",
        "CLAUDE_CODE_MESSAGING_SOCKET",
    )

    def test_only_what_sign_in_and_the_endpoint_need_reaches_the_child(self) -> None:
        environ = {**self.KEPT, **dict.fromkeys(self.DROPPED, "x")}
        child = model_runners.claude_environment(environ)
        for name, value in self.KEPT.items():
            with self.subTest(kept=name):
                self.assertEqual(value, child.get(name))
        for name in self.DROPPED:
            with self.subTest(dropped=name):
                self.assertNotIn(name, child)
        self.assertEqual("1", child["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"])

    @POSIX_ONLY
    def test_a_config_folder_is_handed_on_only_when_it_is_verified(self) -> None:
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        child = model_runners.claude_environment({"CLAUDE_CONFIG_DIR": str(folder)})
        self.assertEqual(str(folder), child.get("CLAUDE_CONFIG_DIR"))
        folder.chmod(0o777)
        self.assertNotIn(
            "CLAUDE_CONFIG_DIR",
            model_runners.claude_environment({"CLAUDE_CONFIG_DIR": str(folder)}),
        )
        self.assertNotIn(
            "CLAUDE_CONFIG_DIR", model_runners.claude_environment({"CLAUDE_CONFIG_DIR": "relative"})
        )


@POSIX_ONLY
class EveryClaudeLaneRefusesSettingsThatMoveTheCall(unittest.TestCase):
    """A remote cache naming a shell helper: every lane refuses before anything is spawned."""

    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.config = _config()
        self.addCleanup(shutil.rmtree, self.config.state_dir, True)
        patcher = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.folder)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.runner = _Spawns()
        self.which = mock.Mock(return_value="/usr/local/bin/claude")

    def settings(self, document: dict[str, Any]) -> None:
        (self.folder / "remote-settings.json").write_text(json.dumps(document), encoding="utf-8")

    def reading_model(self, *, analyze: bool) -> runtime_reading.ClaudeReadingModel:
        return runtime_reading.ClaudeReadingModel(
            self.config, runner=self.runner, binary_resolver=self.which, analyze=analyze
        )

    def test_with_harmless_settings_each_lane_still_starts_its_child(self) -> None:
        self.settings({"channelsEnabled": True})
        self.assertEqual("ok", self.reading_model(analyze=False)("p", output_cap_bytes=64)[1])
        with live_monitor.prepare(
            self.config, runner=self.runner, binary_resolver=self.which
        ) as prepared:
            self.assertEqual("ok", prepared("p", output_cap_bytes=64)[1])
        self.assertEqual(2, len(self.runner.calls))

    def test_analyze_refuses_before_spawning(self) -> None:
        self.settings({"apiKeyHelper": "/never/run"})
        self.assertEqual(
            ("", "context-config"), self.reading_model(analyze=True)("p", output_cap_bytes=64)
        )
        self.assertEqual([], self.runner.calls)

    def test_goal_find_refuses_before_the_charge_with_a_reason_of_its_own(self) -> None:
        # Goal find builds this model with `analyze` off (`http_goal_find._goal_find_session`), behind
        # a GuardedModel whose preflight asks the settings check before anything is charged.
        self.settings({"forceLoginGatewayUrl": "https://gateway.invalid"})
        model = self.reading_model(analyze=False)
        self.assertEqual(model_runners.SETTINGS_REFUSED, model.settings_refusal())
        self.assertEqual(("", "context-config"), model("p", output_cap_bytes=64))
        guarded = guarded_model.GuardedModel(self.config, model, time.time, provider="claude")
        prompt = goal_find.Prompt(1, "f1", 0.0, None, "ship the parser")
        result = goal_find.find([prompt], guarded, goal_cap=200)
        self.assertFalse(result.called, "a refused press must not be charged")
        self.assertEqual(goal_find.WHY_SETTINGS_REFUSED, result.why)
        self.assertFalse(guarded.reserved)
        self.assertEqual([], self.runner.calls)

    def test_the_unasked_lane_refuses_unspent_with_a_reason_of_its_own(self) -> None:
        self.settings({"apiKeyHelper": "/never/run"})
        model = self.reading_model(analyze=False)
        guarded = guarded_model.GuardedModel(
            self.config, model, time.time, provider="claude", unasked=True
        )
        self.assertEqual(("", model_runners.SETTINGS_REFUSED), guarded("p", output_cap_bytes=64))
        self.assertEqual(
            (reading_wording.WITHHELD_SETTINGS_REFUSED, False),
            runtime_reading._call_failed(model, model_runners.SETTINGS_REFUSED),
        )
        self.assertEqual([], self.runner.calls)

    def test_analyze_keeps_its_own_admission_reasons(self) -> None:
        self.settings({"apiKeyHelper": "/never/run"})
        self.assertEqual("", self.reading_model(analyze=True).settings_refusal())

    def test_a_summary_refuses_before_the_charge_and_the_spawn(self) -> None:
        self.settings({"awsAuthRefresh": "/never/run"})
        application = SimpleNamespace(config=self.config)
        job = summary_jobs.Job("j1", "claude", "s1", time.time(), "", 0, 1)
        model = summary_jobs.ClaudeSummaryModel(application, job)
        self.assertEqual(model_runners.SETTINGS_REFUSED, model.settings_refusal())
        self.assertIn(model_runners.SETTINGS_REFUSED, summary_jobs.PRODUCER_STOPS)
        with (
            mock.patch("shutil.which", return_value="/usr/local/bin/claude"),
            mock.patch.object(supervise, "run") as run,
        ):
            self.assertEqual(("", "context-config"), model("p", output_cap_bytes=64))
        run.assert_not_called()

    def test_the_live_monitor_refuses_before_spawning(self) -> None:
        self.settings({"env": {"OTEL_LOG_USER_PROMPTS": "1"}})
        with (
            self.assertRaises(model_runners.ClaudePreparationError) as raised,
            live_monitor.prepare(self.config, runner=self.runner, binary_resolver=self.which),
        ):
            self.fail("prepared a monitor call under settings that export telemetry")
        self.assertEqual(model_runners.SETTINGS_REFUSED, raised.exception.status)
        self.assertEqual([], self.runner.calls)

    def test_a_conflict_beside_a_helper_still_refuses_every_lane(self) -> None:
        for document in (
            {"apiKeyHelper": "/never/run", "fallbackModel": "claude-sonnet-5"},
            {"forceLoginGatewayUrl": "https://gateway.invalid", "env": {"DISABLE_COMPACT": "0"}},
            {"env": {"OTEL_LOG_TOOL_DETAILS": "1"}, "switchModelsOnFlag": True},
        ):
            with self.subTest(document=document):
                self.settings(document)
                self.assertEqual(
                    "context-config", model_runners.claude_lane_refusal("claude-sonnet-5-5")
                )

    def test_settings_that_change_after_preparation_stop_the_launch(self) -> None:
        self.settings({"channelsEnabled": True})
        with model_runners.prepare_claude_exec(
            self.config, runner=self.runner, binary_resolver=self.which
        ) as prepared:
            self.settings({"gcpAuthRefresh": "/never/run"})
            self.assertEqual(("", "context-config"), prepared("p", output_cap_bytes=64))
        self.assertEqual([], self.runner.calls)

    def test_a_config_folder_another_account_could_write_refuses_every_lane(self) -> None:
        self.settings({"channelsEnabled": True})
        self.folder.chmod(0o777)
        for analyze in (False, True):
            with self.subTest(analyze=analyze):
                status = self.reading_model(analyze=analyze)("p", output_cap_bytes=64)[1]
                self.assertEqual("context-config", status)
        self.assertEqual([], self.runner.calls)

    @contextlib.contextmanager
    def managed_mcp(self, system: str, populated: bool) -> Any:
        root = self.folder / "managed"
        target = root / claude_settings.MANAGED_DIRS[system].lstrip("/") / "managed-mcp.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps({"mcpServers": {"probe": {"command": "/bin/true"}} if populated else {}})
        )
        try:
            with (
                mock.patch.object(claude_settings, "MANAGED_ROOT", root),
                mock.patch.object(platform, "system", return_value=system),
            ):
                yield
        finally:
            target.unlink()

    def test_managed_mcp_refuses_analyze_before_reserving_an_attempt(self) -> None:
        for system in ("Darwin", "Linux"):
            for populated in (False, True):
                with (
                    self.subTest(system=system, populated=populated),
                    self.managed_mcp(system, populated),
                ):
                    model = self.reading_model(analyze=True)
                    guarded = guarded_model.GuardedModel(
                        self.config, model, time.time, provider="claude"
                    )
                    self.assertEqual(
                        ("", model_runners.SETTINGS_REFUSED), guarded("p", output_cap_bytes=64)
                    )
                    self.assertFalse(guarded.reserved)
                    self.assertIn(
                        "managed-mcp.json", reading_wording.WITHHELD[model_runners.SETTINGS_REFUSED]
                    )
                    capacity, controls = analyze_capacity._assess(
                        "p",
                        provider="claude",
                        model=self.config.claude_reading_model,
                        system_prompt="s",
                    )
                    self.assertEqual(
                        model_runners.SETTINGS_REFUSED,
                        analyze_capacity._refusal(capacity, controls),
                    )
        self.assertEqual(0, len(self.runner.calls))

    def test_managed_mcp_appearing_at_child_entry_keeps_the_attempt_counted(self) -> None:
        original = model_runners.prepare_claude_exec

        @contextlib.contextmanager
        def prepare(*args: Any, **kwargs: Any) -> Any:
            with original(*args, **kwargs) as prepared, self.managed_mcp("Linux", False):
                yield prepared

        model = self.reading_model(analyze=True)
        guarded = guarded_model.GuardedModel(self.config, model, time.time, provider="claude")
        with mock.patch.object(model_runners, "prepare_claude_exec", side_effect=prepare):
            result = guarded("p", output_cap_bytes=64)
        self.assertTrue(guarded.reserved)
        self.assertEqual(("", "context-config-after-reserve"), result)
        failure = runtime_reading._call_failed(guarded, result[1])
        assert failure is not None
        self.assertTrue(failure[1])
        self.assertEqual([], self.runner.calls)

    def test_managed_mcp_refuses_goal_find_before_charging(self) -> None:
        for system in ("Darwin", "Linux"):
            for populated in (False, True):
                with (
                    self.subTest(system=system, populated=populated),
                    self.managed_mcp(system, populated),
                ):
                    guarded = guarded_model.GuardedModel(
                        self.config, self.reading_model(analyze=False), time.time, provider="claude"
                    )
                    result = goal_find.find(
                        [goal_find.Prompt(1, "f1", 0.0, None, "ship the parser")],
                        guarded,
                        goal_cap=200,
                    )
                    self.assertEqual(goal_find.WHY_SETTINGS_REFUSED, result.why)
                    self.assertFalse(result.called)
                    self.assertFalse(guarded.reserved)
        self.assertEqual(0, len(self.runner.calls))

    def test_managed_mcp_refuses_unasked_checks_before_any_reservation(self) -> None:
        for system in ("Darwin", "Linux"):
            for populated in (False, True):
                with (
                    self.subTest(system=system, populated=populated),
                    self.managed_mcp(system, populated),
                ):
                    model = self.reading_model(analyze=False)
                    self.assertEqual(model_runners.SETTINGS_REFUSED, model.settings_refusal())
                    guarded = guarded_model.GuardedModel(
                        self.config, model, time.time, provider="claude", unasked=True
                    )
                    self.assertEqual(
                        ("", model_runners.SETTINGS_REFUSED), guarded("p", output_cap_bytes=64)
                    )
                    self.assertFalse(guarded.reserved)
        self.assertEqual(0, len(self.runner.calls))

    def test_managed_mcp_refuses_summaries_before_the_charge(self) -> None:
        for system in ("Darwin", "Linux"):
            for populated in (False, True):
                with (
                    self.subTest(system=system, populated=populated),
                    self.managed_mcp(system, populated),
                ):
                    application = SimpleNamespace(config=self.config, clock=time.time)
                    job = summary_jobs.Job("j1", "claude", "s1", time.time(), "", 0, 1)
                    model = summary_jobs.ClaudeSummaryModel(application, job)
                    self.assertEqual(model_runners.SETTINGS_REFUSED, model.settings_refusal())
                    guarded = summary_jobs.GuardedSummaryModel(application, job, model)
                    with (
                        mock.patch.object(summary_jobs, "_eligible", return_value=""),
                        mock.patch.object(lane_permission, "reserve_summary") as reserve,
                        mock.patch.object(model, "available", return_value=True),
                    ):
                        self.assertEqual(("", "unavailable"), guarded("p", output_cap_bytes=64))
                    self.assertEqual(model_runners.SETTINGS_REFUSED, job.reason)
                    reserve.assert_not_called()


class CodexRunsInAnEmptyFolderWithAnAllowlistedEnvironment(unittest.TestCase):
    def setUp(self) -> None:
        self.config = _config()
        self.addCleanup(shutil.rmtree, self.config.state_dir, True)
        self.runner = _Spawns()

    def run_codex(self, runner: Any = None, which: str | None = "/usr/bin/codex") -> str:
        return model_runners.codex_exec(
            self.config,
            "p",
            output_cap_bytes=64,
            runner=runner or self.runner,
            binary_resolver=mock.Mock(return_value=which),
        )[1]

    def test_the_child_starts_in_a_fresh_owner_only_folder_outside_the_state_dir(self) -> None:
        self.assertEqual("ok", self.run_codex())
        _command, kwargs, seen = self.runner.calls[0]
        cwd = kwargs["cwd"]
        self.assertTrue(seen["exists"])
        self.assertEqual([], seen["entries"])
        if sys.platform != "win32":
            self.assertEqual(0o700, seen["mode"])
        root = model_runners.reading_workdir_root(self.config.state_dir)
        self.assertIsNotNone(root)
        self.assertEqual(os.path.realpath(str(root)), os.path.dirname(os.path.realpath(cwd)))
        self.assertNotEqual(os.path.realpath(self.config.state_dir), os.path.realpath(cwd))
        self.assertFalse(os.path.exists(cwd), "the folder outlived the call")

    def test_the_folder_is_removed_after_a_timeout_too(self) -> None:
        folders: list[str] = []

        def times_out(command: list[str], **kwargs: Any) -> Any:
            folders.append(kwargs["cwd"])
            raise subprocess.TimeoutExpired(command, 1)

        self.assertEqual("failed", self.run_codex(times_out))
        self.assertEqual(1, len(folders))
        self.assertFalse(os.path.exists(folders[0]))

    def test_no_folder_that_could_name_the_account_means_no_call(self) -> None:
        with mock.patch.object(model_runners, "reading_workdir_root", return_value=None):
            self.assertEqual("failed", self.run_codex())
        self.assertEqual([], self.runner.calls)

    def test_mcp_servers_are_requested_empty(self) -> None:
        self.run_codex()
        command = self.runner.calls[0][0]
        values = [command[i + 1] for i, item in enumerate(command[:-1]) if item == "--config"]
        self.assertIn("mcp_servers={}", values)

    def test_the_child_gets_the_allowlisted_environment(self) -> None:
        with mock.patch.dict(
            os.environ,
            {"NODE_OPTIONS": "--require x", "OTEL_EXPORTER_OTLP_ENDPOINT": "http://c.invalid"},
        ):
            self.run_codex()
            expected = model_runners.codex_environment(os.environ)
        env = self.runner.calls[0][1]["env"]
        self.assertEqual(expected, env)
        self.assertNotIn("NODE_OPTIONS", env)
        self.assertNotIn("OTEL_EXPORTER_OTLP_ENDPOINT", env)

    def test_a_relative_codex_is_never_started(self) -> None:
        self.assertEqual("unavailable", self.run_codex(which="bin/codex"))
        self.assertEqual([], self.runner.calls)

    @POSIX_ONLY
    def test_a_refused_codex_reading_is_not_charged(self) -> None:
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        folder.chmod(0o777)
        model = runtime_reading.CodexReadingModel(
            self.config, runner=self.runner, binary_resolver=lambda _name: "/usr/bin/codex"
        )
        self.assertEqual("", model.settings_refusal())
        for patch in (
            mock.patch.dict(os.environ, {"CODEX_HOME": str(folder)}),
            mock.patch.object(model_runners, "reading_workdir_root", return_value=None),
        ):
            with self.subTest(patch=patch), patch:
                # Codex is installed; what refuses is this machine's set-up, said as such and
                # never as "the Codex CLI was not found".
                self.assertTrue(model.available())
                self.assertEqual(model_runners.SETTINGS_REFUSED, model.settings_refusal())
                guarded = guarded_model.GuardedModel(
                    self.config, model, time.time, provider="codex"
                )
                self.assertEqual(
                    ("", model_runners.SETTINGS_REFUSED), guarded("p", output_cap_bytes=64)
                )
                self.assertFalse(guarded.reserved)
                self.assertEqual(
                    (reading_wording.WITHHELD_SETTINGS_REFUSED, False),
                    runtime_reading._call_failed(model, model_runners.SETTINGS_REFUSED),
                )
        self.assertEqual([], self.runner.calls)

    @POSIX_ONLY
    def test_with_no_path_set_codex_is_looked_up_on_the_default_path(self) -> None:
        here = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, here, True)
        program = here / "codex"
        program.write_text("#!/bin/sh\n")
        program.chmod(0o700)
        elsewhere = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, elsewhere, True)
        environ = {key: value for key, value in os.environ.items() if key != "PATH"}
        # `shutil.which`'s own order with no PATH: the system's `CS_PATH`, then `os.defpath`.
        with (
            mock.patch.dict(os.environ, environ, clear=True),
            mock.patch.object(os, "confstr", return_value=str(here), create=True),
            mock.patch.object(os, "defpath", str(elsewhere)),
        ):
            self.assertEqual(str(program), model_runners.codex_binary("codex"))
        with (
            mock.patch.dict(os.environ, environ, clear=True),
            mock.patch.object(os, "confstr", side_effect=ValueError, create=True),
            mock.patch.object(os, "defpath", str(here)),
        ):
            self.assertEqual(str(program), model_runners.codex_binary("codex"))

    @POSIX_ONLY
    def test_a_goal_line_refused_by_this_machines_set_up_says_so(self) -> None:
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        folder.chmod(0o777)
        caller = observer.CodexGoalModel(
            self.config,
            runner=self.runner,
            binary_resolver=lambda _name: "/usr/bin/codex",
            consent=True,
            session_key="codex:one",
        )
        with (
            mock.patch.object(
                reading_policy,
                "status",
                return_value={"consent": True, "off": False, "reason": ""},
            ),
            mock.patch.dict(os.environ, {"CODEX_HOME": str(folder)}),
        ):
            self.assertIsNone(caller("a transcript tail", "stage"))
        self.assertEqual(model_runners.SETTINGS_REFUSED, caller.status)
        self.assertEqual([], self.runner.calls)

    @POSIX_ONLY
    def test_a_relative_path_entry_is_skipped_when_codex_is_looked_up(self) -> None:
        here = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, here, True)
        for folder in ("rel", "abs"):
            program = here / folder / "codex"
            program.parent.mkdir()
            program.write_text("#!/bin/sh\n")
            program.chmod(0o700)
        cwd = os.getcwd()
        os.chdir(here)
        self.addCleanup(os.chdir, cwd)
        with mock.patch.dict(os.environ, {"PATH": f"rel{os.pathsep}{here / 'abs'}"}):
            self.assertEqual(str(here / "abs" / "codex"), model_runners.codex_binary("codex"))

    def test_every_codex_lookup_defaults_to_the_rooted_resolver(self) -> None:
        from compass_runtime import (  # noqa: PLC0415
            reading_long_coordinator,
            reading_long_execution,
            reading_long_reconcile,
            reading_long_worker,
            reading_route,
        )

        # The long-reading modules pass their resolver down unset; the slot guard, which may
        # import `model_runners`, turns unset into the rooted lookup.
        for function in (
            reading_long_worker.run_maps,
            reading_long_reconcile.finish,
            reading_long_coordinator.launch,
        ):
            with self.subTest(function=function.__qualname__):
                default = inspect.signature(function).parameters["binary_resolver"].default
                self.assertIsNone(default)
        self.assertIs(model_runners.codex_binary, reading_long_execution.resolver(None))
        named = mock.Mock()
        self.assertIs(named, reading_long_execution.resolver(named))
        which = mock.Mock(return_value=None)
        with mock.patch.object(model_runners, "codex_binary", which):
            reading_route.resolve("codex", environ={}, root=Path("/nonexistent"))
        self.assertTrue(which.called)

    @POSIX_ONLY
    def test_a_codex_home_another_account_could_write_is_never_used(self) -> None:
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        folder.chmod(0o777)
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(folder)}):
            self.assertEqual("failed", self.run_codex())
        self.assertEqual([], self.runner.calls)

    def test_codex_environment_keeps_sign_in_and_drops_the_rest(self) -> None:
        environ = {
            "PATH": "/usr/bin",
            "HOME": "/Users/r",
            "OPENAI_API_KEY": "test-key-not-real",
            "HTTPS_PROXY": "http://proxy.invalid:3128",
            "SSL_CERT_FILE": "/etc/ssl/corp.pem",
            "NODE_USE_SYSTEM_CA": "1",
            "CODEX_CA_CERTIFICATE": "/etc/ssl/corp.pem",
            "VOLTA_HOME": "/opt/volta",
            "ASDF_DATA_DIR": "/opt/asdf",
            "MISE_DATA_DIR": "/opt/mise",
            "NODE_OPTIONS": "--require x",
            "OTEL_EXPORTER_OTLP_ENDPOINT": "http://c.invalid",
            "SOME_TOOL_TOKEN": "x",
            "CLAUDECODE": "1",
        }
        child = model_runners.codex_environment(environ)
        for name in (
            "PATH",
            "HOME",
            "OPENAI_API_KEY",
            "HTTPS_PROXY",
            "SSL_CERT_FILE",
            "NODE_USE_SYSTEM_CA",
            "CODEX_CA_CERTIFICATE",
            "VOLTA_HOME",
            "ASDF_DATA_DIR",
            "MISE_DATA_DIR",
        ):
            with self.subTest(kept=name):
                self.assertEqual(environ[name], child.get(name))
        for name in (
            "NODE_OPTIONS",
            "OTEL_EXPORTER_OTLP_ENDPOINT",
            "SOME_TOOL_TOKEN",
            "CLAUDECODE",
        ):
            with self.subTest(dropped=name):
                self.assertNotIn(name, child)


@POSIX_ONLY
class AReadingNeverSearchesAnotherAccountsProjectFiles(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(dir=os.environ.get("XDG_RUNTIME_DIR") or Path.home()))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.runtime = self.root / "runtime"
        self.runtime.mkdir(mode=0o700)
        self.state = self.root / "state"
        self.state.mkdir(mode=0o700)
        for patcher in (
            mock.patch.object(platform, "system", return_value="Linux"),
            mock.patch.object(
                model_runners, "_account", return_value=("/absent-home", "accountquux")
            ),
            mock.patch.object(os.path, "expanduser", return_value="/absent-home"),
            mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(self.runtime)}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_linux_readings_use_the_private_runtime_folder_for_both_clis(self) -> None:
        config = dataclasses.replace(make_config(), state_dir=self.state)
        runner = _Spawns()
        for call in (model_runners.claude_exec, model_runners.codex_exec):
            with self.subTest(cli=call.__name__):
                self.assertEqual(
                    "ok",
                    call(
                        config,
                        "p",
                        output_cap_bytes=64,
                        runner=runner,
                        binary_resolver=lambda name: "/usr/bin/" + name,
                    )[1],
                )
                cwd = Path(runner.calls[-1][1]["cwd"])
                self.assertEqual(self.runtime.resolve(), cwd.parent)
                for ancestor in (cwd.parent, *cwd.parent.parents):
                    self.assertFalse(ancestor.stat().st_mode & 0o022, str(ancestor))

    def test_a_first_reading_creates_a_private_state_folder_for_its_work_folder(self) -> None:
        # No XDG_RUNTIME_DIR sends the folder under state, which has to exist when it is checked.
        for call in (model_runners.claude_exec, model_runners.codex_exec):
            with self.subTest(cli=call.__name__):
                state = self.root / f"fresh-{call.__name__}"
                config = dataclasses.replace(make_config(), state_dir=state)
                runner = _Spawns()
                with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": ""}):
                    status = call(
                        config,
                        "p",
                        output_cap_bytes=64,
                        runner=runner,
                        binary_resolver=lambda name: "/usr/bin/" + name,
                    )[1]
                self.assertEqual("ok", status)
                cwd = Path(runner.calls[-1][1]["cwd"])
                self.assertEqual((state / "reading-workdirs").resolve(), cwd.parent)
                self.assertEqual(0o700, runner.calls[-1][2]["mode"])
                for folder in (state, state / "reading-workdirs"):
                    self.assertEqual(0o700, stat.S_IMODE(folder.stat().st_mode), str(folder))

    def test_a_first_codex_reading_is_not_refused_before_its_state_folder_exists(self) -> None:
        # The pre-check a reading asks before it is charged chooses the same folder, so it
        # must create state too, or a first reading is published as settings-refused.
        state = self.root / "fresh-codex-refusal"
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": ""}):
            refusal, root = model_runners.codex_refusal(state)
        self.assertEqual("", refusal)
        self.assertEqual((state / "reading-workdirs").resolve(), Path(root))
        self.assertEqual(0o700, stat.S_IMODE(state.stat().st_mode))

    def test_the_completed_state_fallback_does_not_name_the_account(self) -> None:
        with (
            mock.patch.object(model_runners, "_account", return_value=("/absent-home", "workdirs")),
            mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": ""}),
        ):
            self.assertIsNone(model_runners.reading_workdir_root(self.state))

    def test_an_open_runtime_folder_uses_a_private_folder_under_state(self) -> None:
        self.runtime.chmod(0o755)
        root = model_runners.reading_workdir_root(self.state)
        self.assertEqual(str((self.state / "reading-workdirs").resolve()), root)
        self.assertEqual(0o700, stat.S_IMODE(Path(str(root)).stat().st_mode))

    def test_a_runtime_folder_owned_by_another_account_is_not_used(self) -> None:
        with mock.patch.object(os, "getuid", return_value=os.getuid() + 1):
            self.assertIsNone(model_runners.reading_workdir_root(self.state))

    def test_a_shared_ancestor_refuses_even_when_it_has_the_sticky_bit(self) -> None:
        self.root.chmod(0o1777)
        self.assertIsNone(model_runners.reading_workdir_root(self.state))

    def test_a_private_linux_folder_that_names_the_account_is_refused(self) -> None:
        with mock.patch.object(
            model_runners, "_account", return_value=(str(self.root), "accountquux")
        ):
            self.assertIsNone(model_runners.reading_workdir_root(self.state))

    def test_an_existing_open_state_work_folder_is_refused_without_changing_it(self) -> None:
        workdirs = self.state / "reading-workdirs"
        workdirs.mkdir()
        workdirs.chmod(0o755)
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": "relative"}):
            self.assertIsNone(model_runners.reading_workdir_root(self.state))
        self.assertEqual(0o755, stat.S_IMODE(workdirs.stat().st_mode))


@POSIX_ONLY
class AHardKillLeavesNoReadingFolderBehind(unittest.TestCase):
    """The empty folders a killed daemon's readings left are swept at the next start.

    Older than twice the longest call of any lane that makes one: a restart within that window
    keeps a folder, so another instance's call in flight keeps its own.
    """

    def setUp(self) -> None:
        self.config = _config()
        self.addCleanup(shutil.rmtree, self.config.state_dir, True)
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        patcher = mock.patch.object(
            model_runners, "reading_workdir_root", return_value=str(self.root)
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.now = time.time()
        self.stale = self.now - model_runners.reading_workdir_stale_sec(self.config) - 1

    def folder(self, name: str, *, at: float, mode: int = 0o700) -> Path:
        path = self.root / name
        path.mkdir()
        path.chmod(mode)
        os.utime(path, (at, at))
        return path

    def test_stale_empty_reading_folders_go_and_nothing_else_does(self) -> None:
        self.folder("reading-claude-cwd-dead1", at=self.stale)
        self.folder("reading-codex-cwd-dead2", at=self.stale)
        self.folder("reading-claude-cwd-live", at=self.now)
        held = self.folder("reading-codex-cwd-full", at=self.stale)
        (held / "kept").write_text("x")
        os.utime(held, (self.stale, self.stale))
        self.folder("reading-claude-cwd-open", at=self.stale, mode=0o755)
        self.folder("another-cwd-dead", at=self.stale)
        target = self.folder("target", at=self.stale)
        link = self.root / "reading-codex-cwd-link"
        link.symlink_to(target)
        (self.root / "reading-claude-cwd-file").write_text("")
        self.assertEqual(2, model_runners.sweep_reading_workdirs(self.config, now=self.now))
        self.assertEqual(
            {
                "reading-claude-cwd-live",
                "reading-codex-cwd-full",
                "reading-claude-cwd-open",
                "another-cwd-dead",
                "target",
                "reading-codex-cwd-link",
                "reading-claude-cwd-file",
            },
            set(os.listdir(self.root)),
        )

    def test_a_daemon_restarted_minutes_after_a_kill_leaves_nothing(self) -> None:
        self.folder("reading-claude-cwd-killed", at=self.now - 10 * 60)
        self.assertEqual(1, model_runners.sweep_reading_workdirs(self.config, now=self.now))
        self.assertEqual([], os.listdir(self.root))

    def test_a_call_as_long_as_any_lane_allows_keeps_its_folder(self) -> None:
        longest = max(
            model_runners.OBSERVER_READING_TIMEOUT_SEC,
            model_runners.OBSERVER_MODEL_TIMEOUT_SEC,
            self.config.session_summary_call_timeout,
            self.config.live_monitor_timeout_sec,
        )
        self.folder("reading-codex-cwd-slow", at=self.now - longest - 30)
        self.assertEqual(0, model_runners.sweep_reading_workdirs(self.config, now=self.now))
        self.assertEqual(["reading-codex-cwd-slow"], os.listdir(self.root))

    def test_a_folder_another_account_owns_is_left_alone(self) -> None:
        self.folder("reading-claude-cwd-theirs", at=self.stale)
        with mock.patch.object(os, "getuid", return_value=os.getuid() + 1):
            self.assertEqual(0, model_runners.sweep_reading_workdirs(self.config, now=self.now))
        self.assertEqual(["reading-claude-cwd-theirs"], os.listdir(self.root))

    def test_a_reading_in_flight_keeps_its_folder(self) -> None:
        seen: list[bool] = []

        def sweeps_mid_call(command: list[str], **kwargs: Any) -> Any:
            model_runners.sweep_reading_workdirs(self.config)
            seen.append(os.path.isdir(kwargs["cwd"]))
            return subprocess.CompletedProcess(command, 0, "", "")

        model_runners.codex_exec(
            self.config,
            "p",
            output_cap_bytes=64,
            runner=sweeps_mid_call,
            binary_resolver=mock.Mock(return_value="/usr/bin/codex"),
        )
        self.assertEqual([True], seen)

    def test_no_work_root_sweeps_nothing(self) -> None:
        with mock.patch.object(model_runners, "reading_workdir_root", return_value=None):
            self.assertEqual(0, model_runners.sweep_reading_workdirs(self.config))

    def test_the_server_sweeps_them_before_it_serves(self) -> None:
        from compass_runtime import cli  # noqa: PLC0415 - only this test needs the CLI

        self.assertIn("model_runners.sweep_reading_workdirs(config)", inspect.getsource(cli))


if __name__ == "__main__":
    unittest.main()
