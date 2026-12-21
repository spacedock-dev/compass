from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from compass_runtime import cli, lifecycle

from . import SKILL_DIR
from .support import make_config


class DaemonPrivacyTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.log = self.home / "compass-4837.log"

    def child(self, body: str, *, windows: bool = False) -> str:
        setup = """
import os, sys, threading
from unittest import mock
from compass_runtime import cli, http_api, lifecycle
from compass_runtime import io as runtime_io
marker = "violet" + str(73291)
message = "password" + "=" + marker
"""
        if windows:
            setup += """
from dataclasses import replace
config,state = cli.build_runtime(cli.build_parser().parse_args(["--port","4837"]),started=1)
with mock.patch.object(cli,"build_runtime",return_value=(replace(config,os_name="nt"),state)), mock.patch.object(cli,"run_one_shot",return_value=1):
    cli.main(["--port","4837"])
"""
        else:
            setup += "lifecycle.daemon_redirect_stdio(sys.argv[1])\n"
        result = subprocess.run(
            [sys.executable, "-c", setup + body, str(self.log)],
            env={
                **os.environ,
                "PYTHONPATH": str(SKILL_DIR),
                "COMPASS_HOME": str(self.home),
                "_COMPASS_DAEMON_CHILD": "1",
            },
            capture_output=True,
            timeout=30,
            check=False,
        )
        self.assertFalse(("violet" + str(73291)).encode() in result.stderr)
        return self.log.read_text() if self.log.exists() else ""

    def test_a_reader_can_identify_request_worker_and_main_failures_on_either_launch(self) -> None:
        for windows in (False, True):
            with self.subTest(windows=windows):
                self.log.write_bytes(b"")
                text = self.child(
                    """
try:
    raise ValueError("request " + message)
except ValueError:
    server = object.__new__(http_api.CompassHTTPServer)
    server.handle_error(None,("127.0.0.1",4837))
def fail():
    raise RuntimeError("worker " + message)
worker = threading.Thread(target=fail)
worker.start()
worker.join()
try:
    raise KeyError("cause " + message)
except KeyError as e:
    raise RuntimeError("main " + message) from e
""",
                    windows=windows,
                )
                self.assertFalse("violet" + str(73291) in text)
                self.assertTrue(
                    all(word in text for word in ("request", "worker", "cause", "main"))
                )
                self.assertGreaterEqual(text.count("REDACTED"), 4)

    def test_a_reader_gets_a_safe_notice_if_exception_formatting_fails(self) -> None:
        text = self.child("""
with mock.patch.object(runtime_io.records,"redact_secrets",side_effect=ValueError(message)):
    sys.excepthook(ValueError, ValueError(message), None)
""")
        self.assertFalse("violet" + str(73291) in text)
        self.assertTrue("details unavailable" in text)

    def test_a_reader_gets_recent_output_within_the_cap_even_from_descriptor_two(self) -> None:
        for windows in (False, True):
            with self.subTest(windows=windows):
                self.log.write_bytes(b"x" * 1050000)
                text = self.child(
                    """
for _ in range(300):
    os.write(2, b"z" * 4096 + b"\\n")
os.write(1, b"end of diagnostics\\n")
""",
                    windows=windows,
                )
                self.assertLessEqual(self.log.stat().st_size, 1048576)
                self.assertTrue(text.endswith("end of diagnostics\n"))

    def test_a_reader_sees_legacy_errors_masked_before_the_startup_tail_cut(self) -> None:
        marker = "violet" + str(73291)
        self.log.write_text("password" + "=" + marker * 5)
        self.assertFalse(marker in lifecycle.log_tail(str(self.log), 20))

    def test_a_reader_forgets_all_stopped_ports_and_keeps_other_files(self) -> None:
        config = make_config(state_home=str(self.home), state_dir=self.home)
        names = [
            "compass-4837.log",
            "compass-4898.log",
            "compass-04837.log",
            "compass-0.log",
            "compass-4837.log.lock",
        ]
        for name in names:
            (self.home / name).touch()
        with (
            mock.patch.object(lifecycle, "instance_status", return_value={"state": "stopped"}),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(0, cli._forget(config, 4837))
        self.assertEqual(
            [False, False, True, True, True], [(self.home / n).exists() for n in names]
        )

    def test_a_reader_sees_cleanup_fail_on_a_log_link_without_losing_the_target(self) -> None:
        config = make_config(state_home=str(self.home), state_dir=self.home)
        other = self.home / "notes"
        other.touch()
        self.log.symlink_to(other)
        with (
            mock.patch.object(lifecycle, "instance_status", return_value={"state": "stopped"}),
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(1, cli._forget(config, 4837))
        self.assertTrue(other.exists() and self.log.is_symlink())
        self.assertTrue("could not forget daemon logs" in output.getvalue())
