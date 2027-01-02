"""Launch records are observations, never proof that a process is running."""

from __future__ import annotations

import contextlib
import copy
import datetime as dt
import json
import unittest
from typing import TYPE_CHECKING, Any
from unittest import mock

if TYPE_CHECKING:
    from pathlib import Path

from compass_runtime import (
    check_results,
    claude_checks,
    compass_turns,
    declared_scripts,
    harness_prompts,
    levels,
    live_estimate,
    press_checks,
    reading_ledger,
    semantic_facts,
    shell_calls,
    tool_entries,
    tool_tally,
)
from compass_runtime.redaction import words as redaction_words
from compass_runtime.state import build_runtime_state

from .test_claude_checks import START, ClaudeChecksTestCase
from .test_levels import check, evidence, intent, scan
from .test_live_estimate import saved_row


class DelegatedWorkLaunchFacts(ClaudeChecksTestCase):
    def launches(self) -> list[dict[str, Any]]:
        return [row for row in self.read()[0] if row["kind"] == "background_launch"]

    def launch_facts(self) -> list[Any]:
        """Everything the reader's launch counts and times are worked out from."""
        config, path = self.config, str(self.path)
        tally = press_checks._delegated_tally(
            config, path, claude_checks._subagent_transcripts(path)
        )
        answers = {
            call: tally.results.get(tool_entries._launch_record_id(call, "parent"))
            for call in tally.launches
        }
        return [
            list(tally.launches.items()),
            tally.unwatched_calls,
            tally.explicit_background_calls,
            {call: found and found.block.get("is_error") for call, found in answers.items()},
            tally.reads_from,
            tally.parent_failed,
            tally.last_turn_floor,
        ]

    def assert_the_full_record_agrees(self) -> list[Any]:
        """The launches-only read and the whole record must give the same launches."""

        def whole(build: Any) -> Any:
            return lambda *args, **named: build(*args, **{**named, "launches_only": False})

        quick = self.launch_facts()
        with (
            mock.patch.object(
                claude_checks, "_live_check_scan", whole(claude_checks._live_check_scan)
            ),
            mock.patch.object(
                claude_checks, "_tally_from_scan", whole(claude_checks._tally_from_scan)
            ),
        ):
            self.assertEqual(self.launch_facts(), quick)
        return quick

    def read(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        # So every launch shape a test here writes is also read the quick way.
        found = super().read()
        self.assert_the_full_record_agrees()
        return found

    def test_a_reader_gets_the_same_launches_without_the_whole_record_being_built(self) -> None:
        moved = "Command running in background with ID: b7."
        for command, output, extra in (
            ("worker &", "", {}),
            ("a & b & wait", "", {}),
            ("(mypy a.py) & (mypy b.py) & wait", "", {}),
            ("bash -c 'a & b'", "", {}),
            # Starts background work with no `&` written in it.
            ("bash -c $'sleep 5 \\x26'", "", {}),
            ("nohup worker &", "", {}),
            ("nohup worker", "", {}),
            ("a && b", "", {}),
            ("echo 'a & b'", "", {}),
            ("echo 'unclosed &", "", {}),
            ("echo 'unclosed", "", {"run_in_background": True}),
            ("worker", "", {"run_in_background": True}),
            ("worker", moved, {}),
            ("c & d", moved, {}),
            ("pytest & ", "1 passed", {"is_error": True}),
        ):
            self.session.bash(command, output, **extra)
        never_ran = self.session.call("Bash", {"command": "worker &"})
        self.session.result(never_ran, "Permission denied by user", is_error=True)
        self.session.call("Bash", {"command": "still-running &"})
        for tool in ("Agent", "Task", "Monitor"):
            self.session.call(tool, {"run_in_background": True, "name": "reviewer"})
            self.session.call(tool, {"name": "waited-for"})
        refused = self.session.call("Agent", {"run_in_background": True})
        self.session.result(refused, "no", is_error=True)
        self.session.write("src/app.py")
        self.background("b8")
        self.stop("b8", is_error=False, text="Successfully stopped task: b8 (server)")
        self.session.save(self.path)

        launches = dict(self.assert_the_full_record_agrees()[0])
        self.assertEqual(15, len(launches))
        self.assertEqual(17, sum(row["count"] for row in launches.values()))
        self.assertEqual(1, sum(row["completed_at"] is not None for row in launches.values()))

    def test_a_reader_is_not_kept_waiting_for_work_the_launches_do_not_need(self) -> None:
        self.session.prompt("Fix the parser")
        self.session.bash("pytest tests & ", "1 passed")
        self.session.bash("API_TOKEN=hunter2hunter2 pytest", "2 passed")
        self.session.write("src/app.py")
        opened = {"number": 4, "url": "https://github.com/example/repo/pull/4"}
        self.session.result(
            self.session.call("Bash", {"command": "gh pr create"}),
            opened["url"],
            tool_use_result={"gitOperation": {"pr": {"action": "created", **opened}}},
        )
        self.session.save(self.path)
        unneeded: tuple[tuple[Any, str], ...] = (
            (declared_scripts, "_declared_scripts"),
            (check_results, "_redacted"),
            (check_results, "_call_tail"),
            (redaction_words, "masked_values"),
            (shell_calls, "_ShellCall"),
            (claude_checks, "_last_person_at"),
            (claude_checks, "_claude_helpers"),
            (compass_turns, "launcher_calls"),
        )

        def calls(read: Any) -> dict[str, int]:
            with contextlib.ExitStack() as stack:
                seen = {
                    name: stack.enter_context(
                        mock.patch.object(module, name, wraps=getattr(module, name))
                    )
                    for module, name in unneeded
                }
                read()
                return {name: spy.call_count for name, spy in seen.items()}

        # The whole record needs each of them, so a count of none below means it was skipped.
        self.assertNotIn(0, calls(super().read).values())
        self.assertEqual({name: 0 for _module, name in unneeded}, calls(self.published))
        # File writes and pull requests are skipped by the tally itself, so its own rows say so.
        scan = super().read()[1]
        self.assertEqual((1, 1), (scan["written_paths"], scan["pull_requests"]))
        tally = press_checks._delegated_tally(self.config, str(self.path), [])
        self.assertEqual(({}, {}), (tally.writes, tally.prs))

    def test_a_long_command_output_is_joined_once_for_its_result_and_once_for_its_launch(
        self,
    ) -> None:
        result = check_results._Result({"content": [{"text": "first"}, {"text": "second"}]}, 5)
        results = {"call": result, tool_entries._launch_record_id("call", "parent"): result}
        tally = tool_tally._ToolReportTally(results, str(self.cwd))
        with mock.patch.object(
            check_results, "_tool_result_text", wraps=check_results._tool_result_text
        ) as joined:
            tally.add(1, str(self.cwd), "call", "Bash", {"command": "echo test"})
        self.assertEqual(2, joined.call_count)

    def summary(self) -> dict[str, Any]:
        self.session.save(self.path)
        self.assert_the_full_record_agrees()
        return self.published()

    def published(self) -> dict[str, Any]:
        return press_checks.delegated_work_published(
            self.config, str(self.path), own_activity=0, now=10**10
        )

    def test_a_reader_is_not_told_a_shell_job_never_finished(self) -> None:
        for command in ("worker &", "(mypy a.py) & (mypy b.py) & wait", "nohup worker &"):
            self.session.bash(command, "")
        row = self.summary()
        self.assertEqual(0, row["delegated_launches"])
        self.assertEqual(0, row["delegated_unpaired"])
        self.assertIsNone(row["delegated_quiet_since"])
        self.assertIsNone(row["delegated_latest_launch_at"])

    def test_a_shell_job_still_holds_back_the_drift_floor(self) -> None:
        self.session.bash("(mypy a.py) & (mypy b.py) & wait", "")
        self.assertEqual(2, self.read()[1]["background_unpaired"])
        self.assertEqual(2, self.read()[1]["background"])

    def test_a_reader_still_sees_a_background_call_that_holds_shell_jobs(self) -> None:
        self.session.bash("a & b & wait", "", run_in_background=True)
        self.session.bash("c & d", "Command running in background with ID: b2.")
        self.session.bash(
            "e & f",
            "Command did not complete within its 120s timeout and was moved to the background",
        )
        self.assertEqual(3, self.summary()["delegated_unpaired"])

    def test_a_reader_still_sees_a_shell_job_claude_code_moved_to_the_background(self) -> None:
        for text in (
            (
                "Command was moved to the background (ID: b1) so that a message that arrived "
                "while it was running can reach you; it was not interrupted."
            ),
            "Command was manually backgrounded by user with ID: b1. ",
        ):
            with self.subTest(text):
                self.setUp()
                call = self.session.call("Bash", {"command": "npm run dev & npm run test:watch"})
                self.session.result(call, text, tool_use_result={"backgroundTaskId": "b1"})
                row = self.summary()
                self.assertEqual(1, row["delegated_launches"])
                self.assertEqual(1, row["delegated_unpaired"])

    def test_a_reader_still_sees_a_background_call_with_no_ending_after_30_minutes(self) -> None:
        self.session.bash(
            "server", "Command running in background with ID: b1", run_in_background=True
        )
        row = self.summary()
        self.assertEqual(1, row["delegated_unpaired"])
        self.assertIsNotNone(row["delegated_quiet_since"])

    def background(self, task_id: str = "b1") -> str:
        call = self.session.call("Bash", {"command": "server", "run_in_background": True})
        self.session.result(
            call,
            f"Command running in background with ID: {task_id}.",
            tool_use_result={"backgroundTaskId": task_id},
        )
        return call

    def stop(self, task_id: str, *, is_error: bool, text: str) -> None:
        read = self.session.call("TaskStop", {"task_id": task_id})
        self.session.result(read, text, is_error=is_error)

    def test_a_reader_is_told_a_launch_the_session_stopped_has_finished(self) -> None:
        self.background()
        self.stop(
            "b1",
            is_error=False,
            text='{"message":"Successfully stopped task: b1 (server)","task_id":"b1"}',
        )
        self.assertEqual(0, self.summary()["delegated_unpaired"])

    def test_a_reader_is_told_a_plain_text_stop_that_names_the_task_finished_it(self) -> None:
        self.background()
        self.stop("b1", is_error=False, text="Successfully stopped task: b1 (server)")
        self.assertEqual(0, self.summary()["delegated_unpaired"])

    def test_a_reader_is_still_told_of_a_launch_a_stop_only_quotes_success_for(self) -> None:
        for text in (
            '{"message":"Could not stop b1. Expected: Successfully stopped task","task_id":"b1"}',
            '{"message":"Successfully stopped task: b9 (server)","task_id":"b9"}',
            '{"message":"Successfully stopped task: b1 (server)"}',
            '{"task_id":"b1"}',
            '["Successfully stopped task: b1"]',
            "Could not stop b1. Expected: Successfully stopped task: b1",
            "Successfully stopped task: b10 (server)",
            "Successfully stopped task",
            "[" * 100_000,
        ):
            with self.subTest(text[:80]):
                self.setUp()
                self.background()
                self.stop("b1", is_error=False, text=text)
                self.assertEqual(1, self.summary()["delegated_unpaired"])

    def test_a_reader_is_still_told_of_a_launch_a_stop_failed_on(self) -> None:
        self.background()
        self.stop("b1", is_error=True, text="No task found with ID: b1")
        self.stop("b1", is_error=True, text="Successfully stopped task: b1")
        self.stop("b1", is_error=False, text="Task b1 is not running")
        self.stop(
            "b2", is_error=False, text='{"message":"Successfully stopped task: b2","task_id":"b2"}'
        )
        self.assertEqual(1, self.summary()["delegated_unpaired"])

    def queued(self, call: str, *, operation: str = "enqueue", status: str = "killed") -> None:
        self.session.rows.append(
            {
                "type": "queue-operation",
                "operation": operation,
                "timestamp": self.session._stamp(),
                "sessionId": self.session.rows[0]["sessionId"],
                "content": (
                    "<task-notification>\n<task-id>b1</task-id>\n"
                    f"<tool-use-id>{call}</tool-use-id>\n<status>{status}</status>\n"
                    "<summary>Background command was stopped</summary>\n</task-notification>"
                ),
            }
        )

    def test_a_reader_is_told_a_launch_killed_at_close_has_finished(self) -> None:
        for operation in ("enqueue", "remove"):
            with self.subTest(operation):
                self.setUp()
                self.queued(self.background(), operation=operation)
                self.assertEqual(0, self.summary()["delegated_unpaired"])

    def test_a_reader_is_still_told_of_a_launch_another_notice_does_not_name(self) -> None:
        self.background()
        self.queued("toolu_999")
        self.assertEqual(1, self.summary()["delegated_unpaired"])

    def test_a_reader_is_still_told_of_a_launch_a_queued_message_only_mentions(self) -> None:
        call = self.background()
        self.queued(call)
        self.session.rows[-1]["content"] = (
            "What does this mean? " + self.session.rows[-1]["content"]
        )
        self.assertEqual(1, self.summary()["delegated_unpaired"])

    def test_a_reader_is_still_told_of_a_launch_a_person_queued_a_notice_about(self) -> None:
        for name, before, after in (
            ("text after", "", "\nDoes this look like the right format?"),
            ("two notices", "", "\n<task-notification>\n</task-notification>"),
            ("an opening tag inside", "<task-notification>\n", ""),
            ("a closing tag inside", "", "\n</task-notification>"),
        ):
            with self.subTest(name):
                self.setUp()
                self.queued(self.background())
                row = self.session.rows[-1]
                row["content"] = before + row["content"] + after
                self.assertEqual(1, self.summary()["delegated_unpaired"])

    def test_a_reader_is_still_told_of_a_launch_a_queued_notice_has_no_task_id_for(self) -> None:
        for name, old, new in (
            ("no task id", "<task-id>b1</task-id>\n", ""),
            ("another task id", "<task-id>b1</task-id>", "<task-id>b9</task-id>"),
        ):
            with self.subTest(name):
                self.setUp()
                self.queued(self.background())
                row = self.session.rows[-1]
                row["content"] = row["content"].replace(old, new)
                self.assertEqual(1, self.summary()["delegated_unpaired"])

    def test_a_reader_is_still_told_of_a_queued_notice_for_a_launch_with_no_task_id(self) -> None:
        call = self.session.call("Bash", {"command": "server", "run_in_background": True})
        self.session.result(call, "Command running in background with ID: b1.")
        self.queued(call)
        self.assertEqual(1, self.summary()["delegated_unpaired"])

    def test_a_reader_is_told_a_queued_notice_with_space_around_it_finished_the_launch(
        self,
    ) -> None:
        self.queued(self.background())
        row = self.session.rows[-1]
        row["content"] = "\n  " + row["content"] + "\n"
        self.assertEqual(0, self.summary()["delegated_unpaired"])

    def test_a_queue_record_with_no_text_is_passed_over(self) -> None:
        self.queued(self.background(), operation="dequeue")
        del self.session.rows[-1]["content"]
        self.assertEqual(1, self.summary()["delegated_unpaired"])

    def test_a_reader_is_not_told_of_a_shell_job_with_no_result_yet(self) -> None:
        self.session.call("Bash", {"command": "worker &"})
        self.assertEqual(0, self.summary()["delegated_unpaired"])

    def test_a_replayed_estimate_keeps_a_shell_job_holding_back_the_floor(self) -> None:
        self.session.bash("worker &", "")
        self.session.bash("pytest", "2 passed")
        self.session.save(self.path)
        before = live_estimate.for_session(
            self.config, saved_row(), str(self.path), [], floor=None, now=10**10
        )
        self.assertIn(levels.REASON_BACKGROUND_RUN, before["reasons"])
        self.session.bash("ls", "a")
        self.session.save(self.path)
        after = live_estimate.for_session(
            self.config, saved_row(), str(self.path), [], floor=None, now=10**10
        )
        self.assertIn(levels.REASON_BACKGROUND_RUN, after["reasons"])

    def test_shell_background_forms_have_timed_facts(self) -> None:
        for command, extra in [
            ("worker", {"run_in_background": True}),
            ("nohup worker &", {}),
            ("worker &", {}),
        ]:
            with self.subTest(command=command):
                self.session.bash(command, "", **extra)
        self.assertEqual(3, len(self.launches()))
        self.assertTrue(all(row["at"] > 0 for row in self.launches()))
        self.assertTrue(all(row["subject"] == "launch" for row in self.launches()))

    def test_agent_and_monitor_launch_without_publishing_the_task(self) -> None:
        for tool in ("Agent", "Monitor"):
            self.session.call(tool, {"run_in_background": True, "prompt": "PRIVATE_TASK_WORDS"})
        self.assertEqual(2, len(self.launches()))
        self.assertNotIn("PRIVATE_TASK_WORDS", str(self.launches()))

    def test_completed_notification_pairs_by_tool_id(self) -> None:
        call = self.session.bash(
            "worker", "Command running in background with ID: b1", run_in_background=True
        )
        self.session._entry(
            "user",
            [
                {
                    "type": "text",
                    "text": f"<task-notification><task-id>b1</task-id><tool-use-id>{call}</tool-use-id><status>completed</status><summary>PRIVATE_OUTPUT</summary></task-notification>",
                }
            ],
        )
        launch = self.launches()[0]
        self.assertIsNotNone(launch["completed_at"])
        self.assertGreater(launch["completed_at"], launch["at"])
        self.assertEqual(0, self.read()[1]["background_unpaired"])
        self.assertNotIn("PRIVATE_OUTPUT", str(launch))

    def test_running_task_output_does_not_complete_a_launch(self) -> None:
        self.session.bash("worker", run_in_background=True)
        read = self.session.call("TaskOutput", {"task_id": "b1"})
        self.session.result(
            read, "PRIVATE_OUTPUT", tool_use_result={"task": {"id": "b1", "status": "running"}}
        )
        self.assertEqual(1, self.read()[1]["background_unpaired"])

    def test_notification_is_not_a_person_direction(self) -> None:
        self.assertTrue(
            harness_prompts.injected_prompt(
                "<task-notification><status>completed</status></task-notification>", "claude"
            )
        )

    def test_launch_summary_has_absence_and_quiet_threshold(self) -> None:
        self.session.bash("worker", run_in_background=True)
        self.session.save(self.path)
        result = press_checks.delegated_work_published(
            self.config, str(self.path), own_activity=0, now=10**10
        )
        self.assertEqual(1, result["delegated_unpaired"])
        self.assertIsNotNone(result["delegated_quiet_since"])
        self.assertEqual("unattributed", result["delegated_visibility"])

    def test_notification_pairs_task_id_from_launch_result(self) -> None:
        call = self.session.call("Bash", {"command": "worker", "run_in_background": True})
        self.session.result(call, "Started", tool_use_result={"backgroundTaskId": "b1"})
        self.session._entry(
            "user",
            [
                {
                    "type": "text",
                    "text": "<task-notification><task-id>b1</task-id><status>completed</status></task-notification>",
                }
            ],
        )
        self.assertEqual(0, self.read()[1]["background_unpaired"])

    def test_terminal_task_output_pairs_but_does_not_publish_output(self) -> None:
        call = self.session.call("Bash", {"command": "worker", "run_in_background": True})
        self.session.result(call, "Started", tool_use_result={"backgroundTaskId": "b1"})
        read = self.session.call("TaskOutput", {"task_id": "b1"})
        self.session.result(
            read, "PRIVATE_OUTPUT", tool_use_result={"task": {"id": "b1", "status": "completed"}}
        )
        self.assertEqual(0, self.read()[1]["background_unpaired"])
        self.assertNotIn("PRIVATE_OUTPUT", str(self.launches()))

    def test_unrelated_notification_cannot_complete_a_launch(self) -> None:
        self.session.bash("worker &")
        self.session._entry(
            "user",
            [
                {
                    "type": "text",
                    "text": "<task-notification><task-id>different</task-id><status>completed</status></task-notification>",
                }
            ],
        )
        self.assertEqual(1, self.read()[1]["background_unpaired"])

    def test_rejected_agent_is_no_launch(self) -> None:
        call = self.session.call("Agent", {"run_in_background": True})
        self.session.result(call, "Rejected", is_error=True)
        self.assertEqual([], self.launches())

    def test_nohup_alone_is_not_a_background_launch(self) -> None:
        self.session.bash("nohup worker")
        self.assertEqual([], self.launches())

    def test_summary_is_measured_zero_only_when_a_transcript_was_read(self) -> None:
        self.session.save(self.path)
        measured = press_checks.delegated_work_published(
            self.config, str(self.path), own_activity=0, now=10**10
        )
        absent = press_checks.delegated_work_published(
            self.config, None, own_activity=0, now=10**10
        )
        self.assertEqual(0, measured["delegated_launches"])
        self.assertIsNone(absent["delegated_launches"])

    def test_summary_timer_advances_without_rescanning(self) -> None:
        self.session.bash("worker", run_in_background=True)
        self.session.save(self.path)
        state = build_runtime_state(self.config, started=0)
        activity = self.launches()[0]["at"] + 10
        before = press_checks.delegated_work_published(
            self.config, str(self.path), own_activity=activity, now=activity + 1799, state=state
        )
        after = press_checks.delegated_work_published(
            self.config, str(self.path), own_activity=activity, now=activity + 1800, state=state
        )
        self.assertIsNone(before["delegated_quiet_since"])
        self.assertEqual(activity, after["delegated_quiet_since"])
        self.assertEqual(1, len(state.delegated_work_cache))

    def test_a_later_person_turn_does_not_raise_last_turn_quiet(self) -> None:
        self.session.bash("worker", run_in_background=True)
        self.session.prompt("Start a separate task.")
        self.session.save(self.path)
        row = press_checks.delegated_work_published(
            self.config, str(self.path), own_activity=0, now=10**10
        )
        self.assertIsNone(row["delegated_quiet_since"])

    def test_failed_read_does_not_publish_a_measured_zero(self) -> None:
        row = press_checks.delegated_work_published(
            self.config, str(self.path), own_activity=0, now=10**10
        )
        self.assertIsNone(row["delegated_launches"])
        self.assertEqual("partial", row["delegated_visibility"])

    def test_no_more_flag_is_invented_by_completed_launches(self) -> None:
        for _index in range(13):
            call = self.session.bash("worker &")
            self.session._entry(
                "user",
                [
                    {
                        "type": "text",
                        "text": f"<task-notification><tool-use-id>{call}</tool-use-id><status>completed</status></task-notification>",
                    }
                ],
            )
        self.assertEqual(0, self.read()[1]["more"])

    def test_semantic_fact_keeps_launch_times_and_count(self) -> None:
        self.session.bash("worker &")
        source = self.launches()[0]
        fact = semantic_facts._semantic_fact_from_event(
            source, "background_launch", "tool_report", ""
        )
        self.assertEqual("tool_report", fact["type"])
        self.assertEqual(1, fact["count"])
        self.assertEqual(source["last_activity_at"], fact["last_activity_at"])

    def test_launch_is_never_sent_as_model_evidence_of_work(self) -> None:
        self.session.bash("worker &")
        source = self.launches()[0]
        fact = semantic_facts._semantic_fact_from_event(
            source, "background_launch", "tool_report", ""
        )
        self.assertEqual(
            (), reading_ledger.build_ledger([fact], "claude", self.path.stem[:8], tool_output={})
        )

    def test_agent_notification_result_is_terminal_without_status(self) -> None:
        call = self.session.call("Agent", {"run_in_background": True})
        self.session.result(call, "Started", tool_use_result={"agentId": "a1"})
        self.session._entry(
            "user",
            [
                {
                    "type": "text",
                    "text": "<task-notification><task-id>a1</task-id><result>PRIVATE_OUTPUT</result></task-notification>",
                }
            ],
        )
        self.assertEqual(0, self.read()[1]["background_unpaired"])
        self.assertNotIn("PRIVATE_OUTPUT", str(self.launches()))

    def test_named_child_activity_is_used_without_its_words(self) -> None:
        call = self.session.call("Agent", {"run_in_background": True})
        self.session.result(call, "Started", tool_use_result={"agentId": "a1"})
        self.session.save(self.path)
        child = self.path.with_suffix("") / "subagents" / "agent-a1.jsonl"
        child.parent.mkdir(parents=True)
        at = START + dt.timedelta(minutes=10)
        child.write_text(
            json.dumps(
                {
                    "type": "assistant",
                    "agentId": "a1",
                    "isSidechain": True,
                    "timestamp": at.isoformat(),
                    "message": {
                        "role": "assistant",
                        "content": [{"type": "text", "text": "PRIVATE_CHILD_WORDS"}],
                    },
                }
            )
            + "\n"
        )
        state = build_runtime_state(self.config, started=0)
        row = press_checks.delegated_work_published(
            self.config, str(self.path), own_activity=0, now=at.timestamp() + 60, state=state
        )
        self.assertEqual(at.timestamp(), row["delegated_last_activity_at"])
        self.assertIsNone(row["delegated_quiet_since"])
        self.assertEqual("linked", row["delegated_visibility"])
        self.assertNotIn("PRIVATE_CHILD_WORDS", str(row))

    def test_live_replay_refreshes_a_notification_with_no_new_call(self) -> None:
        call = self.session.bash("worker &")
        self.session.bash("pytest", "2 passed")
        self.session.save(self.path)
        before = live_estimate.for_session(
            self.config, saved_row(), str(self.path), [], floor=None, now=10**10
        )
        self.assertIn(levels.REASON_BACKGROUND_RUN, before["reasons"])
        self.session._entry(
            "user",
            [
                {
                    "type": "text",
                    "text": f"<task-notification><tool-use-id>{call}</tool-use-id><status>completed</status></task-notification>",
                }
            ],
        )
        self.session.save(self.path)
        after = live_estimate.for_session(
            self.config, saved_row(), str(self.path), [], floor=None, now=10**10
        )
        self.assertNotIn(levels.REASON_BACKGROUND_RUN, after["reasons"])

    def child_rows(self, name: str, rows: list[dict[str, Any]]) -> Path:
        child = self.path.with_suffix("") / "subagents" / name
        child.parent.mkdir(parents=True, exist_ok=True)
        child.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
        return child

    def notification(self, call_id: str, *, sidechain: bool) -> dict[str, Any]:
        return {
            "type": "user",
            "isSidechain": sidechain,
            "timestamp": (START + dt.timedelta(minutes=2)).isoformat(),
            "message": {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": f"<task-notification><tool-use-id>{call_id}</tool-use-id><status>completed</status></task-notification>",
                    }
                ],
            },
        }

    def test_collector_supplied_compaction_cannot_replace_parent_launch(self) -> None:
        self.session.bash("worker", run_in_background=True)
        self.session.save(self.path)
        copied = dict(self.session.rows[1], isSidechain=True)
        child = self.child_rows("agent-acompact-example.jsonl", [copied])
        row = press_checks.delegated_work_published(
            self.config, str(self.path), own_activity=0, now=10**10, child_paths=[str(child)]
        )
        self.assertEqual(1, row["delegated_launches"])
        self.assertEqual(1, row["delegated_unpaired"])
        self.assertIsNotNone(row["delegated_quiet_since"])

    def test_child_own_completion_retires_only_its_launch(self) -> None:
        call = self.session.bash("worker &")
        self.session.save(self.path)
        copied = dict(self.session.rows[1], isSidechain=True)
        self.child_rows("agent-acde.jsonl", [copied, self.notification(call, sidechain=True)])
        tally = claude_checks._claude_tally(self.config, str(self.path))
        self.assertEqual(2, len(tally.launches))
        self.assertEqual(1, tally.scan["background_unpaired"])
        self.assertIsNone(tally.launches[call]["completed_at"])

    def test_sibling_completion_cannot_complete_another_stream(self) -> None:
        call = self.session.bash("worker &")
        copied = dict(self.session.rows[1], isSidechain=True)
        self.session.rows = self.session.rows[:1]
        self.session.save(self.path)
        self.child_rows("agent-acde.jsonl", [copied, self.notification(call, sidechain=True)])
        self.child_rows("agent-bcde.jsonl", [copied])
        tally = claude_checks._claude_tally(self.config, str(self.path))
        self.assertEqual(2, len(tally.launches))
        self.assertEqual(1, tally.scan["background_unpaired"])

    def test_child_rejected_result_cannot_reject_parent_launch(self) -> None:
        call = self.session.call("Agent", {"run_in_background": True})
        copied = dict(self.session.rows[1], isSidechain=True)
        self.session.result(call, "Rejected", is_error=True)
        rejected = dict(self.session.rows[2], isSidechain=True)
        self.session.rows = self.session.rows[:2]
        self.session.save(self.path)
        self.child_rows("agent-acde.jsonl", [copied, rejected])
        tally = claude_checks._claude_tally(self.config, str(self.path))
        self.assertEqual(1, len(tally.launches))
        self.assertIn(call, tally.launches)

    def test_child_launch_completion_clears_the_floor(self) -> None:
        call = self.session.bash("worker &")
        copied = dict(self.session.rows[1], isSidechain=True)
        self.session.rows = self.session.rows[:1]
        self.session.save(self.path)
        self.child_rows("agent-acde.jsonl", [copied, self.notification(call, sidechain=True)])
        self.assertEqual(0, self.read()[1]["background_unpaired"])

    def test_child_terminal_task_output_uses_its_own_metadata(self) -> None:
        call = self.session.call("Bash", {"command": "worker", "run_in_background": True})
        self.session.result(call, "Started", tool_use_result={"backgroundTaskId": "b1"})
        read = self.session.call("TaskOutput", {"task_id": "b1"})
        self.session.result(
            read, "PRIVATE_OUTPUT", tool_use_result={"task": {"id": "b1", "status": "completed"}}
        )
        child = [dict(row, isSidechain=True) for row in self.session.rows[1:]]
        self.session.rows = self.session.rows[:1]
        self.session.save(self.path)
        self.child_rows("agent-acde.jsonl", child)
        self.assertEqual(0, self.read()[1]["background_unpaired"])
        self.assertNotIn("PRIVATE_OUTPUT", str(self.launches()))

    def test_child_late_completion_refreshes_live_cache(self) -> None:
        call = self.session.bash("worker &")
        copied = dict(self.session.rows[1], isSidechain=True)
        self.session.rows = self.session.rows[:1]
        self.session.bash("pytest", "2 passed")
        self.session.save(self.path)
        child = self.child_rows("agent-acde.jsonl", [copied])
        before = live_estimate.for_session(
            self.config, saved_row(), str(self.path), [], floor=None, now=10**10
        )
        self.assertIn(levels.REASON_BACKGROUND_RUN, before["reasons"])
        child.write_text(
            child.read_text() + json.dumps(self.notification(call, sidechain=True)) + "\n"
        )
        after = live_estimate.for_session(
            self.config, saved_row(), str(self.path), [], floor=None, now=10**10
        )
        self.assertNotIn(levels.REASON_BACKGROUND_RUN, after["reasons"])

    def result_collision(
        self, command: str, output: str, *, rejected: bool
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        self.session.bash("pytest", "2 passed")
        self.session.save(self.path)
        child_call = copy.deepcopy(self.session.rows[1])
        child_call["isSidechain"] = True
        child_call["message"]["content"][0]["input"]["command"] = command
        child = self.child_rows("agent-acde.jsonl", [child_call])
        row = saved_row(annotation_goal="Run tests", annotation_line_1="Tests pass")
        before = live_estimate.for_session(
            self.config, row, str(self.path), [], floor=None, now=10**10
        )
        child_result = copy.deepcopy(self.session.rows[2])
        child_result["isSidechain"] = True
        child_result["message"]["content"][0].update(content=output, is_error=rejected)
        child.write_text(child.read_text() + json.dumps(child_result) + "\n")
        after = live_estimate.for_session(
            self.config, row, str(self.path), [], floor=None, now=10**10
        )
        fresh = live_estimate._replay(
            self.config, str(self.path), row["sid"], live_estimate.saved_intent(row), 0, None
        ).found
        return before, after, fresh

    def test_late_child_rejection_retires_launch_in_cached_replay(self) -> None:
        before, after, fresh = self.result_collision("worker &", "Rejected", rejected=True)
        self.assertIn(levels.REASON_BACKGROUND_RUN, before["reasons"])
        self.assertNotIn(levels.REASON_BACKGROUND_RUN, after["reasons"])
        self.assertEqual(fresh["level"], after["level"])
        self.assertEqual(fresh["reasons"], after["reasons"])

    def test_late_child_background_result_blocks_cached_reassurance(self) -> None:
        before, after, fresh = self.result_collision(
            "pytest", "Command running in background with ID: b1.", rejected=False
        )
        self.assertNotIn(levels.REASON_BACKGROUND_RUN, before["reasons"])
        self.assertIn(levels.REASON_BACKGROUND_RUN, after["reasons"])
        self.assertEqual(fresh["level"], after["level"])
        self.assertEqual(fresh["reasons"], after["reasons"])

    def test_parent_sidechain_notification_is_not_parent_completion(self) -> None:
        call = self.session.bash("worker &")
        self.session.rows.append(self.notification(call, sidechain=True))
        self.assertEqual(1, self.read()[1]["background_unpaired"])


class DelegatedWorkFloor(unittest.TestCase):
    def test_completed_launch_does_not_block_the_floor(self) -> None:
        facts = evidence(
            [check("c1", 100, "passed")], scan(passed=1, background=1, background_unpaired=0)
        )
        self.assertNotIn(
            levels.REASON_BACKGROUND_RUN, levels.live_level(facts, intent("Tests pass")).reasons
        )

    def test_unpaired_launch_blocks_the_floor(self) -> None:
        facts = evidence(
            [check("c1", 100, "passed")], scan(passed=1, background=1, background_unpaired=1)
        )
        self.assertIn(
            levels.REASON_BACKGROUND_RUN, levels.live_level(facts, intent("Tests pass")).reasons
        )
