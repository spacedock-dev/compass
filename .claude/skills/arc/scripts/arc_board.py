"""The arc's long-lived worktrees, and an isolated board served from one."""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from arc_git import PARTLY, Repo
from arc_record import ArcError, say

if TYPE_CHECKING:
    from collections.abc import Mapping

    from arc_compose import Composition, Part

OWNERS_PORT = 4553
PORTS = range(4800, 4900)
BUILD = (("pnpm", "install", "--frozen-lockfile", "--ignore-scripts"), ("pnpm", "build"))
SAMPLE = "sample-session/milestone-session.jsonl"
SAMPLE_HOME = ".claude/projects/-Users-dev-repos-acme-dashboard"
SAMPLE_ID = "c257dd68-f2eb-4148-ac10-abe643ffad7c"
# Every way a board reaches out: model calls, quota, release lookup, other sessions, the desktop.
OFF = [
    *("--no-observer-model", "--no-usage", "--no-update-check", "--no-reach", "--no-focus"),
    *("--quiet-hours", "00:00-23:59"),
]


class Tree:
    """One long-lived worktree of an arc, and a note beside its index of what was put in it."""

    def __init__(self, repo: Repo, arc: str, kind: str) -> None:
        self.repo, self.kind = repo, kind
        self.path = repo.home / ".claude" / "worktrees" / f"arc-{arc}-{kind}"

    def ensure(self, main: str) -> None:
        if not self.path.exists():
            self.repo.git("worktree", "add", "-q", "--detach", str(self.path), main)
            self.write(kind=self.kind)
        elif not self.note:
            # Someone's own work may be in it, and filling it would overwrite that in silence.
            raise ArcError(
                f"{self.path} is there and arc.py did not make it, so it is left alone. Move it, "
                "then run this again",
                1,
            )

    @property
    def note(self) -> dict[str, Any]:
        with contextlib.suppress(ArcError):
            return read_note(self._file())
        return {}

    def write(self, **values: object) -> None:
        file = self._file()
        file.write_text(json.dumps({**read_note(file), **values}), encoding="utf-8")

    def _file(self) -> Path:
        return Path(self.repo.git("rev-parse", "--absolute-git-dir", cwd=self.path)) / "arc.json"

    def holds(self, done: Composition) -> bool:
        """Is this composition, of these very tips, what was put here?"""
        note = self.note
        return (note.get("composed"), note.get("main"), note.get("parts")) == (
            done.tree, done.main, plain(done.parts),
        )  # fmt: skip

    def hand_edits(self) -> list[str]:
        """Paths, derived parts aside, that differ from what was composed here."""
        note = self.note
        if not note.get("composed"):
            return []
        now = self.repo.normal(self.repo.snapshot(self.path), note["main"])
        return self.repo.names(note["composed"], now)

    def fill(self, done: Composition) -> None:
        """Put the composition in the worktree; derived work already written for it stays."""
        edits = self.hand_edits()
        if edits:
            raise ArcError(
                f"{self.path} was edited by hand: {', '.join(edits)}. It is built from the intents "
                "and never edited. Move the edit to its intent's line, undo it here, and run again",
                1,
            )
        note = self.note
        if (note.get("composed"), note.get("main")) != (done.tree, done.main):
            if note.get("composed") and set(PARTLY) & set(
                self.repo.names(note["composed"], self.repo.snapshot(self.path))
            ):
                say("Derived work written by hand for the earlier candidate was cleared.")
            # Empty until it is filled, so that a run cut short is not read as a hand edit.
            self.write(composed="")
            self.repo.git("update-ref", "--no-deref", "HEAD", done.main, cwd=self.path)
            self.repo.git("read-tree", "--reset", "-u", done.tree, cwd=self.path)
        self.write(composed=done.tree, main=done.main, parts=plain(done.parts))

    def build(self) -> None:
        for command in BUILD:
            code, text = attempt(command, self.path)
            if code:
                raise ArcError(f"`{' '.join(command)}` failed in {self.path}:\n{text[-1500:]}")


def read_note(file: Path) -> dict[str, Any]:
    with contextlib.suppress(OSError, ValueError):
        loaded = json.loads(file.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    return {}


def plain(parts: Mapping[str, Part]) -> dict[str, list[str]]:
    return {name: [part.tip, part.base] for name, part in parts.items()}


def attempt(command: tuple[str, ...], cwd: Path) -> tuple[int, str]:
    """Run a program of the repository's; one that cannot start has failed."""
    try:
        done = subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=False)
    except OSError as error:
        return 127, str(error)
    return done.returncode, (done.stdout + done.stderr).strip()


class Board:
    """A board with its own home: no saved goals, no model calls, no desktop banners."""

    def __init__(self, tree: Tree, *, my_sessions: bool = False) -> None:
        self.tree = tree
        self.own = tree.path.with_name(tree.path.name + "-home")
        home = Path.home() if my_sessions else self.own
        self.mine = my_sessions
        self.env = {
            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
            "LANG": "en_US.UTF-8",
            "HOME": str(home),
            "COMPASS_HOME": str(self.own / ".compass"),
        }
        if my_sessions:
            moved = ("CLAUDE_CONFIG_DIR", "CODEX_HOME")
            self.env |= {k: os.environ[k] for k in moved if k in os.environ}

    def server(self, port: int, *args: str) -> str:
        done = subprocess.run(
            # The real interpreter: a pyenv shim finds its versions through HOME, which moved.
            [os.path.realpath(sys.executable), "compass/skills/compass/server.py",
             "--port", str(port), *args],
            cwd=self.tree.path, env=self.env, capture_output=True, text=True, check=False,
            timeout=120,
        )  # fmt: skip
        if done.returncode:
            raise ArcError(f"the {self.tree.kind}'s board: {(done.stdout + done.stderr)[-600:]}")
        return done.stdout.strip()

    def running(self) -> tuple[int, str]:
        """The port of this worktree's own board and what it shows, if its process answers."""
        note = self.tree.note if self.tree.path.exists() else {}
        port, pid = int(note.get("port") or 0), note.get("pid")
        if not port:
            return 0, ""
        health = ask(port, "/api/health")
        if health.get("pid") == pid:
            return port, str(note.get("shows"))
        if not health and held(port) and alive(pid):
            raise ArcError(
                f"the board on port {port}, process {pid}, does not answer. It was not stopped, "
                "and it still holds the port",
                1,
            )
        return 0, ""

    def stop(self) -> int:
        # `--stop` stops whatever Compass is on the port, so only the recorded process is asked.
        port, _ = self.running()
        if port:
            self.server(port, "--stop")
        return port

    def start(self, port: int, shows: str) -> None:
        sample = self.tree.path / SAMPLE
        if not self.mine and sample.is_file():
            seat = self.own / SAMPLE_HOME
            seat.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(sample, seat / f"{SAMPLE_ID}.jsonl")
        self.own.mkdir(parents=True, exist_ok=True)
        # The sample is old, so the window has to reach back to it.
        window = [] if self.mine else ["--window-hours", "100000"]
        self.server(port, "--daemon", *window, *OFF)
        for _ in range(60):
            health = ask(port, "/api/health")
            if health.get("ok"):
                self.tree.write(port=port, pid=health["pid"], shows=shows)
                return
            time.sleep(0.25)
        raise ArcError(f"the board was started and does not answer on port {port}")

    def usable(self, port: int) -> None:
        """Refuse a port this may not use, before anything is built for it."""
        if port == OWNERS_PORT:
            raise ArcError(
                f"port {OWNERS_PORT} is the owner's own board; choose one in 4800-4899", 1
            )
        if port not in PORTS:
            raise ArcError(f"port {port} is outside 4800-4899", 1)
        if port != self.running()[0] and held(port):
            raise ArcError(f"port {port} is held by something else; pass --port", 1)

    def replace(self, port: int, shows: str) -> None:
        """Stop this worktree's board, start it on what the worktree holds now, and link to it."""
        self.stop()
        if held(port):
            raise ArcError(f"port {port} is held by something else; pass --port", 1)
        self.start(port, shows)
        say(f"  open it: http://127.0.0.1:{port}/")
        for row in [] if self.mine else ask(port, "/api/data").get("sessions") or []:
            where = ":".join(quote(str(row.get(k)), safe="") for k in ("project", "harness", "sid"))
            say(f"  a session page: http://127.0.0.1:{port}/#n=session:{where}")
        say(f"  It has its own state in {self.own}.")

    def stop_and_say(self) -> int:
        port = self.stop()
        say(f"Stopped the {self.tree.kind}'s board on port {port}." if port else
            f"No board of this arc's {self.tree.kind} is running.")  # fmt: skip
        return 0


def ask(port: int, route: str, timeout: float = 30) -> dict[str, Any]:
    """A loopback read; nothing there, or something that is not Compass, is an empty answer."""
    link = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        link.request("GET", route)
        body = json.loads(link.getresponse().read())
    except (OSError, ValueError, http.client.HTTPException):
        return {}
    finally:
        link.close()
    return body if isinstance(body, dict) else {}


def held(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(2)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def alive(pid: object) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True
