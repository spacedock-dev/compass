#!/usr/bin/env python3
"""Watch one pull request through CI and the merge queue, and arm the merge only when it is safe.

It never arms at creation: it arms (`gh pr merge --squash --match-head-commit`) only once every
check on the current head has completed green, every completed job's log was read, no test passed
only on retry in a module the branch touches, every other retried test has a ledger row, and, when
the branch can behave differently on macOS, a macOS job ran and passed on this head (the merge queue
runs no macOS leg; a skipped one is not a pass). It never arms a draft; it keeps watching until
the PR is ready. Whenever the head is not safe to arm (running,
red or held), it turns off auto-merge armed by hand. Only a required check's failure is red; any
other failed check is reported as a note and never holds the merge. A red head counts toward the
stop rule once per failing run, however often it is polled. Each step records the PR and its head
on the group.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import bdlib
from bdlib import BurndownError
from check_handback import module_names

FAILED = {
    "FAILURE",
    "ERROR",
    "CANCELLED",
    "TIMED_OUT",
    "ACTION_REQUIRED",
    "STARTUP_FAILURE",
    "STALE",
}
PASSED = {"SUCCESS", "NEUTRAL", "SKIPPED"}
UNREADABLE = "(log unavailable"
LIST_LIMIT = 20
RETRY_RE = re.compile(r"FLAKY-RETRY-PASSED:\s*(\S+)")
FAIL_RE = re.compile(r"\b(?:FAIL|ERROR): \S+ \(([\w.]+)\)")
JOB_RE = re.compile(r"/actions/runs/\d+/job/(\d+)")
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def gh(*args: str, timeout: float = 120, ok: tuple[int, ...] = (0,)) -> str:
    executable = shutil.which("gh")
    if not executable:
        raise BurndownError("gh is not on PATH")
    done = subprocess.run(
        [executable, *args], capture_output=True, text=True, timeout=timeout, check=False
    )
    if done.returncode not in ok:
        raise BurndownError(f"gh {' '.join(args[:3])} failed: {done.stderr.strip()[:300]}")
    return done.stdout


def parse_log(text: str) -> tuple[list[str], list[str]]:
    """Test ids that passed only on retry, and test ids that failed, from a job log."""
    retried = sorted(set(RETRY_RE.findall(text)))
    failed = sorted(set(FAIL_RE.findall(text)))
    return retried, failed


def module_of(test_id: str) -> str:
    """The test module of a unittest id: the last part starting `test_` before the class."""
    parts = test_id.split(".")
    modules = [p for p in parts[:-1] if p.startswith("test_")]
    return modules[-1] if modules else parts[0]


@dataclass
class Assessment:
    complete: bool
    armable: bool = False
    red: bool = False
    failed_jobs: list[str] = field(default_factory=list)
    failed_tests: list[str] = field(default_factory=list)
    retry_touched: list[str] = field(default_factory=list)
    retry_unrecorded: list[str] = field(default_factory=list)
    unread_logs: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    # Failed checks the branch rules do not require: reported, never red, never a blocker.
    nonblocking_failed: list[str] = field(default_factory=list)
    # One identity per check run behind the red, so a run polled twice is counted once.
    red_keys: list[str] = field(default_factory=list)


def check_name(item: dict[str, Any]) -> str:
    return str(item.get("name") or item.get("context") or "check")


def run_key(item: dict[str, Any]) -> str:
    """A check run's identity: its job id, which a re-run replaces, else name and time."""
    url = str(item.get("detailsUrl") or item.get("targetUrl") or "")
    match = JOB_RE.search(url)
    if match:
        return match.group(1)
    when = item.get("completedAt") or item.get("startedAt") or item.get("createdAt") or url
    return f"{check_name(item)}@{when}"


def check_state(item: dict[str, Any]) -> tuple[bool, str]:
    """Whether a rollup item has completed, and its conclusion."""
    if item.get("__typename") == "StatusContext" or "context" in item:
        state = str(item.get("state") or "")
        return state not in ("PENDING", "EXPECTED", ""), state
    status = str(item.get("status") or "")
    return status == "COMPLETED", str(item.get("conclusion") or "")


def assess(
    rollup: list[dict[str, Any]],
    logs: dict[str, str],
    touched: list[str],
    ledger_text: str,
    *,
    macos_required: bool,
    required: set[str] | None = None,
) -> Assessment:
    """`required` names the checks the branch rules require; None, when unknown, counts all."""
    states = [check_state(item) for item in rollup]
    if not rollup or not all(done for done, _ in states):
        return Assessment(complete=False, blockers=["checks still running on this head"])
    result = Assessment(complete=True)
    for item, (_, conclusion) in zip(rollup, states, strict=True):
        name = check_name(item)
        if conclusion not in FAILED:
            continue
        # #1295, 2026-12-05: a non-required audit job failing on a pre-existing advisory raised
        # the red-twice stop while every required check was green.
        if required is None or name in required:
            result.failed_jobs.append(name)
            result.red_keys.append(run_key(item))
        else:
            result.nonblocking_failed.append(name)
    names = module_names(touched)
    # Every job that ran must have its log read: a retry-pass hides in any suite job's log.
    for item, (_, conclusion) in zip(rollup, states, strict=True):
        name = str(item.get("name") or item.get("context") or "check")
        ran = conclusion != "SKIPPED" and JOB_RE.search(str(item.get("detailsUrl") or ""))
        text = logs.get(name)
        if ran and (text is None or text.startswith(UNREADABLE)):
            result.unread_logs.append(name)
    keys = {check_name(item): run_key(item) for item in rollup}
    for log_name, text in logs.items():
        if text.startswith(UNREADABLE):
            continue
        retried, failed = parse_log(text)
        result.failed_tests += failed
        for test_id in retried:
            if module_of(test_id) in names:
                result.retry_touched.append(test_id)
                result.red_keys.append(keys.get(log_name, log_name))
            elif test_id.split(".")[-1] not in ledger_text:
                result.retry_unrecorded.append(test_id)
    result.failed_tests = sorted(set(result.failed_tests))
    result.retry_touched = sorted(set(result.retry_touched))
    result.retry_unrecorded = sorted(set(result.retry_unrecorded))
    result.red_keys = sorted(set(result.red_keys))
    if result.failed_jobs:
        result.red = True
        result.blockers.append("failed: " + ", ".join(result.failed_jobs))
    if result.retry_touched:
        result.red = True
        result.blockers.append(
            "passed only on retry in a touched module: " + ", ".join(result.retry_touched)
        )
    if result.retry_unrecorded:
        result.blockers.append(
            "record these flakes in the ledger first: " + ", ".join(result.retry_unrecorded)
        )
    if result.unread_logs:
        result.blockers.append(
            "logs not read, so a retry-pass cannot be ruled out: " + ", ".join(result.unread_logs)
        )
    if macos_required:
        mac = [
            conclusion
            for item, (_, conclusion) in zip(rollup, states, strict=True)
            if "macos" in str(item.get("name") or "").lower()
        ]
        # A job its lane skipped ran nothing; the ones that ran must pass, and one must have.
        mac_ran = [c for c in mac if c != "SKIPPED"]
        if not mac_ran or any(c not in ("SUCCESS", "NEUTRAL") for c in mac_ran):
            result.blockers.append(
                "the branch needs a green macOS job on this head; the queue runs none"
            )
    result.armable = not result.blockers
    return result


SNAPSHOT_QUERY = """
query($owner: String!, $repo: String!, $pr: Int!) {
  repository(owner: $owner, name: $repo) {
    pullRequest(number: $pr) {
      state isDraft mergeStateStatus headRefOid autoMergeRequest { enabledAt }
      mergeQueueEntry { state }
    }
  }
}"""


def snapshot(repo: str, pr: int) -> dict[str, Any]:
    owner, name = repo.split("/", 1)
    raw = gh(
        "api",
        "graphql",
        "-f",
        f"query={SNAPSHOT_QUERY}",
        "-f",
        f"owner={owner}",
        "-f",
        f"repo={name}",
        "-F",
        f"pr={pr}",
    )
    data = json.loads(raw)["data"]["repository"]["pullRequest"]
    if not isinstance(data, dict):
        raise BurndownError(f"no pull request {repo}#{pr}")
    return data


def rollup_for(repo: str, pr: int) -> tuple[str, list[dict[str, Any]]]:
    raw = gh("pr", "view", str(pr), "-R", repo, "--json", "headRefOid,statusCheckRollup")
    data = json.loads(raw)
    return str(data.get("headRefOid")), list(data.get("statusCheckRollup") or [])


def required_checks(repo: str, pr: int) -> set[str] | None:
    """Names of the checks the branch rules require, or None when they cannot be read."""
    try:
        # Exit 1 (a check failed) and 8 (one is pending) still print the JSON.
        raw = gh("pr", "checks", str(pr), "-R", repo, "--required", "--json", "name", ok=(0, 1, 8))
        rows = json.loads(raw)
    except (BurndownError, ValueError):
        return None
    names = {str(r["name"]) for r in rows if isinstance(r, dict) and r.get("name")}
    return names or None


def job_logs(repo: str, rollup: list[dict[str, Any]]) -> dict[str, str]:
    """The log of every job that ran; a download that fails is marked, never read as clean."""
    logs = {}
    for item in rollup:
        name = str(item.get("name") or "")
        match = JOB_RE.search(str(item.get("detailsUrl") or ""))
        _, conclusion = check_state(item)
        if match and conclusion != "SKIPPED":
            try:
                # Job logs carry ANSI colour. gh 2.105 refuses to print them without this flag,
                # and a colour code would otherwise end up inside a parsed test id.
                raw = gh(
                    "api",
                    "--allow-escape-sequences",
                    f"repos/{repo}/actions/jobs/{match.group(1)}/logs",
                    timeout=300,
                )
                logs[name] = ANSI_RE.sub("", raw)
            except BurndownError as error:
                logs[name] = f"{UNREADABLE}: {error})"
    return logs


def platform_required(repo_dir: Path, touched: list[str]) -> bool:
    script = repo_dir / "scripts" / "ci_scope.py"
    if not script.is_file() or not touched:
        return False
    done = subprocess.run(
        [sys.executable, str(script), "--paths", *touched],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    return "platform=true" in done.stdout.splitlines()


class Watcher:
    def __init__(self, args: argparse.Namespace, profile: dict[str, Any]) -> None:
        self.args = args
        self.profile = profile
        self.run_dir = bdlib.run_path(args.run_dir) if args.run_dir else None
        self.assessed: dict[str, Assessment] = {}
        self.dirty: tuple[str, int] = ("", 0)
        self.queued = False

    def emit(self, etype: str, **fields: object) -> None:
        print(f"{etype} {json.dumps(fields, sort_keys=True)}", flush=True)
        if self.run_dir:
            bdlib.append_event(
                self.run_dir, etype, pr=self.args.pr, group=self.args.group, **fields
            )

    def count_red(self, head: str, keys: list[str]) -> int:
        """Count a red once per new failing run: a relaunched watcher re-reads the same runs."""
        if not (self.run_dir and self.args.group):
            return 0
        with bdlib.update_state(self.run_dir) as state:
            group = state["groups"].setdefault(self.args.group, {"stage": "PLAN"})
            reds = group.setdefault("ci_red", {})
            seen = group.setdefault("ci_red_runs", {}).setdefault(head, [])
            fresh = [key for key in keys if key not in seen]
            if fresh or not keys:
                reds[head] = int(reds.get(head, 0)) + 1
                seen.extend(fresh)
            return int(reds.get(head, 0))

    def record(self, head: str) -> None:
        """Keep the PR and its head on the group, so a resumed coordinator has them."""
        if not (self.run_dir and self.args.group):
            return
        with bdlib.update_state(self.run_dir) as state:
            group = state["groups"].setdefault(self.args.group, {"stage": "PLAN"})
            group["pr"] = self.args.pr
            group["head"] = head

    def disarm(self, snap: dict[str, Any], head: str, reason: str) -> None:
        if self.args.arm and snap.get("autoMergeRequest"):
            gh("pr", "merge", str(self.args.pr), "-R", self.args.repo, "--disable-auto")
            snap["autoMergeRequest"] = None
            self.emit("auto_merge_disarmed", head=head, reason=reason)

    def step(self) -> str | None:
        snap = snapshot(self.args.repo, self.args.pr)
        state, merge, head = snap["state"], snap["mergeStateStatus"], snap["headRefOid"]
        self.record(head)
        entry = (snap.get("mergeQueueEntry") or {}).get("state")
        if state in ("MERGED", "CLOSED"):
            self.emit(state.lower(), head=head)
            return str(state)
        if entry:
            self.queued = True
        elif self.queued:
            self.queued = False
            self.emit("ejected", head=head, merge_state=merge)
            return "EJECTED"
        if merge == "DIRTY" and not entry:
            count = self.dirty[1] + 1 if self.dirty[0] == head else 1
            self.dirty = (head, count)
            if count >= 2:
                self.emit("dirty", head=head)
                return "DIRTY"
        else:
            self.dirty = ("", 0)
        checked_head, rollup = rollup_for(self.args.repo, self.args.pr)
        if checked_head != head:
            return None
        result = self.assessed.get(head)
        if result is None or not result.complete:
            touched = gh(
                "pr", "diff", str(self.args.pr), "-R", self.args.repo, "--name-only"
            ).split()
            ledger = Path(self.args.ledger)
            ledger_text = ledger.read_text(encoding="utf-8") if ledger.is_file() else ""
            states = [check_state(item) for item in rollup]
            complete = bool(rollup) and all(done for done, _ in states)
            logs = job_logs(self.args.repo, rollup) if complete else {}
            required = required_checks(self.args.repo, self.args.pr) if complete else None
            result = assess(
                rollup,
                logs,
                touched,
                ledger_text,
                macos_required=platform_required(Path(self.args.repo_dir), touched),
                required=required,
            )
            self.assessed[head] = result
            if result.complete:
                fields = {
                    "head": head,
                    "failed_jobs": result.failed_jobs[:LIST_LIMIT],
                    "failed_tests": result.failed_tests[:LIST_LIMIT],
                    "retry_touched": result.retry_touched[:LIST_LIMIT],
                    "retry_unrecorded": result.retry_unrecorded[:LIST_LIMIT],
                    "unread_logs": result.unread_logs[:LIST_LIMIT],
                    "blockers": [b[:300] for b in result.blockers[:LIST_LIMIT]],
                }
                if result.nonblocking_failed:
                    fields["nonblocking_failed"] = result.nonblocking_failed[:LIST_LIMIT]
                if required is None:
                    fields["note"] = "required checks unreadable: every failed check counts"
                if not result.armable:
                    self.disarm(snap, head, "red" if result.red else "held")
                if result.red:
                    fields["red_count_on_head"] = self.count_red(head, result.red_keys)
                    self.emit("ci_red", **fields)
                    if int(fields["red_count_on_head"]) >= 2:
                        self.emit("stop_rule", rule="CI red twice on one head", head=head)
                    return "RED"
                self.emit("ci_green" if result.armable else "ci_held", **fields)
        if not result.armable:
            self.disarm(
                snap, head, "red" if result.red else "held" if result.complete else "running"
            )
        if (
            self.args.arm
            and result.armable
            and state == "OPEN"
            and not snap.get("isDraft")
            and not entry
            and not snap.get("autoMergeRequest")
        ):
            gh(
                "pr",
                "merge",
                str(self.args.pr),
                "-R",
                self.args.repo,
                "--squash",
                "--match-head-commit",
                head,
            )
            self.emit("armed", head=head)
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("repo", help="OWNER/REPO")
    parser.add_argument("pr", type=int)
    parser.add_argument("--run-dir")
    parser.add_argument("--group")
    parser.add_argument("--arm", action="store_true", help="enqueue once the head is safe")
    parser.add_argument("--repo-dir", default=".", help="checkout holding scripts/ci_scope.py")
    parser.add_argument("--ledger", default="docs/flaky-tests.md")
    parser.add_argument("--interval", type=float, default=60.0)
    parser.add_argument("--polls", type=int, default=240)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", args.repo):
        print("watch_pr: repo must be OWNER/REPO", file=sys.stderr)
        return 2
    try:
        watcher = Watcher(args, bdlib.load_profile())
        for poll in range(args.polls):
            if poll:
                time.sleep(args.interval)
            try:
                outcome = watcher.step()
            except BurndownError as error:
                print(f"watch_pr: {error}", file=sys.stderr)
                outcome = None
            if outcome or args.once:
                return {"MERGED": 0, None: 0}.get(outcome, 1)
        watcher.emit("timeout")
    except BurndownError as error:
        print(f"watch_pr: {error}", file=sys.stderr)
        return 2
    return 3


if __name__ == "__main__":
    sys.exit(main())
