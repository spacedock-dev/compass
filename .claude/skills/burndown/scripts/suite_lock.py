#!/usr/bin/env python3
"""Run one full test suite at a time across every agent: suite_lock.py [options] -- <command...>.

Waits on an OS file lock, which the operating system releases at once if the holder dies. The
lock is `--lock`, else `$BURNDOWN_SUITE_LOCK`, else `suite.lock` in `$BURNDOWN_RUN_DIR`, else the
repository's git common directory. A run keeps it in the run directory because every delegate's
sandbox can write there and none can write the git common directory. Then it waits while free
memory is under the floor or cannot be read, replaces `{j}` in the command with the worker count
(4 when no other heavy job runs, 2 otherwise), runs the command and exits with its status.
"""

from __future__ import annotations

import argparse
import fcntl
import os
import subprocess
import sys
import time
from pathlib import Path

import bdlib

ALONE_JOBS = 4
SHARED_JOBS = 2


def default_lock() -> Path:
    if os.environ.get("BURNDOWN_SUITE_LOCK"):
        return Path(os.environ["BURNDOWN_SUITE_LOCK"])
    if os.environ.get("BURNDOWN_RUN_DIR"):
        return Path(os.environ["BURNDOWN_RUN_DIR"]) / "suite.lock"
    common = bdlib.git(Path.cwd(), "rev-parse", "--git-common-dir").strip()
    path = Path(common)
    if not path.is_absolute():
        path = Path.cwd() / path
    return path / "burndown-suite.lock"


def other_heavy_jobs() -> int | None:
    """Heavy jobs running in this run besides the caller, or None outside a run."""
    run_dir = os.environ.get("BURNDOWN_RUN_DIR")
    if not run_dir or not (Path(run_dir) / bdlib.STATE).is_file():
        return None
    state = bdlib.read_state(Path(run_dir))
    me = os.environ.get("BURNDOWN_JOB")
    return sum(
        1
        for job_id, job in state.get("jobs", {}).items()
        if job_id != me
        and job.get("state") in bdlib.LIVE_JOB_STATES
        and float(job.get("weight", 0)) > 0
    )


def worker_count(others: int | None, reading: bdlib.SystemReading) -> int:
    if others is None:
        return ALONE_JOBS if reading.load1 < reading.cores / 2 else SHARED_JOBS
    return ALONE_JOBS if others == 0 else SHARED_JOBS


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if "--" not in raw:
        print("usage: suite_lock.py [--lock PATH] [--min-free 30] -- <command...>", file=sys.stderr)
        return 2
    split = raw.index("--")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--lock")
    parser.add_argument("--min-free", type=float, default=30.0)
    parser.add_argument("--poll", type=float, default=30.0)
    args = parser.parse_args(raw[:split])
    command = raw[split + 1 :]
    if not command:
        print("suite_lock: no command after --", file=sys.stderr)
        return 2
    lock = Path(args.lock) if args.lock else default_lock()
    code, _ = run_locked(command, lock, args.min_free, args.poll)
    return code


def run_locked(
    command: list[str],
    lock: Path,
    min_free: float = 30.0,
    poll: float = 30.0,
    cwd: Path | None = None,
) -> tuple[int, float]:
    """Hold the lock, wait for free memory, run the command; its status and its own wall time."""
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a") as handle:
        waited = time.time()
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(f"suite_lock: waiting for {lock}", flush=True)
            fcntl.flock(handle, fcntl.LOCK_EX)
        while True:
            reading = bdlib.system_reading()
            if reading.free_pct is not None and reading.free_pct >= min_free:
                break
            seen = "unreadable" if reading.free_pct is None else f"{reading.free_pct:.0f}%"
            print(f"suite_lock: free memory {seen}, need {min_free:.0f}%; waiting", flush=True)
            time.sleep(poll)
        jobs = worker_count(other_heavy_jobs(), reading)
        command = [part.replace("{j}", str(jobs)) for part in command]
        print(
            f"suite_lock: held {lock} after {time.time() - waited:.0f}s; "
            f"running {' '.join(command)}",
            flush=True,
        )
        started = time.monotonic()
        # No cwd keyword unless asked: callers and tests pass the argv alone.
        code = subprocess.call(command, cwd=cwd) if cwd else subprocess.call(command)
        return code, time.monotonic() - started


if __name__ == "__main__":
    sys.exit(main())
