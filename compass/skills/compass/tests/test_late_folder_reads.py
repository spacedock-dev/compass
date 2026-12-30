"""A session that ended with uncommitted work says so, whatever order its folder reads finish in."""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import threading
import unittest
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest import mock

from compass_runtime import ends, git_status, observation, terminal_sessions

from .test_checkout_reread import GIT, PREFIX, CheckoutCase, _git

if TYPE_CHECKING:
    from collections.abc import Callable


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

    def test_a_session_that_committed_before_its_newest_end_is_not_blamed(self) -> None:
        def finish() -> None:
            self.submit("turn_started")
            self.commit()
            self.end_session()

        self.leave("one.txt")
        self.meanwhile = [finish]
        self.end_session()
        self.assertEqual((False, 0), self.told())

    def test_a_failed_read_is_asked_again_for_a_newer_end(self) -> None:
        # A folder that is no repository, so the first read has no answer at all.
        self.leave("one.txt")
        self.meanwhile = [self.end_session]
        self.end_session(os.path.dirname(self.repo))
        self.assertEqual((True, 1), self.told())

    def test_a_newer_end_in_a_clean_folder_is_not_blamed_for_the_older_ends_files(self) -> None:
        self.leave("one.txt")
        for between in ((), ("turn_started",), ("turn_started", "turn_stopped")):
            with self.subTest(between=between):

                def newer(events: tuple[str, ...] = between) -> None:
                    for event in events:
                        self.submit(event)
                    self.submit("session_ended", self.repo)

                self.meanwhile = [newer]
                self.end_session()
                self.assertEqual((False, 0), self.told())

    def test_a_session_seen_in_use_during_the_read_is_not_told_its_answer(self) -> None:
        # The newer end names no folder, so nothing else can take the answer's place.
        self.leave("one.txt")
        for seen in ("session_started", "store_changed", "turn_stopped", "turn_started"):
            with self.subTest(seen):

                def used(event: str = seen) -> None:
                    self.submit(event)
                    self.submit("session_ended")

                self.meanwhile = [used]
                self.end_session()
                self.assertEqual((None, None), self.told())

    def test_a_newer_end_that_names_no_folder_is_not_told_the_older_ends_answer(self) -> None:
        self.leave("one.txt")
        self.meanwhile = [lambda: self.submit("session_ended")]
        self.end_session()
        self.assertEqual((None, None), self.told())

    def test_an_answer_that_lands_on_a_session_in_use_is_not_kept_for_its_next_end(self) -> None:
        self.leave("one.txt")
        self.meanwhile = [lambda: self.submit("session_started")]
        self.end_session()
        self.submit("session_ended")
        self.assertEqual((None, None), self.told())

    def test_a_read_that_failed_outright_does_not_spoil_the_next_one(self) -> None:
        def broken(_cwd: str) -> None:
            self.submit("session_started")
            raise OSError

        with (
            mock.patch.object(self.coordinator, "_read_folder", broken),
            self.assertRaises(OSError),
        ):
            self.end_session()
        self.leave("one.txt")
        self.end_session()
        self.assertEqual((True, 1), self.told())

    def test_an_end_refused_a_read_does_not_send_the_next_one_to_its_folder(self) -> None:
        self.leave("one.txt")
        full = dataclasses.replace(self.config, git_probe_max_inflight=0)
        with mock.patch.object(self.coordinator, "config", full):
            self.end_session(self.repo)
        self.assertEqual((None, None), self.told())
        self.end_session()
        self.assertEqual((True, 1), self.told())

    def test_a_slow_read_that_saw_work_is_not_repeated(self) -> None:
        self.leave("one.txt")
        self.meanwhile = [self.slow()]
        self.end_session()
        self.assertEqual(((True, 1), 1), (self.told(), self.reads))

    def test_ends_that_keep_arriving_are_read_a_few_times_and_then_say_nothing(self) -> None:
        self.leave("one.txt")
        self.meanwhile = [self.end_session] * 6
        self.end_session()
        self.assertEqual(observation.GIT_READS_PER_CLAIM, self.reads)
        self.assertEqual((None, None), self.told())
        self.assertEqual(set(), self.coordinator._git_inflight)
        self.assertEqual({}, self.coordinator._git_overtaken)
        self.meanwhile = []
        self.end_session()
        self.assertEqual((True, 1), self.told())

    def test_the_newest_end_gets_its_own_second_look_at_a_slow_folder(self) -> None:
        self.meanwhile = [
            self.slow(),
            self.slow(self.end_session),
            self.slow(lambda: self.leave("one.txt")),
        ]
        self.end_session()
        self.assertEqual((True, 1), self.told())

    def test_a_folder_replaced_while_it_was_read_leaves_no_mark_for_the_next_run(self) -> None:
        self.leave("one.txt")
        self.meanwhile = [self.replace_worktree]
        self.end_session()
        self.assertEqual((True, 1), self.told())
        self.assertNotIn("left", Path(ends.store_path(self.config)).read_text(encoding="utf-8"))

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

    def held_restart(self) -> None:
        """A restart whose first refresh has started the read of the folder and not finished it."""
        self.now += 60
        self.start_board()
        self.deferred = True
        self.board()
        self.deferred = False
        self.assertEqual(1, len(self.later))

    def finish_reads(self) -> None:
        while self.later:
            self.later.pop(0)()

    def store(self, **entry: Any) -> None:
        """The stored end as another writer left it."""
        saved = {"harness": "claude", "sid": PREFIX, "at": self.now, **entry}
        Path(ends.store_path(self.config)).write_text(
            json.dumps({"v": 1, "entries": [saved]}), encoding="utf-8"
        )

    def saved(self) -> dict[str, Any]:
        text = Path(ends.store_path(self.config)).read_text(encoding="utf-8")
        entry: dict[str, Any] = json.loads(text)["entries"][0]
        return entry

    def mark(self) -> str:
        return git_status.checkout_digest(git_status.checkout_of(self.worktree))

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
        self.assertIs(True, self.restart()["dirty"])

    def sentence(self, row: dict[str, Any]) -> tuple[bool, str, str]:
        return terminal_sessions._outcome(row, ended=True, state=row["state"], generated=self.now)

    def test_an_end_that_says_nothing_of_its_folder_is_not_blamed_for_files_there_now(self) -> None:
        # An older Compass stores no mark, and drops the marks it finds when it saves.
        self.leave("made-later.txt")
        damaged = ("/Users/someone/repo", "f" * 13, "f" * 64, 7, ["clean"], None)
        for entry in ({}, *({"left": left} for left in damaged)):
            with self.subTest(entry):
                self.store(**entry)
                row = self.restart()
                self.assertTrue(row["ended_at"])
                self.assertIsNone(row["dirty"])
                self.assertEqual((0, {}), (self.reads, self.coordinator._git_restored))
                self.assertEqual({"harness", "sid", "at"}, set(ends.load(self.config)[0]))

    def test_an_end_whose_folder_was_never_read_is_not_blamed_after_a_restart(self) -> None:
        self.end_session(os.path.dirname(self.repo))
        self.leave("made-later.txt")
        self.assertIsNone(self.restart()["dirty"])
        self.assertEqual(0, self.reads)

    def test_another_repository_in_the_same_place_is_not_blamed_on_the_session(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.replace_worktree()
        self.leave("not-this-sessions.txt")
        row = self.restart()
        self.assertIsNone(row["dirty"])
        self.assertEqual([], self.names(self.board()))
        self.assertEqual(0, self.reads)

    def test_a_folder_replaced_while_it_is_read_again_is_not_blamed_on_the_session(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.held_restart()
        self.replace_worktree()
        self.leave("not-this-sessions.txt")
        self.finish_reads()
        self.assertIsNone(self.row()["dirty"])
        self.assertEqual(set(), self.coordinator._git_inflight)

    def test_a_folder_that_is_not_the_one_left_is_looked_at_once(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.replace_worktree()
        self.restart()
        with mock.patch.object(git_status, "checkout_of") as look:
            self.board()
        look.assert_not_called()

    def test_an_end_that_overtakes_a_restored_read_is_told_of_its_own_folder(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.held_restart()
        self.submit("session_ended", self.repo)
        self.finish_reads()
        self.assertIs(False, self.row()["dirty"])

    def test_a_checkout_that_cannot_be_read_leaves_the_mark_as_it_was(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.commit()
        self.now += 61
        self.board()
        self.coordinator._git_prober = lambda _cwd: None
        self.now += 61
        self.board()
        self.assertEqual("unreadable", self.row()["git_reading"]["state"])
        self.assertEqual("clean", self.saved()["left"])

    def test_the_mark_ignores_the_number_a_disk_gets_when_it_is_attached(self) -> None:
        held = git_status.checkout_of(self.worktree)
        assert held is not None
        moved = dataclasses.replace(held, device=held.device + 1)
        self.assertEqual(self.mark(), git_status.checkout_digest(moved))

    def test_a_restored_warning_goes_once_the_work_is_committed(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.restart()
        self.commit()
        self.now += 61
        self.board()
        self.assertIs(False, self.row()["dirty"])

    def test_a_commit_the_board_saw_is_remembered_after_a_restart(self) -> None:
        self.leave("one.txt")
        self.end_session()
        # Seen by the board that watched the end, and by one that read the end back.
        for restarted in (False, True):
            with self.subTest(restarted=restarted):
                if restarted:
                    self.leave("one-more.txt")
                    self.store(left=self.mark())
                    self.assertIs(True, self.restart()["dirty"])
                self.board()
                self.commit()
                self.now += 61
                self.board()
                self.assertIs(False, self.row()["dirty"])
                self.leave("someone-elses.txt")
                self.assertIsNone(self.restart()["dirty"])
                self.assertEqual(0, self.reads)

    def test_work_that_came_back_while_the_board_ran_is_read_again_after_a_restart(self) -> None:
        self.leave("one.txt")
        self.end_session()
        _git(self.worktree, "stash", "-u")
        self.now += 61
        self.board()
        self.assertEqual("clean", self.saved()["left"])
        _git(self.worktree, "stash", "pop")
        self.now += 61
        self.board()
        self.assertIs(True, self.restart()["dirty"])

    def test_a_session_that_ended_clean_is_not_blamed_for_later_files_after_a_restart(self) -> None:
        self.end_session()
        self.leave("made-later.txt")
        self.assertIsNone(self.restart()["dirty"])
        self.assertEqual((0, {}), (self.reads, self.coordinator._git_restored))

    def test_a_session_that_left_its_work_elsewhere_is_not_blamed_for_this_folder(self) -> None:
        self.leave("one.txt")
        self.end_session()
        Path(self.repo, "someone-elses.txt").write_text("theirs\n", encoding="utf-8")
        self.folder = self.repo
        self.assertIsNone(self.restart()["dirty"])
        self.assertEqual((0, set()), (self.reads, self.coordinator._git_inflight))

    def test_a_session_with_no_known_folder_is_not_blamed_for_compasss_own(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.folder = ""
        with contextlib.chdir(self.worktree):
            self.assertIsNone(self.restart()["dirty"])
        self.assertEqual(0, self.reads)

    def test_a_session_used_again_before_its_restored_read_lands_is_not_told_of_it(self) -> None:
        self.leave("one.txt")
        for seen in ("session_started", "store_changed", "turn_stopped", "turn_started"):
            with self.subTest(seen):
                self.end_session()
                self.held_restart()
                self.submit(seen)
                self.submit("session_ended")
                self.finish_reads()
                self.assertIsNone(self.row()["dirty"])

    def test_a_restored_warning_goes_when_the_session_is_used_again(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.assertIs(True, self.restart()["dirty"])
        self.submit("session_started")
        self.submit("session_ended")
        self.assertIsNone(self.row()["dirty"])

    def test_a_session_used_again_as_the_board_was_drawn_is_not_read(self) -> None:
        self.leave("one.txt")
        self.end_session()
        at, left = self.now, self.mark()
        # What the collection loaded, handed over after the event that made it out of date.
        self.restart_without_reading()
        self.submit("session_started")
        self.coordinator.read_restored_end("claude", PREFIX, at, left, self.worktree)
        self.assertEqual(0, self.reads)

    def restart_without_reading(self) -> None:
        self.now += 60
        self.start_board()
        self.reads = 0

    def test_a_newer_end_keeps_its_own_answer_over_the_stored_ends(self) -> None:
        self.leave("one.txt")
        self.end_session()
        at, left = self.now, self.mark()
        self.restart_without_reading()
        # Its own folder could not be read, so nothing is known of it.
        self.end_session(os.path.dirname(self.repo))
        self.reads = 0
        self.coordinator.read_restored_end("claude", PREFIX, at, left, self.worktree)
        self.assertEqual((0, None), (self.reads, self.row()["dirty"]))

    def test_an_end_that_arrives_while_the_folder_is_looked_at_wins(self) -> None:
        self.leave("one.txt")
        self.end_session()
        at, left = self.now, self.mark()
        self.restart_without_reading()
        look = git_status.checkout_of

        def overtaken(folder: str) -> git_status.Checkout | None:
            if not self.coordinator.ended_at("claude", PREFIX):
                self.submit("session_ended")
            return look(folder)

        with mock.patch.object(git_status, "checkout_of", overtaken):
            self.coordinator.read_restored_end("claude", PREFIX, at, left, self.worktree)
        self.assertEqual((0, None), (self.reads, self.row()["dirty"]))

    def test_a_folder_git_cannot_read_is_tried_once_after_a_restart(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.restart_without_reading()
        prober = mock.Mock(return_value=None)
        self.coordinator._git_prober = prober
        for _ in range(3):
            self.board()
        self.assertIsNone(self.row()["dirty"])
        prober.assert_called_once()
        self.assertEqual(self.mark(), self.saved()["left"])

    def test_a_session_that_left_the_board_and_came_back_is_read_again(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.assertIs(True, self.restart()["dirty"])
        self.coordinator.note_rows(set())
        self.board()
        self.assertIs(True, self.row()["dirty"])
        self.assertEqual(2, self.reads)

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
        self.assertRegex(saved, r'"left": "[0-9a-f]{12}"')
        for private in (self.worktree, os.path.basename(self.worktree) + '"', "one.txt"):
            self.assertNotIn(private, saved)

    def test_the_board_keeps_what_the_saved_end_says_to_itself(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.start_board()
        for options in ({}, {"passive": True}):
            self.assertNotIn("work_left", self.board(**options))

    def test_the_saved_ends_are_read_once_for_each_refresh(self) -> None:
        self.leave("one.txt")
        self.end_session()
        self.start_board()
        with mock.patch.object(ends, "load", wraps=ends.load) as load:
            self.board()
            # The second is the write of what the restored read found, off the refresh.
            self.assertEqual(2, load.call_count)
            self.board()
            self.assertEqual(3, load.call_count)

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
            self.coordinator.read_restored_end(
                "claude", PREFIX, self.now, self.mark(), self.worktree
            )
        self.assertEqual(0, self.reads)

    def restored_reads(self, spawn: Callable[[Callable[[], None]], None]) -> Callable[[int], None]:
        self.coordinator._spawn = spawn
        left = self.mark()

        def read(number: int) -> None:
            self.coordinator.read_restored_end(
                "claude", f"{number:08x}", self.now, left, self.worktree
            )

        return read

    def test_a_restart_reads_only_a_few_ended_folders_at_once(self) -> None:
        waiting: list[Callable[[], None]] = []
        read = self.restored_reads(waiting.append)
        for number in range(20):
            read(number)
        self.assertEqual(self.config.git_reread_max_inflight, len(waiting))
        for work in waiting:
            work()
        read(9)
        self.assertEqual(self.config.git_reread_max_inflight + 1, len(waiting))

    def test_reads_that_cannot_start_do_not_keep_the_others_out(self) -> None:
        def refused(_work: Callable[[], None]) -> None:
            raise RuntimeError

        read = self.restored_reads(refused)
        for number in range(self.config.git_reread_max_inflight):
            read(number)
        started: list[Callable[[], None]] = []
        self.coordinator._spawn = started.append
        read(9)
        self.assertEqual(1, len(started))


if __name__ == "__main__":
    unittest.main()
