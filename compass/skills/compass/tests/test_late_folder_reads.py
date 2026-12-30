"""A session that ended with uncommitted work says so, whatever order its folder reads finish in."""

from __future__ import annotations

import dataclasses
import json
import os
import threading
import unittest
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest import mock

from compass_runtime import ends, observation, terminal_sessions

from .test_checkout_reread import GIT, PREFIX, CheckoutCase, _git

if TYPE_CHECKING:
    from collections.abc import Callable

    from compass_runtime import git_status


@unittest.skipUnless(GIT, "git is not installed")
class LateFirstReadTest(CheckoutCase):
    def setUp(self) -> None:
        super().setUp()
        # What happens after `git` has answered and before its answer reaches the board.
        self.meanwhile: list[Callable[[], None]] = []
        read = self.coordinator._git_prober

        def held_open(cwd: str) -> git_status.GitStatus | None:
            answer = read(cwd)
            if self.meanwhile:
                self.meanwhile.pop(0)()
            return answer

        self.coordinator._git_prober = held_open

    def slow(self, *work: Callable[[], None], seconds: float = 3.0) -> Callable[[], None]:
        def pass_time() -> None:
            for step in work:
                step()
            self.now += seconds

        return pass_time

    def told(self) -> tuple[bool | None, int | None]:
        row = self.row()
        return row["dirty"], row["changed"]

    def test_a_reader_is_told_of_a_file_written_while_the_first_read_was_open(self) -> None:
        self.meanwhile = [self.slow(lambda: self.leave("one.txt"))]
        self.end_session()
        self.assertEqual((True, 1), self.told())

    def test_a_first_read_held_open_on_its_own_thread_does_not_hide_the_file(self) -> None:
        started, release = threading.Event(), threading.Event()
        workers: list[threading.Thread] = []

        def spawn(work: Callable[[], None]) -> None:
            workers.append(threading.Thread(target=work, daemon=True))
            workers[-1].start()

        def wait() -> None:
            started.set()
            release.wait(30)
            self.now += 3

        self.coordinator._spawn = spawn
        self.meanwhile = [wait]
        self.end_session()
        self.assertTrue(started.wait(30))
        self.assertEqual((None, None), self.told())
        self.leave("one.txt")
        release.set()
        workers[0].join(30)
        self.assertEqual((True, 1), self.told())

    def test_a_late_clean_read_does_not_clear_the_warning_from_an_earlier_end(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.assertEqual((True, 1), self.told())
        _git(self.worktree, "stash", "-u")
        seen: list[tuple[bool | None, int | None]] = []
        self.meanwhile = [
            self.slow(lambda: _git(self.worktree, "stash", "pop"), lambda: seen.append(self.told()))
        ]
        self.submit("session_ended", self.worktree)
        self.assertEqual([(True, 1)], seen)
        self.assertEqual((True, 1), self.told())

    def test_a_late_clean_read_that_cannot_be_confirmed_says_nothing(self) -> None:
        self.meanwhile = [self.slow(lambda: os.rename(self.worktree, self.worktree + "-away"))]
        self.end_session()
        self.assertEqual((None, None), self.told())

    def test_a_read_begun_before_the_newest_end_does_not_answer_clean_for_it(self) -> None:
        # No time passes, so only the newer end can be what asks again.
        def again() -> None:
            self.submit("turn_started")
            self.leave("one.txt")
            self.end_session()

        self.meanwhile = [again]
        self.end_session()
        self.assertEqual((True, 1), self.told())
        self.assertEqual(set(), self.coordinator._git_inflight)
        self.assertEqual({}, self.coordinator._git_overtaken)

    def test_the_newest_ends_own_folder_is_the_one_read_again(self) -> None:
        Path(self.repo, "elsewhere.txt").write_text("left\n", encoding="utf-8")
        self.meanwhile = [lambda: self.end_session(self.repo)]
        self.end_session()
        self.assertEqual((True, 1), self.told())

    def test_a_reader_is_not_shown_a_first_read_the_session_worked_past(self) -> None:
        self.leave("one.txt")
        self.meanwhile = [lambda: self.submit("turn_started")]
        self.end_session()
        self.submit("turn_stopped")
        # An end that names no folder takes no reading of its own to put in its place.
        self.submit("session_ended")
        self.assertEqual((None, None), self.told())

    def test_a_slow_clean_folder_is_read_twice_and_a_prompt_one_once(self) -> None:
        self.end_session()
        self.assertEqual(((False, 0), 1), (self.told(), self.reads))
        self.meanwhile = [self.slow(), self.slow(), self.slow()]
        self.submit("session_ended", self.worktree)
        self.assertEqual(((False, 0), 3), (self.told(), self.reads))

    def test_a_probe_that_fails_outright_gives_its_slot_back(self) -> None:
        with (
            mock.patch.object(self.coordinator, "_read_folder", side_effect=OSError),
            self.assertRaises(OSError),
        ):
            self.end_session()
        self.assertEqual(set(), self.coordinator._git_inflight)
        self.leave("one.txt")
        self.end_session()
        self.assertEqual((True, 1), self.told())


@unittest.skipUnless(GIT, "git is not installed")
class RestartedBoardTest(CheckoutCase):
    def setUp(self) -> None:
        super().setUp()
        self.folder = self.worktree

    def board(self, **options: Any) -> dict[str, Any]:
        """The board as it is served, whose collection is the one that knows each row's folder."""
        self.now += 5
        _, body = self.app.collect_json(show_all=True, **options)
        payload: dict[str, Any] = json.loads(body)
        return payload

    def restart(self) -> dict[str, Any]:
        """The row a reader sees on the second refresh after a restart."""
        self.now += 60
        self.start_board()
        self.reads = 0
        self.board()
        return self.row()

    def test_a_reader_is_told_of_uncommitted_work_again_after_a_restart(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.board()
        ended = self.row()["ended_at"]
        row = self.restart()
        self.assertEqual((True, 1, ended), (row["dirty"], row["changed"], row["ended_at"]))
        self.assertIn("Session ended with uncommitted work", str(self.sentence(row)))
        self.board()
        self.assertEqual(1, self.reads)

    def sentence(self, row: dict[str, Any]) -> tuple[bool, str, str]:
        return terminal_sessions._outcome(row, ended=True, state=row["state"], generated=self.now)

    def test_an_end_saved_with_no_reading_is_read_after_a_restart(self) -> None:
        self.leave("one.txt")
        ends.record(self.config, harness="claude", sid=PREFIX, at=self.now)
        row = self.restart()
        self.assertEqual((True, 1), (row["dirty"], row["changed"]))

    def test_a_restored_warning_goes_once_the_work_is_committed(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.restart()
        _git(self.worktree, "add", ".")
        _git(self.worktree, "commit", "-q", "-m", "kept")
        self.now += 61
        self.board()
        self.assertIs(False, self.row()["dirty"])

    def test_a_session_that_ended_clean_is_not_blamed_for_later_files_after_a_restart(self) -> None:
        self.end_session()
        self.leave("made-later.txt")
        self.assertIsNone(self.restart()["dirty"])
        self.assertEqual(0, self.reads)

    def test_a_session_that_left_its_work_elsewhere_is_not_blamed_for_this_folder(self) -> None:
        self.leave("one.txt")
        self.end_session()
        Path(self.repo, "someone-elses.txt").write_text("theirs\n", encoding="utf-8")
        self.folder = self.repo
        self.assertIsNone(self.restart()["dirty"])
        self.assertEqual(set(), self.coordinator._git_inflight)

    def test_a_newer_end_that_arrives_as_a_restored_read_is_skipped_is_still_read(self) -> None:
        self.end_session()
        load = ends.load

        def overtaken(config: Any) -> Any:
            held = load(config)
            if not self.coordinator.ended_at("claude", PREFIX):
                self.leave("one.txt")
                self.end_session()
            return held

        self.start_board()
        with mock.patch.object(ends, "load", overtaken):
            self.coordinator.read_restored_end("claude", PREFIX, self.now, self.worktree)
        row = self.row()
        self.assertEqual((True, 1), (row["dirty"], row["changed"]))

    def test_a_folder_that_cannot_be_read_is_tried_once_after_a_restart(self) -> None:
        ends.record(self.config, harness="claude", sid=PREFIX, at=self.now)
        self.folder = os.path.dirname(self.repo)
        self.assertIsNone(self.restart()["dirty"])
        self.board()
        self.assertEqual(1, self.reads)

    def test_the_warning_comes_back_with_the_work_map_off_too(self) -> None:
        self.config = dataclasses.replace(self.config, plan_enabled=False)
        self.leave("one.txt")
        self.end_session()
        self.assertIs(True, self.restart()["dirty"])

    def test_a_session_resumed_while_the_board_was_down_is_not_read(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.activity = self.now + 30
        self.assertIsNone(self.restart()["dirty"])
        self.assertEqual(0, self.reads)

    def test_the_saved_end_names_no_folder(self) -> None:
        self.leave("one.txt")
        self.end_session()
        saved = Path(ends.store_path(self.config)).read_text(encoding="utf-8")
        self.assertIn('"left"', saved)
        for private in (self.worktree, os.path.basename(self.worktree) + '"', "one.txt"):
            self.assertNotIn(private, saved)

    def test_a_saved_end_with_a_damaged_folder_mark_is_read_as_one_never_read(self) -> None:
        self.leave("one.txt")
        for damaged in ("/Users/someone/repo", "f" * 65, 7, ["clean"]):
            with self.subTest(damaged=damaged):
                entry = {"harness": "claude", "sid": PREFIX, "at": self.now, "left": damaged}
                Path(ends.store_path(self.config)).write_text(
                    json.dumps({"v": 1, "entries": [entry]}), encoding="utf-8"
                )
                self.assertEqual({"harness", "sid", "at"}, set(ends.load(self.config)[0]))
                self.assertIs(True, self.restart()["dirty"])

    def test_no_git_and_a_panels_read_start_no_restored_read(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.start_board()
        self.reads = 0
        self.board(passive=True)
        self.assertEqual(0, self.reads)
        with mock.patch.object(
            self.coordinator, "config", mock.Mock(wraps=self.config, git_probe_enabled=False)
        ):
            self.coordinator.read_restored_end("claude", PREFIX, self.now, self.worktree)
        self.assertEqual(0, self.reads)

    def test_a_restart_reads_only_a_few_ended_folders_at_once(self) -> None:
        waiting: list[Callable[[], None]] = []
        coordinator = observation.Observation(self.app, diagnostic_sink=lambda _message: None)
        coordinator._spawn = waiting.append
        for number in range(20):
            coordinator.read_restored_end("claude", f"{number:08x}", self.now, self.worktree)
        self.assertEqual(self.config.git_reread_max_inflight, len(waiting))
        for work in waiting:
            work()
        coordinator.read_restored_end("claude", "00000009", self.now, self.worktree)
        self.assertEqual(self.config.git_reread_max_inflight + 1, len(waiting))


if __name__ == "__main__":
    unittest.main()
