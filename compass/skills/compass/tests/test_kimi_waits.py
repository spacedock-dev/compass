"""Which Kimi Code requests a reader still sees, and what a damaged session costs them."""

from __future__ import annotations

import json
import os
import sys
import unittest
from dataclasses import replace
from typing import Any, ClassVar
from unittest import mock

from compass_runtime import sessions, store_coverage
from compass_runtime.collectors import kimi

from . import kimi_records as records
from .test_kimi import NOW, UNREAD, KimiCase, Row

BLOCK = [sessions.UNREAD_BLOCK]
CAN_LINK = sys.platform != "win32"


class KimiDamageTest(KimiCase):
    """One bad file or value costs its own session, and only what that file says."""

    def nested(self) -> None:
        """A helper's own helper at an approval, beside a second session at work."""
        self.store.session("other", records.metadata(NOW - 50), records.prompt(NOW - 40), when=NOW)
        self.started(
            records.spawned(NOW - 60, "agent-0"),
            helpers={
                "agent-0": [records.spawned(NOW - 50, "agent-1", parent="agent-0")],
                "agent-1": [records.approval(NOW - 45, agent="agent-1")],
            },
            parents={"agent-1": "agent-0"},
        )

    def assert_only_certainty_lost(self) -> None:
        rows = {row["sid"]: row for row in self.collect()}
        self.assertEqual(
            {"other": "working", "session-1": "needs_input"},
            {sid: row["state"] for sid, row in rows.items()},
        )
        self.assertEqual(BLOCK, rows["session-1"]["source_gaps"])
        self.assertEqual([], rows["other"]["source_gaps"])

    def test_a_reader_keeps_every_kimi_row_when_a_middle_helpers_log_is_missing(self) -> None:
        self.nested()
        self.store.log("session-1", "agent-0").unlink()
        self.assert_only_certainty_lost()

    @unittest.skipUnless(CAN_LINK, "needs POSIX permissions")
    def test_a_reader_keeps_every_kimi_row_when_a_middle_helpers_log_is_unreadable(self) -> None:
        if os.geteuid() == 0:
            self.skipTest("this account can read a file with no permissions")
        self.nested()
        log = self.store.log("session-1", "agent-0")
        log.chmod(0)
        self.addCleanup(log.chmod, 0o600)
        self.assert_only_certainty_lost()

    @unittest.skipUnless(CAN_LINK, "needs links")
    def test_a_reader_keeps_every_kimi_row_when_a_middle_helpers_folder_is_linked(self) -> None:
        self.nested()
        folder = self.store.log("session-1", "agent-0").parent
        moved = self.root.parent / "moved"
        folder.rename(moved)
        folder.symlink_to(moved)
        self.assert_only_certainty_lost()

    def test_a_reader_is_told_a_kimi_helper_with_no_log_leaves_its_waits_unknown(self) -> None:
        self.started(records.spawned(NOW - 60, "agent-0"))
        self.assertEqual(BLOCK, self.row()["source_gaps"])

    def test_a_reader_is_told_a_kimi_helper_nothing_links_to_the_session_was_not_read(
        self,
    ) -> None:
        self.started(helpers={"agent-0": [records.approval(NOW - 45, agent="agent-0")]}, agents={})
        row = self.row()
        self.assertEqual((BLOCK, []), (row["source_gaps"], row["subagents"]))

    def test_kimi_helpers_linked_in_a_circle_are_said_to_be_unread(self) -> None:
        self.started(
            helpers={"a": [records.approval(NOW - 45, agent="a")], "b": []},
            parents={"a": "b", "b": "a"},
        )
        row = self.row()
        self.assertEqual((BLOCK, []), (row["source_gaps"], row["subagents"]))

    def test_a_reader_is_told_a_kimi_helper_log_of_another_version_was_not_read(self) -> None:
        for opening in ([records.metadata(NOW - 60, "9.9")], []):
            with self.subTest(opening=opening):
                self.started(
                    records.spawned(NOW - 60, "agent-0"),
                    helpers={"agent-0": []},
                )
                self.store.log("session-1", "agent-0").write_text(
                    "".join(
                        json.dumps(line) + "\n"
                        for line in (*opening, records.approval(NOW - 45, agent="agent-0"))
                    ),
                    encoding="utf-8",
                )
                row = self.row()
                self.assertEqual(
                    (BLOCK, None, []),
                    (row["source_gaps"], row["blocked_since"], row["subagents"]),
                )
                self.state.kimi_scan.clear()

    def test_a_huge_or_odd_kimi_token_count_costs_the_reader_only_that_count(self) -> None:
        self.store.session("other", records.metadata(NOW - 50), records.prompt(NOW - 40), when=NOW)
        self.started(records.usage(NOW - 30, 600))
        damaged: tuple[Any, ...] = (10**400, 10**30, -900, *[True] * 10, "9", None, 1.5, {})
        for tokens in damaged:
            self.store.append("session-1", records.usage(NOW - 10, tokens), when=NOW)
        rates = {row["sid"]: row["rate_per_min"] for row in self.collect()}
        self.assertEqual({"other": None, "session-1": 60}, rates)

    def test_a_kimi_folder_that_cannot_be_a_path_costs_the_reader_only_the_folder_name(
        self,
    ) -> None:
        self.store.session(
            "other", records.metadata(NOW - 50), records.approval(NOW - 40), when=NOW
        )
        for cwd in ("/work/a\x00b", "/work/a\ud800"):
            with self.subTest(cwd=cwd):
                self.started(cwd=cwd)
                rows = {row["sid"]: row["project"] for row in self.collect()}
                self.assertEqual({"other": "work/app", "session-1": "kimi"}, rows)

    def test_a_too_deeply_nested_kimi_state_file_costs_only_its_session(self) -> None:
        self.started()
        folder = self.store.folder("deep")
        folder.mkdir(parents=True)
        (folder / "state.json").write_text("[" * 100_000, encoding="utf-8")
        os.utime(folder / "state.json", (NOW, NOW))
        with store_coverage.collecting("kimi") as report:
            self.assertEqual(["session-1"], [row["sid"] for row in self.collect()])
        self.assertTrue(report.unread)

    @unittest.skipUnless(CAN_LINK, "needs links")
    def test_a_linked_kimi_log_is_not_read(self) -> None:
        self.started(records.approval(NOW - 100))
        log = self.store.log("session-1")
        elsewhere = self.root.parent / "elsewhere.jsonl"
        log.rename(elsewhere)
        log.symlink_to(elsewhere)
        row = self.row()
        self.assertEqual((UNREAD, None), (row["source_gaps"], row["blocked_since"]))

    @unittest.skipUnless(CAN_LINK, "needs links")
    def test_a_linked_kimi_state_file_is_not_read(self) -> None:
        self.started()
        state = self.store.folder("session-1") / "state.json"
        elsewhere = self.root.parent / "elsewhere.json"
        state.rename(elsewhere)
        state.symlink_to(elsewhere)
        with store_coverage.collecting("kimi") as report:
            self.assertEqual([], self.collect())
        self.assertTrue(report.unread)

    def test_a_reader_sees_a_new_kimi_title_and_prompt_after_the_state_file_changes(self) -> None:
        self.started()
        self.assertEqual("Fix the flaky test", self.row()["title"])
        self.started(when=NOW + 1, title="Ship the fix", lastPrompt="Now ship it")
        row = self.row(NOW + 1)
        self.assertEqual(("Ship the fix", "Now ship it"), (row["title"], row["last_prompt"]))

    def test_a_reader_sees_the_newer_of_two_copies_of_a_kimi_session(self) -> None:
        for workspace, title, when in (("wd_new", "newer", NOW), ("wd_old", "older", NOW - 60)):
            self.store.session(
                "session-1",
                records.metadata(when),
                records.prompt(when),
                when=when,
                workspace=workspace,
                title=title,
            )
        self.assertEqual(["newer"], [row["title"] for row in self.collect()])


class KimiClockTest(KimiCase):
    """A record dated in the future decides nothing."""

    def test_a_kimi_prompt_dated_in_the_future_does_not_hide_a_helpers_request(self) -> None:
        self.started(
            records.prompt(NOW + 86_400),
            records.spawned(NOW - 60, "agent-0", background=True),
            helpers={"agent-0": [records.approval(NOW - 45, agent="agent-0")]},
        )
        row = self.row()
        self.assertEqual(("needs_input", NOW - 45), (row["state"], row["blocked_since"]))
        self.assertEqual(NOW - 120, row["prompt_at"])

    def test_a_kimi_turn_end_dated_in_the_future_is_not_published(self) -> None:
        self.started(records.ended(NOW + 86_400))
        self.assertIsNone(self.row()["turn_end_at"])

    def test_a_kimi_helper_with_one_future_record_still_counts_as_working(self) -> None:
        self.started(
            records.spawned(NOW - 60, "agent-0", background=True),
            records.ended(NOW - 30),
            helpers={
                "agent-0": [
                    {**records.step_begin(NOW, agent="agent-0"), "time": records.ms(NOW + 86_400)},
                    records.step_begin(NOW - 2, agent="agent-0"),
                ]
            },
        )
        row = self.row()
        self.assertEqual(("working", None), (row["state"], row["turn_end_at"]))

    def test_a_kimi_request_dated_in_the_future_is_still_shown(self) -> None:
        self.started(records.approval(NOW + 86_400))
        row = self.row()
        self.assertEqual(("needs_input", NOW), (row["state"], row["blocked_since"]))


class KimiQueuedPromptTest(KimiCase):
    """A message the reader queued starts by itself and says nothing about a helper."""

    def asking_in_the_background(self) -> None:
        self.started(
            records.spawned(NOW - 60, "agent-0", background=True),
            helpers={"agent-0": [records.approval(NOW - 45, agent="agent-0")]},
        )

    def blocked_after(self, *main: records.Record) -> float | None:
        self.store.append("session-1", *main, when=NOW)
        blocked: float | None = self.row()["blocked_since"]
        return blocked

    def test_a_message_queued_during_a_turn_does_not_hide_a_background_helpers_request(
        self,
    ) -> None:
        self.asking_in_the_background()
        self.assertEqual(
            NOW - 45,
            self.blocked_after(records.ended(NOW - 30), records.prompt(NOW - 29.994)),
        )
        # The queued message is still the reader's newest prompt.
        self.assertEqual(NOW - 29.994, self.row()["prompt_at"])

    def test_a_message_queued_behind_a_command_does_not_hide_a_background_helpers_request(
        self,
    ) -> None:
        self.asking_in_the_background()
        self.assertEqual(
            NOW - 45,
            self.blocked_after(
                records.ended(NOW - 40),
                records.message(NOW - 16),
                records.prompt(NOW - 15.989),
            ),
        )

    def test_a_queued_message_counts_from_any_record_before_it(self) -> None:
        self.asking_in_the_background()
        unknown = {"type": "changeNotifier.snapshot", "time": records.ms(NOW - 16)}
        self.assertEqual(
            NOW - 45,
            self.blocked_after(records.ended(NOW - 40), unknown, records.prompt(NOW - 15.5)),
        )

    def test_a_message_typed_over_a_second_later_clears_a_background_helpers_request(
        self,
    ) -> None:
        for gap, blocked in ((0.9, NOW - 45), (1.0, NOW - 45), (1.1, None), (12.0, None)):
            with self.subTest(gap=gap):
                self.asking_in_the_background()
                self.assertEqual(
                    blocked,
                    self.blocked_after(records.ended(NOW - 30), records.prompt(NOW - 30 + gap)),
                )
                self.state.kimi_scan.clear()

    def test_a_prompt_dated_before_the_record_ahead_of_it_counts_as_queued(self) -> None:
        self.asking_in_the_background()
        self.assertEqual(
            NOW - 45,
            self.blocked_after(records.ended(NOW - 10), records.prompt(NOW - 20)),
        )

    def test_the_time_of_the_record_before_is_its_own_not_the_newest_seen(self) -> None:
        self.asking_in_the_background()
        self.assertIsNone(
            self.blocked_after(
                records.ended(NOW - 1),
                records.message(NOW - 30),
                records.prompt(NOW - 20),
            )
        )

    def test_a_queued_message_does_not_bring_back_a_request_a_typed_one_cleared(self) -> None:
        self.asking_in_the_background()
        self.assertIsNone(self.blocked_after(records.prompt(NOW - 30)))
        self.assertIsNone(self.blocked_after(records.ended(NOW - 20), records.prompt(NOW - 19.99)))

    def test_a_queued_message_still_clears_a_foreground_helpers_request(self) -> None:
        self.started(
            records.spawned(NOW - 60, "agent-0"),
            helpers={"agent-0": [records.approval(NOW - 45, agent="agent-0")]},
        )
        self.assertIsNone(self.blocked_after(records.ended(NOW - 30), records.prompt(NOW - 29.99)))


class KimiHelperTest(KimiCase):
    """Which helpers are still at work, and whose requests can still be answered."""

    def moved_to_the_background(self, *, detached: bool) -> None:
        """The captured order of Ctrl+B: the move, the call's result, the parent's turn end."""
        self.started(
            records.tool_call(NOW - 61, "call-9", "Agent"),
            records.spawned(NOW - 60, "agent-0"),
            records.task_started(NOW - 50, "agent-0", detached=detached),
            records.tool_result(NOW - 49.999, "call-9"),
            records.ended(NOW - 40),
            helpers={"agent-0": [records.approval(NOW - 35, agent="agent-0")]},
        )
        self.store.append("session-1", records.prompt(NOW - 5, origin="task"), when=NOW)

    def test_a_helper_moved_to_the_background_keeps_its_request_on_screen(self) -> None:
        self.moved_to_the_background(detached=True)
        row = self.row()
        self.assertEqual(("needs_input", NOW - 35), (row["state"], row["blocked_since"]))

    def test_a_task_that_is_not_detached_leaves_a_helper_in_the_foreground(self) -> None:
        self.moved_to_the_background(detached=False)
        self.assertIsNone(self.row()["blocked_since"])

    def reopened(self, *after: records.Record, wrote: tuple[records.Record, ...] = ()) -> Row:
        """A background helper killed at work, and the session opened again."""
        self.started(
            records.spawned(NOW - 60, "agent-0", background=True),
            records.task_started(NOW - 59.9, "agent-0"),
            records.ended(NOW - 50),
            records.lost(NOW - 20, "agent-0"),
            records.ended(NOW - 19.9),
            *after,
            helpers={
                "agent-0": [
                    records.tool_call(NOW - 41, agent="agent-0"),
                    records.approval(NOW - 40, agent="agent-0"),
                    *wrote,
                ]
            },
        )
        return self.row()

    def test_a_background_helper_kimi_calls_lost_is_not_shown_running(self) -> None:
        row = self.reopened(records.prompt(NOW - 10), records.ended(NOW - 5))
        self.assertEqual([False], [helper["active"] for helper in row["subagents"]])
        self.assertEqual(("idle", NOW - 5), (row["state"], row["turn_end_at"]))

    def test_a_lost_helpers_request_stays_until_the_reader_types(self) -> None:
        row = self.reopened()
        self.assertEqual(("needs_input", NOW - 40), (row["state"], row["blocked_since"]))

    def test_a_helper_that_writes_after_it_was_called_lost_is_running(self) -> None:
        row = self.reopened(wrote=(records.tool_call(NOW - 3, agent="agent-0"),))
        self.assertEqual([True], [helper["active"] for helper in row["subagents"]])

    def left_by_a_kill(self, *after: records.Record) -> Row:
        """A foreground helper and its own, killed with a command open and an approval asked."""
        self.started(
            records.spawned(NOW - 60, "agent-0"),
            *after,
            helpers={
                "agent-0": [
                    records.spawned(NOW - 55, "agent-1", parent="agent-0"),
                    records.tool_call(NOW - 54, agent="agent-0"),
                ],
                "agent-1": [
                    records.tool_call(NOW - 50, agent="agent-1"),
                    records.approval(NOW - 45, agent="agent-1"),
                ],
            },
            parents={"agent-1": "agent-0"},
        )
        return self.row()

    def test_a_dead_kimi_helper_is_not_shown_running_and_its_turns_finish_shows(self) -> None:
        for name, later in (
            ("prompt", records.prompt(NOW - 20)),
            ("fork", records.forked(NOW - 20)),
            ("undo", records.undone(NOW - 20)),
        ):
            with self.subTest(name):
                row = self.left_by_a_kill(later)
                self.assertEqual([False, False], [agent["active"] for agent in row["subagents"]])
                self.assertIsNone(row["blocked_since"])
                self.state.kimi_scan.clear()
        row = self.left_by_a_kill(records.prompt(NOW - 20), records.ended(NOW - 1))
        self.assertEqual(
            ("idle", "awaiting your message", NOW - 1),
            (row["state"], row["state_detail"], row["turn_end_at"]),
        )

    def test_a_foreground_kimi_helper_that_wrote_after_the_prompt_is_still_running(self) -> None:
        row = self.left_by_a_kill(records.prompt(NOW - 56))
        self.assertEqual([True, True], [agent["active"] for agent in row["subagents"]])

    def test_a_prompt_above_a_foreground_kimi_helper_ends_its_older_request(self) -> None:
        # It wrote since, so it still runs; the request from before the prompt is dead.
        self.started(
            records.spawned(NOW - 60, "agent-0"),
            records.prompt(NOW - 30, origin="task"),
            helpers={
                "agent-0": [
                    records.approval(NOW - 45, agent="agent-0"),
                    records.step_begin(NOW - 2, agent="agent-0"),
                ]
            },
        )
        row = self.row()
        self.assertEqual(
            (None, [True]), (row["blocked_since"], [one["active"] for one in row["subagents"]])
        )

    def test_a_fork_ends_a_copied_request_even_once_its_kimi_helper_writes_again(self) -> None:
        self.started(
            records.spawned(NOW - 60, "agent-0", background=True),
            records.forked(NOW - 30),
            helpers={
                "agent-0": [
                    records.approval(NOW - 45, agent="agent-0"),
                    records.step_begin(NOW - 2, agent="agent-0"),
                ]
            },
        )
        self.assertIsNone(self.row()["blocked_since"])

    def test_a_background_kimi_helper_silent_in_a_long_command_stays_running(self) -> None:
        for name, move in (
            ("started there", [records.spawned(NOW - 60, "agent-0", background=True)]),
            (
                "moved there",
                [
                    records.spawned(NOW - 60, "agent-0"),
                    records.task_started(NOW - 55, "agent-0"),
                ],
            ),
        ):
            with self.subTest(name):
                self.started(
                    *move,
                    records.prompt(NOW - 20),
                    records.ended(NOW - 1),
                    helpers={"agent-0": [records.tool_call(NOW - 50, agent="agent-0")]},
                )
                row = self.row()
                self.assertEqual(
                    (["running 1 subagent"], [True]),
                    ([row["state_detail"]], [agent["active"] for agent in row["subagents"]]),
                )
                self.state.kimi_scan.clear()

    def test_a_killed_helper_below_a_background_one_is_judged_only_up_to_it(self) -> None:
        # The session's prompts say nothing about `agent-0`, so nothing about its helper.
        self.started(
            records.spawned(NOW - 60, "agent-0", background=True),
            records.prompt(NOW - 20),
            helpers={
                "agent-0": [records.spawned(NOW - 55, "agent-1", parent="agent-0")],
                "agent-1": [records.tool_call(NOW - 50, agent="agent-1")],
            },
            parents={"agent-1": "agent-0"},
        )
        active = {agent["depth"]: agent["active"] for agent in self.row()["subagents"]}
        self.assertTrue(active[2])

    def test_a_dead_request_three_deep_clears_on_a_prompt_two_above_it(self) -> None:
        self.started(
            records.spawned(NOW - 60, "a", background=True),
            helpers={
                "a": [records.spawned(NOW - 59, "b", parent="a")],
                "b": [records.spawned(NOW - 58, "c", parent="b")],
                "c": [records.approval(NOW - 45, agent="c")],
            },
            parents={"b": "a", "c": "b"},
        )
        self.assertEqual(NOW - 45, self.row()["blocked_since"])
        self.store.append(
            "session-1", records.prompt(NOW - 5, origin="task", agent="a"), agent="a", when=NOW
        )
        self.assertIsNone(self.row()["blocked_since"])

    def test_a_request_above_a_background_link_outlives_a_prompt_kimi_wrote_itself(self) -> None:
        self.started(
            records.spawned(NOW - 60, "a"),
            helpers={
                "a": [
                    records.spawned(NOW - 55, "b", parent="a", background=True),
                    records.ended(NOW - 40, agent="a"),
                ],
                "b": [records.approval(NOW - 45, agent="b")],
            },
            parents={"b": "a"},
        )
        self.store.append("session-1", records.prompt(NOW - 5, origin="task"), when=NOW)
        self.assertEqual(NOW - 45, self.row()["blocked_since"])
        self.store.append("session-1", records.prompt(NOW - 2), when=NOW)
        self.assertIsNone(self.row()["blocked_since"])


class KimiUndoTest(KimiCase):
    """While something is asked Kimi takes the keyboard, so after an undo nothing is."""

    def test_an_undo_leaves_nothing_asked_running_or_finished(self) -> None:
        for name, before in (
            (
                "killed at its own request",
                [records.tool_call(NOW - 40), records.approval(NOW - 39)],
            ),
            ("a finished turn", [records.ended(NOW - 30)]),
        ):
            with self.subTest(name):
                self.started(*before, records.undone(NOW - 5))
                row = self.row()
                self.assertEqual(
                    ("idle", "awaiting your message", None, None, None),
                    (
                        row["state"],
                        row["state_detail"],
                        row["blocked_since"],
                        row["turn_end_at"],
                        row["turn"],
                    ),
                )
                self.state.kimi_scan.clear()

    def test_an_undo_drops_a_helpers_request_asked_before_it_and_keeps_a_later_one(
        self,
    ) -> None:
        self.started(
            records.spawned(NOW - 60, "agent-0", background=True),
            records.undone(NOW - 20),
            helpers={"agent-0": [records.approval(NOW - 45, agent="agent-0")]},
        )
        self.assertIsNone(self.row()["blocked_since"])
        self.store.append(
            "session-1",
            records.approval(NOW - 10, "req-9", agent="agent-0"),
            agent="agent-0",
            when=NOW,
        )
        self.assertEqual(NOW - 10, self.row()["blocked_since"])


class KimiLongLogTest(KimiCase):
    """A first read that starts near a log's end still knows what the skipped part settled."""

    changes: ClassVar[dict[str, Any]] = {"turn_scan_max_bytes": 3000}

    def grow(self, sid: str = "session-1") -> None:
        steps = (records.step_begin(NOW - 3 + i / 100) for i in range(40))
        self.store.append(sid, *steps, when=NOW)

    def restarted(self) -> Row:
        self.state.kimi_scan.clear()
        row = self.row()
        log = self.store.log("session-1")
        self.assertGreater(log.stat().st_size, 2 * self.config.turn_scan_max_bytes)
        return row

    def test_a_dead_helper_request_stays_cleared_after_compass_restarts(self) -> None:
        for name, background, settled in (
            ("foreground", False, records.prompt(NOW - 80)),
            ("background", True, records.prompt(NOW - 80)),
            ("forked", True, records.forked(NOW - 80)),
            ("undone", True, records.undone(NOW - 80)),
        ):
            with self.subTest(name):
                self.started(
                    records.spawned(NOW - 90, "agent-0", background=background),
                    settled,
                    helpers={"agent-0": [records.approval(NOW - 85, agent="agent-0")]},
                )
                self.grow()
                self.assertIsNone(self.restarted()["blocked_since"])

    def test_a_request_asked_far_back_in_a_long_log_is_still_shown(self) -> None:
        for agent in ("main", "agent-0"):
            with self.subTest(agent):
                self.started(
                    records.spawned(NOW - 90, "agent-0", background=True),
                    helpers={"agent-0": []},
                )
                self.store.append(
                    "session-1", records.approval(NOW - 85, agent=agent), agent=agent, when=NOW
                )
                steps = (records.step_begin(NOW - 3 + i / 100, agent=agent) for i in range(40))
                self.store.append("session-1", *steps, agent=agent, when=NOW)
                self.state.kimi_scan.clear()
                self.assertEqual(NOW - 85, self.row()["blocked_since"])
                self.assertGreater(self.store.log("session-1", agent).stat().st_size, 6000)

    def test_an_answer_far_back_in_a_long_log_still_counts(self) -> None:
        self.started(records.approval(NOW - 85), records.resolved(NOW - 84))
        self.grow()
        self.assertIsNone(self.restarted()["blocked_since"])

    def test_a_helper_moved_to_the_background_far_back_is_still_known_to_be(self) -> None:
        self.started(
            records.spawned(NOW - 90, "agent-0"),
            records.task_started(NOW - 88, "agent-0"),
            helpers={"agent-0": [records.approval(NOW - 85, agent="agent-0")]},
        )
        self.store.append("session-1", records.prompt(NOW - 80, origin="task"), when=NOW)
        self.grow()
        self.assertEqual(NOW - 85, self.restarted()["blocked_since"])

    def cut_at(self, needle: str) -> None:
        """Set the first read to start on the line after the first one holding `needle`."""
        data = self.store.log("session-1").read_bytes()
        start = data.rindex(b"\n", 0, data.index(needle.encode())) + 1
        self.config = replace(self.config, turn_scan_max_bytes=len(data) - start)

    def queued_behind_a_command(self) -> None:
        self.started(
            records.spawned(NOW - 90, "agent-0", background=True),
            records.ended(NOW - 60),
            records.message(NOW - 36),
            records.prompt(NOW - 35.989),
            helpers={"agent-0": [records.approval(NOW - 50, agent="agent-0")]},
        )
        self.grow()

    def test_a_queued_message_in_the_skipped_part_does_not_hide_a_request(self) -> None:
        self.queued_behind_a_command()
        self.assertEqual(NOW - 50, self.restarted()["blocked_since"])

    def test_a_queued_message_just_after_the_cut_does_not_hide_a_request(self) -> None:
        self.queued_behind_a_command()
        for name, needle in (
            ("the record before it is the line the cut lands in", "context.append_message"),
            ("the record before it is the first one read", "turn.ended"),
        ):
            with self.subTest(name):
                self.cut_at(needle)
                self.state.kimi_scan.clear()
                self.assertEqual(NOW - 50, self.row()["blocked_since"])

    def test_skipped_turns_and_tokens_are_not_counted(self) -> None:
        self.started(records.usage(NOW - 100, 600), records.ended(NOW - 90))
        self.store.append("session-1", records.prompt(NOW - 80), records.ended(NOW - 70), when=NOW)
        self.grow()
        self.store.append("session-1", records.prompt(NOW - 2), when=NOW)
        row = self.restarted()
        self.assertEqual((None, None), (row["rate_per_min"], row["turn"]["eta_h"]))

    def test_a_long_log_is_read_past_its_end_only_once(self) -> None:
        self.started(records.approval(NOW - 85))
        self.grow()
        self.restarted()
        log = self.store.log("session-1")
        before = log.stat().st_size
        read: list[int] = []
        real = kimi._apply

        def counting(wire: Any, line: bytes, *rest: Any) -> None:
            read.append(len(line))
            real(wire, line, *rest)

        with mock.patch.object(kimi, "_apply", counting):
            self.row()
            self.assertEqual([], read)
            self.store.append("session-1", records.resolved(NOW - 1), when=NOW)
            self.assertIsNone(self.row()["blocked_since"])
        self.assertEqual(log.stat().st_size - before, sum(read))

    def test_a_record_still_being_written_at_the_cut_is_read_once_it_is_whole(self) -> None:
        self.started()
        log = self.store.log("session-1")
        line = json.dumps(records.approval(NOW - 5, text="x" * 8000)) + "\n"
        with log.open("a", encoding="utf-8") as out:
            out.write(line[:6000])
        os.utime(log, (NOW, NOW))
        self.assertIsNone(self.row()["blocked_since"])
        with log.open("a", encoding="utf-8") as out:
            out.write(line[6000:])
        os.utime(log, (NOW, NOW))
        self.assertEqual(NOW - 5, self.row()["blocked_since"])


if __name__ == "__main__":
    unittest.main()
