"""Offline coverage for the plan tracker worker and its supervised CLI boundary."""

from __future__ import annotations

import errno
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from dataclasses import replace
from functools import partial
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest import mock

from compass_runtime import (
    cli,
    diagnostics,
    lifecycle,
    loopback_transport,
    state,
    supervise,
)
from compass_runtime import io as runtime_io
from compass_runtime.plan import (
    model,
    publish,
    settings,
    tracker_cli,
    tracker_refresh,
    tracker_source,
    tracker_statuses,
)
from compass_runtime.redaction import recognition

from . import test_plan_linear as linear
from .support import SERVER_PATH
from .test_plan_publish import (
    joined_and_truncated_statuses,
    ordinary_cue_statuses,
    private_cue_statuses,
    quoted_or_comma_flag_statuses,
    request,
    word_shaped_basic_credential,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from compass_runtime.aggregate import Application

DECLARATION = {"provider": "github", "kind": "milestone", "repo": "owner/repo", "number": 7}
SOURCE = tracker_source.declaration(DECLARATION)
MORE = tracker_source.declaration({**DECLARATION, "number": 8})
COMMAND = ("fake-read", "--repo", "github.com/owner/repo", "--number", "7")


class FakeClock:
    now = 100.0

    def __call__(self) -> float:
        return self.now


class FakeAdapter:
    """Test-only reader that accepts a deliberately small, explicit completeness witness."""

    def __call__(
        self, source: tracker_source.Declaration, child: tracker_cli.TrackerCLI
    ) -> tracker_refresh.TrackerData:
        assert isinstance(source, tracker_source.RepositoryDeclaration)
        result = child.read_json(
            ("fake-read", "--repo", f"github.com/{source.repo}", "--number", str(source.number))
        )
        if not isinstance(result, dict) or result.get("complete") is not True:
            raise tracker_cli.TrackerError(tracker_cli.Reason.UNREADABLE_OUTPUT)
        return tracker_refresh.TrackerData(
            goals=(model.Goal("goal", "Example", None, model.Origin(model.Source("fake", "", ""))),)
            if result.get("has_goal")
            else (),
            lanes=(),
        )


class TrackerTestCase(unittest.TestCase):
    def setUp(self) -> None:
        root = tempfile.TemporaryDirectory(dir="/tmp" if sys.platform == "darwin" else None)
        self.addCleanup(root.cleanup)
        self.root = Path(root.name).resolve()
        self.environ = {"PATH": str(self.root), "HOME": str(self.root)}
        self.binary = self.root / ("gh.exe" if os.name == "nt" else "gh")
        self.binary.touch(mode=0o700)
        self.clock = FakeClock()
        self.runner = mock.Mock(side_effect=self.complete)
        self.refresh = tracker_refresh.TrackerRefresh(
            adapters={"github": FakeAdapter()},
            environ=self.environ,
            clock=self.clock,
            runner=self.runner,
        )

    @staticmethod
    def complete(_argv: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
        options["stdout"].write(b'{"complete":true,"has_goal":true}')
        return subprocess.CompletedProcess(_argv, 0)

    def snapshot(
        self,
        digest: str = "one",
        *,
        sources: tuple[tracker_source.Declaration, ...] = (SOURCE,),
        enabled: bool = True,
    ) -> tuple[tracker_refresh.Observation, ...]:
        return self.refresh.observe(digest, sources, enabled=enabled)

    def result(
        self, read: Callable[[], tracker_refresh.Observation]
    ) -> tracker_refresh.Observation:
        stop = time.monotonic() + 3.0
        result = read()
        while (
            result.reason == tracker_cli.Reason.REFRESHING or result.retrying
        ) and time.monotonic() < stop:
            time.sleep(0.005)
            result = read()
        self.assertNotEqual(tracker_cli.Reason.REFRESHING, result.reason)
        self.assertFalse(result.retrying)
        return result


class TrackerLauncherTest(TrackerTestCase):
    def child(self) -> tracker_cli.TrackerCLI:
        return tracker_cli.TrackerCLI(
            SOURCE,
            deadline=self.clock() + 8.0,
            clock=self.clock,
            environ=self.environ,
            runner=self.runner,
        )

    def test_fixed_argv_rooted_scrubbed_launch_in_private_empty_cwd_and_eof(self) -> None:
        self.environ.update(
            {
                "PATH": os.pathsep.join((".", "relative/bin", str(self.root), "")),
                "GH_HOST": "evil.invalid",
                "GH_REPO": "other/repo",
                "GH_TOKEN": "wrong-gh",
                "gh_telemetry": "1",
                "DEBUG": "1",
                "dEbUg": "1",
                "lInEaR_ApI_KeY": "synthetic-only",
                "gh_config_dir": "alt-config",
                "GITHUB_TOKEN": "wrong-github",
                "GITHUB_ENTERPRISE_TOKEN": "wrong-enterprise",
                "GIT_DIR": "elsewhere",
                "GIT_WORK_TREE": "elsewhere",
            }
        )
        workspaces = []

        def inspect(argv: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
            self.assertEqual([str(self.binary), *COMMAND], argv)
            self.assertEqual(b"", options["input"])
            self.assertFalse(options["check"])
            self.assertEqual(8.0, options["timeout"])
            cwd = Path(options["cwd"])
            self.assertNotEqual(self.root, cwd)
            self.assertEqual([], list(cwd.iterdir()))
            if os.name != "nt":
                self.assertEqual(0, cwd.stat().st_mode & 0o077)
            workspaces.append(cwd)
            env = options["env"]
            self.assertEqual("0", env.get("GH_TELEMETRY"))
            self.assertFalse({"DEBUG", "gh_telemetry", "dEbUg"} & env.keys())
            self.assertEqual(
                {
                    **self.environ,
                    "PATH": str(self.root),
                    "GH_TELEMETRY": "0",
                    "GH_PROMPT_DISABLED": "1",
                    "GH_NO_UPDATE_NOTIFIER": "1",
                    "NO_COLOR": "1",
                    "NoDefaultCurrentDirectoryInExePath": "1",
                }.keys()
                - {
                    "GH_HOST",
                    "GH_REPO",
                    "GH_TOKEN",
                    "gh_telemetry",
                    "DEBUG",
                    "dEbUg",
                    "lInEaR_ApI_KeY",
                    "gh_config_dir",
                    "GITHUB_TOKEN",
                    "GITHUB_ENTERPRISE_TOKEN",
                    "GIT_DIR",
                    "GIT_WORK_TREE",
                },
                env.keys(),
            )
            self.assertEqual(str(self.root), env["PATH"])
            self.assertEqual(str(self.root), env["HOME"])
            self.assertEqual("1", env["GH_PROMPT_DISABLED"])
            self.assertEqual("1", env["GH_NO_UPDATE_NOTIFIER"])
            self.assertEqual("1", env["NoDefaultCurrentDirectoryInExePath"])
            self.assertEqual(
                ((options["stdout"].name, 256 * 1024), (options["stderr"].name, 8 * 1024)),
                options["output_limits"],
            )
            return self.complete(argv, **options)

        self.runner.side_effect = inspect
        self.assertEqual("goal", FakeAdapter()(SOURCE, self.child()).goals[0].id)
        self.assertFalse(workspaces[0].exists())

    def test_workspace_cli_ignores_global_key_and_ancestor_config(self) -> None:
        executable = shutil.which("linear")
        if executable is None:
            self.skipTest("Requires Linear CLI 3.1.0")
        isolated = {"PATH": str(self.root), "HOME": str(self.root)}
        version = subprocess.run(
            [executable, "--version"], env=isolated, capture_output=True, timeout=3, check=True
        )
        if version.stdout.strip() != b"linear 3.1.0":
            self.skipTest("Requires Linear CLI 3.1.0")

        shutil.copyfile(executable, self.root / ("linear.exe" if os.name == "nt" else "linear"))
        (self.root / ("linear.exe" if os.name == "nt" else "linear")).chmod(0o700)
        config = self.root / "config" / "linear"
        config.mkdir(parents=True)
        (config / "linear.toml").write_text('api_key = "synthetic-global"\n', encoding="utf-8")
        stored = config / "credentials.toml"
        stored.write_text('default = "other"\nother = "synthetic-other"\n', encoding="utf-8")
        isolated["XDG_CONFIG_HOME"] = str(config.parent)
        repository = self.root / "repo"
        (repository / ".git").mkdir(parents=True)
        local_errors = []

        def run_cli(argv: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
            result = subprocess.run(
                argv,
                cwd=options["cwd"],
                env=options["env"],
                input=options["input"],
                capture_output=True,
                timeout=3,
                check=False,
            )
            options["stdout"].write(result.stdout)
            options["stderr"].write(result.stderr)
            error = result.stderr.lower()
            local_errors.append(b"project url" in error or b"an issue" in error)
            return result

        source = tracker_source.declaration(
            {"provider": "linear", "kind": "project", "workspace": "chosen", "project": "Example"}
        )
        # This reference fails locally after account selection, before the CLI can query anything.
        arguments = (
            "--workspace",
            "chosen",
            "--no-input",
            "project",
            "view",
            "https://linear.app/chosen/issue/TEST-1/sample",
            "--json",
            "--no-pager",
        )

        def read() -> tracker_cli.Reason:
            child = tracker_cli.TrackerCLI(
                source,
                deadline=self.clock() + 8.0,
                clock=self.clock,
                environ=isolated,
                runner=run_cli,
            )
            with self.assertRaises(tracker_cli.TrackerError) as raised:
                child.read_json(arguments)
            return raised.exception.reason

        with mock.patch.object(tempfile, "tempdir", str(repository)):
            self.assertEqual(tracker_cli.Reason.UNKNOWN_WORKSPACE, read())
            (repository / ".linear.toml").write_text("invalid = [toml\n", encoding="utf-8")
            self.assertEqual(tracker_cli.Reason.UNKNOWN_WORKSPACE, read())
            stored.write_text(
                'default = "other"\nother = "synthetic-other"\nchosen = "synthetic-chosen"\n',
                encoding="utf-8",
            )
            read()
        self.assertEqual([False, False, True], local_errors)

    def test_linear_launcher_refuses_unreviewed_viewer_argv_before_spawn(self) -> None:
        source = tracker_source.declaration(
            {"provider": "linear", "kind": "project", "workspace": "chosen", "project": "Example"}
        )
        (self.root / ("linear.exe" if os.name == "nt" else "linear")).touch(mode=0o700)
        child = tracker_cli.TrackerCLI(
            source,
            deadline=self.clock() + 8.0,
            clock=self.clock,
            environ=self.environ,
            runner=self.runner,
        )
        for args in (
            ("--workspace", "other", "api", "query { viewer { id } }"),
            ("--workspace", "chosen", "api", "query { viewer { id email } }"),
            ("--workspace", "chosen", "api", "query { viewer { id } }", "--help"),
            ("api", "query { viewer { id } }", "--workspace", "chosen"),
        ):
            with self.subTest(args=args), self.assertRaises(tracker_cli.TrackerError):
                child.read_json(args)
        self.assertEqual(0, self.runner.call_count)

    def test_linear_milestone_query_requires_the_declared_workspace_and_one_project_uuid(
        self,
    ) -> None:
        source = tracker_source.declaration(
            {"provider": "linear", "kind": "project", "workspace": "chosen", "project": "Example"}
        )
        (self.root / ("linear.exe" if os.name == "nt" else "linear")).touch(mode=0o700)

        def replay(argv: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
            options["stdout"].write(b"{}")
            return subprocess.CompletedProcess(argv, 0)

        self.runner.side_effect = replay
        child = tracker_cli.TrackerCLI(
            source,
            deadline=self.clock() + 8.0,
            clock=self.clock,
            environ=self.environ,
            runner=self.runner,
        )
        query = tracker_cli.LINEAR_MILESTONE_QUERY
        project = "00000000-0000-0000-0000-000000000001"
        raw = json.dumps({"id": project})
        for args in (
            ("--workspace", "other", "api", query, "--variables-json", raw),
            ("--workspace", "chosen", "api", query + " ", "--variables-json", raw),
            ("--workspace", "chosen", "api", query, "--variables-json", '{"id":"Example"}'),
            (
                "--workspace",
                "chosen",
                "api",
                query,
                "--variables-json",
                '{"id":"' + project + '","extra":true}',
            ),
            ("--workspace", "chosen", "--no-input", "milestone", "view", project, "--json"),
        ):
            with self.subTest(args=args), self.assertRaises(tracker_cli.TrackerError):
                child.read_json(args, optional=True)
        self.runner.assert_not_called()
        command = ("--workspace", "chosen", "api", query, "--variables-json", raw)
        self.assertEqual({}, child.read_json(command, optional=True))
        self.assertEqual(command, tuple(self.runner.call_args.args[0][1:]))

    def test_a_reader_can_only_request_linear_descriptions_by_bounded_workspace_issue_ids(
        self,
    ) -> None:
        source = tracker_source.declaration(
            {"provider": "linear", "kind": "project", "workspace": "chosen", "project": "Example"}
        )
        (self.root / ("linear.exe" if os.name == "nt" else "linear")).touch(mode=0o700)
        child = tracker_cli.TrackerCLI(
            source,
            deadline=self.clock() + 8.0,
            clock=self.clock,
            environ=self.environ,
            runner=self.runner,
        )
        query = tracker_cli.LINEAR_ISSUE_TEXT_QUERY
        identity = "00000000-0000-0000-0000-000000000001"
        many = [f"00000000-0000-0000-0000-{i:012d}" for i in range(21)]
        for workspace, operation, variables in (
            ("empty IDs", query, {"ids": []}),
            ("duplicate IDs", query, {"ids": [identity, identity]}),
            ("invalid ID", query, {"ids": ["other"]}),
            ("extra variable", query, {"ids": [identity], "other": True}),
            ("too many IDs", query, {"ids": many}),
            ("different query", "query { viewer { name } }", {"ids": [identity]}),
            ("other", query, {"ids": [identity]}),
        ):
            with self.subTest(case=workspace), self.assertRaises(tracker_cli.TrackerError):
                child.read_json(
                    (
                        "--workspace",
                        "other" if workspace == "other" else "chosen",
                        "api",
                        operation,
                        "--variables-json",
                        json.dumps(variables),
                    )
                )
        self.runner.assert_not_called()

    def test_missing_rooted_cli_starts_nothing(self) -> None:
        self.environ["PATH"] = "."
        with self.assertRaises(tracker_cli.TrackerError) as raised:
            self.child()
        self.assertEqual(tracker_cli.Reason.CLI_MISSING, raised.exception.reason)
        self.runner.assert_not_called()

    def test_all_calls_share_one_deadline_including_spawn_admission(self) -> None:
        child = self.child()
        child.read_json(COMMAND)
        self.clock.now = 106.0
        child.read_json(COMMAND)
        self.assertEqual(
            [8.0, 2.0], [call.kwargs["timeout"] for call in self.runner.call_args_list]
        )

        def expired_at_spawn(_argv: list[str], **options: Any) -> None:
            self.clock.now = 108.0
            options["before_spawn"]()
            self.fail("Expired command got through spawn admission")

        self.runner.side_effect = expired_at_spawn
        with self.assertRaises(tracker_cli.TrackerError) as raised:
            child.read_json(COMMAND)
        self.assertEqual(tracker_cli.Reason.TIMEOUT, raised.exception.reason)
        with self.assertRaises(tracker_cli.TrackerError):
            child.read_json(COMMAND)
        self.assertEqual(3, self.runner.call_count)

    def test_cli_refusals_are_closed_and_never_return_partial_stdout(self) -> None:
        cases = (
            (b"HTTP 401: Bad credentials", tracker_cli.Reason.SIGNED_OUT),
            (b"HTTP 403: API rate limit exceeded", tracker_cli.Reason.RATE_LIMITED),
            (b"HTTP 404: repository not found", tracker_cli.Reason.NOT_FOUND),
            (b"private stderr message", tracker_cli.Reason.CLI_FAILED),
        )
        for stderr, reason in cases:
            with self.subTest(reason=reason):

                def refuse(
                    argv: list[str], *, error: bytes = stderr, **options: Any
                ) -> subprocess.CompletedProcess[bytes]:
                    options["stdout"].write(b'{"complete":true}')
                    options["stderr"].write(error)
                    return subprocess.CompletedProcess(argv, 1)

                self.runner.side_effect = refuse
                with self.assertRaises(tracker_cli.TrackerError) as raised:
                    self.child().read_json(COMMAND)
                self.assertEqual(reason, raised.exception.reason)
                self.assertEqual(reason.value, str(raised.exception))

    def test_bad_json_and_both_post_run_caps_are_closed(self) -> None:
        cases = (
            (b'{"x": 1, "x": 2}', b"", tracker_cli.Reason.UNREADABLE_OUTPUT),
            (b'{"x": NaN}', b"", tracker_cli.Reason.UNREADABLE_OUTPUT),
            (b"\xff", b"", tracker_cli.Reason.UNREADABLE_OUTPUT),
            (b"x" * (256 * 1024 + 1), b"", tracker_cli.Reason.LIMIT_EXCEEDED),
            (b"[]", b"x" * (8 * 1024 + 1), tracker_cli.Reason.LIMIT_EXCEEDED),
        )
        for stdout, stderr, reason in cases:
            with self.subTest(reason=reason):

                def malformed(
                    argv: list[str], *, out: bytes = stdout, err: bytes = stderr, **options: Any
                ) -> subprocess.CompletedProcess[bytes]:
                    options["stdout"].write(out)
                    options["stderr"].write(err)
                    return subprocess.CompletedProcess(argv, 0)

                self.runner.side_effect = malformed
                with self.assertRaises(tracker_cli.TrackerError) as raised:
                    self.child().read_json(COMMAND)
                self.assertEqual(reason, raised.exception.reason)


@unittest.skipUnless(os.name == "posix", "Exercises POSIX process-group cleanup")
class TrackerRealChildTest(TrackerTestCase):
    # A real child and its descendant must die at the timeout and each active cap.
    REAL_TIME_TESTS = True

    def assert_group_stopped(self, stream: int | None, reason: tracker_cli.Reason) -> None:
        import fcntl  # noqa: PLC0415 - available only for the POSIX process-group proof

        self.binary.unlink()
        self.binary.symlink_to(sys.executable)
        marker = self.root / "descendant"
        program = """
import fcntl
import os
import shutil
import sys
import time

assert sys.stdin.buffer.read() == b''
read, write = os.pipe()
if os.fork() == 0:
    os.close(read)
    with open(sys.argv[1], 'w') as marker:
        fcntl.flock(marker, fcntl.LOCK_EX)
        os.write(marker.fileno(), b'ready')
        os.write(write, b'1')
        time.sleep(60)
    os._exit(0)
os.close(write)
assert os.read(read, 1) == b'1'
if sys.argv[2] != 'None':
    fd = int(sys.argv[2])
    while True:
        os.write(fd, b'x' * 4096)
        time.sleep(0.001)
time.sleep(60)
"""
        child = tracker_cli.TrackerCLI(
            SOURCE,
            deadline=time.monotonic() + (1.5 if stream is None else 5.0),
            environ=self.environ,
        )

        def helper_running(_pgid: int, _timeout: float) -> bool | None:
            # This controlled group has one helper. Its kernel lock lets the test observe its
            # exit even in sandboxes where the supervisor's native process-table probe is denied.
            try:
                with marker.open("rb") as handle:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            except FileNotFoundError:
                return None
            return False

        started = time.monotonic()
        with (
            mock.patch.object(supervise, "_group_running", side_effect=helper_running),
            self.assertRaises(tracker_cli.TrackerError) as raised,
        ):
            child.read_json(("-c", program, str(marker), str(stream)))
        self.assertEqual(reason, raised.exception.reason)
        self.assertLess(time.monotonic() - started, 5.0)
        self.assertEqual(b"ready", marker.read_bytes())
        self.assertFalse(helper_running(0, 0))

    def test_supervisor_does_not_spawn_after_the_absolute_deadline(self) -> None:
        with (
            mock.patch.object(supervise, "_spawn") as spawn,
            self.assertRaises(subprocess.TimeoutExpired),
        ):
            supervise.run([str(self.binary)], deadline=time.monotonic() - 1, timeout=8)
        spawn.assert_not_called()

    def test_fake_cli_timeout_kills_the_process_group(self) -> None:
        self.assert_group_stopped(None, tracker_cli.Reason.TIMEOUT)

    def test_fake_cli_stdout_overflow_kills_the_process_group(self) -> None:
        self.assert_group_stopped(1, tracker_cli.Reason.LIMIT_EXCEEDED)

    def test_fake_cli_stderr_overflow_kills_the_process_group(self) -> None:
        self.assert_group_stopped(2, tracker_cli.Reason.LIMIT_EXCEEDED)

    def test_invalidation_cancels_live_child_before_or_after_spawn_callback(self) -> None:
        self.binary.unlink()
        self.binary.symlink_to(sys.executable)
        for late in (False, True):
            with self.subTest(late=late):
                self.assert_child_cancelled_on_invalidation(late=late)

    def assert_child_cancelled_on_invalidation(self, *, late: bool) -> None:
        production_run = supervise.run

        def read(
            _source: tracker_source.Declaration, child: tracker_cli.TrackerCLI
        ) -> tracker_refresh.TrackerData:
            child.read_json(("-c", "import time; time.sleep(60)"))
            return tracker_refresh.TrackerData((), ())

        registered = threading.Event()
        release = threading.Event()
        finished = threading.Event()
        groups: list[supervise.Group] = []

        def run(argv: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
            on_spawn = options.pop("on_spawn", None)

            def register(group: supervise.Group) -> None:
                groups.append(group)
                if late:
                    registered.set()
                    self.assertTrue(release.wait(3.0))
                if on_spawn is not None:
                    on_spawn(group)
                registered.set()

            try:
                return production_run(argv, **options, on_spawn=register)
            finally:
                finished.set()

        refresh = tracker_refresh.TrackerRefresh(
            environ=self.environ, adapters={"github": read}, runner=run
        )
        with mock.patch.object(supervise, "_group_running", return_value=False):
            try:
                refresh.observe("one", (SOURCE,), enabled=True)
                self.assertTrue(registered.wait(3.0))
                (group,) = groups
                refresh.invalidate()
                release.set()
                self.assertTrue(finished.wait(1.0), "superseded child kept running")
                self.assertTrue(group.cancelled())
                self.assertFalse(group.running())
            finally:
                release.set()
                for group in groups:
                    group.cancel()
                self.assertTrue(finished.wait(3.0))


class TrackerSchedulingTest(unittest.TestCase):
    def test_other_provider_settles_while_four_github_reads_are_held(self) -> None:
        release = threading.Event()
        started = threading.Event()

        def blocked(
            _source: tracker_source.Declaration, _child: tracker_cli.TrackerCLI
        ) -> tracker_refresh.TrackerData:
            started.set()
            release.wait()
            raise tracker_cli.TrackerError(tracker_cli.Reason.TIMEOUT)

        def immediate(
            _source: tracker_source.Declaration, _child: tracker_cli.TrackerCLI
        ) -> tracker_refresh.TrackerData:
            raise tracker_cli.TrackerError(tracker_cli.Reason.UNKNOWN_WORKSPACE)

        linear = {
            "provider": "linear",
            "kind": "project",
            "workspace": "none",
            "project": "Example",
        }
        sources = tracker_source.declarations(
            [{**DECLARATION, "number": number} for number in range(1, 5)] + [linear]
        )
        refresh = tracker_refresh.TrackerRefresh(adapters={"github": blocked, "linear": immediate})

        def linear_reason() -> tracker_cli.Reason | None:
            return refresh.observe("same", sources, enabled=True)[-1].reason

        # Scheduling, not CLI lookup: runners without gh or linear on PATH would end at cli-missing.
        resolved = mock.patch.object(tracker_cli, "resolve", return_value=sys.executable)
        resolved.start()
        self.addCleanup(resolved.stop)
        try:
            linear_reason()
            self.assertTrue(started.wait(3))
            stop = time.monotonic() + 1
            reason = linear_reason()
            while reason == tracker_cli.Reason.REFRESHING and time.monotonic() < stop:
                time.sleep(0.005)
                reason = linear_reason()
            self.assertEqual(tracker_cli.Reason.UNKNOWN_WORKSPACE, reason)
        finally:
            refresh.invalidate()
            release.set()


class TrackerRefreshTest(TrackerTestCase):
    def test_failures_wait_as_long_as_successes_before_trying_again(self) -> None:
        self.runner.return_value = subprocess.CompletedProcess([], 4)
        self.runner.side_effect = None
        self.snapshot()
        failure = self.result(lambda: self.snapshot()[0])
        self.assertEqual(tracker_cli.Reason.SIGNED_OUT, failure.reason)

        self.clock.now += tracker_refresh.FRESH_SECONDS - 0.001
        self.assertEqual(failure, self.snapshot()[0])
        self.runner.assert_called_once()

    def test_a_retry_keeps_the_last_failure_until_the_new_read_finishes(self) -> None:
        self.runner.return_value = subprocess.CompletedProcess([], 4)
        self.runner.side_effect = None
        self.snapshot()
        failure = self.result(lambda: self.snapshot()[0])
        self.assertEqual(tracker_cli.Reason.SIGNED_OUT, failure.reason)

        entered = threading.Event()
        release = threading.Event()

        def retry(argv: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
            entered.set()
            if not release.wait(3):
                raise subprocess.TimeoutExpired(argv, options["timeout"])
            return self.complete(argv, **options)

        self.runner.side_effect = retry
        self.clock.now += tracker_refresh.FRESH_SECONDS
        try:
            (pending,) = self.snapshot()
            self.assertTrue(entered.wait(3))
            self.assertEqual(failure.reason, pending.reason)
            self.assertTrue(pending.retrying)
            self.assertEqual(pending, self.snapshot()[0])
            self.assertIsNone(pending.data)
            self.assertIsNone(pending.observed_at)
            self.assertEqual(2, self.runner.call_count)
        finally:
            release.set()
            observed = self.result(lambda: self.snapshot()[0])
        self.assertIsNotNone(observed.data)
        self.assertFalse(observed.retrying)

    def test_shutdown_keeps_an_expired_refusal_without_marking_it_as_retrying(self) -> None:
        self.runner.return_value = subprocess.CompletedProcess([], 4)
        self.runner.side_effect = None
        failure = self.result(lambda: self.snapshot()[0])
        self.assertEqual(tracker_cli.Reason.SIGNED_OUT, failure.reason)

        self.clock.now += tracker_refresh.FRESH_SECONDS
        with mock.patch.object(supervise, "_SHUTDOWN", threading.Event()):
            supervise.kill_all()
            self.assertEqual(failure, self.snapshot()[0])
            self.clock.now += 1
            self.assertEqual(failure, self.snapshot()[0])
            self.assertFalse(self.refresh._active)
            self.assertFalse(self.refresh._waiting)
        self.runner.assert_called_once()

    def test_only_one_off_thread_read_per_source_and_digest(self) -> None:
        entered = threading.Event()
        release = threading.Event()
        request_thread = threading.get_ident()

        def blocking(argv: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
            if argv[-1] == "7":
                self.assertNotEqual(request_thread, threading.get_ident())
                entered.set()
                self.assertTrue(release.wait(3.0))
            return self.complete(argv, **options)

        self.runner.side_effect = blocking
        try:
            (pending,) = self.snapshot()
            self.assertEqual(tracker_cli.Reason.REFRESHING, pending.reason)
            self.assertIsNone(pending.data)
            self.assertTrue(entered.wait(3.0))
            first, _ = self.snapshot(sources=(SOURCE, MORE))
            self.assertEqual(pending, first)
            next_source = self.result(lambda: self.snapshot(sources=(SOURCE, MORE))[1])
            self.assertIsNotNone(next_source.data)
            self.assertEqual(["7", "8"], [call.args[0][-1] for call in self.runner.call_args_list])
        finally:
            release.set()
        first = self.result(lambda: self.snapshot()[0])
        self.assertEqual(1, len(first.data.goals) if first.data else None)

    def test_expired_partial_and_failed_results_are_null_and_complete_empty_is_measured(
        self,
    ) -> None:
        self.snapshot()
        observed = self.result(lambda: self.snapshot()[0])
        self.assertEqual(100.0, observed.observed_at)
        # Just short of the refresh-ahead window, so no early read replaces the result.
        self.clock.now = 130.0 - tracker_refresh.AHEAD_SECONDS - 0.001
        self.assertEqual(observed, self.snapshot()[0])
        self.runner.assert_called_once()

        def partial(argv: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
            options["stdout"].write(b'{"complete":false,"has_goal":true}')
            return subprocess.CompletedProcess(argv, 0)

        self.runner.side_effect = partial
        self.clock.now = 130.0
        (expired,) = self.snapshot()
        self.assertEqual(tracker_cli.Reason.REFRESHING, expired.reason)
        self.assertIsNone(expired.data)
        self.assertIsNone(expired.observed_at)
        incomplete = self.result(lambda: self.snapshot()[0])
        self.assertEqual(tracker_cli.Reason.UNREADABLE_OUTPUT, incomplete.reason)
        self.assertIsNone(incomplete.data)
        self.assertEqual(2, self.runner.call_count)

        def empty(argv: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
            options["stdout"].write(b'{"complete":true}')
            return subprocess.CompletedProcess(argv, 0)

        self.runner.side_effect = empty
        self.clock.now += 30.0
        empty_result = self.result(lambda: self.snapshot()[0])
        self.assertEqual(tracker_refresh.TrackerData(goals=(), lanes=()), empty_result.data)
        self.assertIsNone(empty_result.reason)

        self.runner.side_effect = PermissionError(errno.EACCES, "fake CLI error")
        self.clock.now += 30.0
        refused = self.result(lambda: self.snapshot()[0])
        self.assertEqual(tracker_cli.Reason.CLI_FAILED, refused.reason)
        self.assertIsNone(refused.data)
        self.assertIsNone(refused.observed_at)

    def held_read(self) -> tuple[threading.Event, threading.Event]:
        entered = threading.Event()
        release = threading.Event()

        def held(argv: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
            entered.set()
            if not release.wait(3):
                raise subprocess.TimeoutExpired(argv, options["timeout"])
            return self.complete(argv, **options)

        self.runner.side_effect = held
        self.addCleanup(release.set)
        return entered, release

    def expiry(self, observed: tracker_refresh.Observation) -> float:
        self.assertIsNotNone(observed.observed_at)
        assert observed.observed_at is not None
        return observed.observed_at + tracker_refresh.FRESH_SECONDS

    def settled(self) -> None:
        stop = time.monotonic() + 3.0
        while self.refresh._active and time.monotonic() < stop:
            time.sleep(0.005)
        self.assertFalse(self.refresh._active)

    def test_a_result_near_expiry_stays_served_while_the_next_read_runs_ahead(self) -> None:
        observed = self.result(lambda: self.snapshot()[0])
        expires = self.expiry(observed)
        entered, release = self.held_read()

        self.clock.now = expires - tracker_refresh.AHEAD_SECONDS - 0.001
        self.assertEqual(observed, self.snapshot()[0])
        self.runner.assert_called_once()

        self.clock.now = expires - tracker_refresh.AHEAD_SECONDS + 0.001
        self.assertEqual(observed, self.snapshot()[0])
        self.assertTrue(entered.wait(3))
        # One read in flight: later polls inside the window serve the result and submit nothing.
        self.clock.now = expires - tracker_refresh.AHEAD_SECONDS + 2.0
        self.assertEqual(observed, self.snapshot()[0])
        self.assertEqual(2, self.runner.call_count)

        # Within the read's own deadline, so it lands as data.
        landed = expires - tracker_refresh.AHEAD_SECONDS + 3.0
        self.clock.now = landed
        release.set()
        stop = time.monotonic() + 3.0
        current = self.snapshot()[0]
        while current == observed and time.monotonic() < stop:
            self.assertIsNotNone(current.data)
            time.sleep(0.005)
            current = self.snapshot()[0]
        self.assertEqual(landed, current.observed_at)
        self.assertIsNotNone(current.data)
        self.assertIsNone(current.reason)

        # The old expiry passes without a gap, and the new result waits for its own window.
        self.clock.now = expires
        self.assertEqual(current, self.snapshot()[0])
        self.clock.now = self.expiry(current) - tracker_refresh.AHEAD_SECONDS - 0.001
        self.assertEqual(current, self.snapshot()[0])
        self.settled()
        self.assertEqual(2, self.runner.call_count)

    def test_a_stalled_read_ahead_still_lets_the_result_expire_on_time(self) -> None:
        observed = self.result(lambda: self.snapshot()[0])
        expires = self.expiry(observed)
        entered, release = self.held_read()

        self.clock.now = expires - tracker_refresh.AHEAD_SECONDS + 0.001
        self.assertEqual(observed, self.snapshot()[0])
        self.assertTrue(entered.wait(3))
        self.clock.now = expires - 0.001
        self.assertEqual(observed, self.snapshot()[0])

        self.clock.now = expires
        (expired,) = self.snapshot()
        self.assertEqual(tracker_cli.Reason.REFRESHING, expired.reason)
        self.assertIsNone(expired.data)
        self.assertIsNone(expired.observed_at)
        self.assertEqual((0,), self.refresh.remaining_ms((expired,)))
        self.assertEqual(2, self.runner.call_count)

        # The held read passed its own deadline, so it lands as a timeout rather than as data.
        release.set()
        late = self.result(lambda: self.snapshot()[0])
        self.assertEqual(tracker_cli.Reason.TIMEOUT, late.reason)
        self.assertIsNone(late.data)
        self.assertEqual(2, self.runner.call_count)

    def test_a_failed_read_ahead_keeps_the_result_until_it_expires(self) -> None:
        observed = self.result(lambda: self.snapshot()[0])
        expires = self.expiry(observed)
        self.runner.return_value = subprocess.CompletedProcess([], 4)
        self.runner.side_effect = None

        failed_at = expires - tracker_refresh.AHEAD_SECONDS + 0.001
        self.clock.now = failed_at
        self.assertEqual(observed, self.snapshot()[0])
        self.settled()
        self.assertEqual(2, self.runner.call_count)
        # The failure neither withdraws the fresh result early nor starts another read.
        self.clock.now = expires - 0.001
        self.assertEqual(observed, self.snapshot()[0])
        self.settled()
        self.assertEqual(2, self.runner.call_count)

        self.clock.now = expires
        (failure,) = self.snapshot()
        self.assertEqual(tracker_cli.Reason.SIGNED_OUT, failure.reason)
        self.assertIsNone(failure.data)
        self.assertFalse(failure.retrying)
        self.settled()
        self.assertEqual(2, self.runner.call_count)

        # A failure still waits its full freshness time before the next try.
        self.clock.now = failed_at + tracker_refresh.FRESH_SECONDS - 0.001
        self.assertEqual(failure, self.snapshot()[0])
        self.settled()
        self.assertEqual(2, self.runner.call_count)
        self.clock.now = failed_at + tracker_refresh.FRESH_SECONDS
        (pending,) = self.snapshot()
        self.assertEqual(tracker_cli.Reason.SIGNED_OUT, pending.reason)
        self.assertTrue(pending.retrying)
        self.settled()
        self.assertEqual(3, self.runner.call_count)

    def test_a_freed_slot_goes_to_an_expired_source_before_a_read_ahead(self) -> None:
        ahead_source, expired_source = SOURCE, MORE
        numbers = [str(number) for number in range(11, 11 + tracker_refresh.MAX_WORKERS)]
        holders = tuple(
            tracker_source.declaration({**DECLARATION, "number": int(number)}) for number in numbers
        )
        released = {number: threading.Event() for number in numbers}
        later = threading.Event()
        entered = threading.Semaphore(0)
        self.addCleanup(later.set)
        for event in released.values():
            self.addCleanup(event.set)

        def run(argv: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
            if argv[-1] in released:
                entered.release()
            gate = released.get(argv[-1], later)
            if not gate.wait(3):
                raise subprocess.TimeoutExpired(argv, options["timeout"])
            return self.complete(argv, **options)

        self.clock.now = 100.0
        self.assertIsNotNone(self.result(lambda: self.snapshot(sources=(expired_source,))[0]).data)
        self.clock.now = 110.0
        valid = self.result(lambda: self.snapshot(sources=(ahead_source,))[0])
        self.runner.side_effect = run
        self.snapshot(sources=holders)
        self.assertEqual(tracker_refresh.MAX_WORKERS, len(self.refresh._active))
        # Each holder is inside its read before the clock passes their deadlines.
        for _ in holders:
            self.assertTrue(entered.acquire(timeout=3))

        # The expired source shows nothing; the other still has 9 s of a valid result.
        self.clock.now = 131.0
        ahead, expired = self.snapshot(sources=(ahead_source, expired_source))
        self.assertEqual(valid, ahead)
        self.assertEqual(tracker_cli.Reason.REFRESHING, expired.reason)

        released[numbers[0]].set()
        stop = time.monotonic() + 3.0
        while (
            ahead_source.key not in self.refresh._active
            and expired_source.key not in self.refresh._active
            and time.monotonic() < stop
        ):
            time.sleep(0.005)
        self.assertIn(expired_source.key, self.refresh._active)
        self.assertNotIn(ahead_source.key, self.refresh._active)

    def test_settings_changes_removal_and_disabling_discard_cached_values(self) -> None:
        self.assertIsNotNone(self.result(lambda: self.snapshot()[0]).data)
        (disabled,) = self.snapshot(enabled=False)
        self.assertEqual(tracker_cli.Reason.DISABLED, disabled.reason)
        self.assertIsNone(disabled.data)
        self.assertEqual(1, self.runner.call_count)
        for digest in ("one", "two"):
            (pending,) = self.snapshot(digest)
            self.assertEqual(tracker_cli.Reason.REFRESHING, pending.reason)
            self.assertIsNone(pending.data)

            def read_digest(name: str = digest) -> tracker_refresh.Observation:
                return self.snapshot(name)[0]

            self.assertIsNotNone(self.result(read_digest).data)
        self.assertEqual((), self.snapshot(sources=()))
        self.assertIsNone(self.snapshot("two")[0].data)
        self.result(lambda: self.snapshot("two")[0])
        self.assertEqual(4, self.runner.call_count)

    def test_reversions_run_one_current_replacement_without_another_fetch(self) -> None:
        for enabled in (False, True):
            with self.subTest(intermediate_enabled=enabled):
                self.assert_reversion_refreshes(intermediate_enabled=enabled)

    def assert_reversion_refreshes(self, *, intermediate_enabled: bool) -> None:
        self.runner.reset_mock()
        entered = threading.Event()
        release = threading.Event()
        replacement = threading.Event()
        replacement_can_finish = threading.Event()

        def blocked(argv: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
            if self.runner.call_count == 1:
                entered.set()
                self.assertTrue(release.wait(3.0))
                return self.complete(argv, **options)
            replacement.set()
            self.assertTrue(replacement_can_finish.wait(3.0))
            options["stdout"].write(b'{"complete":true}')
            return subprocess.CompletedProcess(argv, 0)

        self.runner.side_effect = blocked
        try:
            self.snapshot()
            self.assertTrue(entered.wait(3.0))
            self.snapshot("two", enabled=intermediate_enabled)
            self.assertEqual(tracker_cli.Reason.REFRESHING, self.snapshot()[0].reason)
            self.assertEqual(1, self.runner.call_count)
            release.set()
            self.assertTrue(replacement.wait(3.0), "replacement needed another fetch")
            self.assertEqual(tracker_cli.Reason.REFRESHING, self.snapshot()[0].reason)
        finally:
            release.set()
            replacement_can_finish.set()
        read = self.result(lambda: self.snapshot()[0])
        self.assertEqual(tracker_refresh.TrackerData(goals=(), lanes=()), read.data)
        self.assertEqual(2, self.runner.call_count)
        self.refresh.invalidate()

    def test_worker_slots_and_queue_are_bounded_and_drain_without_another_fetch(self) -> None:
        release = threading.Event()
        all_slots = threading.Event()
        drained = threading.Event()
        sources = tuple(
            tracker_source.declaration({**DECLARATION, "number": number}) for number in range(1, 7)
        )

        def blocking(argv: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
            if self.runner.call_count >= 4:
                all_slots.set()
            self.assertTrue(release.wait(3.0))
            if self.runner.call_count >= 6:
                drained.set()
            return self.complete(argv, **options)

        self.runner.side_effect = blocking
        try:
            pending = self.snapshot(sources=sources)
            self.assertEqual([tracker_cli.Reason.REFRESHING] * 6, [item.reason for item in pending])
            self.assertTrue(all_slots.wait(3.0))
            self.assertEqual(4, self.runner.call_count)
        finally:
            release.set()
        self.assertTrue(drained.wait(3.0))
        self.assertEqual(6, self.runner.call_count)

    def test_shutdown_discards_waiting_sources_without_starting_more_workers(self) -> None:
        release = threading.Event()
        workers: list[threading.Thread] = []
        sources = tuple(
            tracker_source.declaration({**DECLARATION, "number": number}) for number in range(1, 11)
        )
        thread_start = threading.Thread.start

        def start(thread: threading.Thread) -> None:
            workers.append(thread)
            if len(workers) <= 4:
                thread_start(thread)

        def blocked(argv: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
            self.assertTrue(release.wait(3.0))
            return self.complete(argv, **options)

        self.runner.side_effect = blocked
        with (
            mock.patch.object(supervise, "_SHUTDOWN", threading.Event()),
            mock.patch.object(threading.Thread, "start", autospec=True, side_effect=start),
        ):
            self.snapshot(sources=sources)
            initial = tuple(workers)
            try:
                self.assertEqual(4, len(initial))
                supervise.kill_all()
            finally:
                release.set()
                for worker in initial:
                    worker.join(3.0)
                    self.assertFalse(worker.is_alive())
            self.snapshot("after shutdown", sources=sources)
            self.assertEqual(4, len(workers))
            self.assertFalse(self.refresh._waiting)

    def test_result_completed_after_the_deadline_is_withdrawn(self) -> None:
        def late(argv: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
            self.clock.now += 8.0
            return self.complete(argv, **options)

        self.runner.side_effect = late
        read = self.result(lambda: self.snapshot()[0])
        self.assertEqual(tracker_cli.Reason.TIMEOUT, read.reason)
        self.assertIsNone(read.data)


@unittest.skipIf(os.name == "nt", "Plan settings require POSIX directory descriptors")
class TrackerEntryPointTest(TrackerTestCase):
    def application(self, *flags: str) -> Any:
        options = cli.build_parser().parse_args(["--no-git", *flags])
        config, _ = cli.build_runtime(options, started=0.0)
        config = replace(config, state_home=str(self.root))
        runtime = state.build_runtime_state(config, started=0.0)
        runtime.plan_trackers = self.refresh
        return SimpleNamespace(
            config=config, state=runtime, clock=time.time, monotonic=time.monotonic
        )

    def declare(self) -> None:
        (self.root / "compass-plan.json").write_text(
            json.dumps({"version": 1, "trackers": [DECLARATION]}), encoding="utf-8"
        )

    def test_an_unstored_workspace_stays_visible_while_github_has_not_timed_out(self) -> None:
        github = {"provider": "github", "kind": "parent-issue", "repo": "owner/repo", "number": 7}
        linear = {
            "provider": "linear",
            "kind": "project",
            "workspace": "no-such-ws",
            "project": "Example",
        }
        (self.root / ("linear.exe" if os.name == "nt" else "linear")).touch(mode=0o700)
        (self.root / settings.FILENAME).write_text(
            json.dumps({"version": 1, "trackers": [github, linear]}), encoding="utf-8"
        )
        github_started = threading.Event()
        github_timeout = threading.Event()

        def run(argv: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
            if argv[0] == str(self.binary):
                github_started.set()
                github_timeout.wait(3)
                raise subprocess.TimeoutExpired(argv, options["timeout"])
            options["stderr"].write(b"Workspace not found in credentials")
            return subprocess.CompletedProcess(argv, 4)

        self.refresh = tracker_refresh.TrackerRefresh(
            environ=self.environ,
            clock=self.clock,
            runner=run,
        )
        app = self.application()
        declarations = (tracker_source.declaration(github), tracker_source.declaration(linear))
        digest = tracker_source_digest(self.root)
        started = self.clock()
        try:
            request(app)
            self.assertTrue(github_started.wait(3))
            immediate = self.result(lambda: self.snapshot(digest, sources=declarations)[1])
            self.assertEqual(tracker_cli.Reason.UNKNOWN_WORKSPACE, immediate.reason)

            # The old failure cache had expired, but GitHub still had time on its deadline.
            self.clock.now = started + 6
            body = json.loads(request(app)[2])
            self.assertEqual(
                [("refreshing", "refreshing"), ("refused", "unknown-workspace")],
                [(source["state"], source["reason"]) for source in body["sources"]],
            )
            self.assertEqual([], body["goals"])
            self.assertEqual([], body["lanes"])
            self.assertIsNone(body["trackerRead"])
        finally:
            self.clock.now = started + tracker_refresh.REFRESH_SECONDS
            github_timeout.set()
            hung = self.result(lambda: self.snapshot(digest, sources=declarations)[0])
        self.assertEqual(tracker_cli.Reason.TIMEOUT, hung.reason)
        self.clock.now = started + 10
        body = json.loads(request(app)[2])
        self.assertEqual(
            [("refused", "timeout"), ("refused", "unknown-workspace")],
            [(source["state"], source["reason"]) for source in body["sources"]],
        )

    def test_only_admitted_fetch_with_declaration_starts_tracker_even_with_git_off(self) -> None:
        app = self.application()
        with mock.patch.object(threading.Thread, "start") as starts:
            self.assertEqual(200, request(app)[0])
            starts.assert_not_called()
        self.runner.assert_not_called()
        self.declare()
        started = threading.Event()

        def run(argv: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
            started.set()
            return self.complete(argv, **options)

        self.runner.side_effect = run
        self.assertEqual(200, request(app)[0])
        self.assertTrue(started.wait(3.0))
        self.assertIsNotNone(
            self.result(
                lambda: self.refresh.observe(
                    tracker_source_digest(self.root), (SOURCE,), enabled=True
                )[0]
            ).data
        )
        self.runner.assert_called_once()

    def test_refused_requests_start_zero_tracker_threads(self) -> None:
        self.declare()
        for options in ({"headers": "Forwarded: for=192.0.2.1\r\n"}, {"peer": "192.0.2.1"}):
            with (
                self.subTest(options=options),
                mock.patch.object(threading.Thread, "start") as starts,
            ):
                app = self.application()
                app.state.plan_trackers = tracker_refresh.TrackerRefresh(environ=self.environ)
                status, _, _ = request(app, **options)
                starts.assert_not_called()
                self.assertEqual(403, status)

    def test_overlapping_fetches_cannot_launch_from_settings_older_than_a_deletion(self) -> None:
        self.declare()
        app = self.application()
        first_loading = threading.Event()
        second_requesting = threading.Event()
        second_loaded_old = threading.Event()
        deleted = threading.Event()
        first_returned = threading.Event()
        thread_start = threading.Thread.start
        real_load = settings.load

        def load(*args: Any, **kwargs: Any) -> settings.Loaded:
            if not second_requesting.is_set():
                first_loading.set()
                self.assertTrue(deleted.wait(3.0))
                return real_load(*args, **kwargs)
            loaded = real_load(*args, **kwargs)
            if loaded.settings is not None:
                second_loaded_old.set()
                self.assertTrue(first_returned.wait(3.0))
            return loaded

        def second() -> tuple[int, bytes, bytes]:
            second_requesting.set()
            return request(app)

        def start(thread: threading.Thread) -> None:
            if thread.name != "compass-plan-tracker":
                thread_start(thread)

        with (
            mock.patch.object(settings, "load", side_effect=load),
            mock.patch.object(
                threading.Thread, "start", autospec=True, side_effect=start
            ) as starts,
            ThreadPoolExecutor(2) as pool,
        ):
            first = pool.submit(request, app)
            try:
                self.assertTrue(first_loading.wait(3.0))
                later = pool.submit(second)
                self.assertTrue(second_requesting.wait(3.0))
                # Give an unserialized load time to retain the old settings before deletion.
                second_loaded_old.wait(0.25)
                (self.root / "compass-plan.json").unlink()
                deleted.set()
                self.assertEqual({"state": "not-configured"}, json.loads(first.result(3.0)[2]))
                first_returned.set()
                self.assertEqual({"state": "not-configured"}, json.loads(later.result(3.0)[2]))
                self.assertFalse(
                    any(
                        call.args[0].name == "compass-plan-tracker"
                        for call in starts.call_args_list
                    )
                )
            finally:
                deleted.set()
                first_returned.set()

    def test_run_wide_off_switches_start_zero_tracker_processes(self) -> None:
        self.declare()
        for flag, status in (("--no-plan", 404), ("--no-plan-trackers", 200)):
            with self.subTest(flag=flag):
                with mock.patch.object(threading.Thread, "start") as starts:
                    self.assertEqual(status, request(self.application(flag))[0])
                    starts.assert_not_called()
                self.runner.assert_not_called()

    def test_the_guide_keeps_a_sparse_mixed_plans_local_log_available(self) -> None:
        guide = (SERVER_PATH.parents[3] / "docs/how-to/17-work-map.md").read_text(encoding="utf-8")
        stopping = " ".join(guide.split("- Start Compass with ", 1)[1].split("\n\n", 1)[0].split())
        flag = stopping.split("`")[1]
        fixture = Path(__file__).parent / "fixtures/plan/stand-in.json"
        log = json.loads(fixture.read_bytes())["log"]
        event_log = self.root / "events.log"
        event_log.write_text("ask a1 Sample question?\n", encoding="utf-8")
        document = {"version": 1, "log": {**log, "path": str(event_log)}, "trackers": [DECLARATION]}
        path = self.root / settings.FILENAME
        path.write_text(json.dumps(document), encoding="utf-8")
        app = self.application(flag)
        body = json.loads(request(app)[2])
        self.assertEqual(body["state"], "ready")
        self.assertEqual([ask["text"] for ask in body["asks"]], ["Sample question?"])
        self.runner.assert_not_called()
        del document["trackers"]
        path.write_text(json.dumps(document), encoding="utf-8")
        self.assertEqual(
            json.loads(request(app)[2]), {"state": "refused", "reason": "malformed settings"}
        )
        self.assertIn("use the flag so the local log stays available", stopping)
        self.assertIn(
            "only if the remaining settings are valid as a standalone file plan", stopping
        )

    def test_diagnose_reports_each_declaration_and_rooted_cli_without_running_it(self) -> None:
        self.declare()
        with (
            mock.patch.dict(os.environ, self.environ, clear=True),
            mock.patch.object(supervise, "run") as default_runner,
        ):
            report = diagnostics._plan_report(self.application().state)
            disabled = diagnostics._plan_report(self.application("--no-plan-trackers").state)
            no_plan = diagnostics._plan_report(self.application("--no-plan").state)
            with mock.patch.dict(os.environ, {"PATH": "."}):
                missing = diagnostics._plan_report(self.application().state)
        self.assertEqual(
            [
                {
                    "provider": "github",
                    "kind": "milestone",
                    "executable": "gh",
                    "resolves": True,
                    "reason": None,
                    "measurement": None,
                }
            ],
            report["trackers"],
        )
        self.assertEqual("disabled", disabled["trackers"][0]["reason"])
        self.assertEqual([], no_plan["trackers"])
        self.assertEqual("cli-missing", missing["trackers"][0]["reason"])
        self.assertIn(
            "github milestone (gh): resolves, not measured",
            "\n".join(diagnostics._plan_lines(report)),
        )
        self.assertNotIn("owner/repo", json.dumps(report))
        default_runner.assert_not_called()
        self.runner.assert_not_called()

    def test_tracker_only_session_summary_stays_silent_and_local(self) -> None:
        doc = {"version": 1, "trackers": [DECLARATION], "summary": {"enabled": True}}
        (self.root / "compass-plan.json").write_text(json.dumps(doc), encoding="utf-8")
        with mock.patch.object(supervise, "run") as launch:
            self.assertEqual("", publish.session_summary(str(self.root), lane="goal"))
            self.assertEqual(
                "", publish.session_summary(str(self.root), lane=None, cwd=str(self.root))
            )
        launch.assert_not_called()

    def test_a_reader_can_configure_review_labels_for_a_github_project(self) -> None:
        from .test_plan_github import PROJECT  # noqa: PLC0415

        path = self.root / settings.FILENAME
        for labels in (["needs-review"], ["different-label"]):
            with self.subTest(labels=labels):
                path.write_text(
                    json.dumps(
                        {
                            "version": 1,
                            "trackers": [
                                {
                                    **PROJECT,
                                    "ask_labels": labels,
                                    "review_labels": ["needs-review"],
                                }
                            ],
                        }
                    ),
                    encoding="utf-8",
                )
                loaded = settings.load(str(self.root), git_enabled=False)
                if labels == ["needs-review"]:
                    self.assertIsNotNone(loaded.settings)
                    assert loaded.settings is not None
                    self.assertEqual(("needs-review",), loaded.settings.trackers[0].review_labels)
                else:
                    self.assertIsNone(loaded.settings)
                    self.assertIn(
                        "add each review label to ask_labels", settings.report(loaded)["reason"]
                    )

    def test_a_reader_gets_a_next_step_for_review_labels_outside_the_ask_list(self) -> None:
        for declaration in (
            DECLARATION,
            {
                "provider": "linear",
                "kind": "project",
                "workspace": "orchard",
                "project": "Orchard plan",
            },
        ):
            for value, message in (
                (["needs-review"], "add each review label to ask_labels"),
                ("needs-review", "invalid review_labels (a list of 1 to 32"),
                ([], "invalid review_labels (a list of 1 to 32"),
                ([" "], "invalid review_labels (a list of 1 to 32"),
                (["x" * 129], "invalid review_labels (a list of 1 to 32"),
                ([str(n) for n in range(33)], "invalid review_labels (a list of 1 to 32"),
                (["needs-review"] * 2, "invalid review_labels (a list of 1 to 32"),
            ):
                with self.subTest(provider=declaration["provider"], value=value):
                    path = self.root / settings.FILENAME
                    path.write_text(
                        json.dumps(
                            {
                                "version": 1,
                                "trackers": [
                                    {
                                        **declaration,
                                        "ask_labels": ["needs-me"],
                                        "review_labels": value,
                                    }
                                ],
                            }
                        ),
                        encoding="utf-8",
                    )
                    loaded = settings.load(str(self.root), git_enabled=False)
                    self.assertIsNone(loaded.settings)
                    self.assertIn(message, settings.report(loaded)["reason"])

    def test_diagnose_names_invalid_ask_labels_without_echoing_them_or_reading_github(self) -> None:
        canary = "synthetic-privately-named-label"
        for invalid in (
            [],
            [""],
            ["   "],
            [canary, canary],
            ["x" * 129],
            [f"label-{n}" for n in range(33)],
            canary,
            None,
        ):
            with self.subTest(invalid=invalid):
                (self.root / settings.FILENAME).write_text(
                    json.dumps(
                        {"version": 1, "trackers": [{**DECLARATION, "ask_labels": invalid}]}
                    ),
                    encoding="utf-8",
                )
                report = diagnostics._plan_report(self.application().state)
                lines = "\n".join(diagnostics._plan_lines(report))
                self.assertIn("Plan settings", lines)
                self.assertIn("Tracker 1: invalid ask_labels (a list of 1 to 32", lines)
                self.assertNotIn(canary, lines)
                self.runner.assert_not_called()

    def test_a_reader_can_find_the_invalid_completion_condition_in_diagnosis(self) -> None:
        from . import test_plan_github as github  # noqa: PLC0415

        canary = "synthetic-private-text"
        linear = {
            "provider": "linear",
            "kind": "project",
            "workspace": "orchard-labs",
            "project": "Orchard inventory",
        }
        for source in (
            {**DECLARATION, "number": 8},
            github.PARENT,
            github.PROJECT,
            linear,
            {**linear, "kind": "milestone", "milestone": "Spring survey"},
        ):
            for invalid in (None, 1, [canary], "", "   ", canary + "\t", "x" * 129):
                with self.subTest(
                    provider=source["provider"], kind=source["kind"], invalid=invalid
                ):
                    (self.root / settings.FILENAME).write_text(
                        json.dumps(
                            {
                                "version": 1,
                                "trackers": [DECLARATION, {**source, "done_when": invalid}],
                            }
                        ),
                        encoding="utf-8",
                    )
                    app = self.application()
                    lines = "\n".join(diagnostics._plan_lines(diagnostics._plan_report(app.state)))
                    self.assertIn(
                        "Tracker 2: invalid done_when (a nonblank string of at most "
                        "128 characters on one line without control characters)",
                        lines,
                    )
                    self.assertNotIn(canary, lines)
                    self.assertEqual(
                        {"state": "refused", "reason": "malformed settings"},
                        json.loads(request(app)[2]),
                    )

    def test_invalid_workspace_tracker_ask_labels_are_refused_before_any_read(self) -> None:
        canary = "synthetic-privately-named-label"
        reason = settings.MALFORMED
        for kind, selector in (("project", {}), ("milestone", {"milestone": "Spring survey"})):
            for labels in ([canary, canary], [], None):
                with self.subTest(kind=kind, labels=labels):
                    source = {
                        "provider": "linear",
                        "kind": kind,
                        "workspace": "orchard-labs",
                        "project": "Orchard inventory",
                        "ask_labels": labels,
                        **selector,
                    }
                    (self.root / settings.FILENAME).write_text(
                        json.dumps({"version": 1, "trackers": [DECLARATION, source]}),
                        encoding="utf-8",
                    )
                    app = self.application()
                    with mock.patch.object(threading.Thread, "start") as starts:
                        report = diagnostics._plan_report(app.state)
                        status, _, body = request(app)
                    starts.assert_not_called()
                    self.runner.assert_not_called()
                    self.assertEqual([], report["trackers"])
                    lines = "\n".join(diagnostics._plan_lines(report))
                    self.assertIn("Tracker 2: invalid ask_labels (a list of 1 to 32", lines)
                    self.assertNotIn(canary, lines)
                    self.assertEqual(200, status)
                    self.assertEqual({"state": "refused", "reason": reason}, json.loads(body))


def tracker_source_digest(root: Path) -> str:
    plan = settings.load(str(root)).settings
    assert plan is not None
    return plan.digest


@unittest.skipIf(os.name == "nt", "Plan settings require POSIX directory descriptors")
class TrackerStatusDiagnosisTest(TrackerTestCase):
    def setUp(self) -> None:
        super().setUp()
        from . import test_plan_github as github  # noqa: PLC0415 - replays share TrackerTestCase

        self.github = github
        self.wall = 1_700_000_000.0
        (self.root / "linear").touch(mode=0o700)
        self.github_reply = github.project_page()
        self.linear_rows = [
            linear.issue(name="Survey queue", kind="unstarted"),
            linear.issue(4, name="Built, not shown", kind="started"),
        ]
        self.environ["COMPASS_HOME"] = str(self.root)
        self.providers = (
            {**github.PROJECT, "issue_text": False},
            {**linear.DECLARATION, "words": {"Built, not shown": "done"}, "issue_text": False},
        )
        self.write_settings(*self.providers)
        self.board = self.start_board()

    def start_board(self) -> Application:
        with (
            mock.patch.dict(os.environ, self.environ, clear=True),
            mock.patch.object(
                tracker_refresh,
                "TrackerRefresh",
                side_effect=partial(
                    tracker_refresh.TrackerRefresh, clock=self.clock, runner=self.replay
                ),
            ),
        ):
            options = cli.build_parser().parse_args(["--no-git"])
            config, runtime = cli.build_runtime(options, started=0.0)
        return cli.build_application(config, runtime, record_history=False)

    def write_settings(self, *sources: dict[str, Any]) -> None:
        (self.root / settings.FILENAME).write_text(
            json.dumps({"version": 1, "trackers": sources}), encoding="utf-8"
        )

    def replay(self, argv: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
        body: object
        if argv[0] == str(self.binary):
            command = " ".join(argv)
            if "query ProjectFields" in command:
                body = self.github.project_fields(self.github.STATUS_FIELD)
            elif "query ProjectIssues" in command:
                body = self.github_reply
            else:
                return subprocess.CompletedProcess(argv, 1)
        elif argv[4:6] == ["project", "view"]:
            body = linear.PROJECT_ROW
        elif argv[4:6] == ["issue", "query"]:
            body = self.linear_rows
        else:
            return subprocess.CompletedProcess(argv, 1)
        options["stdout"].write(json.dumps(body).encode())
        return subprocess.CompletedProcess(argv, 0)

    def github_words(self, *words: str) -> None:
        self.github_reply = self.github.project_page(
            *(
                self.github.project_item(self.github.issue(n), word)
                for n, word in enumerate(words, 1)
            )
        )

    def read_board(self, *reasons: str | None) -> dict[str, Any]:
        stop = time.monotonic() + 3.0
        with mock.patch("time.time", side_effect=lambda: self.wall):
            while time.monotonic() < stop:
                code, _, raw = request(self.board)
                self.assertEqual(200, code)
                reply: dict[str, Any] = json.loads(raw)
                measured = tuple(row["reason"] for row in reply["sources"])
                if measured == reasons:
                    return reply
                time.sleep(0.005)
        msg = f"Board did not settle to {reasons!r}, last reasons were {measured!r}"
        raise AssertionError(msg)

    def diagnose(self, *extra_flags: str, as_json: bool = False) -> str:
        flags = ["--diagnose", "--no-git", *extra_flags]
        if as_json:
            flags.append("--json")
        output = StringIO()
        with (
            mock.patch.dict(os.environ, self.environ, clear=True),
            mock.patch("time.time", side_effect=lambda: self.wall),
            mock.patch.object(
                tracker_refresh.TrackerRefresh,
                "observe",
                side_effect=AssertionError("tracker dispatch"),
            ) as observe,
            mock.patch.object(
                supervise, "run", side_effect=AssertionError("tracker process")
            ) as run,
            mock.patch.object(
                loopback_transport, "exchange", side_effect=AssertionError("loopback exchange")
            ) as exchange,
            redirect_stdout(output),
        ):
            self.assertEqual(0, cli.main(flags))
        observe.assert_not_called()
        run.assert_not_called()
        exchange.assert_not_called()
        return output.getvalue()

    def test_a_reader_sees_each_source_word_without_a_tracker_dispatch_or_loopback_exchange(
        self,
    ) -> None:
        self.github_words("On Watch", "In Workshop", "On Watch")
        self.read_board(None, None)
        output = self.diagnose()
        self.assertIn("Tracker 1. github project (gh)", output)
        self.assertIn("Tracker 2. linear project (linear)", output)
        self.assertIn("Status not in your words map (tracker 1): On Watch", output)
        self.assertIn("Status not in your words map (tracker 2): Survey queue", output)
        trackers = json.loads(self.diagnose(as_json=True))["plan"]["trackers"]
        self.assertEqual(["On Watch"], (trackers[0].get("statuses") or {}).get("unmapped"))
        self.assertEqual(["Survey queue"], trackers[1]["statuses"]["unmapped"])

    def test_a_reader_sees_that_tracker_statuses_were_not_checked_until_a_read_completes(
        self,
    ) -> None:
        self.assertIn("Tracker statuses were not checked", self.diagnose())
        trackers = json.loads(self.diagnose(as_json=True))["plan"]["trackers"]
        self.assertIsNone(trackers[0]["statuses"])
        self.github_reply = {"errors": [{"message": "initial read failed"}]}
        self.read_board("cli-failed", None)
        trackers = json.loads(self.diagnose(as_json=True))["plan"]["trackers"]
        self.assertIsNone(trackers[0]["statuses"])
        self.clock.now += 31
        self.github_words()
        self.read_board(None, None)
        self.assertIn("No unmapped tracker statuses", self.diagnose())
        trackers = json.loads(self.diagnose(as_json=True))["plan"]["trackers"]
        self.assertEqual([], (trackers[0].get("statuses") or {}).get("unmapped"))

    def test_a_reader_sees_ordinary_status_names_and_screened_private_values(self) -> None:
        ordinary = (
            "Built, not shown",
            "QA 2",
            "Won't fix",
            "E\u0301valuation",
            "In Review - QA",
            "Café-P review",
            "Cafe\u0301-P review",
            "हिंदी-P review",
        )
        longest = "Stage " + "x" * 58
        refused = (
            "sk-" + "s" * 36,
            "https://example.test/private",
            "0123456789abcdef" * 2,
            "abcdef" * 5,
            "Ph4se" * 6,
            "Phase 1234",
            "Stage" + "\u200b" + "Hidden",
            "Ready" + "\u034f",
            "999",
            longest + "x",
        )
        self.write_settings(self.providers[0], {**self.providers[1], "words": {"Done": "done"}})
        self.github_words(*ordinary, longest, *refused)
        self.linear_rows = [
            linear.issue(n, name=word) for n, word in enumerate((*ordinary, *refused), 1)
        ]
        self.read_board(None, None)

        output = self.diagnose(as_json=True)
        text = self.diagnose()
        self.assertIn("Status not recognised (tracker 1)", text)
        self.assertNotIn("Status not recognised (tracker 1): Status not recognised", text)
        trackers = json.loads(output)["plan"]["trackers"]
        for index, names in enumerate(([*ordinary, longest], list(ordinary)), 1):
            with self.subTest(index=index):
                for name in names:
                    self.assertIn(f"(tracker {index}): {name}", text)
                self.assertEqual(
                    [*names, "Status not recognised"], trackers[index - 1]["statuses"]["unmapped"]
                )
                record = self.root / f"compass-plan-tracker-status-{index}.json"
                self.assertEqual(0o600, record.stat().st_mode & 0o777)
                self.assertEqual(
                    [*names, "Status not recognised"], json.loads(record.read_bytes())["unmapped"]
                )
                for word in refused:
                    self.assertNotIn(word, output)
                    self.assertNotIn(word, text)

    def test_a_reader_sees_a_generic_tracker_status_for_a_credential_joined_by_a_hyphen(
        self,
    ) -> None:
        # Built at runtime so no credential-shaped literal sits in the file.
        credential = "glpat-" + "aB2cD" * 4
        joined = ("Done-" + credential, "Done - " + credential)
        ordinary = ("In Review-QA", "Built-not-shown")
        self.write_settings(self.providers[0], {**self.providers[1], "words": {"Other": "done"}})
        self.github_words(*ordinary, *joined)
        self.linear_rows = [
            linear.issue(n, name=word) for n, word in enumerate((*ordinary, *joined), 1)
        ]
        self.read_board(None, None)

        output = self.diagnose(as_json=True)
        text = self.diagnose()
        trackers = json.loads(output)["plan"]["trackers"]
        for index in (1, 2):
            with self.subTest(index=index):
                self.assertEqual(
                    [*ordinary, "Status not recognised"],
                    trackers[index - 1]["statuses"]["unmapped"],
                )
                for name in ordinary:
                    self.assertIn(f"(tracker {index}): {name}", text)
        self.assertFalse(credential in output, "json displayed the screened value")
        self.assertFalse(credential in text, "text displayed the screened value")

    def test_a_reader_sees_hyphenated_tracker_statuses_whose_second_half_holds_a_cue_word(
        self,
    ) -> None:
        # Each credential-shaped value is built at runtime so no literal sits in the file.
        basic = "dXNl" + "cjpw" + "YXNz"
        passphrase = "-".join(word.capitalize() for word in ("amber", "river", "stone", "lantern"))
        named = (
            "Docs-Basic JavaScript",
            "Needs-default password Reset",
            "Needs-Default - Password Reset",
            "Ops--dry-run",
            "Ops --password",
            "Ops --secretary review",
            "Ops-Docs-Basic JavaScript",
            "Docs-BASIC JavaScript",
        )
        gitlab = "glpat-" + "aB2cD" * 4
        joins = (
            ("Done-", gitlab),
            ("Ops-QA-", gitlab),
            ("Ops-", "xoxb-" + "aBcDeFgHiJ" * 2),
            ("Done-Basic ", basic),
            ("Docs-bAsIc ", basic),
            ("Docs-Basic ", "aBcDeFgH" + "iJk"),
            ("Done-", "glpat-" + "Abcdef-" + "Ghijkl-" + "Mnopqr"),
            ("Needs-default password ", "Re" + "s3t"),
            ("Needs-default password ", "Q" + "w" * 16),
            ("Needs-default password ", "JBSW" + "YDPE" + "HPKP"),
            # A hyphen in the value: a label's second word and a passphrase look the same.
            ("Needs-default password ", "Reset" + "-Flow"),
            ("Needs-default password ", passphrase),
            ("Ops-Basic ", word_shaped_basic_credential()),
            # Only Basic and default password may keep a word after them.
            ("Docs-Token ", "Refresh" + "Flow"),
            ("Ops-NTLM ", "Hunter" + "Pass"),
            ("Ops-Negotiate ", "Hunter" + "Pass"),
            # More than a cue word: a login before the password, a header before the scheme.
            ("Ops-machine Build login Bot password ", "Hunter"),
            ("Ops-Authorization, Bearer ", "Rollout"),
            ("Done\u2010", gitlab),
            ("Done\u2013Basic ", basic),
        )
        refused = tuple(label + value for label, value in joins)
        self.write_settings(self.providers[0], {**self.providers[1], "words": {"Other": "done"}})
        self.github_words(*named, *refused)
        self.linear_rows = [
            linear.issue(n, name=word) for n, word in enumerate((*named, *refused), 1)
        ]
        self.read_board(None, None)

        output = self.diagnose(as_json=True)
        text = self.diagnose()
        trackers = json.loads(output)["plan"]["trackers"]
        for index in (1, 2):
            with self.subTest(index=index):
                self.assertEqual(
                    [*named, "Status not recognised"],
                    trackers[index - 1]["statuses"]["unmapped"],
                )
                for name in named:
                    self.assertIn(f"Status not in your words map (tracker {index}): {name}\n", text)
        for case, (_, value) in enumerate(joins):
            with self.subTest(case=case):
                self.assertFalse(value in output, "json displayed the screened value")
                self.assertFalse(value in text, "text displayed the screened value")

    def read_statuses_from_both_trackers(self, words: tuple[str, ...]) -> None:
        self.write_settings(self.providers[0], {**self.providers[1], "words": {"Other": "done"}})
        self.github_words(*words)
        self.linear_rows = [linear.issue(n, name=word) for n, word in enumerate(words, 1)]
        self.read_board(None, None)

    def test_a_reader_sees_complete_flag_names_without_values_and_dashes_between_words(
        self,
    ) -> None:
        names = (
            "Ops --secret-string",
            "Ops --SECRET-STRING",
            "Ops --password",
            "Ops --passphrase",
            "Waiting--auth review",
            "Review--pass rate",
            "Cafe\u0301--auth review",
        )
        self.read_statuses_from_both_trackers(names)
        text = self.diagnose()
        plan = json.loads(self.diagnose(as_json=True))["plan"]
        for index in (1, 2):
            for name in names:
                with self.subTest(index=index, name=name):
                    self.assertIn(f"Status not in your words map (tracker {index}): {name}\n", text)
            self.assertEqual(list(names), plan["trackers"][index - 1]["statuses"]["unmapped"])
        self.assertNotIn("status_help", plan)

    def test_a_reader_can_share_both_reports_when_a_flag_has_a_value_after_a_dash_label(
        self,
    ) -> None:
        self.assert_private_tracker_statuses(
            (
                ("Ops --secret-string ", "syntheticone"),
                ("Ops --secret-", "synthetictwo"),
                ("Ops --secret-", "stringsynthetic"),
                ("Ops --auth ", "syntheticthree"),
                ("Ops --pass ", "syntheticfour"),
                ("Review--pass rate --auth ", "syntheticfive"),
                ("Waiting--auth review -P ", "syntheticsix"),
                ("Ops,-pass ", "syntheticseven"),
                ("Ops---auth ", "syntheticeight"),
                ("Ops---pass ", "syntheticnine"),
            )
        )

    def test_a_reader_sees_neighbours_and_options_that_take_a_file_or_stdin(self) -> None:
        target, valid = self.planted_record()
        labels = ["Ready", "Ops --service-key-file", "Ops --password-stdin", "Done"]
        target.write_text(json.dumps({**valid, "unmapped": labels}))
        statuses = json.loads(self.diagnose(as_json=True))["plan"]["trackers"][0]["statuses"]
        self.assertIsNotNone(statuses)
        self.assertEqual(statuses["unmapped"], labels)

    def test_a_reader_keeps_neighbouring_statuses_when_a_compound_flag_is_screened(self) -> None:
        for flag in (
            "service-auth-key",
            "service-key-password",
            "remote-pass-key",
            "service-key-secret",
        ):
            with self.subTest(flag=flag):
                label = "Ops --" + flag
                value = "Orchid" + str(29)
                target, valid = self.planted_record()
                labels = ["Ready", label, label + " " + value, "Done"]
                target.write_text(json.dumps({**valid, "unmapped": labels}))
                text = self.diagnose()
                statuses = json.loads(self.diagnose(as_json=True))["plan"]["trackers"][0][
                    "statuses"
                ]
                self.assertTrue(label in text and value not in text)
                self.assertTrue(
                    statuses["unmapped"] == ["Ready", label, "Status not recognised", "Done"]
                )

        target, valid = self.planted_record()
        marker = "Orchid" + str(29)
        public = "Cafe\u0301--auth review"
        labels = [public, "Ops --private-key " + marker, "Ops --service-key," + marker, "Done"]
        target.write_text(json.dumps({**valid, "unmapped": labels}))
        text = self.diagnose()
        output = self.diagnose(as_json=True)
        self.assertTrue(marker not in text and marker not in output)
        self.assertTrue(public in text)
        self.assertTrue(
            json.loads(output)["plan"]["trackers"][0]["statuses"]["unmapped"]
            == [public, "Status not recognised", "Done"]
        )

    def test_a_reader_keeps_other_cached_statuses_when_a_flag_value_is_newly_hidden(self) -> None:
        target, valid = self.planted_record()
        labels = [
            "Alpha",
            "Phase -P review",
            "Beta",
            "Ops --auth synthetic",
            "Status not recognised",
        ]
        original = json.dumps({**valid, "unmapped": labels})
        target.write_text(original)
        text = self.diagnose()
        output = self.diagnose(as_json=True)
        for value in ("review", "synthetic"):
            self.assertFalse(value in text or value in output, "diagnosis displayed a value")
        self.assertIn("(tracker 1): Alpha\n", text)
        self.assertIn("(tracker 1): Beta\n", text)
        self.assertEqual(1, text.count("Status not recognised (tracker 1)"))
        plan = json.loads(output)["plan"]
        self.assertEqual(
            ["Alpha", "Status not recognised", "Beta"],
            plan["trackers"][0]["statuses"]["unmapped"],
        )
        self.assertIn("status_help", plan)
        self.assertTrue(target.read_text() == original)

    def test_a_reader_keeps_the_age_and_cap_when_cached_flag_values_collapse_to_one_status(
        self,
    ) -> None:
        target, valid = self.planted_record()
        labels = [f"Phase -P synthetic{n}" for n in range(20)]
        target.write_text(json.dumps({**valid, "unmapped": labels, "truncated": True}))
        self.wall += 47
        text = self.diagnose()
        output = self.diagnose(as_json=True)
        self.assertFalse("synthetic" in text or "synthetic" in output)
        self.assertIn("Tracker statuses are stale (47 seconds old)", text)
        self.assertIn("Unmapped tracker status list was capped", text)
        statuses = json.loads(output)["plan"]["trackers"][0]["statuses"]
        self.assertEqual(["Status not recognised"], statuses["unmapped"])
        self.assertTrue(statuses["truncated"])

    def test_a_reader_sees_tracker_names_with_a_lone_cue_after_a_space_or_hyphen(self) -> None:
        names = ordinary_cue_statuses()
        self.read_statuses_from_both_trackers(names)
        text = self.diagnose()
        plan = json.loads(self.diagnose(as_json=True))["plan"]
        for index in (1, 2):
            for name in names:
                with self.subTest(index=index, name=name):
                    self.assertIn(f"Status not in your words map (tracker {index}): {name}\n", text)
                    self.assertIn(name, plan["trackers"][index - 1]["statuses"]["unmapped"])
        self.assertNotIn("status_help", plan)

    def test_a_reader_can_locate_a_withheld_tracker_status_without_seeing_its_value(self) -> None:
        # Sixteen letters after the cue run past a plan file's 32 characters, so only here.
        cases = (*private_cue_statuses(), ("Ops default password ", "A".ljust(16, "b")))
        self.assert_private_tracker_statuses(cases)

    def test_a_reader_can_share_both_tracker_reports_without_joined_or_truncated_credentials(
        self,
    ) -> None:
        self.assert_private_tracker_statuses(joined_and_truncated_statuses())

    def test_a_reader_can_share_both_tracker_reports_without_an_unclosed_quote_or_comma_flag(
        self,
    ) -> None:
        self.assert_private_tracker_statuses(quoted_or_comma_flag_statuses())

    def assert_private_tracker_statuses(self, cases: tuple[tuple[str, str], ...]) -> None:
        self.read_statuses_from_both_trackers(tuple(label + value for label, value in cases))
        text = self.diagnose()
        output = self.diagnose(as_json=True)
        plan = json.loads(output)["plan"]
        for case, (_, value) in enumerate(cases):
            with self.subTest(case=case, format="text"):
                self.assertFalse(value in text, "text displayed the screened value")
            with self.subTest(case=case, format="json"):
                self.assertFalse(value in output, "JSON displayed the screened value")
        for index in (1, 2):
            with self.subTest(index=index):
                self.assertIn(f"Status not recognised (tracker {index})", text)
                expected = ["Status not recognised"]
                self.assertTrue(plan["trackers"][index - 1]["statuses"]["unmapped"] == expected)
                record = self.root / f"compass-plan-tracker-status-{index}.json"
                self.assertTrue(json.loads(record.read_bytes())["unmapped"] == expected)
        self.assertTrue("Check the status in the listed tracker or plan file" in text)
        self.assertIn("Check the status in the listed tracker or plan file", plan["status_help"])

    def test_a_reader_sees_a_generic_status_for_any_recognised_shape_after_a_hyphen(self) -> None:
        # No shape the redactor knows keeps a cue word in front of its value. This pins the
        # rule for one that would, so a shape never reaches the cue-word allowance.
        shape = [("Basic ", "JavaScript", False)]
        with mock.patch.object(recognition, "secret_values", return_value=shape):
            self.assertEqual(
                "Status not recognised", tracker_statuses.status_word("Docs-Basic JavaScript")
            )

    def test_a_reader_does_not_see_a_saved_label_if_another_match_covers_the_same_word(
        self,
    ) -> None:
        target, valid = self.planted_record()
        target.write_text(json.dumps({**valid, "unmapped": ["Docs Basic JavaScript"]}))
        matches = [("Basic ", "JavaScript", True), ("Docs Basic ", "JavaScript", True)]
        with mock.patch.object(recognition, "secret_values", return_value=matches):
            self.assert_statuses_unavailable()

    def test_a_reader_sees_a_saved_hyphenated_status_holding_a_cue_word(self) -> None:
        target, valid = self.planted_record()
        target.write_text(json.dumps({**valid, "unmapped": ["Alpha", "Docs-Basic JavaScript"]}))
        self.assertIn("(tracker 1): Docs-Basic JavaScript\n", self.diagnose())
        tracker = json.loads(self.diagnose(as_json=True))["plan"]["trackers"][0]
        self.assertEqual(["Alpha", "Docs-Basic JavaScript"], tracker["statuses"]["unmapped"])

    def test_a_reader_gets_no_statuses_from_an_old_record_with_a_joined_or_truncated_credential(
        self,
    ) -> None:
        target, valid = self.planted_record()
        for case, (label, value) in enumerate(joined_and_truncated_statuses()):
            with self.subTest(case=case):
                target.write_text(json.dumps({**valid, "unmapped": ["Alpha", label + value]}))
                self.assert_statuses_unavailable()

    def test_a_reader_gets_no_statuses_from_an_old_record_with_an_unclosed_quote_or_comma_flag(
        self,
    ) -> None:
        target, valid = self.planted_record()
        for case, (label, value) in enumerate(quoted_or_comma_flag_statuses()):
            with self.subTest(case=case):
                target.write_text(json.dumps({**valid, "unmapped": ["Alpha", label + value]}))
                self.assert_statuses_unavailable()

    def test_a_reader_cannot_recover_a_flag_value_starting_with_a_mark_from_old_statuses(
        self,
    ) -> None:
        target, valid = self.planted_record()
        for prefix in ("Ops --pass ", "Ops -p", "Ops --pass -"):
            with self.subTest(prefix=prefix):
                label = prefix + "\u0301synthetic"
                target.write_text(json.dumps({**valid, "unmapped": ["Alpha", label]}))
                text = self.diagnose()
                output = self.diagnose(as_json=True)
                self.assertFalse(
                    "synthetic" in text or "synthetic" in output, "diagnosis displayed a value"
                )
                self.assertIn("(tracker 1): Alpha\n", text)
                self.assertEqual(
                    ["Alpha", "Status not recognised"],
                    json.loads(output)["plan"]["trackers"][0]["statuses"]["unmapped"],
                )

    def test_a_reader_does_not_see_a_saved_hyphen_joined_credential(self) -> None:
        target, valid = self.planted_record()
        # Built at runtime so no credential-shaped literal sits in the file.
        passphrase = "-".join(word.capitalize() for word in ("amber", "river", "stone", "lantern"))
        for label, credential in (
            ("Done-", "glpat-" + "aB2cD" * 4),
            ("Needs-default password ", passphrase),
        ):
            with self.subTest(label=label):
                target.write_text(json.dumps({**valid, "unmapped": ["Alpha", label + credential]}))
                self.assertIsNone(
                    tracker_statuses.load(str(self.root), 1, valid["settings"], now=self.wall)
                )
                self.assert_statuses_unavailable()
                self.assertNotIn(credential, self.diagnose())
                self.assertNotIn(credential, self.diagnose(as_json=True))

    def test_a_reader_can_override_linear_names_already_placed_by_workflow_type(self) -> None:
        self.write_settings(
            {key: value for key, value in self.providers[1].items() if key != "words"}
        )
        names = ("Todo", "In Progress", "Done")
        self.linear_rows = [
            linear.issue(index, name=name, kind=kind)
            for index, (name, kind) in enumerate(
                zip(names, ("unstarted", "started", "completed"), strict=True), 1
            )
        ]
        reply = self.read_board(None)
        self.assertEqual(
            ["not_started", "running", "done"], [lane["state"] for lane in reply["lanes"]]
        )
        text = self.diagnose()
        for name in names:
            self.assertIn(f"Status not in your words map (tracker 1): {name}", text)
        self.assertNotIn("Status not recognised", text)
        tracker = json.loads(self.diagnose(as_json=True))["plan"]["trackers"][0]
        self.assertEqual(list(names), tracker["statuses"]["unmapped"])

    def test_a_reader_is_told_when_the_unmapped_word_list_is_cut(self) -> None:
        words = ["Queue " + letter for letter in "abcdefghijklmnopqrstu"]
        self.github_words(*words)
        self.read_board(None, None)
        self.assertIn("Unmapped tracker status list was capped", self.diagnose())
        statuses = json.loads(self.diagnose(as_json=True))["plan"]["trackers"][0]["statuses"]
        self.assertEqual(words[:20], statuses["unmapped"])
        self.assertTrue(statuses["truncated"])

    def test_a_reader_sees_the_age_of_a_stale_read(self) -> None:
        self.github_words("On Watch")
        self.read_board(None, None)
        self.wall += 29
        self.assertNotIn("Tracker statuses are stale", self.diagnose())
        self.wall += 1
        self.assertIn("Tracker statuses are stale (30 seconds old)", self.diagnose())
        self.wall += 17
        output = self.diagnose()
        self.assertIn("Tracker statuses are stale (47 seconds old)", output)
        self.assertIn("Status not in your words map (tracker 1): On Watch", output)
        statuses = json.loads(self.diagnose(as_json=True))["plan"]["trackers"][0]["statuses"]
        self.assertTrue(statuses["stale"])
        self.assertEqual(47, statuses["age_seconds"])

    def test_a_reader_keeps_the_last_complete_statuses_after_a_failed_or_capped_read(self) -> None:
        self.github_words("On Watch")
        self.read_board(None, None)
        for response, reason in (
            ({"errors": [{"message": "read failed"}]}, "cli-failed"),
            (self.github.project_page(total=201), "partial-result"),
        ):
            with self.subTest(reason=reason):
                self.github_reply = response
                self.clock.now += 31
                self.wall += 31
                self.read_board(reason, None)
                trackers = json.loads(self.diagnose(as_json=True))["plan"]["trackers"]
                self.assertEqual(["On Watch"], (trackers[0].get("statuses") or {}).get("unmapped"))
                self.assertTrue(trackers[0]["statuses"]["stale"])
                self.assertEqual(["Survey queue"], trackers[1]["statuses"]["unmapped"])
                self.assertFalse(trackers[1]["statuses"]["stale"])

        self.linear_rows = [
            linear.issue(n, name="In the workshop", kind="started") for n in range(1, 202)
        ]
        self.clock.now += 31
        self.wall += 31
        plan = self.read_board("partial-result", None)
        self.assertEqual(200, plan["sources"][1]["itemCap"])
        trackers = json.loads(self.diagnose(as_json=True))["plan"]["trackers"]
        self.assertEqual(["Survey queue"], trackers[1]["statuses"]["unmapped"])
        self.assertTrue(trackers[1]["statuses"]["stale"])

    def wait_for_reads(self, refresh: tracker_refresh.TrackerRefresh) -> None:
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            with refresh._lock:
                if not refresh._active:
                    return
            time.sleep(0.005)
        self.fail("Tracker refresh did not finish")

    def test_a_reader_never_sees_a_superseded_read_while_its_replacement_is_held(self) -> None:
        github = self.providers[0]
        self.write_settings(github)
        self.github_words("Old Stage")
        finished, release = threading.Event(), threading.Event()
        replacing, replace_release = threading.Event(), threading.Event()
        measure = tracker_refresh.TrackerRefresh._measure

        def hold_read(
            refresh: tracker_refresh.TrackerRefresh,
            source: tracker_source.Declaration,
            flight: Any,
            deadline: float,
        ) -> tracker_refresh.Observation:
            if finished.is_set():
                replacing.set()
                replace_release.wait(4)
                return measure(refresh, source, flight, deadline)
            result = measure(refresh, source, flight, deadline)
            finished.set()
            release.wait(4)
            return result

        with (
            mock.patch.object(tracker_refresh.TrackerRefresh, "_measure", hold_read),
            mock.patch("time.time", side_effect=lambda: self.wall),
        ):
            try:
                self.read_board("refreshing")
                self.assertTrue(finished.wait(3))
                self.write_settings({**github, "words": {"Old Stage": "done"}})
                self.read_board("refreshing")
                self.github_words("New Stage")
                release.set()
                self.assertTrue(replacing.wait(3))
                tracker = json.loads(self.diagnose(as_json=True))["plan"]["trackers"][0]
                self.assertIsNone(tracker["statuses"])
                self.assertIn("Tracker statuses were not checked", self.diagnose())
                replace_release.set()
                self.read_board(None)
                tracker = json.loads(self.diagnose(as_json=True))["plan"]["trackers"][0]
                self.assertEqual(["New Stage"], tracker["statuses"]["unmapped"])
            finally:
                release.set()
                replace_release.set()
                self.wait_for_reads(self.board.state.plan_trackers)

    def test_a_reader_keeps_the_current_record_after_another_board_finishes_an_old_read(
        self,
    ) -> None:
        github = self.providers[0]
        self.write_settings(github)
        self.github_words("Old Stage")
        old_refresh = self.board.state.plan_trackers
        finished, release = threading.Event(), threading.Event()
        measure = tracker_refresh.TrackerRefresh._measure

        def hold_old_read(
            refresh: tracker_refresh.TrackerRefresh,
            source: tracker_source.Declaration,
            flight: Any,
            deadline: float,
        ) -> tracker_refresh.Observation:
            result = measure(refresh, source, flight, deadline)
            if refresh is old_refresh:
                finished.set()
                release.wait(4)
            return result

        with (
            mock.patch.object(tracker_refresh.TrackerRefresh, "_measure", hold_old_read),
            mock.patch("time.time", side_effect=lambda: self.wall),
        ):
            try:
                self.read_board("refreshing")
                self.assertTrue(finished.wait(3))
                self.write_settings({**github, "words": {"Old Stage": "done"}})
                self.github_words("New Stage")
                self.board = self.start_board()
                self.read_board(None)
                self.assertIn("(tracker 1): New Stage", self.diagnose())
                release.set()
                self.wait_for_reads(old_refresh)
                tracker = json.loads(self.diagnose(as_json=True))["plan"]["trackers"][0]
                self.assertEqual(["New Stage"], (tracker["statuses"] or {}).get("unmapped"))
                self.assertIn("(tracker 1): New Stage", self.diagnose())
            finally:
                release.set()
                self.wait_for_reads(old_refresh)
                self.wait_for_reads(self.board.state.plan_trackers)

    def test_a_reader_keeps_the_previous_record_while_the_publication_lock_is_held(self) -> None:
        self.write_settings(self.providers[0])
        self.github_words("Old Stage")
        self.read_board(None)
        lock = self.root / "compass-plan-tracker-status.lock"
        with runtime_io.held_file_lock(lock, wait=0, root=str(self.root)) as held:
            self.assertEqual(runtime_io.LOCK_HELD, held)
            self.clock.now += 31
            self.wall += 31
            self.github_words("New Stage")
            self.read_board(None)
            tracker = json.loads(self.diagnose(as_json=True))["plan"]["trackers"][0]
            self.assertEqual(["Old Stage"], tracker["statuses"]["unmapped"])

    def planted_record(self) -> tuple[Path, dict[str, Any]]:
        return self.root / "compass-plan-tracker-status-1.json", {
            "read_at": self.wall,
            "settings": tracker_source_digest(self.root),
            "unmapped": ["Alpha"],
            "truncated": False,
        }

    def tracker_blocks(self) -> tuple[str, str]:
        text = self.diagnose().split("  Tracker 1. ")[1].split("\n\n", 1)[0]
        first, second = text.split("  Tracker 2. ")
        return first, second

    def test_a_reader_can_install_a_tracker_cli_before_refreshing_work_map(self) -> None:
        self.binary.unlink()
        advice = "No usable saved read is available. Install the CLI, then refresh Work map."
        tracker = json.loads(self.diagnose(as_json=True))["plan"]["trackers"][0]
        self.assertFalse(tracker["resolves"])
        self.assertIsNone(tracker["statuses"])
        self.assertEqual(advice, tracker.get("status_help"))
        self.assertIn(advice, self.tracker_blocks()[0])
        self.assertNotIn(advice, self.diagnose("--no-plan-trackers"))
        self.assertNotIn(advice, self.diagnose("--no-plan-trackers", as_json=True))

    @mock.patch.object(tracker_cli, "resolve", return_value="available")
    def test_a_reader_can_refresh_a_tracker_when_its_saved_read_is_unusable(
        self, _resolve: mock.Mock
    ) -> None:
        target, valid = self.planted_record()
        target.write_text(
            json.dumps({**valid, "unmapped": ["Alpha", "Ops --password \u0301synthetic"]})
        )
        advice = "No usable saved read is available. Refresh Work map on the board."
        for tracker in json.loads(self.diagnose(as_json=True))["plan"]["trackers"]:
            self.assertIsNone(tracker["statuses"])
            self.assertEqual(advice, tracker.get("status_help"))
        first, second = self.tracker_blocks()
        self.assertIn(advice, first)
        self.assertIn(advice, second)
        self.assertNotIn(advice, self.diagnose("--no-plan-trackers"))
        self.assertNotIn(advice, self.diagnose("--no-plan-trackers", as_json=True))
        target.write_text(json.dumps(valid))
        saved, missing = json.loads(self.diagnose(as_json=True))["plan"]["trackers"]
        self.assertNotIn("status_help", saved)
        self.assertEqual(["Alpha"], saved["statuses"]["unmapped"])
        self.assertIsNone(missing["statuses"])
        self.assertEqual(advice, missing.get("status_help"))
        first, second = self.tracker_blocks()
        self.assertNotIn(advice, first)
        self.assertIn(advice, second)

    def assert_statuses_unavailable(self, *extra_flags: str) -> None:
        tracker = json.loads(self.diagnose(*extra_flags, as_json=True))["plan"]["trackers"][0]
        self.assertIsNone(tracker["statuses"])
        text = self.diagnose(*extra_flags)
        self.assertIn("Tracker statuses were not checked", text)
        self.assertNotIn("No unmapped tracker statuses", text)
        self.assertNotIn("Unmapped tracker status list was capped", text)

    def test_a_reader_sees_an_unavailable_result_for_every_damaged_record(self) -> None:
        target, valid = self.planted_record()
        encoded = json.dumps(valid)
        target.write_text(encoded, encoding="utf-8")
        self.assertIn("(tracker 1): Alpha", self.diagnose())
        payloads = (
            ("duplicate key", encoded[:-1] + ', "unmapped": ["Beta"]}'),
            ("unknown constant", encoded[:-1] + ', "extra": NaN}'),
            ("constant in words", encoded.replace('["Alpha"]', "[NaN]")),
            ("extra key", json.dumps({**valid, "extra": "field"})),
            ("duplicate word", json.dumps({**valid, "unmapped": ["Alpha", "Alpha"]})),
            ("empty capped list", json.dumps({**valid, "unmapped": [], "truncated": True})),
            ("short capped list", json.dumps({**valid, "truncated": True})),
            ("empty digest", json.dumps({**valid, "settings": ""})),
        )
        for label, payload in payloads:
            with self.subTest(label=label):
                target.write_text(payload, encoding="utf-8")
                self.assert_statuses_unavailable()
                if label == "empty digest":
                    self.assertIsNone(tracker_statuses.load(str(self.root), 1, "", now=self.wall))

    def test_a_reader_sees_no_result_from_unsafe_files_or_while_tracker_reads_are_off(self) -> None:
        target, valid = self.planted_record()
        encoded = json.dumps(valid)
        target.write_text(encoded, encoding="utf-8")
        self.assertIn("(tracker 1): Alpha", self.diagnose())
        self.assert_statuses_unavailable("--no-plan-trackers")
        other = self.root / "record-alias"
        other.hardlink_to(target)
        self.addCleanup(other.unlink, missing_ok=True)
        with self.subTest(label="hard link"):
            self.assert_statuses_unavailable()
        target.unlink()
        target.symlink_to(other)
        with self.subTest(label="symbolic link"):
            self.assert_statuses_unavailable()
        target.unlink()
        for label, payload in (
            ("byte cap", encoded + " " * (64 * 1024)),
            ("future time", json.dumps({**valid, "read_at": self.wall + 61})),
            ("negative time", json.dumps({**valid, "read_at": -1})),
            ("boolean time", json.dumps({**valid, "read_at": True})),
            ("nonboolean cap flag", json.dumps({**valid, "truncated": 0})),
            ("overlong word", json.dumps({**valid, "unmapped": ["Stage " + "x" * 59]})),
            ("unsafe word", json.dumps({**valid, "unmapped": ["On\u202e Watch"]})),
            ("too many words", json.dumps({**valid, "unmapped": [f"QA {n}" for n in range(21)]})),
        ):
            with self.subTest(label=label):
                target.write_text(payload, encoding="utf-8")
                self.assert_statuses_unavailable()

    def test_a_reader_can_forget_current_and_removed_sources_up_to_the_last_slot(self) -> None:
        self.github_words("On Watch")
        self.read_board(None, None)
        first, _ = self.planted_record()

        def record(pos: int) -> Path:
            return self.root / f"compass-plan-tracker-status-{pos}.json"

        self.assertTrue(record(2).is_file())
        record(33).write_bytes(first.read_bytes())
        record(32).symlink_to(record(33))
        self.write_settings(self.providers[0])
        with (
            mock.patch.dict(os.environ, self.environ, clear=True),
            mock.patch.object(lifecycle, "instance_status", return_value={"state": "stopped"}),
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(0, cli.main(["--forget"]))
        self.assertFalse(first.exists())
        self.assertFalse(record(2).exists())
        self.assertFalse(os.path.lexists(record(32)))
        self.assertTrue(record(33).is_file())
        self.assert_statuses_unavailable()

    def test_a_reader_does_not_see_status_words_from_a_removed_source(self) -> None:
        self.github_words("On Watch")
        self.read_board(None, None)
        self.write_settings(self.providers[1])
        text = self.diagnose()
        self.assertIn("Tracker statuses were not checked", text)
        self.assertNotIn("On Watch", text)
        trackers = json.loads(self.diagnose(as_json=True))["plan"]["trackers"]
        self.assertEqual(["linear"], [tracker["provider"] for tracker in trackers])
        self.assertIsNone(trackers[0]["statuses"])
