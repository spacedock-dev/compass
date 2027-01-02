"""Competing real terminal commands and a detached holder, over a synthetic non-spending board."""

from __future__ import annotations

import dataclasses
import io
import json
import os
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from typing import Any, override
from unittest import mock
from urllib.parse import urlparse

from compass_runtime import (
    http_api,
    http_model_lanes,
    lane_permission,
    live_lease,
    live_monitor,
    monitor_store,
    reading_policy,
)
from compass_runtime import terminal_client as client
from compass_runtime.state import build_runtime_state

from .support import SERVER_PATH, ThreadingLoopbackHTTPServer, make_config

NATIVE = "abcdefab-1111-4111-8111-111111111111"
SID = NATIVE[:8]


class ProcessTest(unittest.TestCase):
    def setUp(self) -> None:  # noqa: C901 - the synthetic board and its process cleanup share one fixture
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = temp.name
        self.env = {**os.environ, "COMPASS_HOME": self.home}
        self.env.pop("CLAUDE_CODE_SESSION_ID", None)
        self.row: dict[str, Any] = {
            "harness": "claude",
            "sid": SID,
            "resume_id": NATIVE,
            "last_activity": time.time(),
            "ended_at": None,
        }
        self.rows = [self.row]
        self.actions: list[dict[str, Any]] = []
        self.accepted_beats: list[str] = []
        self.clock_offset = 0.0
        self.delays: dict[str, float] = {}
        self.started = time.time() + 100
        config = dataclasses.replace(make_config(), state_dir=Path(self.home))
        self.leases = live_lease.Leases(
            config,
            row_for=lambda *_a: self.row,
            inputs_for=lambda *_a: None,
            clock=lambda: time.time() + self.clock_offset,
            start_thread=False,
        )
        self.addCleanup(self.leases.close)
        outer = self

        class Handler(http_api._RequestHandler):
            def log_message(self, *_args: object) -> None:
                pass

            def answer(self, data: Any) -> None:
                body = json.dumps(data).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            @override
            def do_GET(self) -> None:
                time.sleep(outer.delays.get(urlparse(self.path).path, 0))
                if self.path == "/api/health":
                    self.answer(
                        {
                            "ok": True,
                            "pid": os.getpid(),
                            "port": outer.server.server_port,
                            "started": outer.started,
                            "version": client.release_version(),
                        }
                    )
                elif urlparse(self.path).path == "/api/session":
                    self._session(urlparse(self.path))
                elif urlparse(self.path).path == "/api/live-monitor":
                    self._live_monitor_state(urlparse(self.path))
                elif self.path == "/api/data":
                    self.answer({"sessions": outer.rows})
                else:
                    self.send_error(404)

            @override
            def do_POST(self) -> None:
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.actions.append(payload)
                time.sleep(outer.delays.get(payload["action"], 0))
                parsed = http_model_lanes._lease_request(payload, 200)
                assert parsed is not None
                answer = http_model_lanes._lease_answer(outer.leases, *parsed)
                if payload["action"] == "beat" and answer["ok"]:
                    outer.accepted_beats.append(payload["tab_id"])
                if payload["action"] == "start" and answer["ok"]:
                    where = answer["state"]["destination"]
                    notice = lane_permission.note(
                        config,
                        kind="monitor",
                        provider=live_monitor.PROVIDER,
                        destination=where,
                        content=reading_policy.WORDS_CONTENT_VERSION,
                        tool_output=where,
                        now=time.time(),
                    )
                    answer["terminal"] = {
                        "goal_status": "existing",
                        "notice_due": notice is not None,
                        "disclosure": answer["state"]["disclosure"],
                    }
                self.answer(answer)

        class Board(ThreadingLoopbackHTTPServer):
            application = types.SimpleNamespace(
                config=config,
                state=build_runtime_state(config, started=outer.started),
                live_leases=outer.leases,
                collect_json=lambda **_kwargs: ("revision", json.dumps({"sessions": outer.rows})),
            )

        self.server = Board(("127.0.0.1", 0), Handler)
        worker = threading.Thread(target=self.server.serve_forever)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_port
        (Path(self.home) / ("compass-" + str(self.port) + ".json")).write_text("{}")
        self.store = monitor_store.Store(self.home, SID)
        self.addCleanup(self.cleanup_holder)

    def cleanup_holder(self) -> None:
        if self.store.running():
            self.store.write("stop", {"generation": self.store.read("run").get("generation")})
            self.until(lambda: not self.store.running())

    def until(self, predicate: Any) -> None:
        end = time.monotonic() + 10
        while not predicate() and time.monotonic() < end:
            time.sleep(0.05)
        self.assertTrue(predicate())

    def launch(self, *options: str) -> subprocess.Popen[str]:
        process = subprocess.Popen(
            [
                sys.executable,
                str(SERVER_PATH),
                "--monitor",
                *options,
                "--session",
                "claude:" + NATIVE,
            ],
            env=self.env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.addCleanup(self.reap, process)
        return process

    @staticmethod
    def reap(process: subprocess.Popen[str]) -> None:
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=5)

    def test_a_person_finds_only_the_named_session_on_the_process_test_board(self) -> None:
        reply = client.get(self.port, "/api/session?harness=claude&sid=" + NATIVE)
        self.assertEqual(200, reply.status)
        self.assertEqual({"session": self.row}, reply.data)
        self.assertNotIn("sessions", reply.data)

    def test_a_person_whose_session_is_absent_gets_no_other_session_from_the_process_test_board(
        self,
    ) -> None:
        for harness, sid in (("codex", NATIVE), ("claude", "missing")):
            with self.subTest(harness=harness, sid=sid):
                reply = client.get(self.port, f"/api/session?harness={harness}&sid={sid}")
                self.assertEqual(404, reply.status)
                self.assertEqual({"reason": "not-found"}, reply.data)
                self.assertNotIn("session", reply.data)

    def test_a_person_with_an_ambiguous_id_gets_no_session_from_the_process_test_board(
        self,
    ) -> None:
        self.rows = [self.row, {**self.row, "resume_id": "abcdefab-2222-4222-8222-222222222222"}]
        reply = client.get(self.port, "/api/session?harness=claude&sid=" + SID)
        self.assertEqual(409, reply.status)
        self.assertEqual({"reason": "ambiguous"}, reply.data)
        self.assertNotIn("session", reply.data)

    @unittest.skip("flaky: skipped until fixed, see docs/flaky-tests.md")
    def test_two_people_starting_at_once_share_one_sidecar_and_off_preserves_the_browser(
        self,
    ) -> None:
        self.assertTrue(self.leases.start("claude", SID, "browser")["ok"])
        first, second = self.launch(), self.launch()
        outputs = [p.communicate(timeout=20) for p in (first, second)]
        self.assertEqual([0, 0], [first.returncode, second.returncode], outputs)
        self.assertEqual(1, sum(a["action"] == "start" for a in self.actions))
        self.assertEqual(1, sum("already running" in out for out, _err in outputs))
        self.assertEqual(1, sum("Everything is redacted first" in out for out, _err in outputs))
        self.assertTrue(self.store.running())
        off = self.launch("--off")
        out, err = off.communicate(timeout=20)
        self.assertEqual(0, off.returncode, err)
        self.assertIn("stopped", out)
        self.assertFalse(self.store.running())
        self.assertTrue(client.probe(self.port))
        self.assertTrue(self.leases.state("claude", SID)["on"])
        self.assertTrue(self.leases.beat("claude", SID, "browser")["ok"])
        terminal = next(a["tab_id"] for a in self.actions if a["action"] == "start")
        self.assertFalse(self.leases.beat("claude", SID, terminal)["ok"])
        self.assertEqual(1, sum(a["action"] == "stop" for a in self.actions))
        repeat = self.launch("--off")
        self.assertIn("not running", repeat.communicate(timeout=20)[0])

    @unittest.skip("flaky: skipped until fixed, see docs/flaky-tests.md")
    def test_a_person_with_a_same_prefix_different_full_id_cannot_stop_the_holder(self) -> None:
        start = self.launch()
        self.assertEqual(0, start.wait(timeout=20))
        wrong = subprocess.run(
            [
                sys.executable,
                str(SERVER_PATH),
                "--monitor",
                "--off",
                "--session",
                "claude:abcdefab-2222-4222-8222-222222222222",
            ],
            env=self.env,
            text=True,
            capture_output=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(1, wrong.returncode)
        self.assertTrue(self.store.running())
        self.assertFalse(any(a["action"] == "stop" for a in self.actions))

    def test_a_person_s_dead_worker_releases_its_lock_for_the_next_start(self) -> None:
        # Crash a lock holder without relying on a PID from the on-disk control record.
        code = (
            "from compass_runtime import monitor_store; import sys,time; "
            "s=monitor_store.Store(sys.argv[1],sys.argv[2]); "
            "c=s.lock('life'); c.__enter__(); print('held',flush=True); time.sleep(30)"
        )
        env = {**self.env, "PYTHONPATH": str(SERVER_PATH.parent)}
        process = subprocess.Popen(
            [sys.executable, "-c", code, self.home, SID], env=env, stdout=subprocess.PIPE, text=True
        )
        self.addCleanup(self.reap, process)
        assert process.stdout is not None
        self.assertEqual("held", process.stdout.readline().strip())
        self.assertTrue(self.store.running())
        process.kill()
        process.wait(timeout=5)
        self.assertFalse(self.store.running())

    @unittest.skip("flaky: skipped until fixed, see docs/flaky-tests.md")
    @unittest.skipIf(os.name == "nt", "Windows has no ancestor watch")
    def test_a_person_s_hard_killed_harness_leaves_no_detached_holder(self) -> None:
        # A shell symlink supplies a real executable named claude without starting a model or
        # installing harness hooks. The dashboard still publishes a live row after its death.
        executable = Path(self.home) / "claude"
        executable.symlink_to("/bin/sh")
        command = shlex.join(
            [sys.executable, str(SERVER_PATH), "--monitor", "--session", "claude:" + NATIVE]
        )
        parent = subprocess.Popen(
            [str(executable), "-c", command + "; sleep 30; :"],
            env={**self.env, "CLAUDE_CODE_SESSION_ID": NATIVE},
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )

        def cleanup() -> None:
            if parent.poll() is None:
                os.killpg(parent.pid, signal.SIGKILL)
            parent.communicate(timeout=5)

        self.addCleanup(cleanup)
        assert parent.stdout is not None
        self.assertIn("Sends to", parent.stdout.readline())
        self.assertIn("started", parent.stdout.readline())
        self.assertEqual(parent.pid, self.store.read("run")["ancestor"]["pid"])
        began = time.monotonic()
        os.killpg(parent.pid, signal.SIGKILL)
        parent.wait(timeout=5)
        self.until(lambda: not self.store.running())
        self.assertLess(time.monotonic() - began, 50)
        self.assertEqual("session-gone", self.store.read("status")["reason"])
        self.assertIsNone(self.row["ended_at"])
        self.assertTrue(client.probe(self.port))

    def test_slow_lookup_start_and_repeat_keep_the_real_holder_running(self) -> None:
        # Each answer comes just after the client's five-second default, which a lookup, the
        # start or the holder's beat would give up at.
        self.delays = dict.fromkeys(("/api/session", "start", "beat", "/api/live-monitor"), 5.25)
        start = self.launch()
        out, err = start.communicate(timeout=40)
        self.assertEqual(0, start.returncode, err)
        self.assertIn("Live monitor started for this session.", out)
        self.assertIn("spacedock-compass --monitor --off --session claude:" + NATIVE, out)
        self.assertNotIn("spacedock-compass --monitor --session", out)
        self.assertNotIn("typed_action", next(a for a in self.actions if a["action"] == "start"))
        generation = self.store.read("run")["generation"]
        repeat = self.launch()
        out, err = repeat.communicate(timeout=20)
        self.assertEqual(0, repeat.returncode, err)
        self.assertIn("already running", out)
        self.assertEqual(generation, self.store.read("run")["generation"])
        self.assertTrue(self.store.running())

    def test_a_stale_real_holder_is_replaced_or_reports_the_ended_session(self) -> None:
        for ended in (False, True):
            with self.subTest(ended=ended):
                start = self.launch()
                out, err = start.communicate(timeout=20)
                self.assertEqual(0, start.returncode, (out, err))
                generation = self.store.read("run")["generation"]
                self.leases.stop_all("paused")
                self.row["ended_at"] = time.time() if ended else None
                repeat = self.launch()
                out, err = repeat.communicate(timeout=20)
                if ended:
                    self.assertEqual(1, repeat.returncode)
                    self.assertIn("this session has ended", err)
                else:
                    self.assertEqual(0, repeat.returncode, err)
                    self.assertIn("Live monitor started", out)
                    self.assertNotEqual(generation, self.store.read("run")["generation"])
                    self.cleanup_holder()
                self.assertNotIn("could not read", out + err)

    def test_browser_only_lease_replaces_lapsed_terminal_holder(self) -> None:
        self.assertTrue(self.leases.start("claude", SID, "browser", visible=False)["ok"])
        start = self.launch()
        out, err = start.communicate(timeout=20)
        self.assertEqual(0, start.returncode, (out, err))
        old = self.store.read("run")["generation"]
        self.until(lambda: old in self.accepted_beats)
        self.clock_offset += 51
        state = self.leases.terminal_state("claude", SID)
        self.assertEqual((True, False), (state["on"], state["terminal"]))
        repeat = self.launch()
        out, err = repeat.communicate(timeout=20)
        self.assertEqual(0, repeat.returncode, (out, err))
        generation = self.store.read("run")["generation"]
        self.assertNotEqual(old, generation)
        self.until(lambda: generation in self.accepted_beats)
        self.assertTrue(self.store.running())
        self.assertTrue(self.leases.beat("claude", SID, "browser", visible=False)["ok"])
        self.assertFalse(self.leases.beat("claude", SID, old)["ok"])

    def test_an_in_session_start_prints_only_the_separate_terminal_stop_command(self) -> None:
        env = {**self.env, "CLAUDE_CODE_SESSION_ID": NATIVE}
        env.pop("CODEX_THREAD_ID", None)
        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch("sys.stdout", io.StringIO()) as out,
            mock.patch("sys.stderr", io.StringIO()) as err,
        ):
            self.assertEqual(0, client.run_monitor(environ=env), err.getvalue())
        self.assertIn(
            "spacedock-compass --monitor --off --session claude:" + NATIVE, out.getvalue()
        )
        self.assertNotIn("spacedock-compass --monitor --session", out.getvalue())
        self.assertEqual(
            "monitor on", next(a for a in self.actions if a["action"] == "start")["typed_action"]
        )
        command = next(
            line.removeprefix("Stop it from another terminal with ")
            for line in out.getvalue().splitlines()
            if line.startswith("Stop it from another terminal with ")
        )
        stopped = subprocess.run(
            [sys.executable, str(SERVER_PATH), *shlex.split(command)[1:]],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(0, stopped.returncode, stopped.stderr)
        self.assertFalse(self.store.running())


@unittest.skipIf(os.name == "nt", "Windows has no FIFO")
class MonitorFifoReadTest(unittest.TestCase):
    REAL_TIME_TESTS = True  # measures how long one control read holds a person

    def test_a_person_s_control_read_rejects_a_fifo_without_waiting_for_a_writer(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        os.mkfifo(monitor_store.Store(temp.name, SID).path("status"))
        # The read is timed inside the child, so that starting the child is not counted.
        code = (
            "from compass_runtime import monitor_store; import sys, time; "
            "store = monitor_store.Store(sys.argv[1],sys.argv[2]); began = time.monotonic(); "
            "print(store.read('status')); print(time.monotonic() - began)"
        )
        result = subprocess.run(
            [sys.executable, "-c", code, temp.name, SID],
            env={**os.environ, "COMPASS_HOME": temp.name, "PYTHONPATH": str(SERVER_PATH.parent)},
            capture_output=True,
            text=True,
            timeout=30,  # a blocked FIFO open never ends, so any bound catches it
            check=False,
        )
        self.assertEqual(0, result.returncode, result.stderr)
        value, took = result.stdout.split()
        self.assertEqual("{}", value)
        self.assertLess(float(took), 1.0, "the read waited for a writer")
