"""The rows a reader gets from Kimi Code's session files."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, ClassVar

from compass_runtime import sessions, store_coverage
from compass_runtime.collectors import kimi

from . import kimi_records as records
from .redaction_fixtures import BODY, MARKER
from .support import make_runtime

NOW = 1_800_000_000.0
UNREAD = sorted((sessions.UNREAD_BLOCK, sessions.UNREAD_HISTORY, sessions.UNREAD_TOKENS))
Row = dict[str, Any]


class KimiCase(unittest.TestCase):
    changes: ClassVar[dict[str, Any]] = {}

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # realpath, so the symlinked temporary directory of macOS is not what a test measures.
        self.root = Path(os.path.realpath(tmp.name)) / "sessions"
        self.root.mkdir()
        self.config, self.state = make_runtime(
            store_roots={"kimi.sessions": (str(self.root),)}, **self.changes
        )
        self.store = records.KimiStore(self.root)

    def collect(self, now: float = NOW, *, show_all: bool = False) -> list[Row]:
        return kimi.collect(self.config, self.state, now, 24, show_all)

    def row(self, now: float = NOW, *, show_all: bool = False) -> Row:
        (row,) = self.collect(now, show_all=show_all)
        return row

    def started(self, *after: records.Record, when: float = NOW, **fields: Any) -> None:
        """One session whose user prompted it two minutes ago."""
        self.store.session(
            "session-1",
            records.metadata(NOW - 130),
            records.profile_bind(NOW - 125),
            records.prompt(NOW - 120),
            *after,
            when=when,
            **fields,
        )


class KimiRowTest(KimiCase):
    def test_a_reader_sees_a_kimi_session_with_its_folder_title_prompt_model_and_helper(
        self,
    ) -> None:
        self.started(
            records.spawned(NOW - 60, "agent-0"),
            records.usage(NOW - 30, 10),
            helpers={
                "agent-0": [
                    records.metadata(NOW - 60),
                    records.profile_bind(NOW - 60, "kimi-code/helper", agent="agent-0"),
                    records.prompt(NOW - 55, origin="agent", agent="agent-0"),
                    records.tool_call(NOW - 5, agent="agent-0"),
                ]
            },
        )
        self.assertTrue(kimi.discover(self.config, self.state))
        row = self.row()
        self.assertEqual(
            ("kimi", "session-1", "work/app", "Fix the flaky test", "Run the tests again"),
            (row["harness"], row["sid"], row["project"], row["title"], row["last_prompt"]),
        )
        self.assertEqual(
            (records.MODEL, "working", "running 1 subagent", True, NOW - 120, NOW - 600),
            (
                row["model"],
                row["state"],
                row["state_detail"],
                row["active"],
                row["prompt_at"],
                row["started_at"],
            ),
        )
        self.assertEqual(
            [
                {
                    "name": "Look at the tests",
                    "model": "kimi-code/helper",
                    "started_at": NOW - 60,
                    "active": True,
                    "parent": None,
                    "parent_name": None,
                    "depth": 1,
                }
            ],
            row["subagents"],
        )
        self.assertEqual([], row["source_gaps"])

    def test_a_reader_sees_a_kimi_helpers_own_helper_under_it(self) -> None:
        self.started(
            records.spawned(NOW - 60, "agent-0"),
            helpers={
                "agent-0": [
                    records.spawned(
                        NOW - 50, "agent-1", parent="agent-0", description="Read the log"
                    )
                ],
                "agent-1": [records.prompt(NOW - 49, origin="agent", agent="agent-1")],
            },
            parents={"agent-1": "agent-0"},
        )
        nested = {agent["name"]: agent for agent in self.row()["subagents"]}
        self.assertEqual(
            ("Look at the tests", "Look at the tests", 2),
            (
                nested["Read the log"]["parent"],
                nested["Read the log"]["parent_name"],
                nested["Read the log"]["depth"],
            ),
        )

    def test_a_kimi_helper_that_finished_its_turn_is_listed_as_finished(self) -> None:
        self.started(
            records.spawned(NOW - 60, "agent-0"),
            helpers={
                "agent-0": [
                    records.prompt(NOW - 55, origin="agent", agent="agent-0"),
                    records.ended(NOW - 5, agent="agent-0"),
                ]
            },
        )
        row = self.row()
        self.assertEqual([False], [agent["active"] for agent in row["subagents"]])
        self.assertEqual("thinking", row["state_detail"])

    def test_a_reader_sees_how_long_a_kimi_turn_has_run_and_its_output_rate(self) -> None:
        self.store.session(
            "session-1",
            records.metadata(NOW - 1000),
            records.prompt(NOW - 500),
            records.ended(NOW - 440),
            records.prompt(NOW - 400),
            records.ended(NOW - 280),
            records.prompt(NOW - 30),
            records.usage(NOW - 10, 6000),
            when=NOW,
        )
        row = self.row()
        self.assertEqual({"elapsed_h": "30s", "eta_h": "1m", "pct": 25, "long": False}, row["turn"])
        self.assertEqual(600, row["rate_per_min"])

    def test_a_reader_is_told_a_kimi_model_and_rate_are_missing_rather_than_zero(self) -> None:
        self.store.session(
            "session-1", records.metadata(NOW - 130), records.prompt(NOW - 20), when=NOW
        )
        row = self.row()
        self.assertEqual((None, None), (row["model"], row["rate_per_min"]))

    def test_a_kimi_session_that_wrote_nothing_lately_has_a_measured_rate_of_zero(self) -> None:
        self.started(records.usage(NOW - 700, 500), records.ended(NOW - 1))
        self.assertEqual(0, self.row()["rate_per_min"])

    def test_kimi_output_is_counted_once(self) -> None:
        self.started(
            records.step_end(NOW - 20, 600),
            records.usage(NOW - 20, 600),
            records.subagent_completed(NOW - 15, "agent-0", 600),
            records.usage(NOW - 12, 600, scope="prediction"),
        )
        self.assertEqual(60, self.row()["rate_per_min"])

    def test_a_long_kimi_session_is_read_from_where_the_last_refresh_stopped(self) -> None:
        self.started()
        self.assertEqual(records.MODEL, self.row()["model"])
        log = self.store.log("session-1")
        # Spoil the line that named the model without moving the end of the file, so a
        # reader that starts again at the top loses the model.
        data = log.read_bytes()
        with log.open("r+b") as out:
            out.write(data.replace(b"profile.bind", b"profile.gone"))
        self.store.append("session-1", records.tool_call(NOW - 5), when=NOW + 1)
        row = self.row(NOW + 1)
        self.assertEqual((records.MODEL, "running Bash"), (row["model"], row["state_detail"]))

    def test_a_kimi_record_caught_mid_write_is_read_on_the_next_refresh(self) -> None:
        self.started()
        log = self.store.log("session-1")
        line = json.dumps(records.tool_call(NOW - 5)) + "\n"
        with log.open("a", encoding="utf-8") as out:
            out.write(line[:40])
        os.utime(log, (NOW, NOW))
        # The half line is not read yet: the newest whole record is two minutes old.
        self.assertEqual("awaiting your message", self.row()["state_detail"])
        with log.open("a", encoding="utf-8") as out:
            out.write(line[40:])
        os.utime(log, (NOW, NOW))
        self.assertEqual("running Bash", self.row()["state_detail"])

    def rewrite(self, path: Path, *lines: records.Record) -> None:
        path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
        os.utime(path, (NOW, NOW))

    def test_a_replaced_kimi_log_is_read_again_from_its_start(self) -> None:
        self.started(records.tool_call(NOW - 5))
        self.assertEqual("running Bash", self.row()["state_detail"])
        log = self.store.log("session-1")
        # Longer than the log it replaces, so only its being another file gives it away.
        fresh = log.with_name("next")
        self.rewrite(
            fresh,
            records.metadata(NOW - 9),
            records.profile_bind(NOW - 8, "other"),
            {"type": "changeNotifier.snapshot", "pad": "x" * 2000},
        )
        os.replace(fresh, log)
        row = self.row()
        self.assertEqual(("other", "idle"), (row["model"], row["state"]))

    def test_a_kimi_log_cut_short_is_read_again_from_its_start(self) -> None:
        self.started(records.tool_call(NOW - 5))
        self.assertEqual("running Bash", self.row()["state_detail"])
        self.rewrite(self.store.log("session-1"), records.metadata(NOW - 9))
        self.assertEqual(("idle", None), (self.row()["state"], self.row()["model"]))

    def test_a_reader_is_told_a_newer_kimi_session_was_not_fully_read(self) -> None:
        self.store.session(
            "session-1",
            records.metadata(NOW - 130, "9.9"),
            records.profile_bind(NOW - 125),
            records.prompt(NOW - 120),
            records.usage(NOW - 110, 600),
            records.approval(NOW - 100),
            records.ended(NOW - 95),
            when=NOW,
        )
        row = self.row()
        self.assertEqual(
            ("Fix the flaky test", UNREAD, None, None, None, None, None),
            (
                row["title"],
                row["source_gaps"],
                row["model"],
                row["rate_per_min"],
                row["turn"],
                row["blocked_since"],
                row["turn_end_at"],
            ),
        )
        self.assertEqual("idle", row["state"])
        # Something is still writing the log, whatever it now holds.
        self.store.append("session-1", {"type": "turn.v9", "time": records.ms(NOW)}, when=NOW)
        self.assertEqual("working", self.row()["state"])

    def test_a_kimi_session_with_no_log_is_listed_and_said_to_be_unread(self) -> None:
        self.store.session("session-1", when=NOW - 10)
        row = self.row()
        self.assertEqual(
            ("Run the tests again", UNREAD, None),
            (row["last_prompt"], row["source_gaps"], row["rate_per_min"]),
        )

    def test_a_kimi_log_that_never_states_its_version_is_said_to_be_unread(self) -> None:
        self.store.session("session-1", records.prompt(NOW - 5), when=NOW)
        self.assertEqual(UNREAD, self.row()["source_gaps"])

    def test_a_reader_does_not_see_a_session_archived_in_kimi_code(self) -> None:
        self.started(archived=True)
        self.assertEqual([], self.collect(show_all=True))

    def test_an_old_kimi_session_is_listed_only_with_show_all(self) -> None:
        old = NOW - 90_000
        self.store.session("session-1", records.metadata(old - 9), records.prompt(old), when=old)
        self.assertEqual([], self.collect())
        # Its log was not opened: an old session costs a refresh a date check and no read.
        self.assertEqual({}, self.state.kimi_scan)
        self.assertEqual("idle", self.row(show_all=True)["state"])

    def test_a_kimi_helper_still_writing_keeps_its_quiet_parent_on_the_board(self) -> None:
        old = NOW - 90_000
        self.store.session(
            "session-1",
            records.metadata(old - 9),
            records.prompt(old),
            records.spawned(old, "agent-0"),
            when=old,
        )
        self.store.session(
            "session-2",
            records.metadata(old - 9),
            records.prompt(old),
            records.spawned(old, "agent-0"),
            when=old,
            helpers={"agent-0": [records.step_begin(NOW - 5, agent="agent-0")]},
        )
        os.utime(self.store.log("session-2", "agent-0"), (NOW, NOW))
        self.assertEqual(["session-2"], [row["sid"] for row in self.collect()])

    def test_a_reader_never_sees_a_key_from_a_kimi_title_prompt_model_tool_or_helper(
        self,
    ) -> None:
        self.started(
            records.spawned(NOW - 60, "agent-0", description=f"Use {MARKER} once"),
            records.usage(NOW - 30, 10, MARKER),
            records.tool_call(NOW - 5, name=MARKER),
            title=f"Rotate {MARKER} today",
            lastPrompt=f"Use {MARKER} once",
            helpers={"agent-0": [records.profile_bind(NOW - 60, MARKER, agent="agent-0")]},
        )
        row = self.row()
        self.assertNotIn(BODY[:8].lower(), json.dumps(row).lower())
        for value in (row["title"], row["last_prompt"], row["model"], row["subagents"][0]["name"]):
            self.assertIn("REDACTED", value)

    def test_a_damaged_kimi_spawn_record_does_not_undo_what_is_known_of_the_helper(self) -> None:
        self.started(
            records.spawned(NOW - 60, "agent-0", background=True),
            {"type": "subagent.spawned", "subagentId": "agent-0", "description": {"a": 1}},
            helpers={"agent-0": [records.approval(NOW - 45, agent="agent-0")]},
        )
        self.store.append("session-1", records.prompt(NOW - 5, origin="task"), when=NOW)
        row = self.row()
        self.assertEqual(
            (["Look at the tests"], NOW - 45),
            ([agent["name"] for agent in row["subagents"]], row["blocked_since"]),
        )

    def test_a_damaged_kimi_record_costs_only_that_record(self) -> None:
        self.started(
            {"type": ["turn.ended"], "time": "soon"},
            {"type": "interaction.request", "id": ["x"], "kind": {"a": 1}, "time": {}},
            {"type": "interaction.request", "id": "y", "kind": ["approval"], "time": True},
            {"type": "interaction.resolved", "id": {"no": "hash"}},
            {"type": "context.append_loop_event", "event": "not an event"},
            {"type": "context.append_loop_event", "event": {"type": "tool.call", "toolCallId": []}},
            {"type": "context.append_loop_event", "event": {"type": "tool.result"}},
            {"type": "usage.record", "usage": {"output": "lots"}, "model": 9, "time": NOW},
            {"type": "profile.bind", "modelAlias": ["m"]},
            {"type": "subagent.spawned", "subagentId": 4},
            {"type": "usage.record", "time": 10**400},
            records.tool_call(NOW - 5),
        )
        log = self.store.log("session-1")
        with log.open("a", encoding="utf-8") as out:
            out.write('[1, 2]\n41\n{"type": "turn.prompt", "cut\n' + "[" * 100_000 + "\n")
        os.utime(log, (NOW, NOW))
        row = self.row()
        self.assertEqual(
            (records.MODEL, "working", "running Bash", None),
            (row["model"], row["state"], row["state_detail"], row["rate_per_min"]),
        )

    def test_wrong_types_in_a_kimi_state_file_show_as_missing(self) -> None:
        self.started(
            title={"no": 1}, lastPrompt=["no"], cwd=7, createdAt=10**400, agents=["not a map"]
        )
        row = self.row()
        self.assertEqual(
            (None, "", "kimi", None),
            (row["title"], row["last_prompt"], row["project"], row["started_at"]),
        )

    def test_a_kimi_state_file_that_cannot_be_used_costs_only_its_session(self) -> None:
        self.started()
        for sid, text in (("cut", '{"title": "Half'), ("list", "[1]")):
            folder = self.store.folder(sid)
            folder.mkdir(parents=True)
            (folder / "state.json").write_text(text, encoding="utf-8")
            os.utime(folder / "state.json", (NOW, NOW))
        with store_coverage.collecting("kimi") as report:
            self.assertEqual(["session-1"], [row["sid"] for row in self.collect()])
        self.assertTrue(report.unread)

    def test_an_oversized_kimi_state_file_is_not_read(self) -> None:
        self.started(custom={"pad": "x" * 9_000_000})
        with store_coverage.collecting("kimi") as report:
            self.assertEqual([], self.collect())
        self.assertTrue(report.unread)

    @unittest.skipIf(sys.platform == "win32", "needs POSIX permissions and links")
    def test_a_kimi_log_the_account_cannot_read_is_said_to_be_unread(self) -> None:
        if os.geteuid() == 0:
            self.skipTest("this account can read a file with no permissions")
        self.started()
        log = self.store.log("session-1")
        log.chmod(0)
        self.addCleanup(log.chmod, 0o600)
        with store_coverage.collecting("kimi") as report:
            row = self.row()
        self.assertTrue(report.unread)
        self.assertEqual(("Fix the flaky test", UNREAD), (row["title"], row["source_gaps"]))

    @unittest.skipIf(sys.platform == "win32", "needs POSIX permissions and links")
    def test_a_kimi_helper_log_the_account_cannot_read_leaves_its_waits_unknown(self) -> None:
        if os.geteuid() == 0:
            self.skipTest("this account can read a file with no permissions")
        self.started(
            records.spawned(NOW - 60, "agent-0"),
            helpers={"agent-0": [records.approval(NOW - 45, agent="agent-0")]},
        )
        log = self.store.log("session-1", "agent-0")
        log.chmod(0)
        self.addCleanup(log.chmod, 0o600)
        row = self.row()
        self.assertEqual(
            ([sessions.UNREAD_BLOCK], records.MODEL, []),
            (row["source_gaps"], row["model"], row["subagents"]),
        )

    def test_a_kimi_session_resumed_after_a_kill_is_timed_from_its_new_prompt(self) -> None:
        self.store.session(
            "session-1",
            records.metadata(NOW - 90_000),
            records.prompt(NOW - 86_400),
            records.tool_call(NOW - 86_399),
            records.prompt(NOW - 30),
            when=NOW,
        )
        row = self.row()
        self.assertEqual(
            ("thinking", "30s", None),
            (row["state_detail"], row["turn"]["elapsed_h"], row["turn"]["eta_h"]),
        )

    @unittest.skipIf(sys.platform == "win32", "needs POSIX permissions and links")
    def test_a_linked_kimi_session_or_helper_folder_is_not_read(self) -> None:
        elsewhere = records.KimiStore(self.root.parent / "elsewhere")
        elsewhere.session("linked", records.metadata(NOW), records.prompt(NOW - 1), when=NOW)
        self.started(
            records.spawned(NOW - 60, "agent-0"),
        )
        (self.root / "wd_app" / "linked").symlink_to(elsewhere.folder("linked"))
        (self.store.folder("session-1") / "agents" / "agent-0").symlink_to(
            elsewhere.folder("linked") / "agents" / "main"
        )
        row = self.row()
        self.assertEqual(("session-1", []), (row["sid"], row["subagents"]))


class KimiSmallReadTest(KimiCase):
    changes: ClassVar[dict[str, Any]] = {"turn_scan_max_bytes": 2000}

    def test_a_very_long_kimi_log_is_first_read_from_its_end_and_keeps_its_protocol(self) -> None:
        self.started(
            *(records.step_begin(NOW - 100 + i) for i in range(40)),
            records.approval(NOW - 10),
        )
        self.assertGreater(self.store.log("session-1").stat().st_size, 4000)
        row = self.row()
        self.assertEqual(
            ("needs_input", None, []), (row["state"], row["model"], row["source_gaps"])
        )

    def test_a_kimi_turn_whose_start_is_out_of_reach_still_reads_as_working(self) -> None:
        # What a first read of one very long turn sees: tool results and no `turn.prompt`.
        self.store.session(
            "session-1",
            records.metadata(NOW - 130),
            records.tool_result(NOW - 5),
            when=NOW,
        )
        row = self.row()
        self.assertEqual(
            ("working", "thinking", None), (row["state"], row["state_detail"], row["turn"])
        )


class KimiWaitTest(KimiCase):
    """The record order of each arm in the capture, and what the row says of it."""

    def waiting(self, row: Row) -> tuple[str, float | None, str]:
        return row["state"], row["blocked_since"], row["state_detail"]

    def test_a_reader_sees_a_kimi_approval_until_it_is_allowed(self) -> None:
        self.started(records.tool_call(NOW - 101), records.approval(NOW - 100))
        self.assertEqual(
            ("needs_input", NOW - 100, "approval request, waiting 1m"), self.waiting(self.row())
        )
        self.store.append(
            "session-1", records.resolved(NOW - 1), records.tool_result(NOW), when=NOW
        )
        self.assertEqual(("working", None, "thinking"), self.waiting(self.row()))

    def test_a_reader_stops_seeing_a_kimi_approval_once_it_is_refused(self) -> None:
        self.started(records.tool_call(NOW - 101), records.approval(NOW - 100))
        self.assertEqual("needs_input", self.row()["state"])
        self.store.append(
            "session-1",
            records.resolved(NOW - 2, decision="rejected"),
            records.ended(NOW - 1),
            when=NOW,
        )
        row = self.row()
        self.assertEqual(
            ("idle", None, NOW - 1), (row["state"], row["blocked_since"], row["turn_end_at"])
        )

    def test_a_reader_sees_a_kimi_question_until_it_is_answered(self) -> None:
        self.started(records.question(NOW - 30))
        self.assertEqual(
            ("needs_input", NOW - 30, "question, waiting 30s"), self.waiting(self.row())
        )
        self.store.append("session-1", records.resolved(NOW - 1, "req-2", "answers"), when=NOW)
        self.assertEqual("working", self.row()["state"])

    def test_a_reader_sees_the_longest_standing_of_two_kimi_requests(self) -> None:
        self.started(records.approval(NOW - 50), records.question(NOW - 40))
        self.assertEqual(NOW - 50, self.row()["blocked_since"])
        self.store.append("session-1", records.resolved(NOW - 1), when=NOW)
        self.assertEqual(NOW - 40, self.row()["blocked_since"])

    def test_an_unmeasured_kimi_request_is_not_called_a_wait(self) -> None:
        asked = {**records.approval(NOW - 20), "kind": "user_tool"}
        self.started(asked)
        row = self.row()
        self.assertEqual(("working", None), (row["state"], row["blocked_since"]))

    def test_a_kimi_wait_shows_no_command_or_question_text(self) -> None:
        marker = "marker-7f3a"
        self.started(
            records.tool_call(NOW - 40, text=marker),
            records.approval(NOW - 39, text=marker),
            records.question(NOW - 38, text=marker),
            records.tool_result(NOW - 37, "call-0", text=marker),
            records.prompt_aborted(NOW - 36),
        )
        row = self.row()
        self.assertEqual("needs_input", row["state"])
        self.assertNotIn(marker, json.dumps(row))

    def test_a_reader_sees_a_helpers_request_on_its_parent_until_it_is_answered(self) -> None:
        self.started(
            records.spawned(NOW - 60, "agent-0"),
            helpers={
                "agent-0": [
                    records.prompt(NOW - 55, origin="agent", agent="agent-0"),
                    records.approval(NOW - 45, agent="agent-0"),
                ]
            },
        )
        row = self.row()
        self.assertEqual(("needs_input", NOW - 45), (row["state"], row["blocked_since"]))
        self.store.append(
            "session-1",
            records.resolved(NOW - 1, agent="agent-0"),
            agent="agent-0",
            when=NOW,
        )
        self.assertEqual(("working", "running 1 subagent"), self.waiting(self.row())[::2])

    def test_a_killed_kimi_session_stops_waiting_when_it_is_given_a_new_prompt(self) -> None:
        self.started(records.approval(NOW - 100))
        self.assertEqual("needs_input", self.row()["state"])
        # Resumed: the request is never resolved, and a later turn follows in the same file.
        self.store.append("session-1", records.prompt(NOW - 5), when=NOW)
        self.assertEqual(("working", None, "thinking"), self.waiting(self.row()))
        self.store.append("session-1", records.ended(NOW - 1), when=NOW)
        row = self.row()
        self.assertEqual(("idle", NOW - 1), (row["state"], row["turn_end_at"]))

    def test_a_kimi_request_left_behind_stops_waiting_when_the_row_ages_out(self) -> None:
        self.started(records.approval(NOW - 100))
        # Killed, then reopened with nothing typed: Kimi writes nothing, so the request
        # still reads as open. This is the limit the docs state.
        self.assertEqual("needs_input", self.row(NOW + 3600)["state"])
        later = NOW + 25 * 3600
        self.assertEqual([], self.collect(later))
        self.assertEqual(("idle", None), self.waiting(self.row(later, show_all=True))[:2])

    def test_a_command_the_reader_runs_in_kimi_is_not_called_a_wait(self) -> None:
        # `!sleep 12`: nothing is written while it runs, then two messages.
        self.started(records.ended(NOW - 60))
        self.assertEqual(("idle", None), self.waiting(self.row())[:2])
        self.store.append("session-1", records.message(NOW - 2), records.message(NOW - 1), when=NOW)
        row = self.row()
        self.assertEqual(("idle", None, NOW - 60), (*self.waiting(row)[:2], row["turn_end_at"]))

    def test_a_reader_still_sees_the_second_of_two_kimi_requests_in_one_reply(self) -> None:
        # Both are written at once, though the screen shows one at a time.
        self.started(
            records.tool_call(NOW - 40.002, "call-1"),
            records.tool_call(NOW - 40.001, "call-2"),
            records.approval(NOW - 40, "req-1"),
            records.approval(NOW - 39.999, "req-2"),
        )
        self.assertEqual(NOW - 40, self.row()["blocked_since"])
        self.store.append(
            "session-1",
            records.resolved(NOW - 2, "req-1"),
            records.tool_result(NOW - 1, "call-1"),
            when=NOW,
        )
        row = self.row()
        self.assertEqual(("needs_input", NOW - 39.999), (row["state"], row["blocked_since"]))
        self.store.append("session-1", records.resolved(NOW, "req-2"), when=NOW)
        self.assertEqual(("working", None), self.waiting(self.row())[:2])

    def forked_at_a_prompt(self) -> None:
        """`session-1` at an open approval, and `session-2`, the copy `kimi fork` made of it."""
        copied = (
            records.metadata(NOW - 130),
            records.prompt(NOW - 120),
            records.usage(NOW - 105, 600),
            records.tool_call(NOW - 101),
            records.approval(NOW - 100),
        )
        self.store.session("session-1", *copied, when=NOW - 100)
        self.store.session(
            "session-2", *copied, records.forked(NOW - 10), when=NOW, forkedFrom="session-1"
        )

    def by_sid(self) -> dict[str, Row]:
        return {row["sid"]: row for row in self.collect()}

    def test_a_forked_kimi_session_does_not_repeat_the_originals_request(self) -> None:
        self.forked_at_a_prompt()
        rows = self.by_sid()
        self.assertEqual("needs_input", rows["session-1"]["state"])
        copy = rows["session-2"]
        self.assertEqual(
            ("idle", None, None, None, 0),
            (
                copy["state"],
                copy["blocked_since"],
                copy["turn_end_at"],
                copy["turn"],
                # The copied output was not written by the fork.
                copy["rate_per_min"],
            ),
        )

    def test_a_forked_kimi_session_shows_what_it_asks_after_the_fork(self) -> None:
        self.forked_at_a_prompt()
        self.store.append(
            "session-2",
            records.prompt(NOW - 8),
            records.approval(NOW - 5, "req-3"),
            when=NOW,
        )
        row = self.by_sid()["session-2"]
        self.assertEqual(("needs_input", NOW - 5), (row["state"], row["blocked_since"]))

    def test_a_forked_kimi_session_does_not_time_its_work_from_the_originals_prompt(self) -> None:
        self.forked_at_a_prompt()
        self.store.append("session-2", records.step_begin(NOW - 5), when=NOW)
        row = self.by_sid()["session-2"]
        self.assertEqual(("working", None), (row["state"], row["turn"]))

    def test_a_forked_kimi_session_does_not_repeat_a_helpers_request_or_work(self) -> None:
        # Only the main log was seen to take a `forked` record.
        self.started(
            records.spawned(NOW - 60, "agent-0", background=True),
            records.forked(NOW - 10),
            helpers={
                "agent-0": [
                    records.prompt(NOW - 55, origin="system_trigger", agent="agent-0"),
                    records.approval(NOW - 45, agent="agent-0"),
                ]
            },
        )
        row = self.row()
        self.assertEqual(
            ("idle", None, [False]),
            (row["state"], row["blocked_since"], [one["active"] for one in row["subagents"]]),
        )

    def helper_left_waiting(self, *, background: bool) -> None:
        # Composed from captured record shapes. A killed helper's sequence was not captured.
        self.started(
            records.spawned(NOW - 60, "agent-0", background=background),
            helpers={"agent-0": [records.approval(NOW - 45, agent="agent-0")]},
        )
        self.assertEqual("needs_input", self.row()["state"])
        self.store.append("session-1", records.prompt(NOW - 5), when=NOW)

    def test_a_killed_helpers_request_clears_when_its_parent_is_prompted_again(self) -> None:
        self.helper_left_waiting(background=False)
        self.assertEqual(None, self.row()["blocked_since"])

    def test_a_background_helpers_request_clears_when_the_reader_prompts_the_session(
        self,
    ) -> None:
        self.helper_left_waiting(background=True)
        self.assertEqual(None, self.row()["blocked_since"])

    def test_a_foreground_helpers_request_clears_on_any_later_prompt_above_it(self) -> None:
        self.started(
            records.spawned(NOW - 60, "agent-0"),
            helpers={"agent-0": [records.approval(NOW - 45, agent="agent-0")]},
        )
        self.assertEqual("needs_input", self.row()["state"])
        self.store.append("session-1", records.prompt(NOW - 5, origin="task"), when=NOW)
        self.assertEqual(None, self.row()["blocked_since"])

    def test_a_foreground_helpers_own_helper_is_cleared_by_any_later_prompt(self) -> None:
        self.started(
            records.spawned(NOW - 60, "agent-0"),
            helpers={
                "agent-0": [records.spawned(NOW - 50, "agent-1", parent="agent-0")],
                "agent-1": [records.approval(NOW - 45, agent="agent-1")],
            },
            parents={"agent-1": "agent-0"},
        )
        self.assertEqual("needs_input", self.row()["state"])
        self.store.append("session-1", records.prompt(NOW - 5, origin="task"), when=NOW)
        self.assertEqual(None, self.row()["blocked_since"])

    def test_a_background_helpers_request_stays_when_another_helper_finishes(self) -> None:
        # Seen on 2.11.1: two background helpers, one asked, the other finished, Kimi
        # prompted the parent itself (origin `task`), and the approval was still open.
        self.started(
            records.spawned(NOW - 60, "agent-0", background=True),
            records.spawned(NOW - 59, "agent-1", background=True),
            records.ended(NOW - 50),
            helpers={
                "agent-0": [records.approval(NOW - 45, agent="agent-0")],
                "agent-1": [records.ended(NOW - 40, agent="agent-1")],
            },
        )
        self.store.append(
            "session-1",
            records.prompt(NOW - 39, origin="task"),
            records.ended(NOW - 30),
            when=NOW,
        )
        row = self.row()
        self.assertEqual(
            ("needs_input", NOW - 45, None),
            (row["state"], row["blocked_since"], row["turn_end_at"]),
        )

    def under_a_background_helper(self) -> None:
        """A helper a background helper is waiting on, stopped at an approval."""
        self.started(
            records.spawned(NOW - 60, "agent-0", background=True),
            helpers={
                "agent-0": [records.spawned(NOW - 50, "agent-1", parent="agent-0")],
                "agent-1": [records.approval(NOW - 45, agent="agent-1")],
            },
            parents={"agent-1": "agent-0"},
        )
        self.assertEqual("needs_input", self.row()["state"])

    def test_a_request_below_a_background_helper_stays_when_kimi_prompts_the_session(
        self,
    ) -> None:
        self.under_a_background_helper()
        self.store.append("session-1", records.prompt(NOW - 5, origin="task"), when=NOW)
        self.assertEqual(NOW - 45, self.row()["blocked_since"])
        # Over a second after the record before it, so the reader typed it.
        self.store.append("session-1", records.prompt(NOW - 2), when=NOW)
        self.assertEqual(None, self.row()["blocked_since"])

    def test_a_request_below_a_background_helper_clears_when_that_helper_moves_on(self) -> None:
        self.under_a_background_helper()
        self.store.append(
            "session-1",
            records.prompt(NOW - 5, origin="task", agent="agent-0"),
            agent="agent-0",
            when=NOW,
        )
        self.assertEqual(None, self.row()["blocked_since"])

    def test_a_helper_compass_cannot_tell_is_foreground_waits_for_the_readers_prompt(
        self,
    ) -> None:
        # No `subagent.spawned` in reach, so `state.json` alone links it.
        self.started(helpers={"agent-0": [records.approval(NOW - 45, agent="agent-0")]})
        self.store.append("session-1", records.prompt(NOW - 5, origin="task"), when=NOW)
        self.assertEqual(NOW - 45, self.row()["blocked_since"])

    def test_a_killed_nested_helpers_request_clears_when_the_session_is_prompted_again(
        self,
    ) -> None:
        self.started(
            records.spawned(NOW - 60, "agent-0"),
            helpers={
                "agent-0": [records.spawned(NOW - 50, "agent-1", parent="agent-0")],
                "agent-1": [records.approval(NOW - 45, agent="agent-1")],
            },
            parents={"agent-1": "agent-0"},
        )
        self.assertEqual("needs_input", self.row()["state"])
        self.store.append("session-1", records.prompt(NOW - 5), when=NOW)
        self.assertEqual(None, self.row()["blocked_since"])

    def test_a_kimi_request_with_no_time_is_not_taken_for_an_old_one(self) -> None:
        self.started(
            records.spawned(NOW - 60, "agent-0"),
            helpers={"agent-0": [{**records.approval(NOW, agent="agent-0"), "time": "soon"}]},
        )
        row = self.row()
        self.assertEqual(("needs_input", NOW), (row["state"], row["blocked_since"]))

    def test_a_finished_kimi_turn_is_published_from_its_own_record(self) -> None:
        self.started(
            records.tool_call(NOW - 30),
            records.approval(NOW - 29),
            records.resolved(NOW - 25),
            records.tool_result(NOW - 20),
            records.ended(NOW - 10),
        )
        row = self.row()
        self.assertEqual(
            ("idle", "awaiting your message", NOW - 10, None, None),
            (
                row["state"],
                row["state_detail"],
                row["turn_end_at"],
                row["finished_at"],
                row["turn"],
            ),
        )

    def test_an_interrupted_kimi_turn_is_not_called_finished(self) -> None:
        self.started(
            records.tool_call(NOW - 30),
            records.cancel(NOW - 10),
            records.ended(NOW - 9, "cancelled"),
            records.prompt_aborted(NOW - 8),
        )
        row = self.row()
        self.assertEqual(("idle", None), (row["state"], row["turn_end_at"]))

    def test_a_kimi_turn_that_ended_any_other_way_is_not_called_finished(self) -> None:
        for reason in ("failed", "blocked", "something_new", None, ["completed"]):
            with self.subTest(reason=reason):
                self.started({**records.ended(NOW - 10), "reason": reason})
                row = self.row()
                self.assertEqual(("idle", None), (row["state"], row["turn_end_at"]))
                self.state.kimi_scan.clear()

    def test_a_finished_kimi_turn_is_withdrawn_once_kimi_works_again(self) -> None:
        self.started(records.ended(NOW - 30))
        self.assertEqual(NOW - 30, self.row()["turn_end_at"])
        self.store.append("session-1", records.step_begin(NOW - 2), when=NOW)
        row = self.row()
        self.assertEqual(("working", None), (row["state"], row["turn_end_at"]))

    def test_a_finished_kimi_turn_is_not_called_finished_while_a_helper_works(self) -> None:
        self.started(
            records.spawned(NOW - 60, "agent-0", background=True),
            records.ended(NOW - 30),
            helpers={"agent-0": [records.step_begin(NOW - 2, agent="agent-0")]},
        )
        row = self.row()
        self.assertEqual(("working", None), (row["state"], row["turn_end_at"]))

    def test_a_kimi_tool_left_running_by_a_killed_process_stops_reading_as_working(self) -> None:
        self.started(records.tool_call(NOW - 100))
        self.assertEqual("running Bash", self.row()["state_detail"])
        self.assertEqual("idle", self.row(NOW + 900)["state"])


if __name__ == "__main__":
    unittest.main()
