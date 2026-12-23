#!/usr/bin/env python3
"""Watch every job of a burndown run and the machine, and write what changes to events.jsonl.

Start it once per run (`start`); the coordinator follows events with `run_state.py watch`. Each
tick samples memory, swap, compressed memory, load and the largest processes outside the run,
then checks each job, keyed by pid plus process start time: exit (with its exit record and
hand-back), silence with near-zero CPU (a hang), runtime past typical and past the cap, the CLI's
own error lines, and an RSS ceiling. A tick's events and state are written together at its end, so
an error mid-tick repeats nothing. Every signal goes to a job verified by pid and start time, and a
job paused for memory is resumed, or reported, before the supervisor exits. Only one supervisor
runs per run directory.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import bdlib
import checkpoint
from bdlib import BurndownError, Proc

if TYPE_CHECKING:
    from collections.abc import Callable

IDLE_CPU = 0.05
# A dispatch that died between reserving its slot and starting its process leaves this record.
STARTING_LIMIT_S = 600
# The tail of a finished job's log that holds the CLI's own last words, where a refusal shows.
EXIT_TAIL_BYTES = 4096
# Lines a CLI writes about itself; a quoted file or a test's output never takes this shape.
ERROR_LINE = re.compile(r"^(?:\S+\s+)?(?:ERROR|error|Error)\b[:\s]")
PAUSE_SPACING_S = 120
LOCK_NAME = "supervisor.lock"
# A job running the full suite writes nothing until it ends, and waits at 0% CPU while another
# job holds the suite lock: on 2026-12-14 builders doing either were flagged as hung.
SUITE_SCRIPTS = ("suite_lock.py", "run_tests.py")
# Entries read from a silent job's worktree before giving up; a Compass worktree has about 2,600
# outside .git and node_modules.
WORKTREE_ENTRIES = 20_000


def suite_script(command: str) -> str | None:
    """The suite script a process runs as its program or as Python's script, else None.

    Only that position counts, so a search whose arguments name a suite script is not a suite.
    """
    tokens = command.split()
    if not tokens:
        return None
    candidates = tokens[:1]
    if Path(tokens[0]).name.startswith("python"):
        candidates += [t for t in tokens[1:] if not t.startswith("-")][:1]
    names = [Path(token).name for token in candidates]
    return next((name for name in names if name in SUITE_SCRIPTS), None)


def newest_mtime(paths: list[str], limit: int = 2000) -> float:
    """The newest modification time across files and directory trees, bounded in entries read."""
    newest = 0.0
    seen = 0
    for raw in paths:
        path = Path(raw)
        if not path.exists():
            continue
        if path.is_file():
            newest = max(newest, path.stat().st_mtime)
            continue
        for root, dirs, files in os.walk(path):
            dirs[:] = [d for d in dirs if d not in (".git", "node_modules")]
            for name in [*files, "."]:
                seen += 1
                if seen > limit:
                    return newest
                with contextlib.suppress(OSError):
                    newest = max(newest, (Path(root) / name).stat().st_mtime)
    return newest


def written_since(root: str, since: float, run_dir: Path, limit: int = WORKTREE_ENTRIES) -> float:
    """The first modification time after `since` found under `root`, else 0.0.

    Read only once a job is already silent past the hang window: a fix round copying mutants into
    its worktree writes nothing to its log for twenty minutes (2026-12-23).
    """
    seen = 0
    # Others write these: the supervisor the run directory, which is a checkpoint job's worktree,
    # and sibling jobs the worktrees nested in the main checkout.
    others = os.path.realpath(run_dir)
    for base, dirs, files in os.walk(os.path.realpath(root)):
        if base == others:
            dirs[:] = []
            continue
        nested = "worktrees" if Path(base).name == ".claude" else None
        dirs[:] = [d for d in dirs if d not in (".git", "node_modules", nested)]
        for name in [*files, "."]:
            seen += 1
            if seen > limit:
                return 0.0
            with contextlib.suppress(OSError):
                mtime = (Path(base) / name).stat().st_mtime
                if mtime > since:
                    return mtime
    return 0.0


def left_commits(worktree: str, start: str | None) -> list[str] | None:
    """Commits in the worktree beyond where the job started and beyond every remote branch.

    Without a recorded start, the commits on no remote branch. None when Git cannot say.
    """
    # rev-list, not log: no log setting of the user's can add lines of its own.
    argv = ["rev-list", f"--max-count={bdlib.LEFT_COMMITS_LIMIT}", "--no-commit-header"]
    argv += ["--format=%H%x09%s", "HEAD", "--not", "--remotes"]
    if start:
        argv.append(start)
    try:
        out = bdlib.git(worktree, *argv, timeout=30)
    except (BurndownError, OSError, subprocess.SubprocessError, UnicodeDecodeError):
        return None
    commits = []
    for line in out.splitlines():
        sha, _, subject = line.partition("\t")
        commits.append(f"{sha[:12]} {subject[:100]}")
    return commits


def scan_failures(text: str, patterns: dict[str, list[str]]) -> list[str]:
    lowered = text.lower()
    return sorted(
        kind for kind, needles in patterns.items() if any(n.lower() in lowered for n in needles)
    )


def error_lines(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if ERROR_LINE.match(line.strip()))


def tail_of(path: str, size: int = EXIT_TAIL_BYTES) -> str:
    file = Path(path)
    if not file.is_file():
        return ""
    with file.open("rb") as handle:
        end = handle.seek(0, os.SEEK_END)
        handle.seek(max(0, end - size))
        return handle.read().decode("utf-8", "replace")


def read_from(path: str, offset: int, cap: int = 1 << 20) -> tuple[str, int]:
    file = Path(path)
    if not file.is_file():
        return "", offset
    size = file.stat().st_size
    offset = min(offset, size)
    with file.open("rb") as handle:
        handle.seek(max(offset, size - cap))
        data = handle.read()
    return data.decode("utf-8", "replace"), size


class Supervisor:
    def __init__(
        self,
        run_dir: Path,
        profile: dict[str, Any],
        *,
        reader: Callable[[], bdlib.SystemReading] = bdlib.system_reading,
        table: Callable[[], dict[int, Proc]] = bdlib.process_table,
        clock: Callable[[], float] = time.time,
        auto_reroute: bool = True,
        pause: bool = True,
        reroute: Callable[[str], str | None] | None = None,
    ) -> None:
        self.run_dir = run_dir
        self.profile = profile
        self.reader = reader
        self.table = table
        self.clock = clock
        self.auto_reroute = auto_reroute
        self.pause = pause
        self.reroute = reroute or self._reroute
        self.hang_s = float(profile["hang_minutes"]) * 60

    def _reroute(self, job_id: str) -> str | None:
        """Run the reroute; return why it failed, or None when it started."""
        script = Path(__file__).resolve().parent / "dispatch.py"
        try:
            done = subprocess.run(
                [sys.executable, str(script), "reroute", str(self.run_dir), job_id],
                check=False,
                capture_output=True,
                text=True,
                timeout=120,
            )
        except (OSError, subprocess.SubprocessError) as error:
            return str(error)
        return None if done.returncode == 0 else (done.stderr.strip() or "exit status")[-300:]

    def tick(self) -> list[dict[str, Any]]:
        now = self.clock()
        reading = self.reader()
        table = self.table()
        pending: list[tuple[str, dict[str, object]]] = []
        reroutes: list[str] = []
        emitted: list[dict[str, Any]] = []
        with bdlib.update_state(self.run_dir) as state:

            def emit(etype: str, **fields: object) -> None:
                pending.append((etype, fields))

            top = self._system(state, reading, table, emit)
            for job_id, job in sorted(state.get("jobs", {}).items()):
                if job.get("state") == "starting":
                    self._starting(job_id, job, now, emit)
                elif job.get("state") in bdlib.LIVE_JOB_STATES and self._job(
                    job_id, job, table, now, emit
                ):
                    reroutes.append(job_id)
            # After the jobs: a job that exited this tick is never paused or resumed.
            if self.pause:
                self._pause_or_resume(state, table, reading, now, emit)
            self._sample(reading, top, now)
            for key in checkpoint.due(state, now):
                state.setdefault("checkpoints", {}).setdefault("announced", []).append(key)
                emit("checkpoint_due", kind=key)
            for alarm in checkpoint.scope_alarm(state):
                emit("scope_alarm", **alarm)
            state["supervisor"]["last_tick"] = round(now, 3)
            # Written last and inside the lock, with the state: a tick that raised wrote neither.
            emitted = [bdlib.append_event_unlocked(self.run_dir, t, **f) for t, f in pending]
        for job_id in reroutes:
            failure = self.reroute(job_id)
            if failure:
                emitted.append(
                    bdlib.append_event(self.run_dir, "reroute_failed", job=job_id, error=failure)
                )
        return emitted

    def _starting(
        self, job_id: str, job: dict[str, Any], now: float, emit: Callable[..., None]
    ) -> None:
        if now - float(job.get("started_at", now)) > STARTING_LIMIT_S:
            job["state"] = "failed"
            emit("launch_lost", job=job_id)

    def _sample(self, reading: bdlib.SystemReading, top: list[dict[str, Any]], now: float) -> None:
        bdlib.append_jsonl(
            self.run_dir / bdlib.SAMPLES,
            {
                "t": round(now, 3),
                "free_pct": reading.free_pct,
                "swap_used_mb": reading.swap_used_mb,
                "compressed_mb": reading.compressed_mb,
                "load1": reading.load1,
                "cores": reading.cores,
                "top_foreign": top,
            },
        )

    def release_paused(self, reason: str) -> list[dict[str, Any]]:
        """Resume every paused job that is still the same process; report the rest."""
        emitted: list[dict[str, Any]] = []
        table = self.table()
        with bdlib.update_state(self.run_dir) as state:
            for job_id, job in sorted(state.get("jobs", {}).items()):
                if job.get("state") != "paused":
                    continue
                tree = bdlib.job_tree(table, int(job["pid"]), job.get("start"))
                if tree:
                    bdlib.signal_tree(tree, signal.SIGCONT)
                    job["state"] = "running"
                    record = bdlib.append_event_unlocked(
                        self.run_dir, "resumed", job=job_id, reason=reason
                    )
                else:
                    job["state"] = "exited"
                    record = bdlib.append_event_unlocked(
                        self.run_dir, "paused_job_gone", job=job_id, reason=reason
                    )
                emitted.append(record)
        return emitted

    def _system(
        self,
        state: dict[str, Any],
        reading: bdlib.SystemReading,
        table: dict[int, Proc],
        emit: Callable[..., None],
    ) -> list[dict[str, Any]]:
        rules = self.profile["admission"]
        flags = state["supervisor"].setdefault("flags", {})
        run_pids: set[int] = {os.getpid()}
        for job in state.get("jobs", {}).values():
            if job.get("state") in ("running", "paused"):
                tree = bdlib.job_tree(table, int(job["pid"]), job.get("start"))
                run_pids.update(p.pid for p in tree)
        foreign = sorted(
            (p for p in table.values() if p.pid not in run_pids),
            key=lambda p: p.rss_kb,
            reverse=True,
        )[:5]
        previous = bdlib.read_jsonl(self.run_dir / bdlib.SAMPLES)[-1:]
        # Pid, executable name and size only: another program's arguments can carry a token.
        top = [{"pid": p.pid, "name": p.name, "rss_mb": p.rss_kb // 1024} for p in foreign]
        free = reading.free_pct
        swap_growing = bool(
            previous
            and previous[0].get("swap_used_mb") is not None
            and reading.swap_used_mb is not None
            and reading.swap_used_mb - float(previous[0]["swap_used_mb"]) > rules["swap_growth_mb"]
        )
        memory_low = free is None or free < rules["min_free_pct"]
        checks = {
            "memory_unreadable": free is None,
            "memory_low": memory_low,
            "memory_critical": free is not None and free < rules["pause_free_pct"],
            # The same rule admission applies, so the event never says "start nothing" while
            # dispatch would admit.
            "load_high": bdlib.load_refusal(reading, rules, memory_low or swap_growing) is not None,
            "swap_growing": swap_growing,
        }
        for name, on in checks.items():
            if on != bool(flags.get(name)):
                flags[name] = on
                emit(
                    "system" if on else "system_clear",
                    condition=name,
                    free_pct=free,
                    load1=reading.load1,
                    cores=reading.cores,
                    swap_used_mb=reading.swap_used_mb,
                    top_foreign=top[:3] if on else [],
                )
        return top

    def _pause_or_resume(
        self,
        state: dict[str, Any],
        table: dict[int, Proc],
        reading: bdlib.SystemReading,
        now: float,
        emit: Callable[..., None],
    ) -> None:
        """Pause the newest heavy job under critical memory; resume only on a readable recovery."""
        rules = self.profile["admission"]
        free = reading.free_pct
        jobs = state.get("jobs", {})
        flags = state["supervisor"].setdefault("flags", {})
        if free is not None and free < rules["pause_free_pct"]:
            if now - float(flags.get("last_pause", 0)) < PAUSE_SPACING_S:
                return
            running = [
                (float(job.get("started_at", 0)), job_id)
                for job_id, job in jobs.items()
                if job.get("state") == "running" and float(job.get("weight", 0)) > 0
            ]
            for _, job_id in sorted(running, reverse=True):
                job = jobs[job_id]
                tree = bdlib.job_tree(table, int(job["pid"]), job.get("start"))
                if not tree:
                    continue
                bdlib.signal_tree(tree, signal.SIGSTOP)
                job["state"] = "paused"
                flags["last_pause"] = now
                emit("paused", job=job_id, free_pct=free)
                return
        elif free is not None and free >= rules["min_free_pct"]:
            for job_id, job in sorted(jobs.items()):
                if job.get("state") != "paused":
                    continue
                tree = bdlib.job_tree(table, int(job["pid"]), job.get("start"))
                if tree:
                    bdlib.signal_tree(tree, signal.SIGCONT)
                    job["state"] = "running"
                    emit("resumed", job=job_id, free_pct=free)

    def _job(
        self,
        job_id: str,
        job: dict[str, Any],
        table: dict[int, Proc],
        now: float,
        emit: Callable[..., None],
    ) -> bool:
        """Check one live job; return True when it should be rerouted."""
        flags = job.setdefault("flags", {})
        pid = int(job["pid"])
        text, offset = read_from(job["log"], int(job.get("log_offset", 0)))
        job["log_offset"] = offset
        if job.get("cli") == "codex" and not job.get("session_id"):
            match = re.search(r"session id:\s*([0-9a-f-]{36})", text)
            if match:
                job["session_id"] = match.group(1)
        # Only the CLI's own error lines count while it runs: a log also quotes files and test
        # output, and this repository's profile holds every needle.
        self._note_failures(job_id, job, error_lines(text), emit)
        alive = bdlib.same_process(pid, job.get("start"), table)
        if not alive and bdlib.same_process(pid, job.get("start")):
            # The table was read before this job started, so ask about the one process.
            return False
        if not alive:
            return self._finish(job_id, job, pid in table, now, emit)
        tree = bdlib.job_tree(table, pid, job.get("start"))
        cpu_s = sum(p.cpu_s for p in tree)
        rss_kb = sum(p.rss_kb for p in tree)
        last_tick = job.get("last_tick")
        # CPU is counted per process: in a sum, a finished child takes its time back out and can
        # hide the next one's, so a job running one mutant per child could read 0%.
        per_proc = {f"{p.pid} {p.start}": p.cpu_s for p in tree}
        before = job.get("proc_cpu")
        rate = None
        if last_tick is not None and now > float(last_tick):
            span = now - float(last_tick)
            if isinstance(before, dict):
                spent = (max(0.0, c - float(before.get(k, 0.0))) for k, c in per_proc.items())
                rate = sum(spent) / span
                if per_proc.keys() - before.keys():
                    job["new_proc_at"] = now
            else:
                rate = max(0.0, cpu_s - float(job.get("cpu_s", 0))) / span
            job["peak_cpu_pct"] = max(float(job.get("peak_cpu_pct", 0)), round(rate * 100, 1))
        job.update({"cpu_s": cpu_s, "rss_kb": rss_kb, "last_tick": now, "proc_cpu": per_proc})
        job["peak_rss_kb"] = max(int(job.get("peak_rss_kb", 0)), rss_kb)
        quiet_since = max(
            newest_mtime([job["log"], job["output"], *job.get("watch", [])]),
            float(job.get("started_at", now)),
        )
        if now - quiet_since >= self.hang_s and job.get("worktree"):
            written = written_since(job["worktree"], now - self.hang_s, self.run_dir)
            quiet_since = max(quiet_since, written)
        silent = now - quiet_since
        # Busy and still starting processes is work (tests, mutants, tool calls), though the CLI
        # is quiet. Busy with the same processes throughout is still a spin.
        new_at = job.get("new_proc_at")
        working = (
            rate is not None
            and rate >= IDLE_CPU
            and new_at is not None
            and now - float(new_at) < self.hang_s
        )
        # Pid and script name only: a process's other arguments can carry a token.
        suite = [{"pid": p.pid, "script": name} for p in tree if (name := suite_script(p.command))]
        measured = {
            "silent_min": round(silent / 60, 1),
            "cpu_pct": round((rate or 0.0) * 100, 1),
            "procs": len(tree),
        }
        quiet = job.get("state") == "running" and rate is not None and silent >= self.hang_s
        if quiet and suite:
            if not flags.get("suite_quiet"):
                flags["suite_quiet"] = True
                emit("suite_running", job=job_id, suite=suite, **measured)
        elif quiet and not working:
            if not flags.get("stall"):
                flags["stall"] = "hang" if (rate or 0.0) < IDLE_CPU else "spin"
                emit(flags["stall"], job=job_id, suite=[], **measured)
        elif silent < self.hang_s or working:
            if silent < self.hang_s:
                flags.pop("suite_quiet", None)
            if flags.pop("stall", None):
                emit("recovered", job=job_id)
        elapsed = now - float(job.get("started_at", now))
        typical_s = float(job.get("typical_min", 0)) * 60
        if typical_s and elapsed > typical_s and not flags.get("overrun_typical"):
            flags["overrun_typical"] = True
            emit("overrun", job=job_id, level="typical", elapsed_min=round(elapsed / 60, 1))
        cap = float(job.get("cap_s", 0))
        if cap and elapsed > cap + 60 and not flags.get("overrun_cap"):
            flags["overrun_cap"] = True
            emit("overrun", job=job_id, level="cap", elapsed_min=round(elapsed / 60, 1))
        ceiling = float(self.profile["rss_ceiling_mb"]) * 1024
        if rss_kb > ceiling and not flags.get("rss_kill") and tree:
            flags["rss_kill"] = True
            bdlib.signal_tree(tree, signal.SIGTERM)
            emit("rss_kill", job=job_id, rss_mb=rss_kb // 1024)
        return False

    def _note_failures(
        self, job_id: str, job: dict[str, Any], text: str, emit: Callable[..., None]
    ) -> list[str]:
        found = scan_failures(text, self.profile["failure_strings"])
        for kind in found:
            if kind not in job.get("failures", []):
                emit("failure_string", job=job_id, kind=kind)
        job["failures"] = sorted(set(job.get("failures", [])) | set(found))
        return found

    def _finish(
        self,
        job_id: str,
        job: dict[str, Any],
        pid_present: bool,
        now: float,
        emit: Callable[..., None],
    ) -> bool:
        job.pop("proc_cpu", None)
        record: dict[str, Any] = {}
        exit_file = Path(job.get("exit_file") or "")
        if exit_file.is_file():
            with contextlib.suppress(ValueError):
                record = json.loads(exit_file.read_text(encoding="utf-8"))
        reason = str(record.get("reason")) if record else "pid_reused" if pid_present else "unknown"
        # The CLI's final message, or the hand-back the templates name: a builder that wrote
        # out/<label>.handback.md and ended on an empty message still handed back.
        written = (Path(job["output"]), self.run_dir / "out" / f"{job_id}.handback.md")
        handback = (
            "present" if any(p.is_file() and p.stat().st_size > 0 for p in written) else "missing"
        )
        failed = record.get("status") not in (0, None) or reason != "exit" or handback == "missing"
        # A refusal is the CLI's last words: the end of its log, and of its stdout for AGY. A job
        # that finished well may have quoted a needle, so only its own error lines count.
        last_words = tail_of(job["log"])
        if job.get("cli") == "agy" and job.get("output") != job.get("log"):
            last_words += "\n" + tail_of(job["output"])
        if not failed:
            last_words = error_lines(last_words)
        exit_failures = self._note_failures(job_id, job, last_words, emit)
        job.update(
            {
                "state": "exited",
                "status": record.get("status"),
                "reason": reason,
                "ended_at": round(float(record.get("end", now)), 3),
                "wall_s": round(float(record.get("end", now)) - float(job["started_at"]), 1),
                "handback": handback,
            }
        )
        # A job stopped at its cap may have made its commits and written no hand-back; list them
        # so the coordinator verifies them instead of starting again (2026-12-23).
        left: dict[str, Any] = {}
        if reason == "timeout" and job.get("worktree"):
            commits = left_commits(job["worktree"], job.get("head_before"))
            if commits is not None:
                since = str(job.get("head_before") or "")[:12] or "the remote branches"
                left = {"commits": commits, "commits_since": since}
                job.update(left)
        emit(
            "exit",
            job=job_id,
            status=record.get("status"),
            reason=reason,
            handback=handback,
            failures=job.get("failures", []),
            wall_min=round(job["wall_s"] / 60, 1),
            **left,
        )
        from dispatch import hooks_digest, remote_head  # noqa: PLC0415 - avoids a cycle

        if "hooks_digest" in job and job.get("cli") != "cmd":
            baseline = job["hooks_digest"]
            branch = baseline.get("branch") if isinstance(baseline, dict) else None
            if not isinstance(branch, str) or not re.fullmatch(r"(?:[0-9a-f]{2})*", branch):
                emit("git_config_changed", job=job_id, incomplete="before")
            elif (current := hooks_digest(job["worktree"], branch)) is None:
                emit("git_config_changed", job=job_id, incomplete="after")
            elif any(
                key in baseline and key in current and current[key] != baseline[key]
                for key in ("delegate", "local")
            ):
                emit("git_config_changed", job=job_id)
            elif "digest" not in baseline or "delegate" not in baseline:
                emit("git_config_changed", job=job_id, incomplete="before")
            elif "digest" not in current or (
                current["stale"] and current["stale"] != baseline.get("stale")
            ):
                emit("git_config_changed", job=job_id, incomplete="after")
            elif (
                current["stale"] == baseline.get("stale", "")
                and current["digest"] != baseline["digest"]
            ):
                emit("git_config_changed", job=job_id)
            elif baseline.get("stale"):
                emit(
                    "git_config_changed", job=job_id, incomplete="before", next="git worktree prune"
                )
        before = job.get("remote_before")
        if before is not None:
            # A tick commits its pending events together. A remote decoding error
            # must not roll back the exit and config reports.
            try:
                after = remote_head(job["worktree"])
            except UnicodeDecodeError:
                after = None
            if after is not None and after != before:
                emit("remote_changed", job=job_id, before=before, after=after)
        return bool(
            self.auto_reroute
            and failed
            and job.get("cli") in ("codex", "agy")
            and "content_filter" in exit_failures
            and not job.get("rerouted_to")
        )


def run_loop(supervisor: Supervisor, interval: float) -> int:
    with (supervisor.run_dir / LOCK_NAME).open("a") as holder:
        try:
            fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("supervise: another supervisor holds this run", file=sys.stderr)
            return 3
        return _loop(supervisor, interval)


def _test_owner_gone() -> bool:
    # The two start commands exit immediately. Only the test runner holds this
    # lock, which the OS releases even when the runner dies before cleanup.
    owner = os.environ.get("BURNDOWN_TEST_OWNER")
    if not owner:
        return False
    try:
        with Path(owner).open("rb") as lease:
            fcntl.flock(lease, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    except FileNotFoundError:
        return True
    return True


def _loop(supervisor: Supervisor, interval: float) -> int:
    stop = {"flag": False}

    def handle(_signum: int, _frame: object) -> None:
        stop["flag"] = True

    signal.signal(signal.SIGTERM, handle)
    signal.signal(signal.SIGINT, handle)
    while not stop["flag"] and not _test_owner_gone():
        try:
            supervisor.tick()
            report = Path(__file__).resolve().parent / "run_state.py"
            subprocess.run(
                [sys.executable, str(report), "report", str(supervisor.run_dir)],
                check=False,
                capture_output=True,
                timeout=60,
            )
        except Exception as error:  # noqa: BLE001 - any failure is reported and the loop goes on
            with contextlib.suppress(Exception):
                bdlib.append_event(
                    supervisor.run_dir,
                    "supervisor_error",
                    error=f"{type(error).__name__}: {str(error)[:300]}",
                )
        slept = 0.0
        while slept < interval and not stop["flag"]:
            time.sleep(min(1.0, interval - slept))
            slept += 1.0
    # A job paused for memory would stay stopped with nobody watching it.
    supervisor.release_paused("supervisor stopping")
    bdlib.append_event(supervisor.run_dir, "supervisor_stopped", pid=os.getpid())
    return 0


def start(run_dir: Path, args: argparse.Namespace) -> int:
    # Check, spawn and record under one lock, so two starts make one supervisor.
    with (run_dir / "supervisor-start.lock").open("a") as gate:
        fcntl.flock(gate, fcntl.LOCK_EX)
        state = bdlib.read_state(run_dir)
        current = state.get("supervisor", {})
        if current.get("pid") and bdlib.same_process(int(current["pid"]), current.get("start")):
            print(f"supervisor already running: pid {current['pid']}")
            return 0
        argv = [sys.executable, str(Path(__file__).resolve()), "run", str(run_dir)]
        argv += ["--interval", str(args.interval)]
        if not args.auto_reroute:
            argv.append("--no-auto-reroute")
        if args.no_pause:
            argv.append("--no-pause")
        with (run_dir / "supervisor.log").open("ab") as log:
            child = subprocess.Popen(
                argv, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True
            )
        started = None
        for _ in range(50):
            started = bdlib.proc_start(child.pid)
            if started:
                break
            time.sleep(0.05)
        with bdlib.update_state(run_dir) as fresh:
            fresh["supervisor"].update(
                {"pid": child.pid, "start": started, "interval": args.interval}
            )
            bdlib.append_event_unlocked(run_dir, "supervisor_started", pid=child.pid)
        bdlib.ledger(run_dir, "created", "pid", str(child.pid), start=started, job="supervisor")
    print(f"supervisor pid {child.pid}")
    return 0


def stop(run_dir: Path) -> int:
    current = bdlib.read_state(run_dir).get("supervisor", {})
    pid = current.get("pid")
    if not pid or not bdlib.same_process(int(pid), current.get("start")):
        print("supervisor not running")
        return 0
    os.kill(int(pid), signal.SIGTERM)
    for _ in range(100):
        if not bdlib.same_process(int(pid), current.get("start")):
            break
        time.sleep(0.1)
    bdlib.ledger(run_dir, "removed", "pid", str(pid), job="supervisor")
    print(f"stopped supervisor pid {pid}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("start", "run", "once", "stop"))
    parser.add_argument("run_dir")
    parser.add_argument("--interval", type=float, default=30.0)
    parser.add_argument(
        "--auto-reroute",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="reroute a job a content filter stopped to Claude (on by default)",
    )
    parser.add_argument("--no-pause", action="store_true", help="report low memory, never SIGSTOP")
    args = parser.parse_args(argv)
    try:
        run_dir = bdlib.run_path(args.run_dir)
        if args.command == "start":
            return start(run_dir, args)
        if args.command == "stop":
            return stop(run_dir)
        supervisor = Supervisor(
            run_dir, bdlib.load_profile(), auto_reroute=args.auto_reroute, pause=not args.no_pause
        )
        if args.command == "once":
            for event in supervisor.tick():
                print(json.dumps(event, sort_keys=True))
            return 0
        return run_loop(supervisor, args.interval)
    except BurndownError as error:
        print(f"supervise: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
