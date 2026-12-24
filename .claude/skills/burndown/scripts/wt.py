#!/usr/bin/env python3
"""Create and remove a run's worktrees safely, sweep their processes, census leftovers, tear down.

`new` creates a worktree, installs the frontend dependencies so the commit guard can run, and
records the branch, worktree and base on its group. `remove` refuses a worktree that holds
modified, untracked or ignored files that are not rebuildable, commits no remote holds (unless its
pull request merged), an open pull request or one whose state cannot be read, a live process
working inside it, or a job or review that still reads it. `--salvage` copies the untracked and
ignored files out first. `sweep` stops only processes this run started. Batch removals are
throttled, because deleting many large trees at once starts the indexer on every file.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import bdlib
from bdlib import BurndownError

if TYPE_CHECKING:
    from collections.abc import Callable

# Ignored paths a build or an install recreates; anything else ignored may be someone's work.
REBUILDABLE = (
    "node_modules",
    "__pycache__",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
    ".venv",
    "storybook-static",
    "coverage",
    "htmlcov",
    "test-results",
    "playwright-report",
    ".DS_Store",
)
REBUILDABLE_SUFFIXES = (".pyc", ".tsbuildinfo")
UNKNOWN = "UNKNOWN"
ORPHAN_AGE_S = 3600
ORPHAN_PATTERNS = (
    "python3",
    "node",
    "codex exec",
    "agy",
    "server.py",
    "vitest",
    "pnpm",
    "run_tests",
)


def _run(
    argv: list[str], cwd: Path | None = None, timeout: float = 60
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False
    )


def pr_state(repo: Path, branch: str) -> str | None:
    """OPEN, MERGED or CLOSED; None when the branch has no PR; UNKNOWN when it cannot be read."""
    if not branch:
        return None
    gh = shutil.which("gh")
    if not gh:
        return UNKNOWN
    try:
        done = _run([gh, "pr", "view", branch, "--json", "state", "--jq", ".state"], cwd=repo)
    except (OSError, subprocess.SubprocessError):
        return UNKNOWN
    if done.returncode == 0:
        return done.stdout.strip() or UNKNOWN
    return None if "no pull requests found" in done.stderr.lower() else UNKNOWN


def rebuildable(relative: str) -> bool:
    parts = Path(relative.rstrip("/")).parts
    return any(part in REBUILDABLE for part in parts) or relative.endswith(REBUILDABLE_SUFFIXES)


def ignored_to_keep(worktree: Path) -> list[str]:
    """Ignored files and directories that no build recreates (screenshots, env files, notes)."""
    status = bdlib.git(worktree, "status", "--porcelain", "--ignored", "--untracked-files=normal")
    return [
        line[3:]
        for line in status.splitlines()
        if line.startswith("!!") and not rebuildable(line[3:])
    ]


def process_cwds() -> dict[int, str]:
    lsof = shutil.which("lsof")
    if not lsof:
        return {}
    done = _run([lsof, "-nP", "-d", "cwd", "-Fpn"], timeout=60)
    cwds: dict[int, str] = {}
    pid = None
    for line in done.stdout.splitlines():
        if line.startswith("p") and line[1:].isdigit():
            pid = int(line[1:])
        elif line.startswith("n") and pid is not None:
            cwds[pid] = line[1:]
    return cwds


def inside(path: str, root: Path) -> bool:
    with contextlib.suppress(ValueError, OSError):
        Path(path).resolve().relative_to(root)
        return True
    return False


def processes_using(
    root: Path, table: dict[int, bdlib.Proc], cwds: dict[int, str]
) -> list[bdlib.Proc]:
    me = {os.getpid(), os.getppid()}
    found = []
    text = str(root)
    for proc in table.values():
        if proc.pid in me:
            continue
        names = text in proc.command and any(
            proc.command[i + len(text) : i + len(text) + 1] in ("", "/", " ", '"', "'")
            for i in [proc.command.find(text)]
        )
        if names or (proc.pid in cwds and inside(cwds[proc.pid], root)):
            found.append(proc)
    return found


def _landed_review(worktree: Path, state: dict[str, Any] | None) -> bool:
    """Whether every job that used this checkout ended with work that landed.

    A squash merge leaves a reviewed head on no remote. A lens's base checkout sits in its probe
    directory, which the job records in `watch`; in a stack that base is the layer below, squashed
    too. One job that did not land is enough to keep the checkout: groups can share a worktree.
    """
    landed = False
    for job in (state or {}).get("jobs", {}).values():
        probed = any(inside(str(worktree), Path(probe).resolve()) for probe in job.get("watch", []))
        if job.get("worktree") != str(worktree) and not probed:
            continue
        group = (state or {}).get("groups", {}).get(job.get("group") or "", {})
        after = group.get("stage") in ("LANDED", "RECONCILED", "VERIFY", "CLOSEOUT")
        # `landed_at` keeps the first landing, so a job of a reopened group starts after it.
        if (
            job.get("state") in bdlib.LIVE_JOB_STATES
            or not after
            or float(job.get("started_at") or 0) >= float(group.get("landed_at") or 0)
        ):
            return False
        landed = True
    return landed


def removal_refusals(
    worktree: Path,
    state: dict[str, Any] | None,
    *,
    salvage: bool,
    pr_lookup: Callable[[Path, str], str | None] = pr_state,
    users: Callable[[Path], list[bdlib.Proc]] | None = None,
) -> list[str]:
    reasons: list[str] = []
    if not (worktree / ".git").exists():
        return [f"{worktree} is not a git worktree"]
    top = Path(bdlib.git(worktree, "rev-parse", "--show-toplevel").strip()).resolve()
    if top != worktree:
        return [f"{worktree} is not a worktree root (its root is {top})"]
    if (worktree / ".git").is_dir():
        return [f"{worktree} is a main checkout, not a linked worktree"]
    status = bdlib.git(worktree, "status", "--porcelain", "--untracked-files=all").splitlines()
    tracked = [line for line in status if not line.startswith("??")]
    untracked = [line[3:] for line in status if line.startswith("??")]
    if tracked:
        reasons.append(f"{len(tracked)} modified tracked files; commit or discard them by hand")
    if untracked and not salvage:
        reasons.append(
            f"{len(untracked)} untracked files; pass --salvage DIR to copy them out first"
        )
    kept = ignored_to_keep(worktree)
    if kept and not salvage:
        listed = ", ".join(kept[:5]) + (" ..." if len(kept) > 5 else "")
        reasons.append(
            f"{len(kept)} ignored paths no build recreates ({listed}); "
            "pass --salvage DIR to copy them out first"
        )
    branch = bdlib.git(worktree, "symbolic-ref", "--quiet", "--short", "HEAD", check=False).strip()
    unpushed = bdlib.git(worktree, "rev-list", "HEAD", "--not", "--remotes").split()
    state_of_pr = pr_lookup(worktree, branch) if branch else None
    if state_of_pr == UNKNOWN:
        reasons.append(f"cannot read the pull request state for {branch}; check gh, then retry")
    elif unpushed and state_of_pr != "MERGED" and (branch or not _landed_review(worktree, state)):
        where = f"branch {branch}" if branch else "a detached HEAD"
        reasons.append(
            f"{len(unpushed)} commits on {where} are on no remote and no merged pull request"
        )
    if state_of_pr == "OPEN":
        reasons.append(f"pull request for {branch} is still open")
    live = (users or default_users)(worktree)
    # Pid and name only: a command line can carry a token.
    reasons += [f"live process {p.pid} ({p.name}) uses it" for p in live]
    if state:
        target = str(worktree)
        for job_id, job in state.get("jobs", {}).items():
            paths = [job.get("worktree"), *job.get("refs", []), *job.get("watch", [])]
            uses = any(p and (p == target or inside(p, worktree)) for p in paths)
            if not uses:
                continue
            if job.get("state") in bdlib.LIVE_JOB_STATES:
                reasons.append(f"job {job_id} is running in it")
            elif job.get("kind") == "lens":
                group = state.get("groups", {}).get(job.get("group") or "", {})
                if group.get("stage") in ("REVIEW", "FIX"):
                    reasons.append(
                        f"{job.get('group')} is still in {group['stage']}; its findings may need "
                        f"this checkout to reproduce (lens {job_id})"
                    )
    return reasons


def default_users(worktree: Path) -> list[bdlib.Proc]:
    return processes_using(worktree, bdlib.process_table(), process_cwds())


def salvage_untracked(worktree: Path, destination: Path) -> list[str]:
    """Copy untracked files, and ignored paths no build recreates, out of the worktree."""
    status = bdlib.git(worktree, "status", "--porcelain", "--untracked-files=all").splitlines()
    relatives = [line[3:] for line in status if line.startswith("??")]
    relatives += ignored_to_keep(worktree)
    copied = []
    for relative in relatives:
        source = worktree / relative.rstrip("/")
        target = destination / worktree.name / relative.rstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            shutil.copytree(source, target, symlinks=True, dirs_exist_ok=True)
        elif source.exists() or source.is_symlink():
            shutil.copy2(source, target, follow_symlinks=False)
        copied.append(relative)
    return copied


def remove(run_dir: Path | None, worktree: Path, salvage: Path | None) -> list[str]:
    state = bdlib.read_state(run_dir) if run_dir else None
    # Looked up here, not bound as a default, so a test can stand in for `gh`.
    reasons = removal_refusals(worktree, state, salvage=salvage is not None, pr_lookup=pr_state)
    if reasons:
        return reasons
    common = Path(bdlib.git(worktree, "rev-parse", "--git-common-dir").strip())
    repo = common if common.is_absolute() else worktree / common
    copied = salvage_untracked(worktree, salvage) if salvage else []
    argv = ["worktree", "remove", str(worktree)]
    if copied:
        argv.insert(2, "--force")
    bdlib.git(repo.parent, *argv)
    if run_dir:
        bdlib.ledger(run_dir, "removed", "worktree", str(worktree), salvaged=len(copied))
        bdlib.append_event(run_dir, "worktree_removed", path=str(worktree), salvaged=len(copied))
    return []


def main_repository(start: Path) -> Path:
    """The main checkout of the repository `start` is in, from any worktree or subdirectory."""
    common = Path(bdlib.git(start, "rev-parse", "--git-common-dir").strip())
    common = common if common.is_absolute() else start / common
    return common.resolve().parent


def new(run_dir: Path, args: argparse.Namespace) -> Path:
    # Git runs in the caller's checkout, so a base such as HEAD keeps its meaning. The worktree
    # goes under the main one: under the caller's, `new` nested them inside each other.
    repo = Path(bdlib.git(Path(args.repo), "rev-parse", "--show-toplevel").strip())
    root = Path(args.root) if args.root else main_repository(repo) / ".claude" / "worktrees"
    path = (root / args.name).resolve()
    if path.exists():
        raise BurndownError(f"{path} already exists")
    if args.detach:
        bdlib.git(repo, "worktree", "add", "--detach", str(path), args.base)
    else:
        if not args.branch:
            raise BurndownError("a building worktree needs --branch; a review one needs --detach")
        bdlib.git(repo, "worktree", "add", "-b", args.branch, str(path), args.base)
        bdlib.ledger(run_dir, "created", "branch", args.branch, worktree=str(path))
    bdlib.ledger(run_dir, "created", "worktree", str(path), branch=args.branch, base=args.base)
    if getattr(args, "group", None):
        with bdlib.update_state(run_dir) as state:
            group = state["groups"].setdefault(args.group, {"stage": "PLAN"})
            if args.detach:
                group.setdefault("review_worktrees", []).append(str(path))
            else:
                group.update({"branch": args.branch, "worktree": str(path), "base": args.base})
    install = args.install if args.install is not None else not args.detach
    if install and (path / "package.json").is_file():
        pnpm = shutil.which("pnpm")
        if not pnpm:
            raise BurndownError("pnpm is not on PATH; the commit guard needs node_modules")
        done = _run(
            [pnpm, "install", "--frozen-lockfile", "--ignore-scripts"], cwd=path, timeout=600
        )
        if done.returncode != 0:
            raise BurndownError(f"pnpm install failed in {path}: {done.stderr.strip()[-300:]}")
    bdlib.append_event(
        run_dir, "worktree_created", path=str(path), branch=args.branch, base=args.base
    )
    return Path(path)


def run_processes(run_dir: Path, table: dict[int, bdlib.Proc]) -> set[int]:
    """Pids this run started: its ledger processes' trees and whatever carries its run marker."""
    pids = bdlib.run_marked_pids(run_dir)
    for item in bdlib.ledger_open_items(run_dir):
        if item.get("kind") == "pid" and str(item.get("id", "")).isdigit():
            tree = bdlib.job_tree(table, int(item["id"]), item.get("start"))
            pids.update(proc.pid for proc in tree)
    return pids


def owned_worktree(run_dir: Path, worktree: Path) -> bool:
    return any(
        item.get("kind") == "worktree" and Path(str(item.get("id"))).resolve() == worktree
        for item in bdlib.ledger_open_items(run_dir)
    )


def sweep(run_dir: Path, worktree: Path, dry_run: bool) -> list[bdlib.Proc]:
    """Stop processes inside a run worktree, but only ones this run started."""
    if not owned_worktree(run_dir, worktree):
        raise BurndownError(f"{worktree} is not a worktree this run created; sweep refuses")
    table = bdlib.process_table()
    ours = run_processes(run_dir, table)
    users = processes_using(worktree, table, process_cwds())
    procs = [p for p in users if p.pid in ours]
    for proc in users:
        if proc.pid not in ours:
            print(f"leaving {proc.pid} {proc.name}: this run did not start it")
    for proc in procs:
        if dry_run:
            print(f"would stop {proc.pid} {proc.name}")
        elif bdlib.same_process(proc.pid, proc.start):
            print(f"stopping {proc.pid} {proc.name}")
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(proc.pid, signal.SIGTERM)
    return procs


def census(repo: Path, run_dir: Path | None) -> dict[str, list[dict[str, Any]]]:
    owned = set()
    if run_dir:
        owned = {str(row.get("id")) for row in bdlib.read_jsonl(run_dir / bdlib.LEDGER)}
    worktrees = []
    listing = bdlib.git(repo, "worktree", "list", "--porcelain")
    for block in listing.split("\n\n"):
        fields = dict(line.split(" ", 1) for line in block.splitlines() if " " in line)
        path = fields.get("worktree", "")
        if "/.claude/worktrees/" not in path or path in owned:
            continue
        status = bdlib.git(
            Path(path), "status", "--porcelain", "--untracked-files=all", check=False
        )
        worktrees.append(
            {
                "path": path,
                "branch": fields.get("branch", "detached").removeprefix("refs/heads/"),
                "dirty": sum(1 for line in status.splitlines() if not line.startswith("??")),
                "untracked": sum(1 for line in status.splitlines() if line.startswith("??")),
            }
        )
    table = bdlib.process_table()
    marked = bdlib.run_marked_pids(run_dir) if run_dir else set()
    now = time.time()
    orphans = []
    for proc in table.values():
        if proc.ppid != 1 or not any(p in proc.command for p in ORPHAN_PATTERNS):
            continue
        began = bdlib.start_epoch(proc.start)
        if began is None or now - began < ORPHAN_AGE_S:
            continue
        # Only what a burndown made: a process in a burndown worktree or carrying a run marker.
        # The owner's dashboard and the plugin's daemons run from elsewhere and are never listed.
        if "/.claude/worktrees/" not in proc.command and proc.pid not in marked:
            continue
        orphans.append(
            {"pid": proc.pid, "name": proc.name, "cpu_s": proc.cpu_s, "start": proc.start}
        )
    return {"worktrees": worktrees, "orphans": orphans}


def teardown(run_dir: Path) -> list[str]:
    report = []
    items = bdlib.ledger_open_items(run_dir)
    for item in [i for i in items if i.get("kind") == "pid"]:
        pid, start = int(item["id"]), item.get("start")
        if bdlib.same_process(pid, start):
            table = bdlib.process_table()
            bdlib.stop_tree(bdlib.job_tree(table, pid, start))
            report.append(f"stopped pid {pid} ({item.get('job')})")
        bdlib.ledger(run_dir, "removed", "pid", str(pid), job=item.get("job"))
    for item in [i for i in items if i.get("kind") == "worktree"]:
        path = Path(str(item["id"]))
        if not path.exists():
            bdlib.ledger(run_dir, "removed", "worktree", str(path), note="already gone")
            continue
        reasons = remove(run_dir, path, None)
        report.append(f"kept {path}: " + "; ".join(reasons) if reasons else f"removed {path}")
    report.extend(
        f"branch {i['id']}: delete it only when its pull request shows MERGED"
        for i in items
        if i.get("kind") == "branch"
    )
    report.extend(
        f"{i.get('kind')} {i.get('id')}: check and stop by hand"
        for i in items
        if i.get("kind") not in ("pid", "worktree", "branch")
    )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("new")
    p.add_argument("run_dir")
    p.add_argument("name")
    p.add_argument("--repo", default=".")
    p.add_argument("--root", help="parent directory; default <repo>/.claude/worktrees")
    p.add_argument("--branch")
    p.add_argument("--base", default="origin/main")
    p.add_argument("--detach", action="store_true", help="a review checkout at --base")
    p.add_argument("--install", action=argparse.BooleanOptionalAction, default=None)
    p.add_argument("--group", help="record the branch, worktree and base on this group")
    p = sub.add_parser("remove")
    p.add_argument("paths", nargs="+")
    p.add_argument("--run-dir")
    p.add_argument("--salvage", help="copy untracked files here before removing")
    p.add_argument("--pause", type=float, default=20.0, help="seconds between removals")
    p = sub.add_parser("sweep")
    p.add_argument("run_dir")
    p.add_argument("worktree")
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("census")
    p.add_argument("--repo", default=".")
    p.add_argument("--run-dir")
    p = sub.add_parser("teardown")
    p.add_argument("run_dir")
    args = parser.parse_args(argv)
    try:
        if args.command == "new":
            print(new(bdlib.run_path(args.run_dir), args))
        elif args.command == "remove":
            run_dir = bdlib.run_path(args.run_dir) if args.run_dir else None
            failed = 0
            for index, raw in enumerate(args.paths):
                if index:
                    time.sleep(args.pause)
                reasons = remove(
                    run_dir, Path(raw).resolve(), Path(args.salvage) if args.salvage else None
                )
                for reason in reasons:
                    print(f"REFUSE {raw}: {reason}")
                if reasons:
                    failed += 1
                else:
                    print(f"removed {raw}")
            return 1 if failed else 0
        elif args.command == "sweep":
            sweep(bdlib.run_path(args.run_dir), Path(args.worktree).resolve(), args.dry_run)
        elif args.command == "census":
            run_dir = bdlib.run_path(args.run_dir) if args.run_dir else None
            print(json.dumps(census(Path(args.repo).resolve(), run_dir), indent=1))
        elif args.command == "teardown":
            for line in teardown(bdlib.run_path(args.run_dir)):
                print(line)
    except BurndownError as error:
        print(f"wt: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
