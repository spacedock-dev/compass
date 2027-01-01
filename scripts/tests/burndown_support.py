"""Shared fixtures for the burndown skill's script tests: run directories, git repositories,
fake system readings and fake process tables. Nothing here reaches the network."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = REPO_ROOT / ".claude" / "skills" / "burndown"
SCRIPTS = SKILL_DIR / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import bdlib  # noqa: E402 (path set above)
import run_state  # noqa: E402 (path set above)

GIT_IDENTITY = ["-c", "user.name=burndown-test", "-c", "user.email=burndown-test@example.invalid"]
GIT_ENV = {
    **os.environ,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_TERMINAL_PROMPT": "0",
    "HOME": tempfile.gettempdir(),
}


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *GIT_IDENTITY, *args],  # noqa: S607 - the local Git under test
        cwd=cwd,
        env=GIT_ENV,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return done.stdout


def commit(repo: Path, name: str, text: str, message: str) -> str:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    git(repo, "add", name)
    git(repo, "commit", "-q", "--no-verify", "-m", message)
    return git(repo, "rev-parse", "HEAD").strip()


def make_repo(root: Path) -> tuple[Path, Path]:
    """A bare `origin` and a clone with one pushed commit on `main`."""
    origin = root / "origin.git"
    git(root, "init", "-q", "--bare", "-b", "main", str(origin))
    # A push starts maintenance here that outlives it, and a copy of this folder then meets its lock
    # file. The pusher's environment does not reach the receiving side.
    git(origin, "config", "maintenance.auto", "false")
    clone = root / "clone"
    git(root, "clone", "-q", str(origin), str(clone))
    git(clone, "checkout", "-q", "-b", "main")
    commit(clone, "README.md", "hello\n", "first")
    git(clone, "push", "-q", "origin", "main")
    return origin, clone


def add_worktree(clone: Path, name: str, branch: str | None = None) -> Path:
    path = (clone.parent / "worktrees" / name).resolve()
    path.parent.mkdir(exist_ok=True)
    if branch:
        git(clone, "worktree", "add", "-q", "-b", branch, str(path), "main")
    else:
        git(clone, "worktree", "add", "-q", "--detach", str(path), "main")
    return path


def make_run(root: Path, estimate_hours: float = 4.0) -> Path:
    run_dir = root / "run"
    args = argparse.Namespace(
        target="OWNER/REPO#1", tracker="github", repo="OWNER/REPO", estimate_hours=estimate_hours
    )
    run_state.init(run_dir, args)
    ready(run_dir)
    return run_dir


def ready(run_dir: Path, errors: int = 0, issues: list[int] | None = None) -> None:
    """What check_project.py records; by default it read every issue a test might name."""
    read = list(range(1, 3000)) if issues is None else issues
    with bdlib.update_state(run_dir) as state:
        state["readiness"] = {"target": "test", "errors": errors, "issues": read}


def approved_run(root: Path, groups: dict[str, list[int]], estimate_hours: float = 4.0) -> Path:
    """A run past the owner's yes, with its scope frozen to the groups' issues."""
    run_dir = make_run(root, estimate_hours)
    for name, issues in groups.items():
        run_state.write_group(run_dir, name, {"issues": issues, "tier": "standard"})
    run_state.approve(run_dir)
    return run_dir


def move(run_dir: Path, group: str, *stages: str) -> None:
    for stage in stages:
        run_state.set_value(run_dir, f"groups.{group}.stage", stage)


def fake_reading(
    free_pct: float | None = 80.0,
    swap_used_mb: float | None = 100.0,
    load1: float = 1.0,
    cores: int = 10,
) -> bdlib.SystemReading:
    return bdlib.SystemReading(
        free_pct=free_pct,
        swap_used_mb=swap_used_mb,
        compressed_mb=0.0,
        load1=load1,
        cores=cores,
    )


def write_sample(run_dir: Path, swap_used_mb: float | None = 100.0, age_s: float = 0.0) -> None:
    """A supervisor sample, which admission needs before it will start anything heavy."""
    sample = {"t": time.time() - age_s, "free_pct": 80, "swap_used_mb": swap_used_mb}
    bdlib.append_jsonl(run_dir / bdlib.SAMPLES, sample)


def write_fake_system(path: Path, **values: Any) -> Path:
    data = {"free_pct": 80, "swap_used_mb": 100, "load1": 1.0, "cores": 10, **values}
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def proc(pid: int, start: str, *, cpu_s: float = 0.0, rss_kb: int = 1024, ppid: int = 1) -> Any:
    return bdlib.Proc(
        pid=pid, ppid=ppid, pgid=pid, rss_kb=rss_kb, cpu_s=cpu_s, start=start, command="fake job"
    )


def profile(**overrides: Any) -> dict[str, Any]:
    data = bdlib.load_profile()
    for dotted, value in overrides.items():
        bdlib.set_path(data, dotted.replace("__", "."), value)
    return data


class TempDirTest(unittest.TestCase):
    def setUp(self) -> None:
        # Registered first, so it runs after every cleanup a test adds (they run last in, first out).
        self._tmp = tempfile.TemporaryDirectory(prefix="burndown-test-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
