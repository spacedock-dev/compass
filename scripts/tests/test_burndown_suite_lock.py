"""`suite_lock.py` runs one full suite at a time, keeps its lock where a sandboxed delegate can
write, and waits rather than guessing when free memory cannot be read."""

from __future__ import annotations

import contextlib
import fcntl
import io
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".claude/skills/burndown/scripts"))
# `python3 -m unittest scripts.tests.<module>` from the repository root needs the support module.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bdlib
import suite_lock

if TYPE_CHECKING:
    from tests.burndown_support import TempDirTest, fake_reading
else:
    from burndown_support import TempDirTest, fake_reading


class SuiteLockTest(TempDirTest):
    # Holds a real lock for half a second to show a second run waits for it.
    REAL_TIME_TESTS = True

    def test_the_lock_lives_in_the_run_directory_when_there_is_one(self) -> None:
        explicit = str(self.root / "explicit.lock")
        with mock.patch.dict(os.environ, {"BURNDOWN_SUITE_LOCK": explicit}):
            self.assertEqual(suite_lock.default_lock(), Path(explicit))
        env = {"BURNDOWN_RUN_DIR": str(self.root)}
        with mock.patch.dict(os.environ, env):
            os.environ.pop("BURNDOWN_SUITE_LOCK", None)
            self.assertEqual(suite_lock.default_lock(), self.root / "suite.lock")

    def test_an_unreadable_reading_waits_and_never_runs(self) -> None:
        readings = iter([fake_reading(free_pct=None), fake_reading(free_pct=20), fake_reading()])
        calls: list[list[str]] = []
        out = io.StringIO()
        with (
            mock.patch.object(bdlib, "system_reading", lambda: next(readings)),
            mock.patch.object(time, "sleep"),
            mock.patch.object(subprocess, "call", side_effect=calls.append),
            mock.patch.dict(os.environ, {"BURNDOWN_SUITE_LOCK": str(self.root / "s.lock")}),
            contextlib.redirect_stdout(out),
        ):
            code = suite_lock.main(["--", "run", "-j", "{j}"])
        self.assertIsNone(code)
        self.assertIn("free memory unreadable", out.getvalue())
        self.assertIn("free memory 20%", out.getvalue())
        self.assertEqual(len(calls), 1)

    def test_a_second_run_waits_for_the_holder(self) -> None:
        lock = self.root / "s.lock"
        finished: list[float] = []

        def second() -> None:
            with (
                mock.patch.dict(os.environ, {"BURNDOWN_SUITE_LOCK": str(lock)}),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                suite_lock.main(["--", sys.executable, "-c", "pass"])
            finished.append(time.time())

        with lock.open("a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            thread = threading.Thread(target=second)
            thread.start()
            time.sleep(0.5)
            self.assertEqual(finished, [])
            released = time.time()
        thread.join(30)
        self.assertEqual(len(finished), 1)
        self.assertGreaterEqual(finished[0], released)
