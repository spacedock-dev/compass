"""Applicable settings restrict Analyze without claiming a frozen CLI policy."""

from __future__ import annotations

import dataclasses
import importlib
import importlib.util
import inspect
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from compass_runtime import claude_settings, model_runners, reading_capacity, reading_route

from .support import make_config


class ClaudeSettingsTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.env = {"HOME": "/Users/r", "USER": "r"}

    def module(self) -> Any:
        self.assertIsNotNone(importlib.util.find_spec("compass_runtime.claude_settings"))
        return importlib.import_module("compass_runtime.claude_settings")

    def write(self, document: Any, path: str = "/etc/claude-code/managed-settings.json") -> Path:
        target = self.root / path.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(document), encoding="utf-8")
        return target

    def resolve(self, model: str = "claude-sonnet-5-5", **kwargs: Any) -> Any:
        return self.module().resolve(
            model, environ=self.env, root=self.root, system="Linux", **kwargs
        )

    def test_no_observed_controls_is_direct_but_never_a_remote_policy_receipt(self) -> None:
        controls = self.resolve()
        self.assertEqual("direct", controls.deployment)
        self.assertEqual((), controls.window_limits)
        self.assertEqual("", controls.refusal)
        self.assertFalse(controls.policy_verified)

    def test_environment_main_drop_in_and_exact_model_windows_all_constrain(self) -> None:
        self.env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] = "900000"
        self.write(
            {"autoCompactWindow": 700_000, "env": {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "600000"}}
        )
        self.write(
            {
                "modelSettings": {
                    "claude-sonnet-5-5": {"autoCompactWindow": 200_000},
                    "claude-opus-5-5": {"autoCompactWindow": 100_000},
                }
            },
            "/etc/claude-code/managed-settings.d/10-limits.json",
        )
        controls = self.resolve()
        self.assertEqual("", controls.refusal)
        self.assertEqual(200_000, min(controls.window_limits))
        self.assertEqual({900_000, 700_000, 600_000, 200_000}, set(controls.window_limits))
        result = reading_capacity.assess(
            "small",
            system_prompt="system",
            provider="claude",
            model="claude-sonnet-5-5",
            deployment=controls.deployment,
            window_limits=controls.window_limits,
        )
        self.assertEqual(166_842, result.maximum_prompt_bytes)

    def test_disable_one_million_true_restricts_and_false_does_not(self) -> None:
        for flag, limits in (("1", (200_000,)), ("true", (200_000,)), ("0", ()), ("false", ())):
            with self.subTest(flag=flag):
                self.env["CLAUDE_CODE_DISABLE_1M_CONTEXT"] = flag
                self.assertEqual(limits, self.resolve().window_limits)

    def test_auto_and_irrelevant_fields_do_not_invent_restrictions(self) -> None:
        self.write(
            {
                "modelSettings": {
                    "claude-sonnet-5-5": {"autoCompactWindow": "auto", "effortLevel": "high"}
                },
                "companyAnnouncements": ["private"],
            }
        )
        self.assertEqual((), self.resolve().window_limits)

    def test_unknown_gateway_cloud_and_model_remapping_never_earn_expansion(self) -> None:
        for env, expected in (
            ({"ANTHROPIC_BASE_URL": "https://gateway.example"}, "gateway"),
            ({"CLAUDE_CODE_USE_BEDROCK": "1"}, "cloud"),
            ({"ANTHROPIC_UNIX_SOCKET": "/tmp/socket"}, "unknown"),
        ):
            with self.subTest(env=env):
                self.env.update(env)
                self.assertEqual(expected, self.resolve().deployment)
                for key in env:
                    del self.env[key]
        self.write({"modelOverrides": {"claude-sonnet-5-5": "private-target"}})
        controls = self.resolve()
        self.assertEqual("unknown", controls.deployment)
        self.assertEqual("", controls.refusal)
        self.assertNotIn("private-target", json.dumps(dataclasses.asdict(controls)))

    def test_bad_capacity_values_and_ambiguous_model_shapes_refuse(self) -> None:
        for value in (0, -1, True, 1.5, "200k", "1e6", "200000", None):
            with self.subTest(value=value):
                self.write({"autoCompactWindow": value})
                self.assertEqual("context-config", self.resolve().refusal)
        documents: tuple[dict[str, Any], ...] = (
            {"modelSettings": []},
            {"modelSettings": {"sonnet": {"autoCompactWindow": 200_000}}},
            {"modelSettings": {"claude-sonnet-5-5": None}},
            {"modelOverrides": []},
        )
        for document in documents:
            with self.subTest(document=document):
                self.write(document)
                self.assertEqual("context-config", self.resolve().refusal)

    def test_bad_environment_limits_refuse_instead_of_ignoring(self) -> None:
        for value in ("", "0", "-1", "200k", "NaN", "1_000_000", "9" * 100):
            with self.subTest(value=value):
                self.env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] = value
                self.assertEqual("context-config", self.resolve().refusal)

    def test_managed_compaction_and_fallback_conflicts_are_explicit(self) -> None:
        self.env["DISABLE_COMPACT"] = "0"
        self.assertEqual("", self.resolve().refusal)
        for document, reason in (
            ({"env": {"DISABLE_COMPACT": "0"}}, "compaction-policy-conflict"),
            ({"switchModelsOnFlag": True}, "fallback-policy-conflict"),
            ({"fallbackModel": "claude-opus-5"}, "fallback-policy-conflict"),
            ({"fallbackModel": ["claude-opus-5"]}, "fallback-policy-conflict"),
            ({"switchModelsOnFlag": "false"}, "context-config"),
        ):
            with self.subTest(document=document):
                self.write(document)
                self.assertEqual(reason, self.resolve().refusal)
        self.write(
            {"switchModelsOnFlag": False, "fallbackModel": [], "env": {"DISABLE_COMPACT": "1"}}
        )
        self.assertEqual("", self.resolve().refusal)

    def test_dynamic_and_remote_policy_cannot_be_certified_from_a_cache(self) -> None:
        for document in (
            {"policyHelper": {"path": "/never/run"}},
            {"forceRemoteSettingsRefresh": True},
            {"forceLoginGatewayUrl": "https://private"},
        ):
            with self.subTest(document=document):
                self.write(document)
                self.assertEqual("dynamic-policy", self.resolve().refusal)
        self.write({"forceRemoteSettingsRefresh": False})
        self.env["CLAUDE_CONFIG_DIR"] = "/custom"
        self.write({"autoCompactWindow": 180_000}, "/custom/remote-settings.json")
        controls = self.resolve()
        self.assertEqual("dynamic-policy", controls.refusal)
        self.assertIn(180_000, controls.window_limits)
        self.assertFalse(controls.policy_verified)

    def remote(self, document: Any) -> None:
        self.write(document, "/Users/r/.claude/remote-settings.json")

    def test_a_remote_settings_cache_holding_only_channels_enabled_lets_drift_analyze(self) -> None:
        self.remote({"channelsEnabled": True})
        controls = self.resolve()
        self.assertEqual("", controls.refusal)
        self.assertEqual("direct", controls.deployment)
        self.assertFalse(controls.policy_verified)

    def test_an_empty_remote_settings_cache_lets_drift_analyze(self) -> None:
        self.remote({})
        self.assertEqual("", self.resolve().refusal)

    def test_a_remote_settings_cache_with_a_key_that_can_change_the_model_still_refuses(
        self,
    ) -> None:
        for document in (
            {"modelOverrides": {"claude-sonnet-5-5": "other"}},
            {"forceRemoteSettingsRefresh": True},
            {"policyHelper": {"path": "/never/run"}},
            {"forceLoginMethod": "gateway"},
            {"forceLoginGatewayUrl": "https://private"},
            {"env": {"ANTHROPIC_MODEL": "claude-opus-4-1"}},
            {"model": "claude-opus-4-1"},
            {"availableModels": ["opus"]},
            {"someFutureKeyNobodyHasHeardOf": 1},
            {"channelsEnabled": True, "someFutureKeyNobodyHasHeardOf": 1},
        ):
            with self.subTest(document=document):
                self.remote(document)
                self.assertEqual("dynamic-policy", self.resolve().refusal)

    def test_the_harmless_keys_are_the_six_the_owner_ruling_names(self) -> None:
        ruling = (self.repo_root() / "docs/design-reading-a-session.md").read_text(encoding="utf-8")
        heading = "### Owner ruling 2026-11-06: a remote settings cache is dynamic only when"
        paragraph = ruling[ruling.index(heading) :].split("\n\n")
        (named,) = (text for text in paragraph if "`_REMOTE_HARMLESS`" in text)
        listed = named.split("`_REMOTE_HARMLESS`", 1)[1].split(")", 1)[0]
        self.assertEqual(
            set(re.findall(r"`([^`]+)`", listed)), set(claude_settings._REMOTE_HARMLESS)
        )

    def repo_root(self) -> Path:
        return Path(__file__).resolve().parents[4]

    def test_an_unreadable_remote_settings_cache_still_refuses(self) -> None:
        target = self.root / "Users/r/.claude/remote-settings.json"
        target.parent.mkdir(parents=True)
        target.write_text("{not json", encoding="utf-8")
        self.assertEqual("context-config", self.resolve().refusal)

    def test_unreadable_unknown_managed_sources_refuse(self) -> None:
        self.env["CLAUDE_CODE_MANAGED_SETTINGS_PATH"] = "/unknown"
        self.assertEqual("context-config", self.resolve().refusal)
        del self.env["CLAUDE_CODE_MANAGED_SETTINGS_PATH"]
        self.assertEqual(
            "context-config",
            self.module()
            .resolve("claude-sonnet-5-5", environ=self.env, root=self.root, system="Windows")
            .refusal,
        )
        self.write({}, "/Library/Managed Preferences/com.anthropic.claudecode.plist")
        self.assertEqual(
            "context-config",
            self.module()
            .resolve("claude-sonnet-5-5", environ=self.env, root=self.root, system="Darwin")
            .refusal,
        )

    def test_bounded_documents_and_duplicate_keys_refuse(self) -> None:
        path = self.write({})
        for text in (
            '{"autoCompactWindow":200000,"autoCompactWindow":1000000}',
            " " * (1_048_576 + 1),
            "[]",
            '{"env": {"DISABLE_COMPACT": false}}',
        ):
            with self.subTest(length=len(text)):
                path.write_text(text, encoding="utf-8")
                self.assertEqual("context-config", self.resolve().refusal)

    def test_original_destination_env_semantics_and_ignored_user_settings_remain(self) -> None:
        self.write(
            {
                "autoCompactWindow": "invalid",
                "env": {"ANTHROPIC_BASE_URL": "https://gateway.example"},
            }
        )
        self.write({"policyHelper": {"path": "/never"}}, "/Users/r/.claude/settings.json")
        self.assertEqual(
            "gateway.example",
            reading_route.destination("claude", environ=self.env, root=self.root, system="Linux"),
        )
        self.write({})
        self.assertEqual("", self.resolve().refusal)

    def test_unread_windows_policy_and_forced_agent_or_gateway_mode_refuse(self) -> None:
        self.env["WSL_DISTRO_NAME"] = "test"
        self.assertEqual("context-config", self.resolve().refusal)
        del self.env["WSL_DISTRO_NAME"]
        self.write({"agent": "configured-agent"})
        self.assertEqual("context-config", self.resolve().refusal)
        self.write({"forceLoginMethod": "gateway"})
        self.assertEqual("dynamic-policy", self.resolve().refusal)

    def test_date_suffix_keeps_canonical_lower_limit_without_known_model_promotion(self) -> None:
        self.write({"modelSettings": {"claude-sonnet-5-5": {"autoCompactWindow": 150_000}}})
        controls = self.resolve(model="claude-sonnet-5-5-20261101")
        self.assertEqual((150_000,), controls.window_limits)

    def test_relative_source_selectors_cannot_be_resolved_against_the_child_cwd(self) -> None:
        for key, value in (("HOME", "relative"), ("CLAUDE_CONFIG_DIR", "~/claude")):
            with self.subTest(key=key):
                original = self.env.copy()
                self.env[key] = value
                self.assertEqual("context-config", self.resolve().refusal)
                self.env = original

    def test_other_recognized_models_do_not_lower_the_selected_models_window(self) -> None:
        self.write({"modelSettings": {"claude-haiku-5-5": {"autoCompactWindow": 100_000}}})
        controls = self.resolve()
        self.assertEqual("", controls.refusal)
        self.assertEqual((), controls.window_limits)

    def test_nonregular_documents_and_excessive_source_enumeration_refuse(self) -> None:
        path = self.write({})
        path.unlink()
        path.mkdir()
        self.assertEqual("context-config", self.resolve().refusal)
        path.rmdir()
        for index in range(65):
            self.write({}, f"/etc/claude-code/managed-settings.d/{index}.json")
        self.assertEqual("context-config", self.resolve().refusal)


class AnalyzeClaudeExecutionTest(unittest.TestCase):
    def test_analyze_execution_controls_are_explicit_and_stdin_is_unchanged(self) -> None:
        self.assertIn("analyze", inspect.signature(model_runners.claude_exec).parameters)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stub = root / "stub.py"
            stub.write_text(
                "import json, os, sys\nprint(json.dumps({'argv':sys.argv[1:], 'stdin':sys.stdin.read(), 'compact':os.environ.get('DISABLE_COMPACT')}))\n",
                encoding="utf-8",
            )
            config = dataclasses.replace(make_config(), state_dir=root / "state")

            def runner(command: list[str], **kwargs: Any) -> Any:
                self.assertFalse(kwargs.pop("check"))
                return subprocess.run([sys.executable, *command], check=False, **kwargs)

            module = importlib.import_module("compass_runtime.claude_settings")
            controls = module.Controls(deployment="direct")
            with (
                mock.patch.object(module, "resolve", return_value=controls),
                mock.patch.dict(os.environ, {"DISABLE_COMPACT": "0"}),
            ):
                for analyze in (False, True):
                    text, status = model_runners.claude_exec(
                        config,
                        "unchanged 界🙂",
                        output_cap_bytes=8192,
                        runner=runner,
                        binary_resolver=lambda _name: str(stub),
                        analyze=analyze,
                    )
                    self.assertEqual("ok", status)
                    captured = json.loads(text)
                    self.assertEqual("unchanged 界🙂", captured["stdin"])
                    self.assertEqual("1" if analyze else "0", captured["compact"])
                    argv = captured["argv"]
                    self.assertNotIn("--fallback-model", argv)
                    for flag in ("--restricted", "--safe-mode", "--strict-mcp-config"):
                        self.assertIn(flag, argv)
                    if analyze:
                        self.assertEqual(
                            {"switchModelsOnFlag": False},
                            json.loads(argv[argv.index("--settings") + 1]),
                        )
                    else:
                        self.assertNotIn("--settings", argv)
                self.assertEqual("0", os.environ["DISABLE_COMPACT"])

    def test_a_policy_change_after_preparation_refuses_before_the_runner(self) -> None:
        self.assertIn("analyze", inspect.signature(model_runners.prepare_claude_exec).parameters)
        module = importlib.import_module("compass_runtime.claude_settings")
        with tempfile.TemporaryDirectory() as directory:
            config = dataclasses.replace(make_config(), state_dir=Path(directory))
            runner = mock.Mock()
            with (
                mock.patch.object(
                    module,
                    "resolve",
                    side_effect=[
                        module.Controls(deployment="direct"),
                        module.Controls(refusal="fallback-policy-conflict"),
                    ],
                ),
                model_runners.prepare_claude_exec(
                    config,
                    runner=runner,
                    binary_resolver=lambda _name: "/synthetic/claude",
                    analyze=True,
                ) as prepared,
            ):
                self.assertEqual(("", "context-config"), prepared("words", output_cap_bytes=8192))
            runner.assert_not_called()

    def test_the_final_capacity_check_counts_the_actual_explicit_system_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            config = dataclasses.replace(make_config(), state_dir=Path(directory))
            runner = mock.Mock(return_value=subprocess.CompletedProcess([], 0))
            controls = claude_settings.Controls(deployment="direct", window_limits=(180_000,))
            with (
                mock.patch.object(claude_settings, "resolve", return_value=controls),
                model_runners.prepare_claude_exec(
                    config,
                    runner=runner,
                    binary_resolver=lambda _name: "/synthetic/claude",
                    system_prompt="界" * 40_000,
                    analyze=True,
                ) as prepared,
            ):
                self.assertEqual(("", "context-config"), prepared("small", output_cap_bytes=8192))
            runner.assert_not_called()


class EveryClaudeLaneReadsTheSameSettingsTest(unittest.TestCase):
    """Shell helpers, telemetry and an unverified config folder, as every Claude lane sees them."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.env = {"HOME": "/Users/r", "USER": "r"}

    def write(self, document: Any, path: str = "/etc/claude-code/managed-settings.json") -> None:
        target = self.root / path.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(document), encoding="utf-8")

    def resolve(self) -> claude_settings.Controls:
        return claude_settings.resolve(
            "claude-sonnet-5-5", environ=self.env, root=self.root, system="Linux"
        )

    def test_a_shell_helper_in_managed_or_remote_settings_is_dynamic_policy(self) -> None:
        for helper in (
            "apiKeyHelper",
            "awsAuthRefresh",
            "awsCredentialExport",
            "gcpAuthRefresh",
            "otelHeadersHelper",
        ):
            for path in (
                "/etc/claude-code/managed-settings.json",
                "/Users/r/.claude/remote-settings.json",
            ):
                with self.subTest(helper=helper, path=path):
                    self.write({helper: "/never/run"}, path)
                    self.assertEqual("dynamic-policy", self.resolve().refusal)
                    (self.root / path.lstrip("/")).unlink()

    def test_only_telemetry_that_exports_words_is_dynamic(self) -> None:
        # Owner ruling 2026-11-13: metrics and usage export alone neither refuse nor unname.
        export = {
            "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
            "OTEL_EXPORTER_OTLP_ENDPOINT": "http://collector.invalid",
        }
        for env, refusal in (
            (export, ""),
            ({**export, "OTEL_LOG_USER_PROMPTS": "1"}, "dynamic-policy"),
            ({**export, "OTEL_LOG_TOOL_DETAILS": "true"}, "dynamic-policy"),
            ({**export, "OTEL_LOG_TOOL_CONTENT": "1"}, "dynamic-policy"),
            ({**export, "OTEL_LOG_RAW_API_BODIES": "1"}, "dynamic-policy"),
            ({**export, "OTEL_LOG_USER_PROMPTS": "0"}, ""),
            ({"OTEL_LOG_USER_PROMPTS": "maybe"}, "context-config"),
        ):
            with self.subTest(env=env):
                self.write({"env": env})
                self.assertEqual(refusal, self.resolve().refusal)

    @unittest.skipIf(sys.platform == "win32", "ownership and mode bits are POSIX")
    def test_a_config_folder_compass_cannot_verify_refuses(self) -> None:
        owned = self.root / "owned"
        owned.mkdir(mode=0o700)
        shared = self.root / "shared"
        shared.mkdir()
        shared.chmod(0o777)
        for value, refusal in (
            (str(owned), ""),
            (str(self.root / "absent"), "context-config"),
            (str(shared), "context-config"),
            (f"{owned}/../owned", "context-config"),
        ):
            with self.subTest(value=value):
                self.env["CLAUDE_CONFIG_DIR"] = value
                controls = claude_settings.resolve(
                    "claude-sonnet-5-5", environ=self.env, root=Path("/"), system="Linux"
                )
                self.assertEqual(refusal, controls.refusal)

    def test_a_lane_refuses_on_settings_it_cannot_read_or_that_move_the_call(self) -> None:
        def lane(system: str = "Linux") -> str:
            return claude_settings.lane_refusal(
                "claude-sonnet-5-5", environ=self.env, root=self.root, system=system
            )

        self.assertEqual("", lane())
        self.write({"fallbackModel": "claude-sonnet-5"})
        self.assertEqual("", lane(), "a fallback conflict is Analyze's own envelope")
        self.write({"apiKeyHelper": "/never/run"})
        self.assertEqual("dynamic-policy", lane())
        self.write({"env": {"CLAUDE_CODE_USE_BEDROCK": "perhaps"}})
        self.assertEqual("context-config", lane())
        # Nothing on Windows or under WSL can be read, and the board already says the
        # destination cannot be named there: the lane keeps running as it did.
        self.assertEqual("", lane("Windows"))
        self.env["WSL_DISTRO_NAME"] = "Ubuntu"
        self.assertEqual("", lane())

    def lane(self, system: str = "Linux") -> str:
        return claude_settings.lane_refusal(
            "claude-sonnet-5-5", environ=self.env, root=self.root, system=system
        )

    def test_a_conflict_beside_a_dynamic_source_still_refuses_the_lane(self) -> None:
        # `resolve` reports the first conflict and drops `dynamic`; the lanes must not.
        for document in (
            {"apiKeyHelper": "/never/run", "fallbackModel": "claude-sonnet-5"},
            {"forceLoginGatewayUrl": "https://gateway.invalid", "env": {"DISABLE_COMPACT": "0"}},
            {"env": {"OTEL_LOG_TOOL_DETAILS": "1"}, "switchModelsOnFlag": True},
        ):
            with self.subTest(document=document):
                self.write(document)
                self.assertEqual("dynamic-policy", self.lane())

    def test_an_unverified_config_folder_refuses_the_lane_on_every_system(self) -> None:
        self.env["CLAUDE_CONFIG_DIR"] = str(self.root / "absent")
        self.assertEqual("context-config", self.lane())
        self.assertEqual("context-config", self.lane("Windows"))
        self.env["WSL_DISTRO_NAME"] = "Ubuntu"
        self.assertEqual("context-config", self.lane())

    def test_detailed_beta_tracing_to_an_endpoint_exports_words(self) -> None:
        tracing = {
            "ENABLE_BETA_TRACING_DETAILED": "1",
            "BETA_TRACING_ENDPOINT": "http://collector.invalid",
        }
        self.write({"env": tracing})
        self.assertEqual("dynamic-policy", self.resolve().refusal)
        for env in (
            {"BETA_TRACING_ENDPOINT": "http://collector.invalid"},
            {"ENABLE_BETA_TRACING_DETAILED": "1"},
            {**tracing, "ENABLE_BETA_TRACING_DETAILED": "0"},
        ):
            with self.subTest(env=env):
                self.write({"env": env})
                self.assertEqual("", self.resolve().refusal)

    def test_managed_hooks_unname_the_destination_and_refuse_no_lane(self) -> None:
        # Owner ruling 2026-11-13: "Unname, don't refuse".
        hooks = {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": "/never/run"}]}]}
        for path in (
            "/etc/claude-code/managed-settings.json",
            "/etc/claude-code/managed-settings.d/10-hooks.json",
        ):
            with self.subTest(path=path):
                self.write({"hooks": hooks}, path)
                self.assertEqual("", self.lane())
                self.assertEqual(
                    "",
                    reading_route.destination(
                        "claude", environ=self.env, root=self.root, system="Linux"
                    ),
                )
                self.write({"hooks": hooks, "disableAllHooks": True}, path)
                self.assertEqual(
                    "Anthropic",
                    reading_route.destination(
                        "claude", environ=self.env, root=self.root, system="Linux"
                    ),
                )
                (self.root / path.lstrip("/")).unlink()
        self.write({"hooks": hooks}, "/Users/r/.claude/remote-settings.json")
        self.assertEqual("", self.lane(), "a cached remote hook does not refuse a lane either")

    def test_a_bedrock_endpoint_override_is_an_unknown_deployment(self) -> None:
        self.env["CLAUDE_CODE_USE_BEDROCK"] = "1"
        self.assertEqual("cloud", self.resolve().deployment)
        for key in ("AWS_ENDPOINT_URL", "AWS_ENDPOINT_URL_BEDROCK_RUNTIME"):
            with self.subTest(key=key):
                self.write({"env": {key: "https://elsewhere.invalid"}})
                self.assertEqual("unknown", self.resolve().deployment)
        del self.env["CLAUDE_CODE_USE_BEDROCK"]
        self.assertEqual("direct", self.resolve().deployment)


@unittest.skipIf(sys.platform == "win32", "ownership and mode bits are POSIX")
class AConfigFolderIsThisAccountsTest(unittest.TestCase):
    """`verified_folder`: who owns the folder and every link on the way, and who may write it."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.folder = self.root / "config"
        self.folder.mkdir(mode=0o700)

    def group(self, name: str, members: list[str]) -> Any:
        import grp  # noqa: PLC0415 - POSIX only

        entry = mock.Mock(spec=grp.struct_group)
        entry.gr_name, entry.gr_mem = name, members
        return entry

    def primary(self, gid: int) -> Any:
        import pwd  # noqa: PLC0415 - POSIX only

        real = pwd.getpwuid(os.getuid())
        return mock.Mock(pw_gid=gid, pw_name=real.pw_name, pw_uid=os.getuid())

    def everyone(self, gid: int, *others: int) -> list[Any]:
        """The password database: this account, and one more per primary gid given."""
        return [
            self.primary(gid),
            *(
                mock.Mock(pw_gid=other, pw_name=f"other{other}", pw_uid=os.getuid() + 1)
                for other in others
            ),
        ]

    def test_an_owner_only_folder_is_verified(self) -> None:
        self.assertTrue(claude_settings.verified_folder(str(self.folder)))

    def test_a_world_writable_folder_is_refused(self) -> None:
        self.folder.chmod(0o777)
        self.assertFalse(claude_settings.verified_folder(str(self.folder)))

    def test_group_write_is_allowed_only_for_the_accounts_private_group(self) -> None:
        import pwd  # noqa: PLC0415 - POSIX only

        self.folder.chmod(0o770)
        gid = self.folder.stat().st_gid
        name = pwd.getpwuid(os.getuid()).pw_name
        with (
            mock.patch("pwd.getpwuid", return_value=self.primary(gid)),
            mock.patch("pwd.getpwall", return_value=self.everyone(gid, gid + 7)),
            mock.patch("grp.getgrgid", return_value=self.group(name, [])),
        ):
            self.assertTrue(claude_settings.verified_folder(str(self.folder)))
        for group, primary, others in (
            (self.group("staff-for-test", []), gid, ()),
            (self.group(name, ["someone-else"]), gid, ()),
            (self.group(name, []), gid + 1, ()),
            # `gr_mem` lists supplementary members only: an account whose primary group this is
            # appears in the password database instead.
            (self.group(name, []), gid, (gid,)),
        ):
            with (
                self.subTest(group=group.gr_name, members=group.gr_mem, others=others),
                mock.patch("pwd.getpwuid", return_value=self.primary(primary)),
                mock.patch("pwd.getpwall", return_value=self.everyone(primary, *others)),
                mock.patch("grp.getgrgid", return_value=group),
            ):
                self.assertFalse(claude_settings.verified_folder(str(self.folder)))

    def test_the_password_database_is_read_only_when_the_group_could_pass(self) -> None:
        import pwd  # noqa: PLC0415 - POSIX only

        self.folder.chmod(0o770)
        gid = self.folder.stat().st_gid
        name = pwd.getpwuid(os.getuid()).pw_name
        for group, primary in (
            (self.group("staff-for-test", []), gid),
            (self.group(name, ["someone-else"]), gid),
            (self.group(name, []), gid + 1),
        ):
            with (
                self.subTest(group=group.gr_name, members=group.gr_mem, primary=primary),
                mock.patch("pwd.getpwuid", return_value=self.primary(primary)),
                mock.patch("pwd.getpwall", side_effect=AssertionError("read the whole database")),
                mock.patch("grp.getgrgid", return_value=group),
            ):
                self.assertFalse(claude_settings.verified_folder(str(self.folder)))

    def test_a_windows_folder_may_use_either_separator_but_never_climb(self) -> None:
        import ntpath  # noqa: PLC0415
        import types  # noqa: PLC0415

        # Only the module under test sees Windows: swapping the process-wide `os.path` broke
        # coverage's own sysconfig lookup under Python 3.14 (AttributeError: 'userbase').
        windows_os = types.ModuleType("os")
        windows_os.__dict__.update(os.__dict__)
        windows_os.name = "nt"  # type: ignore[attr-defined]
        windows_os.path = ntpath  # type: ignore[attr-defined]
        with (
            mock.patch.object(claude_settings, "os", windows_os),
            mock.patch.object(ntpath, "isdir", return_value=True),
        ):
            for value, verified in (
                ("C:/Users/me/.claude", True),
                ("C:\\Users\\me\\.claude", True),
                ("C:\\Users\\me/.claude/", True),
                ("C:/Users/me/../me/.claude", False),
                ("C:/Users/./me/.claude", False),
                ("Users/me/.claude", False),
                ("\\Users\\me\\.claude", False),
            ):
                with self.subTest(value=value):
                    self.assertEqual(verified, claude_settings.verified_folder(value))

    def test_a_parent_another_account_could_write_is_refused(self) -> None:
        # Another account able to write a parent could rename the checked folder away and put
        # its own in its place after the check.
        self.root.chmod(0o777)
        self.addCleanup(self.root.chmod, 0o700)
        self.assertFalse(claude_settings.verified_folder(str(self.folder)))
        # A sticky parent, as /tmp is, lets nobody else rename an entry this account owns.
        self.root.chmod(0o1777)
        self.assertTrue(claude_settings.verified_folder(str(self.folder)))

    def test_a_parent_another_account_owns_is_refused(self) -> None:
        real_stat = os.stat

        def stat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
            info = real_stat(path, *args, **kwargs)
            if os.fspath(path) == str(self.root):
                fields = list(info)
                fields[4] = os.getuid() + 1  # st_uid
                return os.stat_result(fields)
            return info

        with mock.patch.object(os, "stat", side_effect=stat):
            self.assertFalse(claude_settings.verified_folder(str(self.folder)))

    def test_a_group_writable_parent_is_refused_unless_the_group_is_private(self) -> None:
        import pwd  # noqa: PLC0415 - POSIX only

        self.root.chmod(0o770)
        self.addCleanup(self.root.chmod, 0o700)
        gid = self.root.stat().st_gid
        name = pwd.getpwuid(os.getuid()).pw_name
        with (
            mock.patch("pwd.getpwuid", return_value=self.primary(gid)),
            mock.patch("pwd.getpwall", return_value=self.everyone(gid)),
            mock.patch("grp.getgrgid", return_value=self.group("staff-for-test", [])),
        ):
            self.assertFalse(claude_settings.verified_folder(str(self.folder)))
        with (
            mock.patch("pwd.getpwuid", return_value=self.primary(gid)),
            mock.patch("pwd.getpwall", return_value=self.everyone(gid)),
            mock.patch("grp.getgrgid", return_value=self.group(name, [])),
        ):
            self.assertTrue(claude_settings.verified_folder(str(self.folder)))

    def test_a_link_kept_in_a_folder_another_account_could_write_is_refused(self) -> None:
        shared = self.root / "shared"
        shared.mkdir()
        link = shared / "link"
        link.symlink_to(self.folder)
        self.assertTrue(claude_settings.verified_folder(str(link)))
        shared.chmod(0o777)
        self.addCleanup(shared.chmod, 0o700)
        self.assertFalse(claude_settings.verified_folder(str(link)))

    def test_every_hop_of_a_link_chain_sits_in_a_held_folder(self) -> None:
        # home/link -> m/hop -> safe/real: another account able to write `m` could point `hop`
        # elsewhere after the check, though `m` is above neither the path as written nor the
        # folder it resolves to.
        home = self.root / "home"
        home.mkdir(mode=0o750)
        hops = self.root / "m"
        hops.mkdir(mode=0o755)
        (hops / "hop").symlink_to(self.folder)
        link = home / "link"
        link.symlink_to(hops / "hop")
        self.assertTrue(claude_settings.verified_folder(str(link)))
        hops.chmod(0o777)
        self.addCleanup(hops.chmod, 0o700)
        self.assertFalse(claude_settings.verified_folder(str(link)))

    def test_a_relative_link_is_followed_from_its_own_folder(self) -> None:
        nested = self.root / "a" / "b"
        nested.mkdir(parents=True)
        link = nested / "link"
        link.symlink_to(Path("..") / ".." / "config")
        self.assertTrue(claude_settings.verified_folder(str(link)))
        (self.root / "a").chmod(0o777)
        self.addCleanup((self.root / "a").chmod, 0o700)
        self.assertFalse(claude_settings.verified_folder(str(link)))

    def test_a_chain_too_long_to_follow_is_refused(self) -> None:
        previous = self.folder
        for index in range(41):
            link = self.root / f"hop{index}"
            link.symlink_to(previous)
            previous = link
        self.assertFalse(claude_settings.verified_folder(str(previous)))
        self.assertTrue(claude_settings.verified_folder(str(self.root / "hop5")))

    def test_a_folder_another_account_owns_is_refused(self) -> None:
        with mock.patch.object(os, "getuid", return_value=os.getuid() + 1):
            self.assertFalse(claude_settings.verified_folder(str(self.folder)))

    def test_a_symlink_another_account_owns_on_the_way_is_refused(self) -> None:
        link = self.root / "link"
        link.symlink_to(self.folder)
        self.assertTrue(claude_settings.verified_folder(str(link)))
        real_lstat = os.lstat

        def lstat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
            info = real_lstat(path, *args, **kwargs)
            if os.fspath(path) == str(link):
                fields = list(info)
                fields[4] = os.getuid() + 1  # st_uid
                return os.stat_result(fields)
            return info

        with mock.patch.object(os, "lstat", side_effect=lstat):
            self.assertFalse(claude_settings.verified_folder(str(link)))
