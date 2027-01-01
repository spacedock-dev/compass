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

    def test_a_kimi_request_shows_until_the_record_that_settles_it(self) -> None:
        asks = "needs_input"
        helper = [records.approval(NOW - 45, agent="agent-0")]
        spawned = records.spawned(NOW - 60, "agent-0")
        waiting = {"state": "working", "blocked_since": None}
        rows: tuple[tuple[str, tuple[Any, ...], dict[str, Any], list[Any]], ...] = (
            (
                "allowed",
                (records.tool_call(NOW - 101), records.approval(NOW - 100)),
                {},
                [
                    (
                        (),
                        {
                            "state": asks,
                            "blocked_since": NOW - 100,
                            "state_detail": "approval request, waiting 1m",
                        },
                    ),
                    (
                        (records.resolved(NOW - 1), records.tool_result(NOW)),
                        {**waiting, "state_detail": "thinking"},
                    ),
                ],
            ),
            (
                "refused",
                (records.tool_call(NOW - 101), records.approval(NOW - 100)),
                {},
                [
                    ((), {"state": asks}),
                    (
                        (records.resolved(NOW - 2, decision="rejected"), records.ended(NOW - 1)),
                        {"state": "idle", "blocked_since": None, "turn_end_at": NOW - 1},
                    ),
                ],
            ),
            (
                "question",
                (records.question(NOW - 30),),
                {},
                [
                    (
                        (),
                        {
                            "state": asks,
                            "blocked_since": NOW - 30,
                            "state_detail": "question, waiting 30s",
                        },
                    ),
                    ((records.resolved(NOW - 1, "req-2", "answers"),), {"state": "working"}),
                ],
            ),
            (
                "two-requests",
                (records.approval(NOW - 50), records.question(NOW - 40)),
                {},
                [
                    ((), {"blocked_since": NOW - 50}),
                    ((records.resolved(NOW - 1),), {"blocked_since": NOW - 40}),
                ],
            ),
            (
                "two-in-one-reply",
                (
                    records.tool_call(NOW - 40.002, "call-1"),
                    records.tool_call(NOW - 40.001, "call-2"),
                    records.approval(NOW - 40, "req-1"),
                    records.approval(NOW - 39.999, "req-2"),
                ),
                {},
                [
                    ((), {"blocked_since": NOW - 40}),
                    (
                        (
                            records.resolved(NOW - 2, "req-1"),
                            records.tool_result(NOW - 1, "call-1"),
                        ),
                        {"state": asks, "blocked_since": NOW - 39.999},
                    ),
                    ((records.resolved(NOW, "req-2"),), waiting),
                ],
            ),
            (
                "new-prompt",
                (records.approval(NOW - 100),),
                {},
                [
                    ((), {"state": asks}),
                    ((records.prompt(NOW - 5),), {**waiting, "state_detail": "thinking"}),
                    ((records.ended(NOW - 1),), {"state": "idle", "turn_end_at": NOW - 1}),
                ],
            ),
            (
                "own-command",
                (records.ended(NOW - 60),),
                {},
                [
                    ((), {"state": "idle", "blocked_since": None}),
                    (
                        (records.message(NOW - 2), records.message(NOW - 1)),
                        {"state": "idle", "blocked_since": None, "turn_end_at": NOW - 60},
                    ),
                ],
            ),
            (
                "works-again",
                (records.ended(NOW - 30),),
                {},
                [
                    ((), {"turn_end_at": NOW - 30}),
                    ((records.step_begin(NOW - 2),), {"state": "working", "turn_end_at": None}),
                ],
            ),
            (
                "unmeasured",
                ({**records.approval(NOW - 20), "kind": "user_tool"},),
                {},
                [((), waiting)],
            ),
            (
                "no-time",
                (spawned,),
                {
                    "helpers": {
                        "agent-0": [{**records.approval(NOW, agent="agent-0"), "time": "soon"}]
                    }
                },
                [((), {"state": asks, "blocked_since": NOW})],
            ),
        )
        for label, sent, fields, steps in rows:
            with self.subTest(label):
                self.setUp()
                self.started(*sent, **fields)
                for added, want in steps:
                    if added:
                        self.store.append("session-1", *added, when=NOW)
                    row = self.row()
                    self.assertEqual(want, {key: row[key] for key in want})
        with self.subTest("helper-request"):
            self.setUp()
            self.started(
                spawned,
                helpers={
                    "agent-0": [records.prompt(NOW - 55, origin="agent", agent="agent-0"), *helper]
                },
            )
            row = self.row()
            self.assertEqual((asks, NOW - 45), (row["state"], row["blocked_since"]))
            self.store.append(
                "session-1", records.resolved(NOW - 1, agent="agent-0"), agent="agent-0", when=NOW
            )
            self.assertEqual(("working", "running 1 subagent"), self.waiting(self.row())[::2])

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

    def test_a_kimi_request_left_behind_stops_waiting_when_the_row_ages_out(self) -> None:
        self.started(records.approval(NOW - 100))
        # Killed, then reopened with nothing typed: Kimi writes nothing, so the request
        # still reads as open. This is the limit the docs state.
        self.assertEqual("needs_input", self.row(NOW + 3600)["state"])
        later = NOW + 25 * 3600
        self.assertEqual([], self.collect(later))
        self.assertEqual(("idle", None), self.waiting(self.row(later, show_all=True))[:2])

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

    def test_a_prompt_clears_a_helpers_request_only_when_it_is_above_that_helper(self) -> None:
        def nest(*, background: bool, leaf: str = "agent-1") -> dict[str, Any]:
            return {
                "after": (records.spawned(NOW - 60, "agent-0", background=background),),
                "helpers": {
                    "agent-0": [records.spawned(NOW - 50, leaf, parent="agent-0")],
                    leaf: [records.approval(NOW - 45, agent=leaf)],
                },
                "parents": {leaf: "agent-0"},
            }

        def one(*, background: bool, spawned: bool = True) -> dict[str, Any]:
            return {
                "after": (records.spawned(NOW - 60, "agent-0", background=background),)
                if spawned
                else (),
                "helpers": {"agent-0": [records.approval(NOW - 45, agent="agent-0")]},
            }

        reader = records.prompt(NOW - 5)
        kimi_own = records.prompt(NOW - 5, origin="task")
        # label, who is stopped, then each prompt: record, whose log, is the request still shown
        rows = (
            ("foreground-reader-prompt", one(background=False), [(reader, None, False)]),
            ("background-reader-prompt", one(background=True), [(reader, None, False)]),
            ("foreground-kimi-prompt", one(background=False), [(kimi_own, None, False)]),
            ("nested-kimi-prompt", nest(background=False), [(kimi_own, None, False)]),
            ("nested-reader-prompt", nest(background=False), [(reader, None, False)]),
            (
                "below-background",
                nest(background=True),
                [(kimi_own, None, True), (records.prompt(NOW - 2), None, False)],
            ),
            (
                "below-background-helper-moves",
                nest(background=True),
                [(records.prompt(NOW - 5, origin="task", agent="agent-0"), "agent-0", False)],
            ),
            ("unlinked", one(background=False, spawned=False), [(kimi_own, None, True)]),
        )
        for label, who, steps in rows:
            with self.subTest(label):
                self.setUp()
                fields = dict(who)
                self.started(*fields.pop("after"), **fields)
                self.assertEqual(NOW - 45, self.row()["blocked_since"])
                for record, agent, shown in steps:
                    extra = {"agent": agent} if agent else {}
                    self.store.append("session-1", record, when=NOW, **extra)
                    self.assertEqual(NOW - 45 if shown else None, self.row()["blocked_since"])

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

    def test_a_kimi_turn_reads_as_finished_only_while_it_is(self) -> None:
        done = records.ended(NOW - 30)
        ran = (records.tool_call(NOW - 30), records.cancel(NOW - 10))
        over = {"state": "idle", "turn_end_at": None}
        busy = {"state": "working", "turn_end_at": None}
        finished = (
            records.tool_call(NOW - 30),
            records.approval(NOW - 29),
            records.resolved(NOW - 25),
            records.tool_result(NOW - 20),
            records.ended(NOW - 10),
        )
        # label, records, extra session fields, the row
        rows: tuple[tuple[str, tuple[Any, ...], dict[str, Any], Any], ...] = (
            (
                "finished",
                finished,
                {},
                {
                    "state": "idle",
                    "state_detail": "awaiting your message",
                    "turn_end_at": NOW - 10,
                    "finished_at": None,
                    "turn": None,
                },
            ),
            (
                "interrupted",
                (*ran, records.ended(NOW - 9, "cancelled"), records.prompt_aborted(NOW - 8)),
                {},
                over,
            ),
            *(
                ("other-reason", ({**records.ended(NOW - 10), "reason": reason},), {}, over)
                for reason in ("failed", "blocked", "something_new", None, ["completed"])
            ),
            (
                "helper-works",
                (records.spawned(NOW - 60, "agent-0", background=True), done),
                {"helpers": {"agent-0": [records.step_begin(NOW - 2, agent="agent-0")]}},
                busy,
            ),
        )
        for index, (label, sent, fields, want) in enumerate(rows):
            with self.subTest(label, row=index):
                self.setUp()
                self.started(*sent, **fields)
                row = self.row()
                self.assertEqual(want, {key: row[key] for key in want})

    def test_a_kimi_tool_left_running_by_a_killed_process_stops_reading_as_working(self) -> None:
        self.started(records.tool_call(NOW - 100))
        self.assertEqual("running Bash", self.row()["state_detail"])
        self.assertEqual("idle", self.row(NOW + 900)["state"])


if __name__ == "__main__":
    unittest.main()
