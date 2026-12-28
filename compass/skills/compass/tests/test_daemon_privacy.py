from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from compass_runtime import cli, daemon_log, lifecycle
from compass_runtime import io as runtime_io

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
from compass_runtime import cli, daemon_log, daemon_start, http_api, lifecycle
from compass_runtime import io as runtime_io
marker = "violet" + str(73291)
message = "password" + "=" + marker
"""
        if windows:
            setup += """
from dataclasses import replace
config,state = cli.build_runtime(cli.build_parser().parse_args(["--port","4837"]),started=1)
with (
    mock.patch.object(cli,"build_runtime",return_value=(replace(config,os_name="nt"),state)),
    mock.patch.object(cli,"build_server"),
    mock.patch.object(lifecycle,"start_refusal",return_value=None),
    mock.patch.object(lifecycle,"serve",side_effect=lambda *a, **kw: kw["before_ready"]()),
    mock.patch.object(cli.frozen_facts,"sweep_codex_cuts"),
    mock.patch.object(cli.model_runners,"sweep_claude_scratch"),
    mock.patch.object(cli.model_runners,"sweep_reading_workdirs"),
):
    cli.main(["--port","4837","--no-events","--no-focus"])
"""
        else:
            setup += "daemon_log.daemon_redirect_stdio(sys.argv[1])\n"
        result = subprocess.run(
            [sys.executable, "-c", setup + body, str(self.log)],
            env={
                **os.environ,
                "PYTHONPATH": os.pathsep.join((str(self.home), str(SKILL_DIR))),
                "COMPASS_HOME": str(self.home),
                "_COMPASS_DAEMON_CHILD": "1",
            },
            capture_output=True,
            timeout=30,
            check=False,
        )
        self.assertFalse(("violet" + str(73291)).encode() in result.stderr)
        return self.log.read_text() if self.log.exists() else ""

    def test_a_second_compass_cannot_take_the_log_while_its_writer_is_writing(self) -> None:
        # The board asks, from its own process, for the lock its writer should be holding.
        text = self.child(
            "with runtime_io.open_owner_append(sys.argv[1]) as other:\n"
            "    print('second holder:', runtime_io._lock_fd(other.fileno(), 0.2))\n"
        )
        self.assertEqual(f"second holder: {runtime_io.LOCK_BUSY}\n", text)

    def test_a_reader_gets_a_masked_cause_even_when_the_writer_starts_with_a_warning(self) -> None:
        (self.home / "sitecustomize.py").write_text(
            'import sys\nprint("interpreter warning", file=sys.stderr)\n',
            encoding="utf-8",
        )
        text = self.child('raise RuntimeError("collection stopped " + message)')
        self.assertTrue("RuntimeError: collection stopped " in text and "REDACTED" in text)
        self.assertFalse("violet" + str(73291) in text)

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

    def test_a_reader_sees_masked_finalizer_failures_through_the_previous_hook(self) -> None:
        (self.home / "sitecustomize.py").write_text(
            """
import sys
previous = sys.unraisablehook
def report(args):
    if args.exc_traceback is None and args.object is None and type(args.exc_value) is Exception:
        print("previous hook", file=sys.stderr)
    previous(args)
sys.unraisablehook = report
""",
            encoding="utf-8",
        )
        text = self.child(r"""
import gc
class Finalizer:
    def __init__(self, value):
        self.value = value
    def __del__(self):
        raise ValueError(self.value)
Finalizer.__del__.__qualname__ = message
for item in (message, "cleanup "+message, 'password="'+marker+'"', "password%3D"+marker,
             "password&#61;"+marker, "pass\u200bword="+marker, "cleanup\r\n"+message):
    Finalizer(item+"\r\nNext sentence.")
gc.collect()
""")
        self.assertFalse("violet" + str(73291) in text)
        for word in (
            "previous hook",
            "ValueError",
            "REDACTED",
            "Next sentence.",
            "Exception ignored",
        ):
            self.assertGreaterEqual(text.count(word), 7, word)

    def test_a_reader_gets_one_masked_finalizer_stack_or_a_safe_formatter_failure(self) -> None:
        text = self.child("""
class Finalizer:
    def __del__(self):
        raise ValueError(message)
Finalizer()
with mock.patch.object(runtime_io.rows, "redact_secrets", side_effect=KeyboardInterrupt):
    Finalizer()
""")
        self.assertFalse("violet" + str(73291) in text)
        self.assertEqual(text.count("Traceback"), 1)
        self.assertEqual(text.count("ValueError:"), 1)
        self.assertEqual(text.count("details unavailable"), 1)
        self.assertTrue("REDACTED" in text)

    def test_a_reader_gets_no_raw_fallback_when_the_previous_hook_raises(self) -> None:
        (self.home / "sitecustomize.py").write_text(
            """
import sys
def report(args):
    raise RuntimeError("hook failed")
sys.unraisablehook = report
""",
            encoding="utf-8",
        )
        text = self.child("""
class Finalizer:
    def __del__(self):
        raise ValueError(message)
Finalizer()
""")
        self.assertFalse("violet" + str(73291) in text)
        self.assertTrue("ValueError" in text and "REDACTED" in text)
        self.assertFalse("hook failed" in text)

    def test_a_reader_can_find_a_finalizer_failure_even_with_a_silent_hook(self) -> None:
        (self.home / "sitecustomize.py").write_text(
            "import sys\nsys.unraisablehook = lambda args: None\n", encoding="utf-8"
        )
        text = self.child("""
class Finalizer:
    def __del__(self):
        raise ValueError(message)
Finalizer()
""")
        self.assertFalse("violet" + str(73291) in text)
        self.assertTrue("ValueError" in text and "REDACTED" in text)

    def test_a_reader_gets_a_safe_notice_if_exception_formatting_fails(self) -> None:
        text = self.child("""
with mock.patch.object(runtime_io.rows,"redact_secrets",side_effect=ValueError(message)):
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
        self.assertFalse(marker in daemon_log.log_tail(str(self.log), 20))

    def test_a_reader_forgets_all_stopped_ports_and_keeps_other_files(self) -> None:
        config = make_config(state_home=str(self.home), state_dir=self.home)
        names = [
            "compass-4837.log",
            "compass-4898.log",
            "compass-65535.log",
            "compass-65536.log",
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
            [False, False, False, True, True, True, True], [(self.home / n).exists() for n in names]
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

    @unittest.skipUnless(os.name == "posix", "POSIX can unlink an open log")
    def test_a_reader_can_reach_the_announced_log_after_cleanup_during_launch(self) -> None:
        for windows in (False, True):
            with self.subTest(windows=windows):
                self.log.write_bytes(b"")
                text = self.child(
                    """
import contextlib, io
cfg,_=cli.build_runtime(cli.build_parser().parse_args(["--port","4837"]),started=1)
with mock.patch.object(lifecycle,"instance_status",return_value={"state":"stopped"}),contextlib.redirect_stdout(io.StringIO()):
    forgotten=cli._forget(cfg,4837)
reader,writer=os.pipe()
server=mock.Mock(application=None,observation=None,interaction_prototype=None)
with mock.patch.object(lifecycle,"run_producer"),mock.patch.object(lifecycle.update_check,"start"):
    lifecycle.serve(cfg,server,4837,started=1,announce_fd=writer)
report,code=daemon_start.await_daemon(cfg,reader,4837,sys.argv[1],timeout=1)
if not forgotten and not code and sys.argv[1] in report:
    print("published after cleanup")
""",
                    windows=windows,
                )
                self.assertTrue("published after cleanup" in text)

    def test_a_reader_keeps_the_last_diagnostic_after_an_abrupt_exit(self) -> None:
        for ending in ("os._exit(3)", "os.kill(os.getpid(),9)"):
            self.log.write_bytes(b"")
            self.child('os.write(2,b"last diagnostic\\n")\n' + ending)
            for _ in range(100):
                if b"last diagnostic" in self.log.read_bytes():
                    break
                time.sleep(0.01)
            self.assertTrue(b"last diagnostic" in self.log.read_bytes())

    def test_a_reader_sees_a_clear_refusal_when_the_log_cannot_be_locked(self) -> None:
        def refused(mode: str) -> None:
            child = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    """
import sys
from compass_runtime import daemon_log
from compass_runtime import io as runtime_io
if sys.argv[2]=="unsupported":
    runtime_io._lock_fd=lambda *args: runtime_io.LOCK_UNSUPPORTED
daemon_log.daemon_redirect_stdio(sys.argv[1])
print("started")
""",
                    str(self.log),
                    mode,
                ],
                env={**os.environ, "PYTHONPATH": str(SKILL_DIR)},
                capture_output=True,
                timeout=10,
                check=False,
            )
            self.assertTrue(child.returncode != 0 and b"log lock" in child.stderr)

        if os.name == "posix":
            import fcntl  # noqa: PLC0415 - POSIX only

            with self.log.open("ab") as handle:
                fcntl.flock(handle, fcntl.LOCK_EX)
                refused("busy")
        refused("unsupported")

    def test_a_reader_keeps_the_cause_when_the_traceback_just_fits_the_log(self) -> None:
        crash = 'raise RuntimeError("reading failed " + message)'
        size = len(self.child(crash).rstrip("\n").encode()) + 1
        for delta in (0, -1, 1):
            with self.subTest(delta=delta):
                self.log.write_bytes(b"." * (1048576 - size + delta - 1) + b"\n")
                text = self.child(crash)
                self.assertTrue("RuntimeError: reading failed " in text and "REDACTED" in text)
                self.assertFalse("violet" + str(73291) in text)
                self.assertLessEqual(len(text.encode()), 1048576)

    def test_a_reader_gets_the_masked_cause_after_a_deep_stack_or_wide_message(self) -> None:
        for deep in (True, False):
            with self.subTest(deep=deep):
                self.log.write_bytes(b"")
                text = self.child(f"""
if {deep}:
    import traceback
    stack = ["Traceback\\n"] + [" frame " + "x"*200 + "\\n"]*350
    with mock.patch.object(traceback,"format_exception",return_value=stack+["ValueError: stopped " + message + "\\n"]):
        sys.excepthook(ValueError,ValueError("stopped "+message),None)
else:
    raise ValueError("stopped " + message + " " + "界"*40000)
""")
                self.assertTrue("ValueError: stopped " in text and "REDACTED" in text)
                self.assertFalse("violet" + str(73291) in text or "oversized" in text)
                self.assertLessEqual(len(text.encode()), 65536)

    def test_a_reader_keeps_exact_log_and_line_limits_and_sees_oversized_notices(self) -> None:
        for size in (1048576, 1048577):
            self.log.write_bytes(b"a" * size)
            self.child("pass")
            self.assertEqual(self.log.stat().st_size, size if size == 1048576 else 0)
        text = self.child("""
os.write(2,b"x"*65535+b"\\n")
os.write(2,b"\\n")
os.write(2,b"y"*65536+b"\\n")
""")
        self.assertTrue(text.startswith("x" * 65535 + "\n\n"))
        self.assertTrue(text.endswith("oversized diagnostic omitted\n"))
        self.assertFalse("y" in text)

    def test_a_reader_sees_a_large_legacy_tail_only_within_the_log_cap(self) -> None:
        self.log.write_bytes(b"." * (1048576 - 4) + b"done")
        self.assertTrue(daemon_log.log_tail(str(self.log)).endswith("done"))
        self.log.write_bytes(b"." * (1048576 - 3) + b"done")
        self.assertTrue("oversized legacy log omitted" in daemon_log.log_tail(str(self.log)))

    def test_a_reader_keeps_both_names_of_a_hard_link_when_forgetting(self) -> None:
        config = make_config(state_home=str(self.home), state_dir=self.home)
        self.log.touch()
        alias = self.home / "notes"
        alias.hardlink_to(self.log)
        self.assertFalse(lifecycle.forget_logs(config))
        self.assertTrue(self.log.exists() and alias.exists())

    @unittest.skipUnless(os.name == "posix", "POSIX advisory lock")
    def test_a_reader_can_start_after_brief_log_contention(self) -> None:
        setup = """
import sys
from compass_runtime import daemon_log
from compass_runtime import io as runtime_io
real = runtime_io._try_lock
def once(fd):
    runtime_io._try_lock = real
    raise BlockingIOError
runtime_io._try_lock = once
daemon_log.daemon_redirect_stdio(sys.argv[1])
print("brief wait")
"""
        result = subprocess.run(
            [sys.executable, "-c", setup, str(self.log)],
            env={**os.environ, "PYTHONPATH": str(SKILL_DIR)},
            capture_output=True,
            timeout=15,
            check=False,
        )
        self.assertTrue(result.returncode == 0 and "brief wait" in self.log.read_text())
