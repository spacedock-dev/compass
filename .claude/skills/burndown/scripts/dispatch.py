#!/usr/bin/env python3
"""Start delegated jobs under admission control, and reroute a content-filtered one.

`admit` answers whether a job may start now. `launch` admits and reserves the job's slot in one
locked step, builds the CLI command (prompt on stdin or in a file, never on the command line),
strips credentials, starts it under capped.sh with a cap of twice the stage's seed time, and
registers it in state.json for the supervisor. At the cap, capped.sh ends the job's whole
process tree, grandchildren that left its process group included. `reroute` relaunches a job's
unchanged prompt on Claude. `stop` ends a running job with the coordinator's reason, and `relaunch`
restarts a stopped job on a corrected prompt in the same worktree.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import selectors
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import bdlib
import guards
from bdlib import BurndownError

if TYPE_CHECKING:
    from collections.abc import Mapping

KINDS = ("build", "fix", "lens", "arbiter", "plan", "other")
CLIS = ("codex", "agy", "claude", "cmd")
REFUSED = 75


@dataclass
class Decision:
    ok: bool
    weight: float
    reasons: list[str] = field(default_factory=list)


def job_weight(kind: str, cli: str, load1: float, profile: dict[str, Any]) -> float:
    weights = profile["weights"]
    if kind == "lens" and cli == "agy":
        limit = profile["admission"]["agy_half_slot_below_load"]
        return float(weights["lens_agy"]) if load1 < limit else 1.0
    return float(weights.get(kind, 0))


def heavy_in_use(state: dict[str, Any]) -> float:
    return sum(
        float(job.get("weight", 0))
        for job in state.get("jobs", {}).values()
        if job.get("state") in bdlib.LIVE_JOB_STATES
    )


NO_SAMPLE = "no supervisor sample in the last 5 minutes; start or restart the supervisor"


def last_swap(run_dir: Path, now: float, max_age: float = 300) -> float | str:
    """Swap use at the supervisor's last sample, or the reason there is no usable one."""
    samples = bdlib.read_jsonl(run_dir / bdlib.SAMPLES)
    if not samples or now - float(samples[-1].get("t", 0)) > max_age:
        return NO_SAMPLE
    value = samples[-1].get("swap_used_mb")
    return float(value) if value is not None else "swap unreadable at the last sample"


def admit(
    state: dict[str, Any],
    reading: bdlib.SystemReading,
    profile: dict[str, Any],
    kind: str,
    cli: str,
    worktree: str | None,
    previous_swap_mb: float | str,
) -> Decision:
    """Admit only on readings that were taken and are within the rules; unreadable refuses."""
    rules = profile["admission"]
    weight = job_weight(kind, cli, reading.load1, profile)
    decision = Decision(ok=True, weight=weight)
    if reading.free_pct is None:
        decision.reasons.append("free memory unreadable")
    elif reading.free_pct < rules["min_free_pct"]:
        decision.reasons.append(f"free memory {reading.free_pct:.0f}% < {rules['min_free_pct']}%")
    if reading.swap_used_mb is None:
        decision.reasons.append("swap unreadable")
    elif isinstance(previous_swap_mb, str):
        decision.reasons.append(previous_swap_mb)
    elif reading.swap_used_mb - previous_swap_mb > rules["swap_growth_mb"]:
        decision.reasons.append(
            f"swap grew {reading.swap_used_mb - previous_swap_mb:.0f} MB since the last sample"
        )
    load = bdlib.load_refusal(reading, rules, memory_pressure=bool(decision.reasons))
    if load:
        decision.reasons.append(load)
    in_use = heavy_in_use(state)
    if weight > 0 and in_use + weight > rules["heavy_slots"]:
        decision.reasons.append(
            f"heavy slots {in_use:g} in use + {weight:g} > {rules['heavy_slots']}"
        )
    if worktree:
        target = str(Path(worktree).resolve())
        for job_id, job in state.get("jobs", {}).items():
            if job.get("state") in bdlib.LIVE_JOB_STATES and job.get("worktree") == target:
                decision.reasons.append(f"{job_id} is already working in {target}")
    decision.ok = not decision.reasons
    return decision


# What each harness exports to its own shell commands (docs/how-to/11-nest-a-run.md).
SESSION_VARIABLES = {"claude": "CLAUDE_CODE_SESSION_ID", "codex": "CODEX_THREAD_ID"}


def parent_session(environ: Mapping[str, str]) -> str | None:
    """The coordinator, as Compass reads a declared parent, or None unless exactly one is named.

    A harness started inside the other inherits its variable, so two names do not say which one
    is running this. A missing link is better than a wrong one.
    """
    named = [
        f"{key}:{environ[name]}" for key, name in SESSION_VARIABLES.items() if environ.get(name)
    ]
    return named[0] if len(named) == 1 else None


def delegate_env(run_dir: Path, job_id: str, profile: dict[str, Any]) -> dict[str, str]:
    """The job's environment: no tokens, no agent socket, and pushes routed to a dead host."""
    env = {k: v for k, v in os.environ.items() if k not in profile["strip_env"]}
    # An inherited value names the coordinator's own parent, never this job's.
    env.pop("COMPASS_PARENT_SESSION", None)
    parent = parent_session(os.environ)
    if parent:
        env["COMPASS_PARENT_SESSION"] = parent
    env["GH_CONFIG_DIR"] = tempfile.mkdtemp(prefix="burndown-gh-")
    env["GIT_TERMINAL_PROMPT"] = "0"
    hosts = profile["push_hosts"]
    env["GIT_CONFIG_COUNT"] = str(len(hosts))
    for index, host in enumerate(hosts):
        env[f"GIT_CONFIG_KEY_{index}"] = "url.https://push-disabled.invalid/.pushInsteadOf"
        env[f"GIT_CONFIG_VALUE_{index}"] = host
    env["BURNDOWN_RUN_DIR"] = str(run_dir)
    env["BURNDOWN_JOB"] = job_id
    env["CAPPED_EXIT_FILE"] = str(run_dir / "exit" / f"{job_id}.json")
    # The run directory is a writable root in every sandbox; the git common directory is not.
    env["BURNDOWN_SUITE_LOCK"] = str(run_dir / "suite.lock")
    return env


@dataclass
class Plan:
    argv: list[str]
    cwd: str
    stdin: str | None
    stdout: str
    stderr: str


def shell_env(run_dir: Path) -> list[str]:
    """Codex settings that put the run's variables into the commands Codex runs.

    Measured: a config with `shell_environment_policy.inherit = "core"` drops every custom variable,
    so the run marker and the suite lock path never reached a delegate's shell.
    """
    values = {"BURNDOWN_RUN_DIR": str(run_dir), "BURNDOWN_SUITE_LOCK": str(run_dir / "suite.lock")}
    return [
        arg
        for name, value in values.items()
        for arg in ("-c", f"shell_environment_policy.set.{name}={json.dumps(value)}")
    ]


def build_command(  # noqa: PLR0913 - mirrors the launch arguments one to one
    cli: str,
    *,
    kind: str,
    model: str,
    effort: str,
    worktree: str,
    prompt: str,
    output: str,
    log: str,
    run_dir: Path,
    profile: dict[str, Any],
    resume_session: str | None = None,
    extra: list[str] | None = None,
    probes: list[str] | None = None,
) -> Plan:
    if cli in ("codex", "claude") and not effort:
        raise BurndownError(f"--cli {cli} needs --effort")
    if cli == "codex":
        common = ["-m", model, "-c", f"model_reasoning_effort={effort}"]
        if resume_session:
            argv = ["codex", "exec", "resume", resume_session, *common]
            # `exec resume` takes no --add-dir, so the run directory is granted through config.
            roots = f'sandbox_workspace_write.writable_roots=["{run_dir}"]'
            argv += [*profile["codex_resume_args"], "-c", roots, *shell_env(run_dir)]
            argv += ["-o", output, "-"]
        else:
            argv = ["codex", "exec", *common, *profile["codex_args"], "--add-dir", str(run_dir)]
            argv += [*shell_env(run_dir), "-C", worktree, "-o", output, "-"]
        return Plan(argv, worktree, prompt, log, log)
    if cli == "agy":
        argv = ["agy", "--model", model, *profile["agy_args"]]
        # AGY writes only where it is given a directory: the prompt's, the report's and the probes'.
        dirs = [str(Path(prompt).parent), str(Path(output).parent), *(probes or [])]
        for directory in dict.fromkeys(dirs):
            argv += ["--add-dir", directory]
        if kind == "lens":
            argv.append("--dangerously-skip-permissions")
        argv += ["-p", f"Read {prompt} and do what it says."]
        return Plan(argv, worktree, None, output, log)
    if cli == "claude":
        argv = ["claude", "-p", "--model", model, "--effort", effort, *profile["claude_args"]]
        argv += ["--add-dir", str(run_dir), "--output-format", "text"]
        return Plan(argv, worktree, prompt, output, log)
    if not extra:
        raise BurndownError("--cli cmd needs a command after --")
    return Plan(list(extra), worktree, prompt, output, log)


# Branch tracking the coordinator writes into the shared config while delegates run (`wt.py new`,
# `git push -u`, `git branch -D`). Hashing it raised `git_config_changed` against delegates that had
# changed nothing. Everything else is hashed: an allowlist of risky keys missed `diff.external`,
# `pager.*`, `branch.*.pushRemote` and others that run code or redirect a push. `branch.*.remote`
# stays hashed unless it names a configured remote, since a URL there redirects a plain push.
def _coordinator_tracking(entry: bytes, remotes: set[bytes], branch: bytes) -> bool:
    key, _, value = entry.partition(b"\n")
    section, _, rest = key.partition(b".")
    subsection, _, variable = rest.rpartition(b".")
    if section.lower() != b"branch" or not subsection or subsection == branch:
        return False
    variable = variable.lower()
    return variable == b"merge" or (variable == b"remote" and (value in remotes or value == b"."))


# The supervisor holds the run lock during this check. A repeated include can expand a
# small file many times before Git reaches its recursion limit.
CONFIG_MAX_BYTES = 4 * 1024 * 1024
CONFIG_TIMEOUT_S = 5


def _snapshot_git(
    worktree: str, deadline: float, *args: str, limit: int = CONFIG_MAX_BYTES
) -> bytes:
    """Bound the pipes themselves. Even a Git diagnostic can contain a config value."""
    # Dispatch and the long-lived supervisor may run under different shells. Use
    # the system Git when available and compare files, not shell-specific -c entries.
    search = os.pathsep.join([os.defpath, *sorted(os.get_exec_path())])
    executable = shutil.which("git", path=search) or "git"
    argv = [executable, "-C", worktree, *args]
    data = bytearray()
    # GIT_CONFIG redirects only "git config", never an ordinary checkout command.
    # Disable tracing at the source. Any remaining stderr is a diagnostic.
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"GIT_CONFIG", "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS"}
        and not key.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_", "GIT_TRACE"))
    }
    with subprocess.Popen(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
        try:
            if child.stdout is None or child.stderr is None:
                raise ValueError
            with selectors.DefaultSelector() as pipes:
                pipes.register(child.stdout, selectors.EVENT_READ)
                pipes.register(child.stderr, selectors.EVENT_READ)
                while pipes.get_map():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not (ready := pipes.select(remaining)):
                        raise TimeoutError
                    for key, _ in ready:
                        chunk = os.read(key.fd, min(65536, limit - len(data) + 1))
                        if not chunk:
                            pipes.unregister(key.fd)
                        elif key.fileobj is child.stderr or len(data) + len(chunk) > limit:
                            raise ValueError
                        else:
                            data.extend(chunk)
            status = child.wait(timeout=deadline - time.monotonic())
            # symbolic-ref -q exits 1 without output for a detached HEAD.
            if args == ("symbolic-ref", "--quiet", "HEAD") and not data:
                if status == 1:
                    return b""
                raise ValueError
            if status:
                raise ValueError
        finally:
            if child.poll() is None:
                child.kill()
    return bytes(data)


def _watched_config(checkout: str, listed: bytes, remotes: set[bytes], branch: bytes) -> bytes:
    # --null --show-origin alternates origin and key/value records. Repeated settings
    # can override earlier ones, so keep Git's order and the original byte boundaries.
    fields = listed.split(b"\0")
    if fields.pop() or len(fields) % 2:
        raise ValueError
    root = os.fsencode(os.path.realpath(checkout))
    watched = bytearray()
    pairs = iter(fields)
    for origin, entry in zip(pairs, pairs, strict=True):
        if not origin or not entry:
            raise ValueError
        if not _coordinator_tracking(entry, remotes, branch):
            # Git reports .git/config in main and its absolute path in linked checkouts.
            source = origin
            if origin.startswith(b"file:"):
                source = b"file:" + os.path.join(root, origin[5:])
            watched.extend(source + b"\0" + entry + b"\0")
    return bytes(watched)


def _checkouts(worktree: str, deadline: float) -> tuple[list[str], str]:
    listing = _snapshot_git(worktree, deadline, "worktree", "list", "--porcelain", "-z")
    if not listing.endswith(b"\0\0"):
        raise ValueError
    paths = []
    stale = bytearray()
    for record in listing[:-2].split(b"\0\0"):
        first, *attributes = record.split(b"\0")
        path = first.removeprefix(b"worktree ")
        if first == path or not os.path.isabs(path):
            raise ValueError
        if b"bare" not in attributes:
            if any(field.startswith(b"prunable ") for field in attributes):
                stale.extend(path + b"\0")
            else:
                paths.append(os.fsdecode(path))
    return paths, hashlib.sha256(stale).hexdigest() if stale else ""


def hooks_digest(worktree: str, launch_branch: str | None = None) -> dict[str, str] | None:
    """Keep a definite delegate comparison even if a later checkout read fails."""
    deadline = time.monotonic() + CONFIG_TIMEOUT_S
    options = ("config", "--null", "--show-origin", "--list")
    remaining = CONFIG_MAX_BYTES

    def read(checkout: str, *args: str) -> bytes:
        nonlocal remaining
        listed = _snapshot_git(checkout, deadline, *options, *args, limit=remaining)
        remaining -= len(listed)
        return _watched_config(checkout, listed, remotes, branch)

    try:
        location = _snapshot_git(worktree, deadline, "rev-parse", "--git-common-dir")
        if not location.endswith(b"\n") or location == b"\n":
            return None
        common = Path(os.fsdecode(location[:-1]))
        if not common.is_absolute():
            common = Path(worktree) / common
        # A checkout alone must not change which tracking entries we compare.
        if launch_branch is None:
            head = _snapshot_git(worktree, deadline, "symbolic-ref", "--quiet", "HEAD")
            if not head:  # detached
                branch = b""
            elif re.fullmatch(rb"refs/heads/[^\s\x00]+\n", head):
                branch = head[:-1].removeprefix(b"refs/heads/")
            else:
                return None
        else:
            branch = bytes.fromhex(launch_branch)
        remotes = set(_snapshot_git(worktree, deadline, "remote").splitlines())
        digest = hashlib.sha256(read(worktree, "--includes"))
        effective = digest.digest()
    except (OSError, ValueError, subprocess.SubprocessError):
        return None

    result = {"branch": branch.hex(), "delegate": effective.hex()}
    try:
        # Retain the earlier alarm for edits to other checkouts' private files too.
        for path in [
            common / "config.worktree",
            *sorted(common.glob("worktrees/*/config.worktree")),
        ]:
            if path.is_file():
                digest.update(read(worktree, "--file", str(path)))
        for path in sorted((common / "hooks").glob("*")):
            if path.is_file() and not path.name.endswith(".sample"):
                digest.update(path.name.encode())
                digest.update(path.read_bytes())
        result["local"] = digest.hexdigest()
        delegate = os.path.realpath(worktree)
        others = set()
        paths, result["stale"] = _checkouts(worktree, deadline)
        for checkout in paths:
            if os.path.realpath(checkout) != delegate:
                # A locked record can outlive its checkout. Git config still succeeds
                # in an empty replacement directory, possibly using a parent repo.
                root = _snapshot_git(
                    checkout, deadline, "rev-parse", "--show-prefix", "--git-common-dir"
                )
                if not root.startswith(b"\n") or not root.endswith(b"\n"):
                    return result
                if not common.samefile(Path(checkout) / os.fsdecode(root[1:-1])):
                    return result
                others.add(hashlib.sha256(read(checkout, "--includes")).digest())
        others.discard(effective)
        for snapshot in sorted(others):
            digest.update(b"\0checkout\0" + snapshot)
    except (OSError, ValueError, subprocess.SubprocessError):
        return result
    result["digest"] = digest.hexdigest()
    return result


def remote_head(worktree: str) -> str | None:
    def read(*args: str, timeout: int = 120) -> str:
        # Git can echo arbitrary config bytes on stderr, even on a failed lookup.
        result = subprocess.run(
            [shutil.which("git") or "git", "-C", worktree, *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=True,
        )
        return result.stdout.decode("utf-8").strip()

    with contextlib.suppress(UnicodeDecodeError, OSError, subprocess.SubprocessError):
        branch = read("symbolic-ref", "--quiet", "--short", "HEAD")
        if branch:
            out = read("ls-remote", "origin", f"refs/heads/{branch}", timeout=30)
            return out.split()[0] if out else ""
    return None


def check_fresh_base(worktree: str, base_ref: str) -> None:
    """A lens reads a head that already contains the base; a stale head wastes the round."""
    done = subprocess.run(
        [
            shutil.which("git") or "git",
            "-C",
            worktree,
            "merge-base",
            "--is-ancestor",
            base_ref,
            "HEAD",
        ],
        capture_output=True,
        check=False,
    )
    if done.returncode != 0:
        raise BurndownError(
            f"the head in {worktree} does not contain {base_ref}; rebase before review, "
            "or pass --stale-ok with the reason"
        )


def _same_dir(first: str, second: str) -> bool:
    try:
        return os.path.samefile(first, second)
    except OSError:
        return False


def absolute(raw: str, *, cwd: str | None = None, pwd: str | None = None) -> str:
    """`raw` as an absolute path, a relative one read from the shell's own directory.

    `Path.resolve()` reads `..` against the physical cwd. On 2026-12-05 a relative worktree path
    typed in the shell's `/tmp/...`, which is `/private/tmp/...` on macOS, resolved to
    `/private/Users/...` and the launch failed. `$PWD` is used when it names the same directory,
    so `..` means what it meant to whoever typed it.
    """
    path = Path(raw).expanduser()
    if not path.is_absolute():
        here = cwd or os.getcwd()
        logical = os.environ.get("PWD", "") if pwd is None else pwd
        base = logical if os.path.isabs(logical) and _same_dir(logical, here) else here
        path = Path(os.path.normpath(Path(base) / path))
    return str(path.resolve())


def check_clean_start(run_dir: Path, worktree: str, group: str | None) -> None:
    """Refuse a group's first builder in a worktree that already holds untracked files.

    The builder may neither commit nor delete a file it did not write, so it can only hand back a
    dirty worktree. A later job of the group is let through: a stopped builder may have left work.
    """
    for job in bdlib.read_state(run_dir)["jobs"].values():
        if job.get("worktree") == worktree and job.get("group") == group:
            return
    status = bdlib.git(
        worktree, "status", "--porcelain", "-z", "--untracked-files=all", check=False
    )
    left = [entry[3:] for entry in status.split("\0") if entry.startswith("?? ")]
    if left:
        more = f" and {len(left) - 3} more" if len(left) > 3 else ""
        raise BurndownError(
            f"{worktree} holds untracked files: {', '.join(left[:3])}{more}. Move them to "
            f"{run_dir / 'tools'}, or branch from the pull request that adds them"
        )


def launch(run_dir: Path, args: argparse.Namespace, profile: dict[str, Any]) -> dict[str, Any]:
    if args.kind not in KINDS or args.cli not in CLIS:
        raise BurndownError(f"kind must be one of {KINDS} and cli one of {CLIS}")
    worktree = absolute(args.worktree)
    # Refused before a slot is reserved, so a bad path costs no admission and no launch_failed.
    if not Path(worktree).is_dir():
        raise BurndownError(
            f"--worktree {worktree} is not a directory; pass the path `git worktree list` prints"
        )
    # Codex exits at config load on an empty effort, three relaunches on 2026-12-09.
    if args.cli in ("codex", "claude") and not args.effort:
        raise BurndownError(f"--cli {args.cli} needs --effort")
    prompt = absolute(args.prompt) if args.prompt else None
    if args.cli != "cmd" and (prompt is None or not Path(prompt).is_file()):
        raise BurndownError("a delegate needs --prompt naming an existing prompt file")
    if args.kind == "lens" and not args.stale_ok:
        check_fresh_base(worktree, args.base_ref)
    if args.kind == "build" and args.cli != "cmd":
        check_clean_start(run_dir, worktree, args.group)
    resume_session = None
    if args.resume_from:
        state = bdlib.read_state(run_dir)
        previous = state["jobs"].get(args.resume_from, {})
        resume_session = previous.get("session_id")
        if not resume_session or not codex_resume_available():
            bdlib.append_event(
                run_dir, "resume_unavailable", job=args.label, source=args.resume_from
            )
            resume_session = None
    decision = reserve(run_dir, args, profile, worktree)
    try:
        return _start(run_dir, args, profile, worktree, prompt, resume_session, decision)
    except BaseException as error:
        with bdlib.update_state(run_dir) as state:
            job = state["jobs"].get(args.label, {})
            if job.get("state") == "starting":
                job.update({"state": "failed", "error": str(error)[:300]})
                bdlib.append_event_unlocked(
                    run_dir, "launch_failed", job=args.label, error=str(error)[:300]
                )
        raise


def reserve(
    run_dir: Path, args: argparse.Namespace, profile: dict[str, Any], worktree: str
) -> Decision:
    """Admit and hold the slot in one locked step: a `starting` record counts against the cap."""
    deadline = time.time() + args.wait
    while True:
        reading = bdlib.system_reading()
        with bdlib.update_state(run_dir) as state:
            if args.label in state["jobs"]:
                raise BurndownError(f"job {args.label} exists; give a relaunch a new label")
            refusal = guards.group_refusal(state, args.kind, args.group)
            if refusal is None and args.kind == "build":
                refusal = guards.build_refusal(state)
            elif refusal is None and args.kind == "lens":
                refusal = guards.lens_refusal(state, args.cli, args.model)
            if refusal:
                bdlib.append_event_unlocked(run_dir, "refused", job=args.label, reasons=[refusal])
                raise BurndownError(refusal)
            decision = admit(
                state,
                reading,
                profile,
                args.kind,
                args.cli,
                worktree,
                last_swap(run_dir, time.time()),
            )
            if decision.ok:
                state["jobs"][args.label] = {
                    "id": args.label,
                    "kind": args.kind,
                    "cli": args.cli,
                    "group": args.group,
                    "worktree": worktree,
                    "weight": decision.weight,
                    "state": "starting",
                    "started_at": round(time.time(), 3),
                }
                return decision
        if time.time() >= deadline:
            bdlib.append_event(run_dir, "refused", job=args.label, reasons=decision.reasons)
            raise BurndownError("not admitted: " + "; ".join(decision.reasons))
        time.sleep(min(30.0, max(1.0, deadline - time.time())))


def _start(
    run_dir: Path,
    args: argparse.Namespace,
    profile: dict[str, Any],
    worktree: str,
    prompt: str | None,
    resume_session: str | None,
    decision: Decision,
) -> dict[str, Any]:
    typical = args.typical or profile["seed_minutes"].get(
        args.kind, profile["seed_minutes"]["other"]
    )
    cap_s = int(typical * 60 * 2)
    log = str(run_dir / "logs" / f"{args.label}.log")
    # The CLI's own output (Codex's -o, or stdout) never shares a path with the hand-back the
    # templates name, out/<label>.handback.md: `codex -o` at out/<label>.md overwrote three
    # builders' hand-backs on 2026-12-05.
    output = (
        absolute(args.output) if args.output else str(run_dir / "out" / f"{args.label}.final.md")
    )
    probe = absolute(args.probe) if args.probe else None
    plan = build_command(
        args.cli,
        kind=args.kind,
        model=args.model or "",
        effort=args.effort or "",
        worktree=worktree,
        prompt=prompt or os.devnull,
        output=output,
        log=log,
        run_dir=run_dir,
        profile=profile,
        resume_session=resume_session,
        extra=args.extra,
        probes=[probe] if probe else None,
    )
    capped = str(Path(__file__).resolve().parent / "capped.sh")
    argv = [capped, str(cap_s), *plan.argv]
    env = delegate_env(run_dir, args.label, profile)
    before = remote_head(worktree) if args.cli != "cmd" else None
    digest = hooks_digest(worktree) if args.cli != "cmd" else None
    # Where the job starts, so a job stopped at its cap can be told apart from what was there.
    head = bdlib.git(worktree, "rev-parse", "--verify", "-q", "HEAD", check=False).strip()
    with contextlib.ExitStack() as stack:
        stdin = (
            stack.enter_context(Path(plan.stdin).open("rb")) if plan.stdin else subprocess.DEVNULL
        )
        stdout = stack.enter_context(Path(plan.stdout).open("ab"))
        stderr = (
            stdout
            if plan.stderr == plan.stdout
            else stack.enter_context(Path(plan.stderr).open("ab"))
        )
        child = subprocess.Popen(
            argv,
            cwd=plan.cwd,
            stdin=stdin,
            stdout=stdout,
            stderr=stderr,
            env=env,
            start_new_session=True,
        )
    start = None
    for _ in range(50):
        start = bdlib.proc_start(child.pid)
        if start:
            break
        time.sleep(0.05)
    job = {
        "id": args.label,
        "kind": args.kind,
        "cli": args.cli,
        "group": args.group,
        "model": args.model,
        "effort": args.effort,
        "pid": child.pid,
        "start": start,
        "pgid": child.pid,
        "worktree": worktree,
        "prompt": prompt,
        "log": log,
        "output": output,
        "exit_file": env["CAPPED_EXIT_FILE"],
        "typical_min": typical,
        "cap_s": cap_s,
        "weight": decision.weight,
        "started_at": round(time.time(), 3),
        "state": "running",
        "watch": [probe] if probe else [],
        "refs": [absolute(r) for r in args.ref],
        "remote_before": before,
        "head_before": head or None,
        "hooks_digest": digest,
        "argv": [*argv[:3], "..."] if args.cli != "cmd" else argv,
    }
    if resume_session:
        job["resumed_session"] = resume_session
    with bdlib.update_state(run_dir) as state:
        state["jobs"][args.label] = {**state["jobs"].get(args.label, {}), **job}
        bdlib.append_event_unlocked(
            run_dir,
            "dispatch",
            job=args.label,
            kind=args.kind,
            cli=args.cli,
            pid=child.pid,
            weight=decision.weight,
            cap_s=cap_s,
            group=args.group,
        )
    bdlib.ledger(run_dir, "created", "pid", str(child.pid), start=start, job=args.label)
    return job


def codex_resume_available() -> bool:
    executable = shutil.which("codex")
    if not executable:
        return False
    done = subprocess.run(
        [executable, "exec", "resume", "--help"], capture_output=True, check=False, timeout=30
    )
    return done.returncode == 0


def reroute(
    run_dir: Path, job_id: str, profile: dict[str, Any], model: str, effort: str
) -> dict[str, Any]:
    """Relaunch a job's unchanged prompt on Claude, as a new job, after a content-filter stop."""
    state = bdlib.read_state(run_dir)
    source = state["jobs"].get(job_id)
    if source is None:
        raise BurndownError(f"no job {job_id}")
    if source.get("rerouted_to"):
        raise BurndownError(f"{job_id} was already rerouted to {source['rerouted_to']}")
    label = f"{job_id}-claude"
    args = argparse.Namespace(
        kind=source["kind"],
        cli="claude",
        group=source.get("group"),
        label=label,
        model=model,
        effort=effort,
        worktree=source["worktree"],
        prompt=source["prompt"],
        output=None,
        typical=source.get("typical_min"),
        probe=(source.get("watch") or [None])[0],
        ref=source.get("refs", []),
        resume_from=None,
        stale_ok=True,
        base_ref="origin/main",
        wait=0,
        extra=None,
    )
    job = launch(run_dir, args, profile)
    with bdlib.update_state(run_dir) as fresh:
        fresh["jobs"][job_id]["rerouted_to"] = label
        bdlib.append_event_unlocked(run_dir, "reroute", job=job_id, to=label, cli="claude")
    return job


def stop(run_dir: Path, job_id: str, reason: str, grace: float = 5.0) -> dict[str, Any]:
    """End a live job's process tree and record why. The worktree is left as it is.

    The job is marked exited before its processes are signalled, so the supervisor never reads
    the stop as a failed exit with a missing hand-back.
    """
    if not reason.strip():
        raise BurndownError("--reason is required: say what was refuted or changed")
    now = time.time()
    with bdlib.update_state(run_dir) as state:
        job = state.get("jobs", {}).get(job_id)
        if job is None:
            raise BurndownError(f"no job {job_id}")
        if job.get("state") == "starting":
            raise BurndownError(f"{job_id} is still starting; stop it once it is registered")
        if job.get("state") not in bdlib.LIVE_JOB_STATES:
            raise BurndownError(f"{job_id} is not running (state {job.get('state')})")
        job.update(
            {
                "state": "exited",
                "reason": "stopped",
                "stop_reason": reason,
                "ended_at": round(now, 3),
                "wall_s": round(now - float(job.get("started_at", now)), 1),
            }
        )
        bdlib.append_event_unlocked(
            run_dir, "stopped", job=job_id, group=job.get("group"), reason=reason[:300]
        )
        pid, start = int(job["pid"]), job.get("start")
        stopped = dict(job)
    tree = bdlib.job_tree(bdlib.process_table(), pid, start)
    if tree:
        bdlib.stop_tree(tree, grace=grace)
    return stopped


def relaunch_label(state: dict[str, Any], job_id: str) -> str:
    stem = re.sub(r"-r\d+$", "", job_id)
    number = 1
    while f"{stem}-r{number}" in state.get("jobs", {}):
        number += 1
    return f"{stem}-r{number}"


def relaunch(
    run_dir: Path,
    job_id: str,
    profile: dict[str, Any],
    prompt: str,
    label: str | None = None,
    wait: float = 0,
) -> dict[str, Any]:
    """Start a stopped job again on a corrected prompt, as a new job in the same worktree."""
    state = bdlib.read_state(run_dir)
    source = state["jobs"].get(job_id)
    if source is None:
        raise BurndownError(f"no job {job_id}")
    if source.get("state") in bdlib.LIVE_JOB_STATES:
        raise BurndownError(f"{job_id} is still running; `dispatch.py stop` it first")
    if source.get("relaunched_to"):
        raise BurndownError(f"{job_id} was already relaunched as {source['relaunched_to']}")
    # A `cmd` job keeps its own argv after capped.sh and the cap.
    extra = list(source.get("argv", [])[2:]) if source.get("cli") == "cmd" else None
    args = argparse.Namespace(
        kind=source["kind"],
        cli=source["cli"],
        group=source.get("group"),
        label=label or relaunch_label(state, job_id),
        model=source.get("model"),
        effort=source.get("effort"),
        worktree=source["worktree"],
        prompt=prompt,
        output=None,
        typical=source.get("typical_min"),
        probe=(source.get("watch") or [None])[0],
        ref=source.get("refs", []),
        resume_from=None,
        stale_ok=True,
        base_ref="origin/main",
        wait=wait,
        extra=extra,
    )
    job = launch(run_dir, args, profile)
    with bdlib.update_state(run_dir) as fresh:
        fresh["jobs"][job_id]["relaunched_to"] = args.label
        bdlib.append_event_unlocked(
            run_dir, "relaunch", job=job_id, to=args.label, worktree=source["worktree"]
        )
    return job


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("admit", help="say whether a job of this kind may start now")
    p.add_argument("run_dir")
    p.add_argument("--kind", choices=KINDS, required=True)
    p.add_argument("--cli", choices=CLIS, default="codex")
    p.add_argument("--worktree")
    p = sub.add_parser("launch", help="admit and start a job")
    p.add_argument("run_dir")
    p.add_argument("--kind", choices=KINDS, required=True)
    p.add_argument("--cli", choices=CLIS, required=True)
    p.add_argument("--label", required=True, help="unique job id, such as build-g3 or lens-g3-a")
    p.add_argument("--group")
    p.add_argument("--model")
    p.add_argument("--effort")
    p.add_argument("--worktree", required=True)
    p.add_argument("--prompt")
    p.add_argument("--output")
    p.add_argument("--typical", type=float, help="typical minutes; the cap is twice this")
    p.add_argument("--probe", help="a lens probe directory the supervisor watches")
    p.add_argument("--ref", action="append", default=[], help="another path this job reads")
    p.add_argument("--resume-from", help="a finished Codex job whose session a fix round resumes")
    p.add_argument("--base-ref", default="origin/main")
    p.add_argument("--stale-ok", action="store_true")
    p.add_argument("--wait", type=float, default=0, help="seconds to wait for admission")
    p = sub.add_parser("reroute", help="relaunch a content-filtered job on Claude")
    p.add_argument("run_dir")
    p.add_argument("job")
    p.add_argument("--model", default="opus")
    p.add_argument("--effort", default="high")
    p = sub.add_parser("stop", help="stop a running job and record why; keeps its worktree")
    p.add_argument("run_dir")
    p.add_argument("job")
    p.add_argument("--reason", required=True)
    p = sub.add_parser("relaunch", help="restart a stopped job on a new prompt, same worktree")
    p.add_argument("run_dir")
    p.add_argument("job")
    p.add_argument("--prompt", required=True, help="the corrected prompt file")
    p.add_argument("--label", help="the new job's id; default <job>-r1, then -r2")
    p.add_argument("--wait", type=float, default=0, help="seconds to wait for admission")
    return parser


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    # A `cmd` job's own argv follows `--`; argparse cannot hold it after a positional.
    extra: list[str] = []
    if "--" in raw:
        split = raw.index("--")
        raw, extra = raw[:split], raw[split + 1 :]
    args = build_parser().parse_args(raw)
    args.extra = extra
    try:
        run_dir = bdlib.run_path(args.run_dir)
        profile = bdlib.load_profile()
        if args.command == "admit":
            now = time.time()
            decision = admit(
                bdlib.read_state(run_dir),
                bdlib.system_reading(),
                profile,
                args.kind,
                args.cli,
                absolute(args.worktree) if args.worktree else None,
                last_swap(run_dir, now),
            )
            word = "ADMIT" if decision.ok else "REFUSE"
            print(f"{word} weight={decision.weight:g} " + "; ".join(decision.reasons))
            return 0 if decision.ok else REFUSED
        if args.command == "launch":
            job = launch(run_dir, args, profile)
            print(f"{job['id']} pid={job['pid']} cap={job['cap_s']}s log={job['log']}")
        elif args.command == "reroute":
            job = reroute(run_dir, args.job, profile, args.model, args.effort)
            print(f"{job['id']} pid={job['pid']} log={job['log']}")
        elif args.command == "stop":
            job = stop(run_dir, args.job, args.reason)
            print(f"{job['id']} stopped; worktree kept: {job['worktree']}")
        elif args.command == "relaunch":
            job = relaunch(run_dir, args.job, profile, args.prompt, args.label, args.wait)
            print(f"{job['id']} pid={job['pid']} log={job['log']} worktree={job['worktree']}")
    except BurndownError as error:
        print(f"dispatch: {error}", file=sys.stderr)
        return REFUSED if str(error).startswith("not admitted") else 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
