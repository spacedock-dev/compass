"""The session's terminal holder: spend admission, ownership, and bounded lifetime."""

from __future__ import annotations

import contextlib
import gc
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import warnings
import weakref
from pathlib import Path
from typing import Any, ClassVar
from unittest import mock

from compass_runtime import io as runtime_io
from compass_runtime import loopback_transport, monitor_store, terminal_sessions
from compass_runtime import terminal_client as client
from compass_runtime import terminal_monitor as monitor

from . import support
from .support import SERVER_PATH, saturated_server
from .test_terminal_client import ClockedDashboard, FakeDashboard


class MonitorCommandTest(unittest.TestCase):
    def test_successful_in_session_start_announces_dashboard_on_stdout(self) -> None:
        for accepted in (True, False):
            with self.subTest(accepted=accepted), tempfile.TemporaryDirectory() as home:
                store = monitor_store.Store(home, "one")
                store.write(
                    "status",
                    {
                        "generation": "a" * 32,
                        "answer": {
                            "ok": accepted,
                            "reason": "paused" if not accepted else "",
                            "terminal": {"notice_due": True, "disclosure": "Sends to Haiku."},
                        },
                    },
                )
                dashboard = client.Dashboard(4554, 42, 100.0, client.release_version())
                env = {"COMPASS_HOME": home, "CLAUDE_CODE_SESSION_ID": "one"}
                with (
                    mock.patch.dict(os.environ, env, clear=True),
                    mock.patch.object(client, "find_dashboard", side_effect=[None, dashboard]),
                    mock.patch.object(client, "start_daemon", return_value=None),
                    mock.patch.object(
                        client,
                        "request",
                        return_value=client.Reply(
                            200,
                            {
                                "session": {
                                    "harness": "claude",
                                    "sid": "one",
                                    "resume_id": "one-full",
                                },
                            },
                        ),
                    ),
                    mock.patch("uuid.uuid4", return_value=types.SimpleNamespace(hex="a" * 32)),
                    mock.patch.object(monitor, "ancestor", return_value={}),
                    mock.patch.object(monitor, "spawn"),
                    mock.patch("sys.stdout", io.StringIO()) as out,
                    mock.patch("sys.stderr", io.StringIO()) as err,
                ):
                    self.assertEqual(0 if accepted else 1, client.run_monitor(environ=env))
                if accepted:
                    self.assertIn(client.sentence("starting"), out.getvalue())
                    self.assertIn("Sends to Haiku.", out.getvalue())
                    self.assertIn("--monitor --off --session claude:one-full", out.getvalue())
                    self.assertEqual("", err.getvalue())
                else:
                    self.assertIn(client.sentence("starting"), err.getvalue())
                    self.assertEqual("", out.getvalue())
                self.assertNotIn(
                    "spacedock-compass --monitor --session", out.getvalue() + err.getvalue()
                )

    def test_a_person_without_a_session_starts_nothing_and_sends_nothing(self) -> None:
        with (
            mock.patch.object(client, "ensure_dashboard") as ensure,
            mock.patch.object(client, "post") as post,
            mock.patch.object(monitor, "spawn") as spawn,
            mock.patch("sys.stderr", io.StringIO()),
        ):
            self.assertEqual(1, client.run_monitor(environ={}))
        ensure.assert_not_called()
        post.assert_not_called()
        spawn.assert_not_called()

    def test_a_person_can_only_combine_monitor_with_off_and_session(self) -> None:
        self.assertEqual(
            (True, True, "claude:one"),
            client.parse_monitor_args(["--session=claude:one", "--monitor", "--off"]),
        )
        for argv in (["--off"], ["--monitor", "--daemon"], ["--monitor", "--off", "--off"]):
            self.assertFalse(client.parse_monitor_args(argv)[0])

    def test_a_person_in_another_harness_is_not_told_a_drift_action_ran(self) -> None:
        err = io.StringIO()
        with mock.patch("sys.stderr", err), mock.patch.object(monitor, "spawn") as spawn:
            self.assertEqual(
                1,
                client.run_monitor(
                    environ={"CODEX_THREAD_ID": "thread", "CLAUDE_CODE_SESSION_ID": "inherited"}
                ),
            )
        self.assertNotIn("drift", err.getvalue())
        spawn.assert_not_called()


class SidecarTest(unittest.TestCase):
    def setUp(self) -> None:
        self.now = 0.0
        self.actions: list[str] = []
        self.dashboard = client.Dashboard(4553, 42, 100.0, "1.0.0")
        self.answer: Any = {"ok": True, "state": {"on": True}, "activity": 100}

    def wait(self, seconds: float) -> bool:
        self.now += seconds
        return False

    def post(self, _port: int, _path: str, payload: Any, **_kwargs: Any) -> client.Reply:
        self.actions.append(payload["action"])
        return client.Reply(200, self.answer)

    def run_loop(self, **kwargs: Any) -> str:
        return monitor.hold(
            self.dashboard,
            "one",
            "generation",
            clock=lambda: self.now,
            wait=self.wait,
            stopped=lambda: False,
            alive=lambda: True,
            post=self.post,
            probe=lambda *_a, **_k: self.dashboard,
            **kwargs,
        )

    def test_a_person_s_ended_lease_exits_within_one_lapse_and_never_restarts(self) -> None:
        self.answer = {
            "ok": False,
            "reason": "not-monitoring",
            "state": {"on": False, "last_end": {"reason": "left"}},
        }
        self.assertEqual("left", self.run_loop())
        self.assertLess(self.now, 50)
        self.assertEqual(["beat"], self.actions)

    def test_a_person_s_restarted_dashboard_ends_the_holder_without_replaying_start(self) -> None:
        self.dashboard = client.Dashboard(4553, 99, 200.0, "1.0.0")
        original = client.Dashboard(4553, 42, 100.0, "1.0.0")
        reason = monitor.hold(
            original,
            "one",
            "generation",
            clock=lambda: self.now,
            wait=self.wait,
            stopped=lambda: False,
            alive=lambda: True,
            post=self.post,
            probe=lambda *_a, **_k: self.dashboard,
        )
        self.assertEqual("restarted", reason)
        self.assertEqual([], self.actions)
        self.assertLess(self.now, 50)

    def test_a_person_s_dead_harness_ends_the_holder_within_one_lapse(self) -> None:
        with mock.patch.object(monitor, "BEAT_SEC", 20):
            reason = monitor.hold(
                self.dashboard,
                "one",
                "generation",
                clock=lambda: self.now,
                wait=self.wait,
                stopped=lambda: False,
                alive=lambda: self.now < 5,
                post=self.post,
                probe=lambda *_a, **_k: self.dashboard,
            )
        self.assertEqual("session-gone", reason)
        self.assertLess(self.now, 50)

    def test_a_person_s_missing_dashboard_exhausts_one_continuous_failure_budget(self) -> None:
        reason = monitor.hold(
            self.dashboard,
            "one",
            "generation",
            clock=lambda: self.now,
            wait=self.wait,
            stopped=lambda: False,
            alive=lambda: True,
            post=self.post,
            probe=lambda *_a, **_k: None,
        )
        self.assertEqual("unreachable", reason)
        self.assertLessEqual(self.now, 31)
        self.assertEqual([], self.actions)

    def test_a_person_s_blocked_monitor_connection_ends_as_unreachable_without_a_heartbeat(
        self,
    ) -> None:
        post = mock.Mock(side_effect=AssertionError("sent a heartbeat after blocked discovery"))
        reason = monitor.hold(
            self.dashboard,
            "one",
            "generation",
            clock=lambda: self.now,
            wait=self.wait,
            stopped=lambda: False,
            alive=lambda: True,
            post=post,
            probe=lambda *_a, **_k: client.Refusal(client.sentence("loopback_blocked")),
        )
        self.assertEqual("unreachable", reason)
        self.assertLessEqual(self.now, 31)
        post.assert_not_called()

    def test_a_person_s_holder_checks_the_harness_without_starting_ps_on_every_file_poll(
        self,
    ) -> None:
        alive = mock.Mock(side_effect=lambda: self.now < 25)
        reason = monitor.hold(
            self.dashboard,
            "one",
            "generation",
            clock=lambda: self.now,
            wait=self.wait,
            stopped=lambda: False,
            alive=alive,
            post=self.post,
            probe=lambda *_a, **_k: self.dashboard,
        )
        self.assertEqual("session-gone", reason)
        self.assertLess(self.now, 50)
        self.assertLessEqual(alive.call_count, 6)

    def test_a_person_s_answering_health_probe_cannot_extend_a_failed_beat_budget(self) -> None:
        post = mock.Mock(side_effect=client.DashboardUnreachable)
        reason = monitor.hold(
            self.dashboard,
            "one",
            "generation",
            clock=lambda: self.now,
            wait=self.wait,
            stopped=lambda: False,
            alive=lambda: True,
            post=post,
            probe=lambda *_a, **_k: self.dashboard,
        )
        self.assertEqual("unreachable", reason)
        self.assertLessEqual(self.now, 31)
        self.assertTrue(post.called)

    def test_a_person_s_beat_at_the_connection_cap_keeps_the_lease(self) -> None:
        # The first beat is sent, with whatever the holder asks of the transport, to a dashboard
        # whose one connection slot is taken. Read as an answer, the cap's empty 503 ended the
        # lease as "refused"; it is a busy dashboard, retried within the failure budget.
        ended = {
            "ok": False,
            "reason": "not-monitoring",
            "state": {"on": False, "last_end": {"reason": "left"}},
        }

        def post(port: int, path: str, payload: Any, **kwargs: Any) -> client.Reply:
            del port
            self.actions.append(payload["action"])
            if len(self.actions) > 1:
                return client.Reply(200, ended)
            with saturated_server() as (httpd, _release):
                return client.post(httpd.server_port, path, payload, **{**kwargs, "timeout": 0.3})

        reason = monitor.hold(
            self.dashboard,
            "one",
            "generation",
            clock=lambda: self.now,
            wait=self.wait,
            stopped=lambda: False,
            alive=lambda: True,
            post=post,
            probe=lambda *_a, **_k: self.dashboard,
        )
        self.assertEqual("left", reason)
        self.assertEqual(["beat", "beat"], self.actions)

    def test_a_person_s_idle_session_cannot_leave_an_orphan_forever(self) -> None:
        self.assertEqual("idle", self.run_loop())
        self.assertLessEqual(self.now, 7201)
        self.assertNotIn("start", self.actions)


class LockTest(unittest.TestCase):
    def test_a_person_s_crashed_holder_leaves_a_reclaimable_persistent_lock_path(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            store = monitor_store.Store(root, "one")
            with store.lock("life") as first:
                self.assertTrue(first)
                with store.lock("life") as second:
                    self.assertFalse(second)
            with store.lock("life") as third:
                self.assertTrue(third)
            self.assertTrue((Path(root) / "monitor" / (store.key + ".life.lock")).is_file())


class AncestorTest(unittest.TestCase):
    def test_a_person_s_nearest_claude_ancestor_is_bound_to_its_start_time(self) -> None:
        with (
            mock.patch.object(os, "getppid", return_value=30),
            mock.patch.object(
                monitor,
                "process_identity",
                side_effect=[
                    (20, "/bin/bash", "shell-start"),
                    (10, "/tools/claude", "harness-start"),
                ],
            ),
        ):
            record = monitor.ancestor()
        self.assertEqual({"pid": 20, "started": "harness-start"}, record)
        for identity, expected in (
            (None, False),
            ((10, "claude", "reused"), False),
            ((10, "claude", "harness-start"), True),
        ):
            with mock.patch.object(monitor, "process_identity", return_value=identity):
                self.assertEqual(expected, monitor.ancestor_alive(record))
        self.assertTrue(monitor.ancestor_alive({}))

    def test_a_person_s_windows_holder_does_not_probe_pids_with_kill(self) -> None:
        with (
            mock.patch.object(os, "name", "nt"),
            mock.patch.object(os, "kill") as kill,
        ):
            self.assertIsNone(monitor.process_identity(99))
        kill.assert_not_called()


class SpawnTest(unittest.TestCase):
    def test_a_person_s_source_and_frozen_holders_detach_without_inherited_pipes(self) -> None:
        for frozen in (False, True):
            for platform in ("linux", "win32"):
                with (
                    mock.patch.object(sys, "frozen", frozen, create=True),
                    mock.patch.object(sys, "platform", platform),
                    mock.patch.object(subprocess, "DETACHED_PROCESS", 8, create=True),
                    mock.patch.object(subprocess, "CREATE_NEW_PROCESS_GROUP", 512, create=True),
                    mock.patch.object(subprocess, "Popen") as popen,
                ):
                    monitor.spawn("one", "a" * 32)
                argv = popen.call_args.args[0]
                options = popen.call_args.kwargs
                self.assertEqual([monitor.SIDECAR_FLAG, "one", "a" * 32], argv[-3:])
                self.assertEqual(4 if frozen else 6, len(argv))
                self.assertTrue(options["close_fds"])
                for stream in ("stdin", "stdout", "stderr"):
                    self.assertEqual(subprocess.DEVNULL, options[stream])
                self.assertNotIn("shell", options)
                if platform == "win32":
                    self.assertEqual(520, options["creationflags"])
                else:
                    self.assertTrue(options["start_new_session"])

    def test_a_person_whose_filesystem_cannot_lock_starts_nothing(self) -> None:
        with (
            tempfile.TemporaryDirectory() as home,
            mock.patch.object(monitor_store.Store, "lock", side_effect=PermissionError),
            mock.patch.object(monitor, "spawn") as spawn,
            mock.patch.object(client, "ensure_dashboard") as ensure,
            mock.patch("sys.stderr", io.StringIO()),
        ):
            self.assertEqual(
                1,
                monitor.command(
                    client.Session("claude", "one", "flag"), off=False, home=home, in_session=False
                ),
            )
        spawn.assert_not_called()
        ensure.assert_not_called()


class ReadinessTest(unittest.TestCase):
    def test_http_refusals_stay_distinct_from_unreadable_success(self) -> None:
        for status, body in (
            *(
                (status, body)
                for status in (400, 403, 503)
                for body in (b"", b"<html>refused</html>")
            ),
            (200, b"not-json"),
        ):
            with (
                self.subTest(status=status, body=body),
                FakeDashboard(answers={"/api/live-monitor": (status, {}, body)}) as board,
                tempfile.TemporaryDirectory() as home,
            ):
                store = monitor_store.Store(home, "one")
                generation = "a" * 32
                store.write(
                    "run",
                    {
                        "sid": "one",
                        "generation": generation,
                        "dashboard": [board.port, 4242, 100.0, "1.0.0"],
                    },
                )
                with (
                    mock.patch.object(client, "state_home", return_value=home),
                    mock.patch("signal.signal"),
                    mock.patch.object(monitor, "_stop_holder", return_value=False),
                ):
                    self.assertEqual(1, monitor.sidecar("one", generation))
                with (
                    mock.patch.object(monitor, "spawn"),
                    mock.patch("sys.stderr", io.StringIO()) as err,
                ):
                    self.assertEqual(1, monitor._await_start(store, "one", generation))
                self.assertEqual(
                    "unreadable" if status == 200 else "refused", store.read("status")["reason"]
                )
                self.assertIn(
                    "could not read"
                    if status == 200
                    else "Compass refused this Live monitor start.",
                    err.getvalue(),
                )

    def test_a_person_whose_dashboard_cannot_be_reached_gets_the_transport_failure(self) -> None:
        store = mock.Mock()
        store.read.return_value = {"generation": "a" * 32, "reason": "unreachable", "answer": {}}
        with mock.patch.object(monitor, "spawn"), mock.patch("sys.stderr", io.StringIO()) as err:
            self.assertEqual(1, monitor._await_start(store, "one", "a" * 32))
        self.assertIn("no dashboard answered", err.getvalue())

    def test_a_person_repeating_the_command_reads_the_board_without_another_start(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            store = monitor_store.Store(home, "one")
            store.write(
                "run", {"sid": "one", "project": "billing", "dashboard": [4553, 42, 100.0, "1.0.0"]}
            )
            for due in (False, True):
                board = {
                    "state": {
                        "on": True,
                        "terminal": True,
                        "notice_due": due,
                        "disclosure": "Sends to the changed destination.",
                    }
                }
                with (
                    self.subTest(due=due),
                    mock.patch.object(store, "running", return_value=True),
                    mock.patch.object(
                        client, "request", return_value=client.Reply(200, board)
                    ) as get,
                    mock.patch.object(client, "post") as post,
                    mock.patch.object(monitor, "spawn") as spawn,
                    mock.patch("sys.stdout", io.StringIO()) as out,
                ):
                    self.assertEqual(
                        0,
                        monitor._command(
                            store,
                            client.Session("claude", "one", "flag"),
                            off=False,
                            in_session=True,
                        ),
                    )
                    self.assertEqual(due, "Sends to the changed destination." in out.getvalue())
                    self.assertIn("already running", out.getvalue())
                    self.assertIn("/api/live-monitor?", get.call_args.args[2])
                    post.assert_not_called()
                    spawn.assert_not_called()

    def test_a_person_repeating_a_slow_start_waits_and_reads_the_running_monitor(self) -> None:
        # At the old readiness-only deadline the first command still owns admission.
        # The third case releases only after the replacement budgets, inside dashboard discovery.
        for request_budget, ready_budget, release_at in (
            (0.4, 0.5, 4.0),
            (0.8, 0.2, 4.2),
            (0.4, 0.5, 4.8),
        ):
            with self.subTest(request_budget=request_budget), tempfile.TemporaryDirectory() as home:
                store = monitor_store.Store(home, "one")
                store.write("run", {"sid": "one", "dashboard": [4553, 42, 100.0, "1.0.0"]})
                clock = types.SimpleNamespace(now=0.0)
                with contextlib.ExitStack() as owner:
                    self.assertTrue(owner.enter_context(store.lock("command")))

                    def advance(
                        seconds: float,
                        clock: types.SimpleNamespace = clock,
                        release_at: float = release_at,
                    ) -> None:
                        clock.now += seconds
                        if clock.now >= release_at:
                            owner.close()

                    with (
                        mock.patch.object(monitor, "REQUEST_TIMEOUT_SEC", request_budget),
                        mock.patch.object(monitor, "READY_SEC", ready_budget),
                        mock.patch.object(monitor, "WORKER_WAIT_SEC", 0.1),
                        mock.patch.object(monitor, "DISCOVERY_SEC", 1.0),
                        mock.patch("time.monotonic", side_effect=lambda clock=clock: clock.now),
                        mock.patch("time.sleep", side_effect=advance),
                        mock.patch.object(monitor_store.Store, "running", return_value=True),
                        mock.patch.object(
                            client,
                            "request",
                            return_value=client.Reply(
                                200,
                                {
                                    "state": {"on": True, "terminal": True, "disclosure": "notice"},
                                },
                            ),
                        ),
                        mock.patch.object(monitor, "spawn") as spawn,
                        mock.patch("sys.stdout", io.StringIO()) as out,
                        mock.patch("sys.stderr", io.StringIO()) as err,
                    ):
                        code = monitor.command(
                            client.Session("claude", "one", "flag"),
                            off=False,
                            home=home,
                            in_session=False,
                        )
                self.assertEqual((0, ""), (code, err.getvalue()))
                self.assertIn("already running", out.getvalue())
                spawn.assert_not_called()

    def test_the_lock_wait_covers_dashboard_discovery_and_startup(self) -> None:
        self.assertEqual(
            client.MAX_CANDIDATES * (client.HEALTH_TIMEOUT_SEC + client.STARTED_PROBE_SEC)
            + client.START_TIMEOUT_SEC,
            monitor.DISCOVERY_SEC,
        )

    def test_a_person_whose_command_stays_locked_gets_the_busy_sentence_within_the_bound(
        self,
    ) -> None:
        clock = 0.0

        def advance(seconds: float) -> None:
            nonlocal clock
            clock += seconds

        with tempfile.TemporaryDirectory() as home:
            store = monitor_store.Store(home, "one")
            with (
                store.lock("command") as held,
                mock.patch.object(monitor, "REQUEST_TIMEOUT_SEC", 0.4),
                mock.patch.object(monitor, "READY_SEC", 0.5),
                mock.patch.object(monitor, "WORKER_WAIT_SEC", 0.1),
                mock.patch.object(monitor, "DISCOVERY_SEC", 1.0),
                mock.patch("time.monotonic", side_effect=lambda: clock),
                mock.patch("time.sleep", side_effect=advance),
                mock.patch.object(client, "request") as request,
                mock.patch("sys.stdout", io.StringIO()) as out,
                mock.patch("sys.stderr", io.StringIO()) as err,
            ):
                self.assertTrue(held)
                code = monitor.command(
                    client.Session("claude", "one", "flag"), off=False, home=home, in_session=False
                )
            self.assertEqual((1, ""), (code, out.getvalue()))
            self.assertEqual(client.sentence("monitor_busy") + "\n", err.getvalue())
            # Discovery, two reads, two readiness waits, three cleanup waits, and handoff margin.
            self.assertGreaterEqual(clock, 5.1)
            self.assertLessEqual(clock, 5.15)
            request.assert_not_called()

    def test_a_person_is_told_when_the_monitor_worker_is_blocked_before_its_first_lease(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as home:
            store = monitor_store.Store(home, "one")
            generation = "a" * 32
            store.write(
                "run",
                {
                    "generation": generation,
                    "sid": "one",
                    "dashboard": [4999, 42, 100.0, "1.0.0"],
                    "ancestor": {},
                },
            )
            with (
                mock.patch.dict(os.environ, {"COMPASS_HOME": home}),
                mock.patch("signal.signal"),
                mock.patch.object(client, "post", side_effect=client.LoopbackBlockedError),
                mock.patch.object(client, "probe", return_value=None),
            ):
                self.assertEqual(1, monitor.sidecar("one", generation))
            out, err = io.StringIO(), io.StringIO()
            with (
                mock.patch.object(monitor, "spawn"),
                mock.patch.object(
                    monitor,
                    "command",
                    side_effect=lambda *_a, **_k: monitor._await_start(store, "one", generation),
                ),
                contextlib.redirect_stdout(out),
                contextlib.redirect_stderr(err),
            ):
                code = client.run_monitor(session="claude:one", environ={"COMPASS_HOME": home})
            self.assertEqual((1, ""), (code, out.getvalue()))
            self.assertEqual(
                "Compass's connection to the dashboard was blocked by a sandbox or permissions.\n",
                err.getvalue(),
            )

    def test_a_person_s_long_unicode_goal_keeps_the_start_receipt_readable(self) -> None:
        answer = {
            "ok": True,
            "terminal": {
                "goal_status": "adopted",
                "goal": {"text": "字" * 10000, "source": "first-prompt"},
                "disclosure": "Sends to Haiku.",
                "notice_due": True,
            },
        }
        with tempfile.TemporaryDirectory() as home:
            store = monitor_store.Store(home, "one")
            store.write("status", {"answer": monitor._start_receipt(client.Reply(200, answer))})
            saved = store.read("status")["answer"]
            self.assertTrue(saved["ok"])
            self.assertTrue(saved["terminal"]["goal"]["text"].endswith("…"))
            self.assertEqual("Sends to Haiku.", saved["terminal"]["disclosure"])

    def test_a_person_reads_the_receipt_even_when_the_holder_already_exited(self) -> None:
        answer = {
            "ok": True,
            "terminal": {
                "notice_due": True,
                "disclosure": "Sends your words to Haiku.",
                "goal_status": "adopted",
                "goal": {"text": "Ship the parser", "source": "first-prompt", "at": 100},
                "page_url": "http://127.0.0.1:4553/#n=session:billing:claude:one",
            },
        }
        with tempfile.TemporaryDirectory() as home:
            store = monitor_store.Store(home, "one")
            generation = "a" * 32
            store.write(
                "run",
                {
                    "generation": generation,
                    "sid": "one",
                    "dashboard": [4553, 42, 100.0, "1.0.0"],
                    "ancestor": {},
                },
            )
            with (
                mock.patch.dict(os.environ, {"COMPASS_HOME": home}),
                mock.patch("signal.signal"),
                mock.patch.object(client, "post", return_value=client.Reply(200, answer)),
                mock.patch.object(
                    client, "probe", return_value=client.Dashboard(4553, 42, 100.0, "1.0.0")
                ),
                mock.patch.object(monitor, "hold", return_value="stopped"),
            ):
                self.assertEqual(0, monitor.sidecar("one", generation))
            with (
                mock.patch.object(monitor, "spawn"),
                mock.patch("sys.stdout", io.StringIO()) as out,
            ):
                self.assertEqual(0, monitor._await_start(store, "one", generation))
            self.assertIn("Sends your words to Haiku.", out.getvalue())
            self.assertIn("From your first prompt · saved", out.getvalue())
            self.assertIn("Ship the parser", out.getvalue())
            self.assertIn("http://127.0.0.1:4553/#n=session:billing:claude:one", out.getvalue())

    def test_a_person_without_a_goal_is_told_why_the_monitor_is_quiet(self) -> None:
        with mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(
                0,
                monitor._report_start(
                    {
                        "ok": True,
                        "terminal": {
                            "goal_status": "missing",
                            "page_url": "http://127.0.0.1:4553/#n=session:p:claude:one",
                        },
                    }
                ),
            )
        self.assertIn("on", out.getvalue())
        self.assertIn("no check until a goal is saved", out.getvalue())
        self.assertIn("http://127.0.0.1:4553/", out.getvalue())

    def test_a_person_reads_one_sentence_for_each_known_refusal(self) -> None:
        for reason, words in (
            ("paused", "Live monitor cannot start while AI use is paused."),
            ("no-observer-model", "--no-observer-model"),
            ("ended", "ended"),
            ("settings-refused", "your Claude Code settings could send"),
        ):
            with self.subTest(reason=reason), mock.patch("sys.stderr", io.StringIO()) as err:
                self.assertEqual(1, monitor._report_start({"ok": False, "reason": reason}))
                self.assertIn(words, err.getvalue())
                self.assertEqual(1, len(err.getvalue().splitlines()))

    def test_a_person_reads_the_pages_settings_refusal_word_for_word(self) -> None:
        expected = json.loads(
            (SERVER_PATH.parents[3] / "frontend/test/fixtures/terminal-wording.json").read_text()
        )["monitor"]
        self.assertEqual(expected["settings-refused"], client.sentence("monitor_settings-refused"))

    def test_a_person_whose_start_times_out_does_not_leave_a_late_ready_worker(self) -> None:
        store = mock.Mock()
        store.read.return_value = {"generation": "a" * 32, "reason": "started"}
        worker = mock.Mock()
        with (
            mock.patch.object(monitor, "spawn", return_value=worker),
            mock.patch("time.monotonic", side_effect=[0, monitor.READY_SEC + 1]),
            mock.patch("sys.stderr", io.StringIO()),
        ):
            self.assertEqual(1, monitor._await_start(store, "one", "a" * 32))
        store.write.assert_called_once_with("stop", {"generation": "a" * 32})
        worker.wait.assert_called_once()

    def test_a_person_s_stop_request_cannot_stop_a_new_generation(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            store = monitor_store.Store(home, "one")
            generation = "a" * 32
            store.write(
                "run",
                {
                    "generation": generation,
                    "sid": "one",
                    "dashboard": [4553, 42, 100.0, "1.0.0"],
                    "typed": True,
                    "ancestor": {},
                },
            )
            store.write("stop", {"generation": "b" * 32})
            answer = client.Reply(200, {"ok": True})
            with (
                mock.patch.dict(os.environ, {"COMPASS_HOME": home}),
                mock.patch("signal.signal"),
                mock.patch.object(client, "post", return_value=answer) as post,
                mock.patch.object(
                    client, "probe", return_value=client.Dashboard(4553, 42, 100.0, "1.0.0")
                ),
                mock.patch.object(monitor, "hold", return_value="stopped") as hold,
            ):
                self.assertEqual(0, monitor.sidecar("one", generation))
                self.assertFalse(hold.call_args.kwargs["stopped"]())
                store.write("stop", {"generation": generation})
                self.assertTrue(hold.call_args.kwargs["stopped"]())
            self.assertEqual("monitor on", post.call_args_list[0].args[2]["typed_action"])
            self.assertEqual(
                ["start", "stop"], [call.args[2]["action"] for call in post.call_args_list]
            )


class MonitorCorrectionsTest(unittest.TestCase):
    row: ClassVar[dict[str, str]] = {
        "harness": "claude",
        "sid": "abcdefab",
        "resume_id": "abcdefab-1111-4111-8111-111111111111",
    }
    dashboard = client.Dashboard(4553, 42, 100.0, "1.0.0")

    def test_a_person_only_hears_ended_when_the_board_uniquely_identifies_their_session(
        self,
    ) -> None:
        for reply, sentence in (
            (client.Reply(200, {"session": {**self.row, "ended_at": 100.0}}), "monitor_ended"),
            (client.Reply(404, {"reason": "not-found"}), "monitor_unavailable"),
            (client.Reply(409, {"reason": "ambiguous"}), "monitor_unavailable"),
        ):
            with (
                self.subTest(reply=reply),
                tempfile.TemporaryDirectory() as home,
                mock.patch.object(client, "ensure_dashboard", return_value=self.dashboard),
                mock.patch.object(client, "request", return_value=reply),
                mock.patch.object(monitor, "spawn") as spawn,
                mock.patch("sys.stderr", io.StringIO()) as err,
            ):
                result = monitor.command(
                    client.Session("claude", self.row["resume_id"], "flag"),
                    off=False,
                    home=home,
                    in_session=False,
                )
                self.assertEqual(1, result)
                self.assertEqual(client.sentence(sentence) + "\n", err.getvalue())
                spawn.assert_not_called()

    def test_a_person_with_a_long_history_still_finds_their_live_session(self) -> None:
        history = json.dumps(
            {"sessions": [self.row], "history": "x" * client.DATA_CAP_BYTES}
        ).encode()
        self.assertGreater(len(history), client.DATA_CAP_BYTES)
        path = "/api/session?harness=claude&sid=" + self.row["resume_id"]
        answers = {
            "/api/data?all=1": (200, {"Content-Type": "application/json"}, history),
            path: (
                200,
                {"Content-Type": "application/json"},
                json.dumps({"session": self.row}).encode(),
            ),
        }
        with (
            FakeDashboard(answers=answers) as board,
            tempfile.TemporaryDirectory() as home,
            mock.patch.object(
                client, "ensure_dashboard", return_value=self.dashboard._replace(port=board.port)
            ),
            mock.patch.object(monitor, "_await_start", return_value=0),
            mock.patch("sys.stderr", io.StringIO()),
        ):
            result = monitor.command(
                client.Session("claude", self.row["resume_id"], "flag"),
                off=False,
                home=home,
                in_session=False,
            )
        self.assertEqual(0, result)
        self.assertEqual([("GET", path)], board.requests)

    def test_a_person_with_an_unreadable_board_is_never_told_their_session_is_missing(self) -> None:
        for reply in (
            client.Reply(200, None),
            client.Reply(200, {}),
            client.Reply(500, {}),
            client.Reply(404, None),
            client.Reply(200, {"session": {}}),
        ):
            with (
                self.subTest(reply=reply),
                tempfile.TemporaryDirectory() as home,
                mock.patch.object(client, "ensure_dashboard", return_value=self.dashboard),
                mock.patch.object(client, "request", return_value=reply),
                mock.patch.object(monitor, "spawn") as spawn,
                mock.patch("sys.stderr", io.StringIO()) as err,
            ):
                self.assertEqual(
                    1,
                    monitor.command(
                        client.Session("claude", "abcdefab", "flag"),
                        off=False,
                        home=home,
                        in_session=False,
                    ),
                )
                self.assertIn("could not read", err.getvalue())
                self.assertNotIn("could not find", err.getvalue())
                spawn.assert_not_called()

    def test_a_person_who_stops_the_monitor_while_a_killed_start_is_still_launching_is_not_left_with_one_running(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as home:
            store = monitor_store.Store(home, "abcdefab")
            generation = "a" * 32
            store.write(
                "run",
                {
                    **self.row,
                    "generation": generation,
                    "dashboard": list(self.dashboard),
                    "ancestor": {},
                },
            )
            waiting = threading.Event()
            results: list[int] = []
            lock = monitor_store.Store.lock

            @contextlib.contextmanager
            def observed_lock(target: monitor_store.Store, kind: str) -> Any:
                with lock(target, kind) as held:
                    if kind == "command" and not held:
                        waiting.set()
                    yield held

            def off() -> None:
                results.append(
                    monitor.command(
                        client.Session("claude", self.row["resume_id"], "flag"),
                        off=True,
                        home=home,
                        in_session=False,
                    )
                )

            with (
                mock.patch("sys.stdout", io.StringIO()),
                mock.patch.object(monitor_store.Store, "lock", observed_lock),
            ):
                with store.lock("command") as held:
                    self.assertTrue(held)
                    stopper = threading.Thread(target=off)
                    stopper.start()
                    self.assertTrue(waiting.wait(2), "off never waited on the starting command")
                # Releasing command models its owner being killed before the worker takes life.
                stopper.join(timeout=3)
                self.assertFalse(stopper.is_alive())
                self.assertEqual([0], results)
            with (
                mock.patch.dict(os.environ, {"COMPASS_HOME": home}),
                mock.patch("signal.signal"),
                mock.patch.object(client, "probe", return_value=self.dashboard),
                mock.patch.object(
                    client, "post", return_value=client.Reply(200, {"ok": True})
                ) as post,
                mock.patch.object(monitor, "hold", return_value="stopped"),
            ):
                self.assertEqual(0, monitor.sidecar("abcdefab", generation))
            self.assertNotIn("start", [call.args[2]["action"] for call in post.call_args_list])
            self.assertFalse(store.running())

    def test_a_person_stopping_a_different_full_id_does_not_cancel_a_pending_monitor(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            store = monitor_store.Store(home, "abcdefab")
            store.write("run", {**self.row, "generation": "a" * 32})
            with mock.patch("sys.stdout", io.StringIO()):
                monitor.command(
                    client.Session("claude", "abcdefab-2222-4222-8222-222222222222", "flag"),
                    off=True,
                    home=home,
                    in_session=False,
                )
            self.assertEqual({}, store.read("stop"))

    def test_a_person_who_starts_a_monitor_for_another_session_keeps_it_when_their_own_session_closes(
        self,
    ) -> None:
        for own, expected_alive in (
            ("abcdefab-2222-4222-8222-222222222222", True),
            (self.row["resume_id"], False),
            ("abcdefab", False),
        ):
            with (
                self.subTest(own=own),
                tempfile.TemporaryDirectory() as home,
                mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": own}),
                mock.patch.object(client, "ensure_dashboard", return_value=self.dashboard),
                mock.patch.object(
                    client,
                    "request",
                    return_value=client.Reply(200, {"session": self.row, "sessions": [self.row]}),
                ),
                mock.patch.object(
                    monitor, "ancestor", return_value={"pid": 99999, "started": "gone"}
                ),
                mock.patch.object(monitor, "process_identity", return_value=None),
                mock.patch.object(monitor, "_await_start", return_value=0),
            ):
                store = monitor_store.Store(home, "abcdefab")
                self.assertEqual(
                    0,
                    monitor.command(
                        client.Session("claude", self.row["resume_id"], "flag"),
                        off=False,
                        home=home,
                        in_session=False,
                    ),
                )
                self.assertEqual(
                    expected_alive, monitor.ancestor_alive(store.read("run")["ancestor"])
                )

    def test_a_person_on_windows_running_two_monitor_commands_at_once_is_told_one_is_busy(
        self,
    ) -> None:
        locks: set[int] = set()

        def locking(fd: int, action: int, _size: int) -> None:
            self.assertEqual(0, os.lseek(fd, 0, os.SEEK_CUR))
            if action == 1:
                if locks:
                    raise PermissionError
                locks.add(fd)
            else:
                locks.remove(fd)

        msvcrt = types.SimpleNamespace(LK_NBLCK=1, LK_UNLCK=2, locking=locking)
        with tempfile.TemporaryDirectory() as home:
            store = monitor_store.Store(home, "abcdefab")
            with (
                mock.patch.object(runtime_io, "_LOCK_BUSY", PermissionError),
                mock.patch.object(
                    runtime_io,
                    "_try_lock",
                    side_effect=lambda fd: msvcrt.locking(fd, msvcrt.LK_NBLCK, 1),
                ),
                mock.patch.object(
                    runtime_io,
                    "_release_lock",
                    side_effect=lambda fd: msvcrt.locking(fd, msvcrt.LK_UNLCK, 1),
                ),
            ):
                with store.lock("command") as first:
                    self.assertTrue(first)
                    with store.lock("command") as second:
                        self.assertFalse(second)
                    self.assertEqual(b"", store.path("command.lock").read_bytes())
                self.assertEqual(set(), locks)
                with store.lock("command") as third:
                    self.assertTrue(third)

    def test_a_person_on_windows_gets_a_failure_instead_of_busy_when_locking_is_broken(
        self,
    ) -> None:
        msvcrt = types.SimpleNamespace(
            LK_NBLCK=1, LK_UNLCK=2, locking=mock.Mock(side_effect=OSError("broken"))
        )
        with tempfile.TemporaryDirectory() as home:
            store = monitor_store.Store(home, "abcdefab")
            with (
                mock.patch.object(runtime_io, "_LOCK_BUSY", PermissionError),
                mock.patch.object(
                    runtime_io,
                    "_try_lock",
                    side_effect=lambda fd: msvcrt.locking(fd, msvcrt.LK_NBLCK, 1),
                ),
                mock.patch.object(
                    runtime_io,
                    "_release_lock",
                    side_effect=lambda fd: msvcrt.locking(fd, msvcrt.LK_UNLCK, 1),
                ),
                self.assertRaises(OSError),
                store.lock("command"),
            ):
                pass

    def test_a_person_whose_board_hangs_is_told_the_monitor_failed_instead_of_refused(self) -> None:
        store = mock.Mock()
        store.read.return_value = {"generation": "a" * 32, "reason": "unreachable"}
        with mock.patch.object(monitor, "spawn"), mock.patch("sys.stderr", io.StringIO()) as err:
            self.assertEqual(1, monitor._await_start(store, "one", "a" * 32))
        self.assertIn("no dashboard answered", err.getvalue())
        self.assertNotIn("refused", err.getvalue())

    def test_a_person_whose_worker_ignores_terminate_does_not_leave_it_after_a_readiness_timeout(
        self,
    ) -> None:
        store = mock.Mock()
        worker = mock.Mock()
        worker.poll.return_value = None
        worker.wait.side_effect = [
            subprocess.TimeoutExpired("worker", 6),
            subprocess.TimeoutExpired("worker", 6),
            0,
        ]
        with (
            mock.patch.object(monitor, "spawn", return_value=worker),
            mock.patch("time.monotonic", side_effect=[0, monitor.READY_SEC + 1]),
            mock.patch("sys.stderr", io.StringIO()),
        ):
            self.assertEqual(1, monitor._await_start(store, "one", "a" * 32))
        worker.kill.assert_called_once()
        self.assertEqual(3, worker.wait.call_count)

    def test_a_person_whose_monitor_starts_does_not_get_a_resource_warning(self) -> None:
        store = mock.Mock()
        store.read.return_value = {"generation": "a" * 32, "reason": "started"}
        workers: list[weakref.ReferenceType[subprocess.Popen[bytes]]] = []

        def launch(*_args: Any) -> subprocess.Popen[bytes]:
            worker = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(20)"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            workers.append(weakref.ref(worker))
            return worker

        try:
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always", ResourceWarning)
                with (
                    mock.patch.object(monitor, "spawn", side_effect=launch),
                    mock.patch("sys.stdout", io.StringIO()),
                ):
                    self.assertEqual(0, monitor._await_start(store, "one", "a" * 32))
                gc.collect()
            self.assertFalse([w for w in caught if w.category is ResourceWarning])
        finally:
            worker = workers[0]() if workers else None
            if worker is not None:
                worker.kill()
                worker.wait()


class MonitorAtTheConnectionCapTest(unittest.TestCase):
    def test_the_stop_is_delivered_once_a_slot_frees(self) -> None:
        # The real server at cap 1 with its one slot held: neither the probe nor the stop gets in
        # until the slot is released half a second in, and the stop still arrives.
        with support.saturated_server() as (httpd, release):
            threading.Timer(0.5, release).start()
            dashboard = client.Dashboard(httpd.server_port, 7, 1.0, None)
            with mock.patch.object(client, "post", wraps=client.post) as post:
                busy = monitor._stop_holder(dashboard, "one", "a" * 32)
        self.assertFalse(busy)
        post.assert_called_once()
        self.assertTrue(post.call_args.kwargs["wait_when_busy"])

    def test_a_stop_at_a_cap_that_never_clears_is_reported_busy(self) -> None:
        dashboard = client.Dashboard(4554, 7, 1.0, None)
        busy = client.DashboardBusy("busy")
        with (
            mock.patch.object(client, "probe", return_value=dashboard),
            mock.patch.object(client, "post", side_effect=busy),
        ):
            self.assertTrue(monitor._stop_holder(dashboard, "one", "a" * 32))

    def test_a_stop_is_busy_when_the_cap_never_clears_for_the_probe_or_the_post(self) -> None:
        post = client.post

        def short(*args: Any, **kwargs: Any) -> client.Reply:
            return post(*args, **{**kwargs, "timeout": 0.3})

        with (
            support.saturated_server() as (httpd, _release),
            mock.patch.object(client, "post", short),
        ):
            dashboard = client.Dashboard(httpd.server_port, 7, 1.0, None)
            self.assertTrue(monitor._stop_holder(dashboard, "one", "a" * 32))

    def test_a_start_at_a_cap_that_never_clears_is_said_to_be_busy_not_refused(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            generation = "b" * 32
            store = monitor_store.Store(home, "one")
            store.write(
                "run",
                {"sid": "one", "generation": generation, "dashboard": [4554, 7, 1.0, None]},
            )
            posts: list[dict[str, Any]] = []

            def post(*_args: Any, **kwargs: Any) -> client.Reply:
                posts.append(kwargs)
                raise client.DashboardBusy("busy")

            with (
                mock.patch.dict(os.environ, {"COMPASS_STATE_HOME": home}),
                mock.patch.object(client, "state_home", return_value=home),
                mock.patch.object(client, "post", post),
                mock.patch.object(monitor, "_stop_holder", return_value=False),
            ):
                self.assertEqual(1, monitor.sidecar("one", generation))
            status = store.read("status")
        self.assertTrue(posts[0]["wait_when_busy"])
        self.assertEqual("busy", status["reason"])
        self.assertFalse(status["started"])

    def test_the_command_tells_a_busy_start_from_a_refused_one(self) -> None:
        store = mock.Mock()
        store.read.return_value = {"generation": "a" * 32, "reason": "busy", "answer": {}}
        with mock.patch.object(monitor, "spawn"), mock.patch("sys.stderr", io.StringIO()) as err:
            self.assertEqual(1, monitor._await_start(store, "one", "a" * 32))
        self.assertIn(client.sentence("dashboard_busy"), err.getvalue())
        self.assertNotIn(client.sentence("monitor_refused"), err.getvalue())

    def test_off_says_when_the_dashboard_was_never_told(self) -> None:
        generation = "c" * 32
        with tempfile.TemporaryDirectory() as home:
            store = monitor_store.Store(home, "one")
            store.write("run", {"sid": "one", "generation": generation})
            store.write(
                "status", {"generation": generation, "reason": "stopped", "stop_busy": True}
            )
            named = client.Session("claude", "one", "flag")
            with (
                mock.patch.object(store, "running", side_effect=[True, False, False]),
                mock.patch.object(terminal_sessions, "names", return_value=True),
                mock.patch("sys.stderr", io.StringIO()) as err,
            ):
                self.assertEqual(1, monitor._command(store, named, off=True, in_session=False))
        self.assertIn(client.sentence("monitor_stop_undelivered"), err.getvalue())

    def test_off_says_stopped_when_the_stop_was_delivered(self) -> None:
        generation = "c" * 32
        with tempfile.TemporaryDirectory() as home:
            store = monitor_store.Store(home, "one")
            store.write("run", {"sid": "one", "generation": generation})
            store.write(
                "status", {"generation": generation, "reason": "stopped", "stop_busy": False}
            )
            named = client.Session("claude", "one", "flag")
            with (
                mock.patch.object(store, "running", side_effect=[True, False, False]),
                mock.patch.object(terminal_sessions, "names", return_value=True),
                mock.patch("sys.stdout", io.StringIO()) as out,
            ):
                self.assertEqual(0, monitor._command(store, named, off=True, in_session=False))
        self.assertIn(client.sentence("monitor_stopped"), out.getvalue())


class MonitorBudgetTest(unittest.TestCase):
    def test_a_beat_reply_after_six_seconds_is_accepted(self) -> None:
        data = {"ok": True, "state": {"on": True}, "activity": 123}
        board = ClockedDashboard(
            answers={"/api/live-monitor": (200, {}, json.dumps(data).encode())},
            delays={"/api/live-monitor": 6.0},
        )
        accepted = []

        def post(*args: Any, **kwargs: Any) -> client.Reply:
            reply = client.post(*args, **kwargs)
            if reply.status == 200 and reply.data == data:
                accepted.append(reply.data)
            return reply

        dashboard = client.Dashboard(board.port, 4242, 1.0, None)
        with board:
            reason = monitor.hold(
                dashboard,
                "one",
                "a" * 32,
                clock=lambda: board.now,
                wait=lambda _seconds: True,
                stopped=lambda: False,
                alive=lambda: True,
                post=post,
                probe=lambda *_a, **_k: dashboard,
            )
        self.assertEqual("stopped", reason)
        self.assertEqual([data], accepted)
        self.assertGreaterEqual(board.now, 106.0)

    def test_a_start_reply_over_one_mib_is_accepted(self) -> None:
        answer = {
            "ok": True,
            "state": {"on": True},
            "padding": "x" * 1_100_000,
            "terminal": {"notice_due": False, "disclosure": "Sends to Haiku."},
        }
        with (
            FakeDashboard(
                answers={"/api/live-monitor": (200, {}, json.dumps(answer).encode())}
            ) as board,
            tempfile.TemporaryDirectory() as home,
        ):
            generation = "a" * 32
            store = monitor_store.Store(home, "one")
            store.write(
                "run",
                {
                    "sid": "one",
                    "generation": generation,
                    "dashboard": [board.port, 4242, 100.0, "1.0.0"],
                },
            )
            with (
                mock.patch.object(client, "state_home", return_value=home),
                mock.patch("signal.signal"),
                mock.patch.object(monitor, "hold", return_value="stopped"),
                mock.patch.object(monitor, "_stop_holder", return_value=False),
            ):
                self.assertEqual(0, monitor.sidecar("one", generation))
            status = store.read("status")
            self.assertIs(True, status["started"])
            self.assertIs(True, status["answer"]["ok"])

    def test_a_beat_reply_over_one_mib_is_accepted(self) -> None:
        answer = {"ok": True, "state": {"on": True}, "padding": "x" * 1_100_000}
        with FakeDashboard(
            answers={"/api/live-monitor": (200, {}, json.dumps(answer).encode())}
        ) as board:
            dashboard = client.Dashboard(board.port, 4242, 100.0, "1.0.0")
            reason = monitor.hold(
                dashboard,
                "one",
                "a" * 32,
                wait=lambda _seconds: True,
                stopped=lambda: False,
                alive=lambda: True,
                post=client.post,
                probe=lambda *_a, **_k: dashboard,
            )
        self.assertEqual("stopped", reason)

    def test_initial_session_lookup_retries_busy_then_succeeds(self) -> None:
        path = "/api/session?harness=claude&sid=one"
        answers: dict[str, tuple[int, dict[str, str], bytes]] = {
            path: (503, {"Retry-After": "0"}, b"")
        }
        row = {"harness": "claude", "sid": "one"}
        with FakeDashboard(answers=answers) as board, tempfile.TemporaryDirectory() as home:
            exchange = loopback_transport._exchange

            def free_slot(*args: Any, **kwargs: Any) -> Any:
                reply = exchange(*args, **kwargs)
                if reply[0] == 503:
                    answers[path] = (200, {}, json.dumps({"session": row}).encode())
                return reply

            with (
                mock.patch.object(loopback_transport, "_exchange", side_effect=free_slot),
                mock.patch.object(
                    client,
                    "ensure_dashboard",
                    return_value=client.Dashboard(board.port, 4242, 100.0, "1.0.0"),
                ),
                mock.patch.object(monitor, "_await_start", return_value=0),
                mock.patch("sys.stderr", io.StringIO()),
            ):
                self.assertEqual(
                    0,
                    monitor.command(
                        client.Session("claude", "one", "flag"),
                        off=False,
                        home=home,
                        in_session=False,
                    ),
                )
            self.assertEqual(2, board.requests.count(("GET", path)))
            self.assertEqual("one", monitor_store.Store(home, "one").read("run")["sid"])

    def test_a_start_receipt_after_thirteen_seconds_is_still_reported(self) -> None:
        now = 0.0
        with tempfile.TemporaryDirectory() as home:
            store = monitor_store.Store(home, "one")
            generation = "a" * 32
            store.write("run", {"resume_id": "one-full"})

            def sleep(seconds: float) -> None:
                nonlocal now
                now += seconds
                if now >= 13 and not store.read("status"):
                    store.write(
                        "status",
                        {
                            "generation": generation,
                            "answer": {
                                "ok": True,
                                "terminal": {"notice_due": False, "disclosure": "notice"},
                            },
                        },
                    )

            with (
                mock.patch.object(
                    monitor, "time", types.SimpleNamespace(monotonic=lambda: now, sleep=sleep)
                ),
                mock.patch.object(
                    monitor, "spawn", return_value=mock.Mock(poll=mock.Mock(return_value=None))
                ),
                mock.patch("sys.stdout", io.StringIO()) as out,
                mock.patch("sys.stderr", io.StringIO()) as err,
            ):
                self.assertEqual(0, monitor._await_start(store, "one", generation))
            self.assertGreaterEqual(now, 13)
            self.assertLess(now, 30)
            self.assertIn("Live monitor started", out.getvalue())
            self.assertIn("--off --session claude:one-full", out.getvalue())
            self.assertEqual("", err.getvalue())


class MonitorRecoveryTest(unittest.TestCase):
    def test_only_an_explicit_off_reply_replaces_a_stale_helper(self) -> None:
        for state in (
            {"on": False, "terminal": False, "disclosure": None},
            {"on": False, "terminal": False, "disclosure": None, "last_end": {"reason": "ended"}},
        ):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as home:
                store = monitor_store.Store(home, "one")
                store.write(
                    "run",
                    {"sid": "one", "generation": "old", "dashboard": [4553, 42, 100.0, "1.0.0"]},
                )
                with (
                    mock.patch.object(store, "running", side_effect=[True, False, False]),
                    mock.patch.object(
                        client, "request", return_value=client.Reply(200, {"state": state})
                    ),
                    mock.patch.object(monitor, "_start", return_value=7) as start,
                ):
                    self.assertEqual(
                        7,
                        monitor._command(
                            store,
                            client.Session("claude", "one", "environment"),
                            off=False,
                            in_session=True,
                        ),
                    )
                self.assertEqual({"generation": "old"}, store.read("stop"))
                self.assertTrue(start.call_args.kwargs["in_session"])

    def test_an_unknown_lease_never_stops_the_working_helper(self) -> None:
        invalid: tuple[Any, ...] = (None, 0, 1, "false", [], {})
        malformed: list[dict[str, Any]] = [
            {"on": on, "terminal": True, "disclosure": "notice"} for on in invalid
        ]
        malformed.extend(
            [
                {"on": False, "disclosure": None},
                {"on": True, "disclosure": "notice"},
            ]
        )
        malformed.extend(
            {"on": True, "terminal": value, "disclosure": "notice"} for value in invalid
        )
        malformed.extend(
            {"on": True, "terminal": True, "disclosure": value} for value in (None, 42)
        )
        for answer in (
            *(client.Reply(200, {"state": state}) for state in malformed),
            client.Reply(200, {}),
            client.Reply(200, {"state": {}}),
            client.Reply(500, {"state": {"on": False}}),
            client.DashboardUnreachable(),
            client.DashboardBusy(),
        ):
            with self.subTest(answer=answer), tempfile.TemporaryDirectory() as home:
                store = monitor_store.Store(home, "one")
                store.write(
                    "run",
                    {"sid": "one", "generation": "old", "dashboard": [4553, 42, 100.0, "1.0.0"]},
                )
                with (
                    mock.patch.object(store, "running", return_value=True),
                    mock.patch.object(monitor, "READY_SEC", 0.01),
                    mock.patch("sys.stdout", io.StringIO()),
                    mock.patch.object(
                        client,
                        "request",
                        side_effect=answer if isinstance(answer, Exception) else None,
                        return_value=answer,
                    ),
                    mock.patch.object(monitor, "_start") as start,
                    mock.patch("sys.stderr", io.StringIO()),
                ):
                    self.assertEqual(
                        1,
                        monitor._command(
                            store,
                            client.Session("claude", "one", "flag"),
                            off=False,
                            in_session=False,
                        ),
                    )
                self.assertEqual({}, store.read("stop"))
                start.assert_not_called()

    def test_a_helper_that_keeps_its_life_lock_is_not_replaced(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            store = monitor_store.Store(home, "one")
            store.write(
                "run", {"sid": "one", "generation": "old", "dashboard": [4553, 42, 100.0, "1.0.0"]}
            )
            with (
                store.lock("life") as held,
                mock.patch.object(
                    client,
                    "request",
                    return_value=client.Reply(
                        200,
                        {
                            "state": {"on": False, "terminal": False, "disclosure": None},
                        },
                    ),
                ),
                mock.patch.object(
                    monitor,
                    "time",
                    types.SimpleNamespace(
                        monotonic=mock.Mock(side_effect=[0, 0, 100]),
                        sleep=mock.Mock(),
                    ),
                ),
                mock.patch.object(monitor, "_start") as start,
                mock.patch("sys.stderr", io.StringIO()),
            ):
                self.assertTrue(held)
                self.assertEqual(
                    1,
                    monitor._command(
                        store, client.Session("claude", "one", "flag"), off=False, in_session=False
                    ),
                )
                self.assertTrue(store.running())
            self.assertEqual({"generation": "old"}, store.read("stop"))
            start.assert_not_called()

    def test_a_never_answering_repeat_names_timeout_and_keeps_the_helper(self) -> None:
        path = "/api/live-monitor?harness=claude&sid=one"
        with FakeDashboard(delays={path: None}) as board, tempfile.TemporaryDirectory() as home:
            store = monitor_store.Store(home, "one")
            store.write(
                "run",
                {"sid": "one", "generation": "old", "dashboard": [board.port, 42, 100.0, "1.0.0"]},
            )
            with (
                mock.patch.object(store, "running", return_value=True),
                mock.patch.object(monitor, "REQUEST_TIMEOUT_SEC", 0.2, create=True),
                mock.patch("sys.stderr", io.StringIO()) as err,
            ):
                began = time.monotonic()
                self.assertEqual(
                    1,
                    monitor._command(
                        store, client.Session("claude", "one", "flag"), off=False, in_session=False
                    ),
                )
            self.assertLess(time.monotonic() - began, 2)
            self.assertIn("dashboard did not answer in time", err.getvalue())
            self.assertEqual({}, store.read("stop"))

    def test_a_start_announces_the_dashboard_it_started(self) -> None:
        def ensure(*_args: Any, **kwargs: Any) -> client.Dashboard:
            (kwargs.get("say") or client._say)(client.sentence("starting"))
            return client.Dashboard(4553, 42, 100.0, "1.0.0")

        with (
            tempfile.TemporaryDirectory() as home,
            mock.patch.object(client, "ensure_dashboard", side_effect=ensure),
            mock.patch.object(
                client, "request", return_value=client.Reply(404, {"reason": "not-found"})
            ),
            mock.patch("sys.stderr", io.StringIO()) as err,
        ):
            monitor.command(
                client.Session("claude", "one", "flag"), off=False, home=home, in_session=False
            )
        self.assertIn(client.sentence("starting"), err.getvalue())

    def test_large_session_and_lease_replies_are_read_without_stopping_the_holder(self) -> None:
        row = {"harness": "claude", "sid": "one", "resume_id": "one-full"}
        for repeat in (False, True):
            path = ("/api/live-monitor" if repeat else "/api/session") + "?harness=claude&sid=one"
            data: dict[str, Any] = (
                {"state": {"on": True, "terminal": True, "disclosure": "notice"}}
                if repeat
                else {"session": row}
            )
            data["padding"] = "x" * (client.REPLY_CAP_BYTES + 100)
            answers = {path: (200, {"Content-Type": "application/json"}, json.dumps(data).encode())}
            with (
                self.subTest(repeat=repeat),
                FakeDashboard(answers=answers) as board,
                tempfile.TemporaryDirectory() as home,
            ):
                dashboard = client.Dashboard(board.port, 42, 100.0, "1.0.0")
                store = monitor_store.Store(home, "one")
                store.write("run", {**row, "generation": "old", "dashboard": list(dashboard)})
                with (
                    mock.patch.object(store, "running", return_value=repeat),
                    mock.patch.object(client, "ensure_dashboard", return_value=dashboard),
                    mock.patch.object(monitor, "_await_start", return_value=0),
                    mock.patch("sys.stdout", io.StringIO()),
                ):
                    self.assertEqual(
                        0,
                        monitor._command(
                            store,
                            client.Session("claude", "one", "flag"),
                            off=False,
                            in_session=False,
                        ),
                    )
                self.assertEqual({}, store.read("stop"))
                self.assertEqual([("GET", path)], board.requests)

    def test_helper_start_timeouts_use_the_shared_timeout_diagnostic(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            store = monitor_store.Store(home, "one")
            store.write("run", {"dashboard": [4553, 42, 100.0, "1.0.0"]})
            store.write("status", {"generation": "a" * 32, "reason": "timeout", "answer": {}})
            with (
                mock.patch.object(monitor, "spawn"),
                mock.patch("sys.stderr", io.StringIO()) as err,
            ):
                self.assertEqual(1, monitor._await_start(store, "one", "a" * 32))
            self.assertIn("dashboard did not answer in time", err.getvalue())
            self.assertIn(home, err.getvalue())
            self.assertIn("State files were left alone", err.getvalue())
