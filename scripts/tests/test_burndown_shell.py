"""The burndown skill's shell scripts: both parse, `capped.sh` records how its command ended and
kills the whole process group at the deadline, and `restack.sh` refuses to run without the
generated paths it may resolve."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path
from typing import TYPE_CHECKING, Any

# `python3 -m unittest scripts.tests.<module>` from the repository root needs the support module.
sys.path.insert(0, str(Path(__file__).resolve().parent))

if TYPE_CHECKING:
    from tests.burndown_support import SCRIPTS, TempDirTest
else:
    from burndown_support import SCRIPTS, TempDirTest

CAPPED = SCRIPTS / "capped.sh"
RESTACK = SCRIPTS / "restack.sh"


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    done = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)],  # noqa: S607 - system ps
        capture_output=True,
        text=True,
        check=False,
    )
    return bool(done.stdout.strip()) and not done.stdout.strip().startswith("Z")


class SyntaxTest(unittest.TestCase):
    def test_both_scripts_parse(self) -> None:
        for script in (CAPPED, RESTACK):
            done = subprocess.run(
                ["bash", "-n", str(script)],  # noqa: S607 - the system shell
                capture_output=True,
                check=False,
            )
            self.assertEqual(done.returncode, 0, done.stderr)

    @unittest.skipUnless(shutil.which("shellcheck"), "shellcheck is not installed")
    def test_shellcheck_is_clean(self) -> None:
        done = subprocess.run(
            ["shellcheck", str(CAPPED), str(RESTACK)],  # noqa: S607 - optional linter
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(done.returncode, 0, done.stdout)


class CappedTest(TempDirTest):
    def capped(self, *argv: str, grace: str = "0") -> tuple[int, dict[str, Any]]:
        exit_file = self.root / "exit.json"
        env = {**os.environ, "CAPPED_EXIT_FILE": str(exit_file), "CAPPED_GRACE_SECONDS": grace}
        done = subprocess.run(
            [str(CAPPED), *argv], env=env, capture_output=True, text=True, timeout=60, check=False
        )
        record = json.loads(exit_file.read_text(encoding="utf-8")) if exit_file.is_file() else {}
        return done.returncode, record

    def test_a_normal_exit_is_recorded_with_its_status(self) -> None:
        code, record = self.capped("30", "sh", "-c", "exit 3")
        self.assertEqual(code, 3)
        self.assertEqual((record["status"], record["reason"]), (3, "exit"))

    def test_a_signal_is_recorded_as_a_signal(self) -> None:
        code, record = self.capped("30", "sh", "-c", "kill -TERM $$")
        self.assertEqual(code, 143)
        self.assertEqual(record["reason"], "signal")

    def test_bad_usage_exits_two(self) -> None:
        self.assertEqual(self.capped("0", "true")[0], 2)
        self.assertEqual(self.capped("abc", "true")[0], 2)


class CappedDeadlineTest(TempDirTest):
    # Measures a real one-second deadline and the kill of a background grandchild.
    REAL_TIME_TESTS = True

    def test_the_deadline_kills_the_whole_group_and_records_a_timeout(self) -> None:
        exit_file = self.root / "exit.json"
        pid_file = self.root / "grandchild.pid"
        env = {**os.environ, "CAPPED_EXIT_FILE": str(exit_file), "CAPPED_GRACE_SECONDS": "0"}
        script = f"sleep 30 & echo $! > {pid_file}; wait"
        started = time.monotonic()
        done = subprocess.run(
            [str(CAPPED), "1", "sh", "-c", script],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual(done.returncode, 124)
        self.assertIn("time limit", done.stderr)
        record = json.loads(exit_file.read_text(encoding="utf-8"))
        self.assertEqual((record["status"], record["reason"]), (124, "timeout"))
        grandchild = int(pid_file.read_text(encoding="utf-8"))
        deadline = time.monotonic() + 5
        while alive(grandchild) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(alive(grandchild))


class RestackTest(TempDirTest):
    def test_it_refuses_without_generated_paths_or_regeneration(self) -> None:
        env = {k: v for k, v in os.environ.items() if not k.startswith("RESTACK_")}
        done = subprocess.run(
            [str(RESTACK), str(self.root), "origin/main", "b:abc"],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(done.returncode, 2)
        self.assertIn("RESTACK_GENERATED_PATHS", done.stderr)

    def test_the_hook_is_never_bypassed(self) -> None:
        text = RESTACK.read_text(encoding="utf-8")
        self.assertNotIn("--no-verify", text)
        self.assertNotIn("SKIP_CLAUDE_PRECOMMIT", text)


if __name__ == "__main__":
    unittest.main()
