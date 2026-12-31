"""Kilo Code permission requests and questions in Needs you, read from its store.

Each case writes the store as it stood at one step of
`docs/captures/kilo/plugin-waits-7.11.3-macos.jsonl`; a case that rests on Kilo's
source instead says so. Every step is ten seconds old unless the age is the point.
"""

from __future__ import annotations

import json
import unittest
from typing import Any

from compass_runtime import sessions, terminal_sessions

from . import kilo_fixture
from .kilo_fixture import ALLOWED_RUNNING, ASKED_TWICE, HELPER_STARTED
from .test_kilo_collector import NOW, KiloTestCase

SID = kilo_fixture.session_id("parent")
HELPER = kilo_fixture.session_id("helper")
NESTED = kilo_fixture.session_id("nested")
OTHER = kilo_fixture.session_id("other")
ASKED = NOW - 10


class WaitTestCase(KiloTestCase):
    def seed(
        self,
        data: object | None = None,
        *,
        sid: str = SID,
        parent: str | None = None,
        title: str = "Fix the queue retries",
        asked: float = ASKED,
        updated: float | None = None,
        when: float | None = None,
    ) -> str:
        """A session holding one tool part under its newest reply. Returns the part id."""
        when = asked if when is None else when
        if data is None:
            data = kilo_fixture.tool_data("bash", "running", started=asked)
        with kilo_fixture.store(self.database) as db:
            kilo_fixture.add_session(db, sid, when=when, title=title, parent=parent)
            kilo_fixture.add_prompt(db, sid, "Run the build", when=asked - 30)
            reply = kilo_fixture.add_reply(db, sid, when=asked - 1)
            return kilo_fixture.add_tool(db, sid, reply, data, when=asked, updated=updated)

    def delegate(self, *, sid: str = SID, helper: str = HELPER, keys: Any = HELPER_STARTED) -> str:
        """The `task` part a parent holds while its helper runs."""
        data = kilo_fixture.tool_data(
            "task", "running", started=ASKED - 40, metadata=keys, helper=helper
        )
        return self.seed(data, sid=sid, asked=ASKED - 40, when=ASKED)

    def step(self, pid: str, data: object) -> None:
        with kilo_fixture.store(self.database) as db:
            kilo_fixture.set_part(db, pid, data, updated=NOW - 1)

    def answer(self, *, sid: str = SID, at: float = NOW - 5) -> None:
        with kilo_fixture.store(self.database) as db:
            kilo_fixture.add_reply(db, sid, when=at, tag="2")

    def row(self, sid: str = SID, **options: Any) -> dict[str, Any]:
        return dict(self.rows(self.publish(**options))[sid])

    def assert_waiting(self, detail: str, *, since: float = ASKED) -> dict[str, Any]:
        row = self.row()
        self.assertEqual("needs_input", row["state"])
        self.assertEqual(f"{detail}, waiting {int(NOW - since)}s", row["state_detail"])
        self.assertEqual(since, row["blocked_since"])
        return row

    def assert_not_waiting(self) -> dict[str, Any]:
        row = self.row()
        self.assertNotEqual("needs_input", row["state"])
        self.assertIsNone(row["blocked_since"])
        return row


class KiloRequestTest(WaitTestCase):
    def test_a_reader_sees_a_kilo_permission_request_in_needs_you(self) -> None:
        self.seed()

        row = self.assert_waiting("permission request")

        self.assertIsNone(row["turn"])

    def test_a_reader_sees_a_kilo_question_in_needs_you(self) -> None:
        self.seed(kilo_fixture.tool_data("question", "running", started=ASKED))

        self.assert_waiting("question")

    def test_a_reader_sees_each_of_kilos_own_asking_tools_in_needs_you(self) -> None:
        # `edit`, `apply_patch`, `webfetch` and `skill` are from Kilo's source at 7.11.3.
        tools = (
            "bash",
            "edit",
            "write",
            "apply_patch",
            "read",
            "glob",
            "grep",
            "todowrite",
            "task",
            "webfetch",
            "skill",
        )
        pid = self.seed()
        for tool in tools:
            with self.subTest(tool=tool):
                self.step(pid, kilo_fixture.tool_data(tool, "running", started=ASKED))
                self.assert_waiting("permission request")

    def test_an_approved_request_leaves_needs_you(self) -> None:
        pid = self.seed()
        self.assert_waiting("permission request")

        self.step(
            pid,
            kilo_fixture.tool_data("bash", "running", started=ASKED, metadata=ALLOWED_RUNNING),
        )

        self.assertEqual("working", self.assert_not_waiting()["state"])

    def test_a_refused_request_and_one_closed_by_ctrl_c_leave_needs_you(self) -> None:
        pid = self.seed()

        self.step(pid, kilo_fixture.tool_data("bash", "error", started=ASKED))

        self.assert_not_waiting()

    def test_an_answered_question_leaves_needs_you(self) -> None:
        pid = self.seed(kilo_fixture.tool_data("question", "running", started=ASKED))

        self.step(
            pid,
            kilo_fixture.tool_data(
                "question", "completed", started=ASKED, metadata=("answers", "truncated")
            ),
        )

        self.assert_not_waiting()

    def test_a_dismissed_question_leaves_needs_you(self) -> None:
        # The capture holds the event and not the stored part, so both endings.
        pid = self.seed(kilo_fixture.tool_data("question", "running", started=ASKED))
        for status in ("completed", "error"):
            with self.subTest(status=status):
                self.step(pid, kilo_fixture.tool_data("question", status, started=ASKED))
                self.assert_not_waiting()

    def test_a_shell_commands_second_request_shows(self) -> None:
        data = kilo_fixture.tool_data("bash", "running", started=ASKED - 60, metadata=ASKED_TWICE)
        self.seed(data, updated=ASKED)

        self.assert_waiting("permission request")

    def test_a_reader_sees_how_long_the_oldest_of_two_open_requests_has_stood(self) -> None:
        self.seed()
        with kilo_fixture.store(self.database) as db:
            older = kilo_fixture.tool_data("bash", "running", started=NOW - 50)
            kilo_fixture.add_tool(db, SID, f"msg_a1_{SID}", older, when=NOW - 50, tag="0")

        self.assert_waiting("permission request", since=NOW - 50)

    def test_a_writes_second_request_is_not_claimed(self) -> None:
        """Nothing captured tells it from a slow write, so it is left out and the docs say so."""
        for tool in ("write", "edit", "apply_patch"):
            with self.subTest(tool=tool):
                self.database.unlink(missing_ok=True)
                data = kilo_fixture.tool_data(tool, "running", started=ASKED, metadata=ASKED_TWICE)
                self.seed(data)

                self.assert_not_waiting()


class KiloLookAlikeTest(WaitTestCase):
    def test_an_approved_command_still_running_is_not_waiting(self) -> None:
        self.seed(
            kilo_fixture.tool_data("bash", "running", started=ASKED, metadata=ALLOWED_RUNNING)
        )

        self.assert_not_waiting()

    def test_a_tool_a_rule_allows_is_not_waiting(self) -> None:
        # It kept the open shape for 25 ms at most.
        self.seed(asked=NOW - 0.025)

        self.assert_not_waiting()

    def test_a_request_counts_only_after_it_has_stood_two_seconds(self) -> None:
        for age, state in ((1.9, "working"), (2.0, "needs_input")):
            with self.subTest(age=age):
                self.database.unlink(missing_ok=True)
                self.seed(asked=NOW - age)

                self.assertEqual(state, self.row()["state"])

    def test_a_second_request_counts_only_after_it_has_stood_two_seconds(self) -> None:
        data = kilo_fixture.tool_data("bash", "running", started=ASKED, metadata=ASKED_TWICE)
        self.seed(data, updated=NOW - 1)

        self.assert_not_waiting()

    def test_a_second_request_with_no_start_is_not_recognised(self) -> None:
        data = kilo_fixture.tool_data("bash", "running", started=ASKED, metadata=ASKED_TWICE)
        del data["state"]["time"]
        self.seed(data, updated=ASKED)

        self.assert_not_waiting()

    def test_a_custom_tool_that_runs_ten_seconds_is_not_waiting(self) -> None:
        for tool in ("deploy_preview", "myserver_search", "websearch"):
            with self.subTest(tool=tool):
                self.database.unlink(missing_ok=True)
                self.seed(kilo_fixture.tool_data(tool, "running", started=ASKED))

                self.assert_not_waiting()

    def test_an_unrecognised_part_is_not_a_wait(self) -> None:
        def part(**changes: Any) -> dict[str, Any]:
            data = kilo_fixture.tool_data("bash", "running", started=ASKED)
            for key, value in changes.items():
                holder = data if key in ("type", "tool", "state") else data["state"]
                holder[key] = value
            return data

        def without(key: str) -> dict[str, Any]:
            data = part()
            del data["state"][key]
            return data

        cases: dict[str, object] = {
            "another type": part(type="patch"),
            "a tool that is not a name": part(tool=["bash"]),
            "a state that is not an object": part(state="running"),
            "not yet running": part(status="pending"),
            "no input": without("input"),
            "no start": without("time"),
            "a start that is not a number": part(time={"start": "soon"}),
            "a start in the future": part(time={"start": (NOW + 3600) * 1000}),
            "an empty metadata": part(metadata=None),
            "a metadata that is not an object": part(metadata=["approval"]),
            "a metadata with no approval": part(metadata={"description": "x"}),
            "a part that is not an object": "[1, 2]",
            "a cut-off part": '{"type": "tool", "tool": "bash',
        }
        pid = self.seed()
        self.assert_waiting("permission request")
        for name, data in cases.items():
            with self.subTest(name), kilo_fixture.store(self.database) as db:
                text = data if isinstance(data, str) else json.dumps(data)
                db.execute("UPDATE part SET data = ? WHERE id = ?", (text, pid))
                db.commit()

                self.assert_not_waiting()

    def test_a_newest_message_of_unknown_role_is_not_read_past(self) -> None:
        self.seed()
        with kilo_fixture.store(self.database) as db:
            kilo_fixture.add_message(db, SID, "msg_new", {"role": "compaction"}, when=NOW - 5)

        self.assert_not_waiting()

    def test_an_opencode_session_with_the_same_open_part_is_not_waiting(self) -> None:
        opencode = self.root / "opencode" / "opencode.db"
        self.database = opencode
        self.seed()

        data = self.publish(self.root / "none.db", OPENCODE_DATA=str(opencode.parent))

        self.assertEqual("working", self.rows(data, "opencode")[SID]["state"])


class KiloHelperRequestTest(WaitTestCase):
    def ask_as_helper(self, *, sid: str = HELPER, parent: str = SID, asked: float = ASKED) -> str:
        return self.seed(sid=sid, parent=parent, title="Read the worker", asked=asked)

    def test_a_helpers_request_shows_on_its_parent_and_clears(self) -> None:
        self.delegate()
        pid = self.ask_as_helper()

        row = self.assert_waiting("a helper's permission request")

        self.assertEqual(["Read the worker"], [agent["name"] for agent in row["subagents"]])
        self.assertNotIn(HELPER, self.rows(self.publish()))
        self.step(
            pid,
            kilo_fixture.tool_data("bash", "running", started=ASKED, metadata=ALLOWED_RUNNING),
        )
        self.assertEqual("working", self.assert_not_waiting()["state"])

    def test_a_helper_that_waits_past_the_working_time_stays_listed(self) -> None:
        self.seed(
            kilo_fixture.tool_data(
                "task", "running", started=NOW - 1900, metadata=HELPER_STARTED, helper=HELPER
            ),
            asked=NOW - 1900,
        )
        self.ask_as_helper(asked=NOW - 1800)

        row = self.row()

        self.assertEqual("needs_input", row["state"])
        self.assertEqual("a helper's permission request, waiting 30m", row["state_detail"])
        self.assertEqual(["Read the worker"], [agent["name"] for agent in row["subagents"]])

    def test_a_waiting_helper_keeps_its_parent_inside_the_window(self) -> None:
        self.seed(
            kilo_fixture.tool_data(
                "task", "running", started=NOW - 90_000, metadata=HELPER_STARTED, helper=HELPER
            ),
            asked=NOW - 90_000,
        )
        self.ask_as_helper(asked=NOW - 3600)

        row = self.row()

        self.assertEqual("needs_input", row["state"])
        self.assertEqual(NOW - 3600, row["last_activity"])

    def test_a_helper_of_a_helper_shows_on_the_top_session(self) -> None:
        self.delegate()
        self.delegate(sid=HELPER, helper=NESTED)
        with kilo_fixture.store(self.database) as db:
            db.execute("UPDATE session SET parent_id = ? WHERE id = ?", (SID, HELPER))
        self.ask_as_helper(sid=NESTED, parent=HELPER)

        row = self.assert_waiting("a helper's permission request")

        self.assertIn("Read the worker", [agent["name"] for agent in row["subagents"]])
        self.answer()
        self.assert_not_waiting()

    def test_a_reader_sees_the_sessions_own_request_before_a_helpers(self) -> None:
        self.seed(kilo_fixture.tool_data("question", "running", started=ASKED))
        self.ask_as_helper(asked=NOW - 40)

        self.assert_waiting("question")

    def test_a_reader_sees_the_helper_that_has_waited_longest(self) -> None:
        self.delegate()
        self.ask_as_helper(asked=NOW - 20)
        self.seed(
            kilo_fixture.tool_data("question", "running", started=ASKED),
            sid=OTHER,
            parent=SID,
            title="Check the docs",
        )

        self.assert_waiting("a helper's permission request", since=NOW - 20)

    def test_a_helper_with_no_listed_session_above_it_shows_nowhere(self) -> None:
        self.delegate()
        self.ask_as_helper()
        with kilo_fixture.store(self.database) as db:
            db.execute("UPDATE session SET time_archived = 1 WHERE id = ?", (SID,))

        data = self.publish()

        self.assertEqual({}, self.rows(data))
        self.assertIsNone(self.harness(data)["error"])

    def test_two_helpers_that_name_each_other_as_parent_show_no_wait(self) -> None:
        self.seed(sid=OTHER)
        self.ask_as_helper(parent=NESTED)
        self.ask_as_helper(sid=NESTED, parent=HELPER)

        data = self.publish()

        self.assertEqual([OTHER], list(self.rows(data)))
        self.assertIsNone(self.harness(data)["error"])


class KiloAbandonedRequestTest(WaitTestCase):
    """Kilo records nothing when it is killed, so a killed request keeps its open shape."""

    def test_a_killed_session_leaves_once_resumed_and_answered(self) -> None:
        self.seed(asked=NOW - 3600, when=NOW - 5)
        self.assert_waiting_since_an_hour_ago()

        self.answer()

        self.assert_not_waiting()

    def assert_waiting_since_an_hour_ago(self) -> None:
        self.assertEqual("permission request, waiting 1h 0m", self.row()["state_detail"])

    def test_a_killed_session_leaves_when_it_ages_out(self) -> None:
        self.seed(asked=NOW - 90_000)

        self.assertEqual({}, self.rows(self.publish()))
        row = self.row(show_all=True)

        self.assertNotEqual("needs_input", row["state"])
        self.assertIsNone(row["blocked_since"])

    def test_a_new_message_without_an_answer_keeps_the_request(self) -> None:
        """Kilo's source can save a prompt while a permission is still open."""
        self.seed()
        with kilo_fixture.store(self.database) as db:
            kilo_fixture.add_prompt(db, SID, "Are you there?", when=NOW - 5, tag="2")

        self.assert_waiting("permission request")

    def test_a_killed_helper_clears_once_its_parent_answers(self) -> None:
        self.delegate()
        self.seed(sid=HELPER, parent=SID)
        self.assert_waiting("a helper's permission request")

        self.answer()

        row = self.assert_not_waiting()
        self.assertEqual("working", row["state"])

    def test_a_background_helpers_request_stands_after_its_parent_answers(self) -> None:
        # `background: true` is from Kilo's source at 7.11.3; no capture holds one.
        pid = self.delegate()
        data = kilo_fixture.tool_data(
            "task", "completed", started=ASKED - 40, metadata=HELPER_STARTED, helper=HELPER
        )
        data["state"]["metadata"]["background"] = True
        self.step(pid, data)
        self.seed(sid=HELPER, parent=SID)

        self.answer()

        self.assert_waiting("a helper's permission request")

    def test_a_helper_no_task_part_names_stays_until_it_ages_out(self) -> None:
        self.delegate(helper=OTHER)
        self.seed(sid=HELPER, parent=SID)

        self.answer()

        self.assert_waiting("a helper's permission request")


class KiloWaitPrivacyTest(WaitTestCase):
    def test_a_reader_never_sees_the_command_or_the_question(self) -> None:
        marker = "quaggamarker"
        cases = (
            ("bash", {"command": f"rm {marker}", "description": marker}),
            ("question", {"questions": [{"question": marker, "header": marker}]}),
        )
        for tool, tool_input in cases:
            with self.subTest(tool=tool):
                self.database.unlink(missing_ok=True)
                self.delegate()
                self.seed(
                    kilo_fixture.tool_data(tool, "running", started=ASKED, tool_input=tool_input),
                    sid=HELPER,
                    parent=SID,
                )

                data = self.publish()

                self.assertEqual("needs_input", self.rows(data)[SID]["state"])
                self.assertNotIn(marker, json.dumps(data))
                self.assertNotIn(marker, "\n".join(terminal_sessions.render_sessions(data)))

    def test_a_part_that_cannot_be_read_costs_only_that_sessions_wait(self) -> None:
        pid = self.seed()
        self.seed(sid=OTHER)
        with kilo_fixture.store(self.database) as db:
            db.execute("UPDATE part SET data = CAST(X'7bff' AS TEXT) WHERE id = ?", (pid,))

        data = self.publish()

        rows = self.rows(data)
        self.assertNotEqual("needs_input", rows[SID]["state"])
        self.assertIn(sessions.UNREAD_HISTORY, rows[SID]["source_gaps"])
        self.assertEqual("needs_input", rows[OTHER]["state"])
        self.assertIsNone(self.harness(data)["error"])


if __name__ == "__main__":
    unittest.main()
