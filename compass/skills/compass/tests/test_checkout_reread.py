"""The uncommitted work row is read again, so it describes the checkout as it is now.

Real repositories and the real `git`: what "gone", "clean" and "still changed" mean is a property
of the files on disk, and a mocked runner cannot show it.
"""

from __future__ import annotations

import dataclasses
import http.client
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest import mock

from compass_runtime import aggregate, git_status, harness_registry, http_api, observation
from compass_runtime import sessions as runtime_sessions

from . import support

if TYPE_CHECKING:
    from collections.abc import Callable

GIT = shutil.which("git")
NOW = support.SERVER_STARTED
SESSION = "abcdef12-3456-7890-abcd-ef1234567890"
PREFIX = "abcdef12"


def _git(cwd: str, *args: str) -> None:
    subprocess.run(
        [str(GIT), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


@unittest.skipUnless(GIT, "git is not installed")
class CheckoutRereadTest(unittest.TestCase):
    def setUp(self) -> None:
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        # Resolved, because macOS's temporary directory is behind a link.
        root = os.path.realpath(home.name)
        self.repo = os.path.join(root, "repo")
        os.makedirs(self.repo)
        _git(self.repo, "init", "-q", "-b", "main")
        Path(self.repo, "kept.txt").write_text("kept\n", encoding="utf-8")
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-q", "-m", "first")
        self.worktree = os.path.join(root, "work")
        _git(self.repo, "worktree", "add", "-q", self.worktree)

        self.now = NOW
        config = support.make_config(state_home=root, state_dir=Path(root))
        _, state = support.runtime()
        self.later: list[Callable[[], None]] = []
        self.deferred = False
        self.reads = 0

        self.activity = 0.0

        def collect(
            _config: Any, _state: Any, _when: float, _window: float, _show_all: bool
        ) -> list[Any]:
            row = runtime_sessions.base_session("claude", PREFIX, "proj")
            row["last_activity"] = row["own_activity"] = self.activity
            return [row]

        self.app = aggregate.Application(
            config,
            state,
            (
                harness_registry.HarnessSpec(
                    key="claude", label="claude", discover=lambda *_: True, collect=collect
                ),
            ),
            native_notifier=lambda _platform: "",
            popup_notifier=lambda *_: None,
            diagnostic_sink=lambda _message: None,
            clock=lambda: self.now,
        )
        self.coordinator = observation.Observation(
            self.app,
            clock=lambda: self.now,
            monotonic=lambda: self.now,
            diagnostic_sink=lambda _message: None,
        )
        self.app.overlays = self.coordinator
        self.coordinator._spawn = self._spawn
        real = self.coordinator._git_prober

        def prober(cwd: str) -> Any:
            self.reads += 1
            return real(cwd)

        self.coordinator._git_prober = prober

    def _spawn(self, work: Callable[[], None]) -> None:
        if self.deferred:
            self.later.append(work)
        else:
            work()

    def submit(self, event: str, cwd: str | None = None) -> None:
        payload: dict[str, Any] = {"v": 1, "event": event, "session_id": SESSION}
        if cwd:
            payload["cwd"] = cwd
        self.assertEqual("accepted", self.coordinator.submit("claude", payload))

    def end_session(self, cwd: str | None = None) -> None:
        self.submit("turn_stopped")
        self.submit("session_ended", cwd or self.worktree)

    def leave(self, *names: str) -> None:
        for name in names:
            Path(self.worktree, name).write_text("left\n", encoding="utf-8")

    def board(self, **options: Any) -> dict[str, Any]:
        return self.app.collect(show_all=True, **options)

    def row(self, **options: Any) -> dict[str, Any]:
        return next(row for row in self.board(**options)["sessions"] if row["sid"] == PREFIX)

    def names(self, board: dict[str, Any]) -> list[str]:
        return [name for entry in board.get("checkout_files", []) for name in entry["names"]]

    def later_row(self, seconds: float = 61.0) -> dict[str, Any]:
        """The row a reader sees once the re-read this collection asks for has landed."""
        self.now += seconds
        self.board()
        return self.row()

    def test_a_reader_sees_which_files_an_ended_session_left(self) -> None:
        self.leave("one.txt")
        self.end_session()
        board = self.board()
        row = board["sessions"][0]
        self.assertEqual((True, 1), (row["dirty"], row["changed"]))
        self.assertEqual({"read_at": NOW, "state": "read"}, row["git_reading"])
        self.assertEqual(
            [{"harness": "claude", "sid": PREFIX, "names": ["one.txt"]}], board["checkout_files"]
        )

    def test_a_reader_is_shown_the_first_three_files_and_the_count_of_the_rest(self) -> None:
        self.leave("a.txt", "b.txt", "c.txt", "d.txt", "e.txt")
        self.end_session()
        board = self.board()
        self.assertEqual(5, board["sessions"][0]["changed"])
        self.assertEqual(["a.txt", "b.txt", "c.txt"], self.names(board))

    def test_a_reader_is_not_shown_a_removed_worktree_as_uncommitted_work(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.assertTrue(self.row()["dirty"])
        _git(self.repo, "worktree", "remove", "--force", self.worktree)
        row = self.later_row()
        self.assertEqual((None, None), (row["dirty"], row["changed"]))
        self.assertEqual("gone", row["git_reading"]["state"])
        self.assertNotIn("checkout_files", self.board())

    def test_a_reader_sees_a_commit_clear_the_row(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.row()
        _git(self.worktree, "add", ".")
        _git(self.worktree, "commit", "-q", "-m", "done")
        row = self.later_row()
        self.assertEqual((False, 0), (row["dirty"], row["changed"]))
        self.assertEqual("read", row["git_reading"]["state"])

    def test_a_reader_sees_a_deleted_file_clear_the_row(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.row()
        os.unlink(os.path.join(self.worktree, "one.txt"))
        self.assertEqual(False, self.later_row()["dirty"])

    def test_a_reader_is_told_the_age_of_a_reading_when_the_checkout_cannot_be_read(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.row()
        self.coordinator._git_prober = lambda _cwd: None
        row = self.later_row(3600.0)
        self.assertEqual((True, 1), (row["dirty"], row["changed"]))
        self.assertEqual({"read_at": NOW, "state": "unreadable"}, row["git_reading"])
        self.assertEqual(["one.txt"], self.names(self.board()))

    def test_a_reader_is_not_shown_another_repository_recreated_at_the_path(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.row()
        _git(self.repo, "worktree", "remove", "--force", self.worktree)
        os.makedirs(self.worktree)
        _git(self.worktree, "init", "-q")
        self.leave("unrelated.txt")
        row = self.later_row()
        self.assertEqual((None, "gone"), (row["dirty"], row["git_reading"]["state"]))
        self.assertEqual([], self.names(self.board()))

    def test_a_reader_is_not_shown_a_resumed_sessions_late_reading(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.row()
        self.deferred = True
        self.now += 61
        self.board()
        self.submit("turn_started")
        for work in self.later:
            work()
        self.now += 86_400
        row = self.row()
        self.assertEqual((None, None, None), (row["dirty"], row["changed"], row["git_reading"]))

    def test_a_reader_keeps_the_newer_reading_when_an_older_re_read_lands_late(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.row()
        self.deferred = True
        self.now += 61
        self.board()
        self.deferred = False
        self.leave("two.txt")
        self.now += 1
        self.end_session()
        os.unlink(os.path.join(self.worktree, "one.txt"))
        os.unlink(os.path.join(self.worktree, "two.txt"))
        for work in self.later:
            work()
        row = self.row()
        self.assertEqual((True, 2), (row["dirty"], row["changed"]))

    def test_a_listed_checkout_is_read_at_most_once_a_minute(self) -> None:
        self.leave("one.txt")
        self.end_session()
        for _ in range(5):
            self.now += 5
            self.board()
        self.assertEqual(1, self.reads)
        self.now += 60
        self.board()
        self.board()
        self.assertEqual(2, self.reads)

    def test_a_checkout_that_is_no_longer_listed_is_not_read_again(self) -> None:
        self.leave("one.txt")
        self.end_session()
        os.unlink(os.path.join(self.worktree, "one.txt"))
        self.later_row()
        reads = self.reads
        self.later_row(600.0)
        self.assertEqual(reads, self.reads)

    def test_a_passive_read_starts_no_git_command(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.now += 600
        self.board(notify=False, passive=True)
        self.assertEqual(1, self.reads)

    def test_a_board_of_many_listed_rows_reads_only_a_few_checkouts_at_once(self) -> None:
        self.coordinator.config = dataclasses.replace(
            self.coordinator.config, git_reread_max_inflight=1
        )
        self.leave("one.txt")
        self.end_session()
        self.deferred = True
        self.now += 61
        with self.coordinator._lock:
            held = self.coordinator._git["claude", PREFIX]
            self.coordinator._git["claude", "other"] = held
        self.coordinator.reread_git("claude", PREFIX)
        self.coordinator.reread_git("claude", "other")
        self.assertEqual(1, len(self.later))

    def test_a_deleted_subdirectory_does_not_clear_the_repositorys_changes(self) -> None:
        inner = os.path.join(self.worktree, "build")
        os.makedirs(inner)
        self.leave("one.txt")
        self.end_session(inner)
        self.row()
        os.rmdir(inner)
        self.assertEqual(True, self.later_row()["dirty"])

    def test_a_reader_who_turned_git_reading_off_starts_no_further_command(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.coordinator.config = dataclasses.replace(
            self.coordinator.config, git_probe_enabled=False
        )
        self.later_row()
        self.assertEqual(1, self.reads)

    def test_a_checkout_already_read_as_gone_or_clean_is_not_asked_about_again(self) -> None:
        for state, dirty in (("gone", True), ("read", False)):
            with self.subTest(state=state, dirty=dirty):
                self.leave("one.txt")
                self.end_session()
                with self.coordinator._lock:
                    held = self.coordinator._git["claude", PREFIX]
                    self.coordinator._git["claude", PREFIX] = dataclasses.replace(
                        held, state=state, dirty=dirty
                    )
                reads = self.reads
                self.now += 600
                self.coordinator.reread_git("claude", PREFIX)
                self.assertEqual(reads, self.reads)

    def test_a_slow_checkout_is_not_read_twice_at_once(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.deferred = True
        self.now += 61
        self.board()
        self.now += 61
        self.board()
        self.assertEqual(1, len(self.later))

    def replace_during_the_read(self) -> None:
        """The next command answers about the worktree, which is another repository by then."""
        real = self.coordinator._git_prober

        def prober(cwd: str) -> Any:
            found = real(cwd)
            _git(self.repo, "worktree", "remove", "--force", self.worktree)
            os.makedirs(self.worktree)
            _git(self.worktree, "init", "-q")
            self.coordinator._git_prober = real
            return found

        self.coordinator._git_prober = prober

    def test_a_reader_is_not_shown_a_reading_of_a_path_replaced_while_it_was_read(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.row()
        self.replace_during_the_read()
        row = self.later_row()
        self.assertEqual((None, "gone"), (row["dirty"], row["git_reading"]["state"]))

    def test_a_path_replaced_during_the_first_reading_is_never_read_again(self) -> None:
        self.leave("one.txt")
        self.replace_during_the_read()
        self.end_session()
        self.later_row(600.0)
        self.assertEqual(1, self.reads)

    def test_a_reader_is_not_shown_a_worktree_git_has_forgotten_as_uncommitted_work(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.row()
        os.unlink(os.path.join(self.worktree, ".git"))
        _git(self.repo, "worktree", "prune")
        self.assertEqual((None, "gone"), self.dirty_and_state(self.later_row()))

    def test_a_reader_keeps_the_warning_when_only_the_git_link_is_missing(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.row()
        os.unlink(os.path.join(self.worktree, ".git"))
        self.assertEqual((True, "unreadable"), self.dirty_and_state(self.later_row()))

    def dirty_and_state(self, row: dict[str, Any]) -> tuple[Any, Any]:
        return row["dirty"], row["git_reading"]["state"]

    def test_a_session_seen_writing_since_its_end_has_no_checkout_read_or_named(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.now += 600
        self.activity = self.now
        board = self.board()
        self.assertIsNone(board["sessions"][0]["dirty"])
        self.assertNotIn("checkout_files", board)
        self.assertEqual(1, self.reads)

    def test_a_reader_sees_no_file_name_on_the_session_row(self) -> None:
        # Model prompts are built from session rows, so a name on a row could reach one.
        marker = "a-very-distinctive-filename-8f3c21.txt"
        self.leave(marker)
        self.end_session()
        board = self.board()
        self.assertEqual([marker], self.names(board))
        rest = {key: value for key, value in board.items() if key != "checkout_files"}
        self.assertNotIn(marker, repr(self.coordinator.git_for("claude", PREFIX)))
        self.assertNotIn(marker, json.dumps(rest))

    def fetch(self, peer: str) -> str:
        """`/api/data` as a reader at `peer` receives it."""
        httpd = support.make_server(application=self.app, observation=self.coordinator)
        httpd.bound_host = "0.0.0.0"
        thread = threading.Thread(target=support.poll_fast(httpd), daemon=True)
        thread.start()
        original = http_api._RequestHandler.__init__

        def handler(instance: Any, request: Any, address: Any, server: Any) -> None:
            original(instance, request, (peer, address[1]), server)

        try:
            with mock.patch.object(http_api._RequestHandler, "__init__", handler):
                connection = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=10)
                connection.request("GET", "/api/data?all=1", headers={"Connection": "close"})
                return connection.getresponse().read().decode()
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(2)

    def test_only_a_reader_on_this_computer_is_sent_file_names(self) -> None:
        marker = "a-very-distinctive-filename-8f3c21.txt"
        self.leave(marker)
        self.end_session()
        self.assertIn(marker, self.fetch("127.0.0.1"))
        remote = self.fetch("192.0.2.10")
        self.assertNotIn(marker, remote)
        row = json.loads(remote)["sessions"][0]
        self.assertEqual((True, 1), (row["dirty"], row["changed"]))


class ShownNamesTest(unittest.TestCase):
    """File names are text somebody else wrote."""

    def names(self, porcelain: bytes) -> tuple[str, ...]:
        return git_status._reading(porcelain).files

    def test_a_renamed_file_is_named_by_its_new_name(self) -> None:
        self.assertEqual(("new.txt",), self.names(b"R  old.txt -> new.txt\n"))
        self.assertEqual(("b c.txt",), self.names(b'R  "a -> x" -> "b c.txt"\n'))

    def test_a_reader_sees_quoted_names_as_they_are_on_disk(self) -> None:
        self.assertEqual(
            ("caf\u00e9 menu.txt", 'say "hi".md'),
            self.names(b'?? "caf\\303\\251 menu.txt"\n M "say \\"hi\\".md"\n'),
        )

    def test_an_arrow_in_an_untracked_name_is_not_a_rename(self) -> None:
        self.assertEqual(("a -> b",), self.names(b'?? "a -> b"\n'))

    def test_only_a_rename_status_splits_a_name_at_an_arrow(self) -> None:
        self.assertEqual(("a -> b",), self.names(b"?? a -> b\n"))

    def test_a_name_cannot_put_a_control_character_on_the_board(self) -> None:
        (name,) = self.names(b'?? "a\\033[31m\\nb\\342\\200\\256c"\n')
        self.assertEqual("a\ufffd[31m\ufffdb\ufffdc", name)

    def test_a_long_name_is_cut_and_keeps_its_end(self) -> None:
        (name,) = self.names(b"?? " + b"d/" * 200 + b"leaf.txt\n")
        self.assertEqual(80, len(name))
        self.assertTrue(name.startswith("\u2026") and name.endswith("/leaf.txt"))

    def test_a_credential_in_a_name_is_masked(self) -> None:
        (name,) = self.names(b"?? notes/AKIAIOSFODNN7EXAMPLE.txt\n")
        self.assertNotIn("AKIAIOSFODNN7EXAMPLE", name)

    def test_ordinary_names_are_left_alone(self) -> None:
        porcelain = b"?? password.py\n?? src/token_test.ts\n?? .env.example\n"
        self.assertEqual(
            ("password.py", "src/token_test.ts", ".env.example"), self.names(porcelain)
        )
