"""Shared helpers for the burndown scripts: run files, locks, readings and the process table.

Standard library only. Every script that writes the run directory goes through `update_state`
or `append_event`, which hold one lock file, so the supervisor and a dispatch never interleave.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterator

SKILL_DIR = Path(__file__).resolve().parent.parent
STATE = "state.json"
EVENTS = "events.jsonl"
LEDGER = "ledger.jsonl"
SAMPLES = "samples.jsonl"
WATCH_NAME = "coord"
LOCK = "run.lock"
# Commits listed for a job stopped at its cap.
LEFT_COMMITS_LIMIT = 50

STAGES = (
    "PLAN",
    "APPROVED",
    "UNDERSTAND",
    "BUILD",
    "REVIEW",
    "FIX",
    "SUBMIT",
    "QUEUED",
    "LANDED",
    "RECONCILED",
    "VERIFY",
    "CLOSEOUT",
    "STOPPED",
)
# A group may move only along these edges; STOPPED is reachable from anywhere.
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "PLAN": ("APPROVED",),
    # A Verification group has no build: it waits at APPROVED and is walked last.
    "APPROVED": ("UNDERSTAND", "BUILD", "VERIFY"),
    "UNDERSTAND": ("BUILD",),
    "BUILD": ("REVIEW", "SUBMIT"),
    "REVIEW": ("FIX", "SUBMIT"),
    "FIX": ("FIX", "SUBMIT"),
    # SUBMIT is a PR open with CI running; QUEUED is in the merge queue. A stack merges straight
    # from SUBMIT when `gh stack merge` enqueues and lands it in one command.
    "SUBMIT": ("QUEUED", "LANDED", "FIX"),
    "QUEUED": ("LANDED", "FIX", "SUBMIT"),
    "LANDED": ("RECONCILED",),
    "RECONCILED": ("VERIFY", "CLOSEOUT"),
    "VERIFY": ("CLOSEOUT",),
    "CLOSEOUT": (),
    "STOPPED": STAGES,
}
IN_FLIGHT = ("UNDERSTAND", "BUILD", "REVIEW", "FIX", "SUBMIT", "QUEUED")
DONE = ("LANDED", "RECONCILED", "VERIFY", "CLOSEOUT", "STOPPED")
# "starting" holds a slot from admission until the process is registered, so two dispatches
# started together cannot both pass the cap.
LIVE_JOB_STATES = ("starting", "running", "paused")


class BurndownError(Exception):
    """A refusal or a bad argument; the message is what the caller prints."""


def run_path(run_dir: str | Path) -> Path:
    path = Path(run_dir).resolve()
    if not path.is_dir():
        raise BurndownError(f"run directory does not exist: {path}")
    return path


@contextlib.contextmanager
def locked(run_dir: Path) -> Iterator[None]:
    with (run_dir / LOCK).open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def write_json_atomic(path: Path, value: object) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(value, handle, indent=1, sort_keys=True)
        handle.write("\n")
    Path(tmp).replace(path)


def read_state(run_dir: Path) -> dict[str, Any]:
    path = run_dir / STATE
    if not path.is_file():
        raise BurndownError(f"no {STATE} in {run_dir}; run run_state.py init first")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise BurndownError(f"{path} does not hold an object")
    return data


@contextlib.contextmanager
def update_state(run_dir: Path) -> Iterator[dict[str, Any]]:
    """Hold the run lock, yield the state, and write it back when the block succeeds."""
    with locked(run_dir):
        state = read_state(run_dir)
        yield state
        write_json_atomic(run_dir / STATE, state)


def _last_seq(path: Path) -> int:
    """The last event's sequence number, reading back until a whole event line is found."""
    if not path.is_file() or path.stat().st_size == 0:
        return 0
    with path.open("rb") as handle:
        size = handle.seek(0, os.SEEK_END)
        window = 65536
        while True:
            start = max(0, size - window)
            handle.seek(start)
            lines = handle.read().decode("utf-8", "replace").splitlines()
            # The first line of a partial window may be cut; trust it only from offset 0.
            usable = lines if start == 0 else lines[1:]
            for line in reversed(usable):
                with contextlib.suppress(ValueError):
                    record = json.loads(line)
                    if isinstance(record, dict) and isinstance(record.get("seq"), int):
                        return int(record["seq"])
            if start == 0:
                return 0
            window *= 4


def append_event_unlocked(run_dir: Path, etype: str, **fields: object) -> dict[str, Any]:
    """Append one event; the caller already holds the run lock."""
    path = run_dir / EVENTS
    record: dict[str, Any] = {"seq": _last_seq(path) + 1, "t": round(time.time(), 3), "type": etype}
    record.update(fields)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True) + "\n")
    return record


def append_event(run_dir: Path, etype: str, **fields: object) -> dict[str, Any]:
    with locked(run_dir):
        return append_event_unlocked(run_dir, etype, **fields)


def append_jsonl(path: Path, record: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True) + "\n")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        with contextlib.suppress(ValueError):
            row = json.loads(line)
            if isinstance(row, dict):
                rows.append(row)
    return rows


def ledger(run_dir: Path, action: str, kind: str, ident: str, **fields: object) -> None:
    """Record what the run created, adopted or removed, when it happens."""
    if action not in ("created", "adopted", "removed"):
        raise BurndownError(f"ledger action must be created, adopted or removed, not {action}")
    record: dict[str, Any] = {"t": round(time.time(), 3), "action": action, "kind": kind}
    record["id"] = ident
    record.update(fields)
    append_jsonl(run_dir / LEDGER, record)


def ledger_open_items(run_dir: Path) -> list[dict[str, Any]]:
    """Ledger items created or adopted and not yet removed, latest record per kind and id."""
    current: dict[tuple[str, str], dict[str, Any]] = {}
    for row in read_jsonl(run_dir / LEDGER):
        key = (str(row.get("kind")), str(row.get("id")))
        if row.get("action") == "removed":
            current.pop(key, None)
        else:
            current[key] = row
    return list(current.values())


def get_path(data: Any, dotted: str) -> Any:
    node = data
    for part in [p for p in dotted.split(".") if p]:
        if isinstance(node, dict) and part in node:
            node = node[part]
        elif isinstance(node, list) and part.isdigit() and int(part) < len(node):
            node = node[int(part)]
        else:
            raise BurndownError(f"no value at {dotted}")
    return node


def set_path(data: dict[str, Any], dotted: str, value: object) -> None:
    parts = [p for p in dotted.split(".") if p]
    if not parts:
        raise BurndownError("an empty path cannot be set")
    node: Any = data
    for part in parts[:-1]:
        if not isinstance(node, dict):
            raise BurndownError(f"{dotted} passes through a non-object")
        node = node.setdefault(part, {})
    if not isinstance(node, dict):
        raise BurndownError(f"{dotted} passes through a non-object")
    node[parts[-1]] = value


def profile_path(name: str) -> Path:
    """A bare name is a file under profile/; anything with a separator or suffix is a path."""
    if "/" in name or name.endswith(".md"):
        return Path(name)
    return SKILL_DIR / "profile" / f"{name}.md"


def load_profile(path: Path | None = None, _seen: tuple[Path, ...] = ()) -> dict[str, Any]:
    """Read the fenced JSON block in a repository profile, merged over the profile it extends.

    `BURNDOWN_PROFILE` names the profile (a bare name or a path); the default is Compass's. A
    profile for another repository extends Compass's, so the machine and harness settings stay in
    one place, and replaces any top-level key it names, `surfaces` included, whole.
    """
    source = path or profile_path(os.environ.get("BURNDOWN_PROFILE") or "compass")
    if source.resolve() in _seen:
        raise BurndownError(f"{source} extends itself")
    text = source.read_text(encoding="utf-8")
    match = re.search(r"```json\n(.*?)\n```", text, re.DOTALL)
    if not match:
        raise BurndownError(f"{source} has no fenced json block")
    data = json.loads(match.group(1))
    if not isinstance(data, dict):
        raise BurndownError(f"{source} json block is not an object")
    parent = data.pop("extends", None)
    if parent is None:
        return data
    if not isinstance(parent, str) or not parent:
        raise BurndownError(f"{source} extends must name a profile")
    base = load_profile(source.parent / f"{parent}.md", (*_seen, source.resolve()))
    return {**base, **data}


def work_seconds(state: dict[str, Any], now: float) -> float:
    """Run time with owner waits taken out, including a wait that is still open."""
    waited = float(state.get("owner_wait_s", 0))
    open_wait = state.get("owner_wait_open")
    if isinstance(open_wait, dict) and open_wait.get("since"):
        waited += max(0.0, now - float(open_wait["since"]))
    return max(0.0, now - float(state.get("created", now)) - waited)


# An unreadable load average reads as infinite, so every load check refuses rather than admits.
UNREADABLE_LOAD = float("inf")


@dataclass
class SystemReading:
    free_pct: float | None
    swap_used_mb: float | None
    compressed_mb: float | None
    load1: float
    cores: int


def load_refusal(
    reading: SystemReading, rules: dict[str, Any], memory_pressure: bool
) -> str | None:
    """Why the load refuses heavy work, or None: the hard ceiling always, the soft limit only
    while memory is short or swap grows.

    2026-12-14: load 16.9 on ten cores (Spotlight and a browser, not the run) refused a lens at the
    old single limit of 1.5 per core while swap was 0 MB and 89% of memory was free.
    """
    hard = rules["hard_load_per_core"] * reading.cores
    soft = rules["max_load_per_core"] * reading.cores
    if reading.load1 > hard:
        return f"load {reading.load1:.1f} > hard ceiling {hard:.1f}"
    if memory_pressure and reading.load1 > soft:
        return f"load {reading.load1:.1f} > {soft:.1f} under memory pressure"
    return None


def _run_text(argv: list[str], timeout: float = 10) -> str:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout


def _megabytes(token: str) -> float | None:
    match = re.fullmatch(r"([\d.]+)([KMGT])", token.strip())
    if not match:
        return None
    scale = {"K": 1 / 1024, "M": 1.0, "G": 1024.0, "T": 1024.0 * 1024}[match.group(2)]
    return float(match.group(1)) * scale


def system_reading() -> SystemReading:
    """Free memory, swap, compressed memory and load. BURNDOWN_FAKE_SYSTEM names a JSON stand-in."""
    fake = os.environ.get("BURNDOWN_FAKE_SYSTEM")
    if fake:
        data = json.loads(Path(fake).read_text(encoding="utf-8"))
        return SystemReading(
            free_pct=data.get("free_pct"),
            swap_used_mb=data.get("swap_used_mb"),
            compressed_mb=data.get("compressed_mb"),
            load1=UNREADABLE_LOAD if data.get("load1") is None else float(data["load1"]),
            cores=int(data.get("cores", os.cpu_count() or 1)),
        )
    cores = os.cpu_count() or 1
    try:
        load1 = os.getloadavg()[0]
    except OSError:
        load1 = UNREADABLE_LOAD
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        fields = {}
        for line in meminfo.read_text(encoding="utf-8").splitlines():
            name, _, rest = line.partition(":")
            with contextlib.suppress(ValueError, IndexError):
                fields[name] = float(rest.split()[0]) / 1024
        total = fields.get("MemTotal") or 0.0
        free = 100.0 * fields.get("MemAvailable", 0.0) / total if total else None
        swap = fields.get("SwapTotal", 0.0) - fields.get("SwapFree", 0.0)
        return SystemReading(free, swap, None, load1, cores)
    pressure = re.search(r"free percentage:\s*(\d+)%", _run_text(["memory_pressure"]))
    swap_text = _run_text(["sysctl", "-n", "vm.swapusage"])
    swap_match = re.search(r"used = (\S+)", swap_text)
    vm_stat = _run_text(["vm_stat"])
    page = re.search(r"page size of (\d+) bytes", vm_stat)
    compressor = re.search(r"Pages occupied by compressor:\s+(\d+)", vm_stat)
    compressed = (
        int(compressor.group(1)) * int(page.group(1)) / (1024 * 1024)
        if page and compressor
        else None
    )
    return SystemReading(
        free_pct=float(pressure.group(1)) if pressure else None,
        swap_used_mb=_megabytes(swap_match.group(1)) if swap_match else None,
        compressed_mb=compressed,
        load1=load1,
        cores=cores,
    )


@dataclass
class Proc:
    pid: int
    ppid: int
    pgid: int
    rss_kb: int
    cpu_s: float
    start: str
    command: str

    @property
    def name(self) -> str:
        """The executable's base name, without arguments; safe to write to run files."""
        first = self.command.split(" ", 1)[0] if self.command else ""
        return Path(first).name[:40]


def start_epoch(start: str | None) -> float | None:
    """Seconds since the epoch for a `ps lstart` value, or None when it does not parse."""
    if not start:
        return None
    try:
        return time.mktime(time.strptime(" ".join(start.split()), "%a %b %d %H:%M:%S %Y"))
    except ValueError:
        return None


def parse_cputime(text: str) -> float:
    """Read ps `time` values: `0:01.23`, `12:34.56`, `1:02:03` or `1-02:03:04`."""
    days = 0
    if "-" in text:
        head, _, text = text.partition("-")
        days = int(head)
    parts = [float(part) for part in text.split(":")]
    seconds = 0.0
    for part in parts:
        seconds = seconds * 60 + part
    return days * 86400 + seconds


PS_FIELDS = ["pid=", "ppid=", "pgid=", "rss=", "time=", "stat=", "lstart=", "command="]


def parse_ps(text: str) -> dict[int, Proc]:
    """The process table, without zombies: an exited job whose parent has not reaped it is gone."""
    table: dict[int, Proc] = {}
    for line in text.splitlines():
        tokens = line.split(None, 11)
        if len(tokens) < 11 or tokens[5].startswith("Z"):
            continue
        with contextlib.suppress(ValueError):
            pid = int(tokens[0])
            table[pid] = Proc(
                pid=pid,
                ppid=int(tokens[1]),
                pgid=int(tokens[2]),
                rss_kb=int(tokens[3]),
                cpu_s=parse_cputime(tokens[4]),
                start=" ".join(tokens[6:11]),
                command=tokens[11] if len(tokens) > 11 else "",
            )
    return table


def process_table() -> dict[int, Proc]:
    return parse_ps(_run_text(["ps", "-axo", ",".join(PS_FIELDS)]))


def proc_start(pid: int) -> str | None:
    """The process start time, which with the pid identifies a process across pid reuse."""
    tokens = _run_text(["ps", "-o", "stat=,lstart=", "-p", str(pid)]).split()
    if not tokens or tokens[0].startswith("Z"):
        return None
    return " ".join(tokens[1:]) or None


def same_process(pid: int, start: str | None, table: dict[int, Proc] | None = None) -> bool:
    if start is None:
        return False
    if table is not None:
        proc = table.get(pid)
        return proc is not None and proc.start == start
    return proc_start(pid) == start


def job_tree(table: dict[int, Proc], root: int, start: str | None = None) -> list[Proc]:
    """A job's processes: the root, its descendants, and the rest of the process groups they lead.

    Nothing when `start` is given and the root is no longer that process (its pid was reused).
    A group is followed only when one of the job's own processes leads it, and a member counts only
    when it started no earlier than the root, so another session's group is never taken in.
    """
    if root not in table or (start is not None and table[root].start != start):
        return []
    children: dict[int, list[int]] = {}
    for proc in table.values():
        children.setdefault(proc.ppid, []).append(proc.pid)
    seen: set[int] = set()
    stack = [root]
    while stack:
        pid = stack.pop()
        if pid in seen or pid not in table:
            continue
        seen.add(pid)
        stack.extend(children.get(pid, []))
    led = {table[pid].pgid for pid in seen if table[pid].pgid == pid}
    since = start_epoch(table[root].start)
    for proc in table.values():
        if proc.pid in seen or proc.pgid not in led:
            continue
        began = start_epoch(proc.start)
        if since is not None and began is not None and began >= since:
            seen.add(proc.pid)
    return [table[pid] for pid in sorted(seen)]


def signal_tree(procs: list[Proc], sig: int) -> None:
    """Signal each process, and each process group one of them leads (catching late children)."""
    members = {proc.pid for proc in procs}
    for group in sorted({proc.pgid for proc in procs if proc.pgid in members and proc.pgid > 1}):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(group, sig)
    for proc in procs:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(proc.pid, sig)


def stop_tree(procs: list[Proc], grace: float = 5.0) -> None:
    """TERM, then CONT (a stopped process would hold the TERM), then KILL after the grace period."""
    signal_tree(procs, signal.SIGTERM)
    signal_tree(procs, signal.SIGCONT)
    deadline = time.time() + grace
    while time.time() < deadline:
        table = process_table()
        if not any(same_process(p.pid, p.start, table) for p in procs):
            return
        time.sleep(0.2)
    signal_tree(procs, signal.SIGKILL)


RUN_MARKER = "BURNDOWN_RUN_DIR"


def run_marked_pids(run_dir: Path) -> set[int]:
    """Processes whose environment names this run: every delegate and what it started."""
    needle = f"{RUN_MARKER}={run_dir}"
    found: set[int] = set()
    proc_root = Path("/proc")
    if proc_root.is_dir() and (proc_root / "self" / "environ").is_file():
        for entry in proc_root.iterdir():
            if not entry.name.isdigit():
                continue
            with contextlib.suppress(OSError):
                if needle.encode() in (entry / "environ").read_bytes().split(b"\0"):
                    found.add(int(entry.name))
        return found
    # macOS: `ps -E` appends each process's environment; only this user's processes show it.
    for line in _run_text(["ps", "-axwwE", "-o", "pid=,command="], timeout=30).splitlines():
        head, _, rest = line.strip().partition(" ")
        if head.isdigit() and f" {needle} " in f" {rest} ":
            found.add(int(head))
    return found


def git(repo: Path | str, *args: str, check: bool = True, timeout: float = 120) -> str:
    executable = shutil.which("git") or "git"
    done = subprocess.run(
        [executable, "-C", str(repo), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if check and done.returncode != 0:
        raise BurndownError(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout


def fmt_minutes(seconds: float) -> str:
    return f"{int(seconds // 60)}m"
