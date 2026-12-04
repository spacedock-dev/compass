#!/usr/bin/env python3
"""Watch every job of a burndown run and the machine, and write what changes to events.jsonl.

Start it once per run (`start`); the coordinator follows events with `run_state.py watch`. Each
tick samples memory, swap, compressed memory, load and the largest processes outside the run,
then checks each job, keyed by pid plus process start time: exit (with its exit record and
hand-back), silence with near-zero CPU (a hang), runtime past typical and past the cap, known
failure strings in the log, and an RSS ceiling. Every event is written once; the supervisor keeps
its flags in state.json, so a restart resumes without repeating or missing one.
"""

from __future__ import annotations

import argparse
import contextlib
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


def scan_failures(text: str, patterns: dict[str, list[str]]) -> list[str]:
    lowered = text.lower()
    return sorted(
        kind for kind, needles in patterns.items() if any(n.lower() in lowered for n in needles)
    )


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
        auto_reroute: bool = False,
        pause: bool = True,
        reroute: Callable[[str], None] | None = None,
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

    def _reroute(self, job_id: str) -> None:
        script = Path(__file__).resolve().parent / "dispatch.py"
        subprocess.run(
            [sys.executable, str(script), "reroute", str(self.run_dir), job_id],
            check=False,
            capture_output=True,
            timeout=120,
        )

    def tick(self) -> list[dict[str, Any]]:
        now = self.clock()
        reading = self.reader()
        table = self.table()
        emitted: list[dict[str, Any]] = []
        reroutes: list[str] = []
        with bdlib.update_state(self.run_dir) as state:

            def emit(etype: str, **fields: object) -> None:
                emitted.append(bdlib.append_event_unlocked(self.run_dir, etype, **fields))

            self._system(state, reading, table, now, emit)
            for job_id, job in sorted(state.get("jobs", {}).items()):
                if job.get("state") in bdlib.LIVE_JOB_STATES and self._job(
                    job_id, job, table, now, emit
                ):
                    reroutes.append(job_id)
            for kind in checkpoint.due(state, now):
                state.setdefault("checkpoints", {}).setdefault("announced", []).append(kind)
                emit("checkpoint_due", kind=kind)
            for alarm in checkpoint.scope_alarm(state):
                emit("scope_alarm", **alarm)
            state["supervisor"]["last_tick"] = round(now, 3)
        for job_id in reroutes:
            self.reroute(job_id)
        return emitted

    def _system(
        self,
        state: dict[str, Any],
        reading: bdlib.SystemReading,
        table: dict[int, Proc],
        now: float,
        emit: Callable[..., None],
    ) -> set[int]:
        rules = self.profile["admission"]
        flags = state["supervisor"].setdefault("flags", {})
        run_pids: set[int] = {os.getpid()}
        for job in state.get("jobs", {}).values():
            if job.get("state") in bdlib.LIVE_JOB_STATES:
                run_pids.update(p.pid for p in bdlib.job_tree(table, int(job["pid"])))
        foreign = sorted(
            (p for p in table.values() if p.pid not in run_pids),
            key=lambda p: p.rss_kb,
            reverse=True,
        )[:5]
        previous = bdlib.read_jsonl(self.run_dir / bdlib.SAMPLES)[-1:]
        top = [
            {"pid": p.pid, "rss_mb": p.rss_kb // 1024, "command": p.command[:80]} for p in foreign
        ]
        sample = {
            "t": round(now, 3),
            "free_pct": reading.free_pct,
            "swap_used_mb": reading.swap_used_mb,
            "compressed_mb": reading.compressed_mb,
            "load1": reading.load1,
            "cores": reading.cores,
            "top_foreign": top,
        }
        bdlib.append_jsonl(self.run_dir / bdlib.SAMPLES, sample)
        free = reading.free_pct
        checks = {
            "memory_low": free is not None and free < rules["min_free_pct"],
            "memory_critical": free is not None and free < rules["pause_free_pct"],
            "load_high": reading.load1 > rules["max_load_per_core"] * reading.cores,
            "swap_growing": bool(
                previous
                and previous[0].get("swap_used_mb") is not None
                and reading.swap_used_mb is not None
                and reading.swap_used_mb - float(previous[0]["swap_used_mb"])
                > rules["swap_growth_mb"]
            ),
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
        if self.pause:
            self._pause_or_resume(state, table, checks, free, emit)
        return run_pids

    def _pause_or_resume(
        self,
        state: dict[str, Any],
        table: dict[int, Proc],
        checks: dict[str, bool],
        free: float | None,
        emit: Callable[..., None],
    ) -> None:
        jobs = state.get("jobs", {})
        if checks["memory_critical"]:
            running = [
                (float(job.get("started_at", 0)), job_id)
                for job_id, job in jobs.items()
                if job.get("state") == "running" and float(job.get("weight", 0)) > 0
            ]
            if running:
                _, newest = max(running)
                job = jobs[newest]
                bdlib.signal_tree(bdlib.job_tree(table, int(job["pid"])), signal.SIGSTOP)
                job["state"] = "paused"
                emit("paused", job=newest, free_pct=free)
        elif not checks["memory_low"]:
            for job_id, job in jobs.items():
                if job.get("state") == "paused":
                    bdlib.signal_tree(bdlib.job_tree(table, int(job["pid"])), signal.SIGCONT)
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
        patterns = self.profile["failure_strings"]
        text, offset = read_from(job["log"], int(job.get("log_offset", 0)))
        job["log_offset"] = offset
        # AGY writes its report to stdout, so its output is the CLI's own stream. A Codex or Claude
        # hand-back quotes test output, which would raise false failure strings.
        if job.get("cli") in ("agy", "cmd") and job.get("output") != job.get("log"):
            out_text, out_offset = read_from(job["output"], int(job.get("out_offset", 0)))
            job["out_offset"] = out_offset
            text += out_text
        if job.get("cli") == "codex" and not job.get("session_id"):
            match = re.search(r"session id:\s*([0-9a-f-]{36})", text)
            if match:
                job["session_id"] = match.group(1)
        found = sorted(set(job.get("failures", [])) | set(scan_failures(text, patterns)))
        for kind in found:
            if kind not in job.get("failures", []):
                emit("failure_string", job=job_id, kind=kind)
        job["failures"] = found
        alive = bdlib.same_process(pid, job.get("start"), table)
        if not alive:
            return self._finish(job_id, job, pid in table, now, emit)
        tree = bdlib.job_tree(table, pid)
        cpu_s = sum(p.cpu_s for p in tree)
        rss_kb = sum(p.rss_kb for p in tree)
        last_tick = job.get("last_tick")
        rate = None
        if last_tick is not None and now > float(last_tick):
            rate = max(0.0, cpu_s - float(job.get("cpu_s", 0))) / (now - float(last_tick))
            job["peak_cpu_pct"] = max(float(job.get("peak_cpu_pct", 0)), round(rate * 100, 1))
        job.update({"cpu_s": cpu_s, "rss_kb": rss_kb, "last_tick": now})
        job["peak_rss_kb"] = max(int(job.get("peak_rss_kb", 0)), rss_kb)
        quiet_since = max(
            newest_mtime([job["log"], job["output"], *job.get("watch", [])]),
            float(job.get("started_at", now)),
        )
        silent = now - quiet_since
        if job.get("state") == "running" and rate is not None and silent >= self.hang_s:
            label = "hang" if rate < IDLE_CPU else "spin"
            if not flags.get("stall"):
                flags["stall"] = label
                emit(
                    label,
                    job=job_id,
                    silent_min=round(silent / 60, 1),
                    cpu_pct=round(rate * 100, 1),
                )
        elif flags.get("stall") and silent < self.hang_s:
            flags.pop("stall")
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
        if rss_kb > ceiling and not flags.get("rss_kill"):
            flags["rss_kill"] = True
            bdlib.signal_tree(tree, signal.SIGTERM)
            emit("rss_kill", job=job_id, rss_mb=rss_kb // 1024)
        return False

    def _finish(
        self,
        job_id: str,
        job: dict[str, Any],
        pid_present: bool,
        now: float,
        emit: Callable[..., None],
    ) -> bool:
        record: dict[str, Any] = {}
        exit_file = Path(job.get("exit_file") or "")
        if exit_file.is_file():
            with contextlib.suppress(ValueError):
                record = json.loads(exit_file.read_text(encoding="utf-8"))
        reason = str(record.get("reason")) if record else "pid_reused" if pid_present else "unknown"
        output = Path(job["output"])
        handback = "present" if output.is_file() and output.stat().st_size > 0 else "missing"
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
        emit(
            "exit",
            job=job_id,
            status=record.get("status"),
            reason=reason,
            handback=handback,
            failures=job.get("failures", []),
            wall_min=round(job["wall_s"] / 60, 1),
        )
        before = job.get("remote_before")
        if before is not None:
            from dispatch import hooks_digest, remote_head  # noqa: PLC0415 - avoids a cycle

            after = remote_head(job["worktree"])
            if after is not None and after != before:
                emit("remote_changed", job=job_id, before=before, after=after)
            if job.get("hooks_digest") and hooks_digest(job["worktree"]) != job["hooks_digest"]:
                emit("git_config_changed", job=job_id)
        return (
            self.auto_reroute
            and job.get("cli") == "codex"
            and "content_filter" in job.get("failures", [])
            and not job.get("rerouted_to")
        )


def run_loop(supervisor: Supervisor, interval: float) -> int:
    stop = {"flag": False}

    def handle(_signum: int, _frame: object) -> None:
        stop["flag"] = True

    signal.signal(signal.SIGTERM, handle)
    signal.signal(signal.SIGINT, handle)
    while not stop["flag"]:
        try:
            supervisor.tick()
            report = Path(__file__).resolve().parent / "run_state.py"
            subprocess.run(
                [sys.executable, str(report), "report", str(supervisor.run_dir)],
                check=False,
                capture_output=True,
                timeout=60,
            )
        except (BurndownError, OSError, ValueError) as error:
            bdlib.append_event(supervisor.run_dir, "supervisor_error", error=str(error)[:300])
        slept = 0.0
        while slept < interval and not stop["flag"]:
            time.sleep(min(1.0, interval - slept))
            slept += 1.0
    bdlib.append_event(supervisor.run_dir, "supervisor_stopped", pid=os.getpid())
    return 0


def start(run_dir: Path, args: argparse.Namespace) -> int:
    state = bdlib.read_state(run_dir)
    current = state.get("supervisor", {})
    if current.get("pid") and bdlib.same_process(int(current["pid"]), current.get("start")):
        print(f"supervisor already running: pid {current['pid']}")
        return 0
    argv = [sys.executable, str(Path(__file__).resolve()), "run", str(run_dir)]
    argv += ["--interval", str(args.interval)]
    if args.auto_reroute:
        argv.append("--auto-reroute")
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
        fresh["supervisor"].update({"pid": child.pid, "start": started, "interval": args.interval})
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
    parser.add_argument("--auto-reroute", action="store_true", help="reroute content-filter stops")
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
