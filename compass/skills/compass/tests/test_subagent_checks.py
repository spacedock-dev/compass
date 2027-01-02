"""DRC-4687 and DRC-4709's subagent item: a subagent's checks and writes are the parent's.

DEC-23's amendment of 2026-09-28 (docs/design-reading-a-session.md) is the ruling. Every
fixture is built from the field shapes in
`docs/captures/claude/subagent-transcript-shapes-2.1.281-macos.jsonl`: a subagent writes its
own transcript at `<session id>/subagents/agent-<id>.jsonl` beside the parent's, every record
in it is a sidechain carrying the parent's `sessionId` and its own `agentId`, and the parent's
Agent result names that id. No text here came from a real transcript.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import heapq
import json
import os
import re
from pathlib import Path
from typing import Any, cast
from unittest import mock

from compass_runtime import (
    claude_checks,
    frozen_facts,
    http_press,
    levels,
    observer,
    press_checks,
    project_context,
    reading,
    reading_prompt,
    reading_records,
    reading_wording,
)
from compass_runtime import io as runtime_io
from compass_runtime.state import build_runtime_state

from . import test_reading
from .test_claude_checks import (
    SHORT,
    SID,
    START,
    ClaudeChecksTestCase,
    Transcript,
    skip_git_where_there_is_no_repository,
)


def setUpModule() -> None:
    skip_git_where_there_is_no_repository()


class Subagent(Transcript):
    """A subagent's own transcript, on the parent's clock, in the recorded shapes."""

    def __init__(self, parent: Transcript, agent_id: str) -> None:
        super().__init__(Path(parent.cwd))
        self.parent = parent
        self.agent_id = agent_id
        # Call ids are disjoint between a parent and its subagents (measured:
        # 245 of 245 sampled subagent files shared none with their parent).
        self.calls = 500 + 100 * len(agent_id)

    def _stamp(self) -> str:
        return self.parent._stamp()

    def _entry(self, kind: str, content: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
        row = super()._entry(kind, content, **extra)
        row["isSidechain"] = True
        row["agentId"] = self.agent_id
        return row

    def call(self, name: str, tool_input: dict[str, Any], *, sidechain: bool = True) -> str:
        del sidechain
        self.calls += 1
        call_id = f"toolu_sub_{self.agent_id}_{self.calls:03d}"
        self._entry(
            "assistant",
            [
                {
                    "type": "tool_use",
                    "id": call_id,
                    "name": name,
                    "input": tool_input,
                    "caller": {"type": "direct"},
                }
            ],
        )
        return call_id


class SubagentChecksTestCase(ClaudeChecksTestCase):
    NOW = START.timestamp() + 3600

    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.object(observer.CodexGoalModel, "__call__", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.subagents: list[tuple[Subagent, Path]] = []

    def delegate(self, agent_id: str = "a1b2c3d4e5f60718", *, layout: str = "") -> Subagent:
        """The parent's Agent call, and the subagent transcript it starts."""
        self.agent_call = self.session.call(
            "Agent", {"description": "Run the tests", "prompt": "Run the tests."}
        )
        sub = Subagent(self.session, agent_id)
        sub.prompt("Run the tests.")
        base = self.path.with_suffix("") / "subagents"
        folder = base / layout if layout else base
        self.subagents.append((sub, folder / f"agent-{agent_id}.jsonl"))
        return sub

    def returns(self, sub: Subagent) -> None:
        """The parent's Agent result, which names the subagent's id."""
        self.session.result(
            self.agent_call,
            [{"type": "text", "text": "Done."}],
            tool_use_result={"agentId": sub.agent_id, "status": "completed"},
        )

    def save_all(self) -> None:
        self.session.save(self.path)
        for sub, path in self.subagents:
            sub.save(path)

    def read(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        self.save_all()
        return claude_checks.claude_tool_reports(self.config, str(self.path), SHORT)

    def collect(self) -> dict[str, Any]:
        """`collect` for the focused parent session, as `WhereTheChecksGoOnceCollected` runs it."""
        self.save_all()
        state = build_runtime_state(self.config, started=self.NOW)
        row = {
            "project": "billing",
            "harness": "claude",
            "sid": SHORT,
            "resume_id": SID,
            "last_activity": self.NOW,
            "active": True,
        }
        return project_context.collect(
            self.config, state, [row], "billing", now=self.NOW, focus=("claude", SHORT)
        )

    def live(self, *lines: str) -> levels.Level:
        """The live estimate over what `collect` publishes for the session."""
        context = self.collect()
        facts = tuple(f for f in context["semantic"]["facts"] if f.get("type") == "tool_report")
        scan = context["sources"]["work"]["tool_reports"][0]
        return levels.live_level(
            levels.Evidence(facts=facts, scan=scan, unsettled_directions=0, cwd=str(self.cwd)),
            levels.Intent(
                saved=True, goal="Add retry with backoff", lines=lines or ("Tests pass",)
            ),
        )


class FinishedHelpers(SubagentChecksTestCase):
    def launch(self, status: str = "async_launched", tool: str = "Agent") -> str:
        call = self.session.call(
            tool,
            {
                "prompt": "PRIVATE TASK",
                "name": "repeat",
                "run_in_background": status != "completed",
            },
        )
        self.session.result(
            call,
            "PRIVATE REPORT tests passed",
            tool_use_result={"agentId": "a1234567", "status": status},
        )
        return call

    def notice(self, call: str, status: str = "completed", task: str = "a1234567") -> None:
        text = f"<task-notification><task-id>{task}</task-id><tool-use-id>{call}</tool-use-id><status>{status}</status><result>PRIVATE REPORT</result></task-notification>"
        self.session._entry(
            "attachment",
            [],
            attachment={
                "commandMode": "task-notification",
                "origin": {"kind": "task-notification", "producer": "session-task"},
                "prompt": text,
            },
        )

    def helpers(self) -> list[dict[str, Any]]:
        events, scan = self.read()
        rows = [row for row in events if row["subject"] == "helper"]
        self.assertEqual(len(rows), scan.get("helpers_finished", 0))
        self.assertNotIn("PRIVATE", json.dumps(rows))
        self.assertFalse(any(row["subject"] == "check" for row in events))
        return rows

    def test_a_reader_sees_one_return_per_call_even_with_a_reused_name(self) -> None:
        child = self.delegate()
        call = child.call("Agent", {})
        child.result(call, "ok", tool_use_result={"status": "completed", "agentId": "a1234567"})
        _, path = self.subagents[0]
        self.subagents.append((child, path.parent / "workflows" / "extra" / path.name))
        self.assertEqual(1, len(self.helpers()))
        other = Subagent(self.session, child.agent_id)
        other.rows = json.loads(json.dumps(child.rows))
        other.rows[-1]["toolUseResult"]["status"] = "failed"
        self.subagents[-1] = (other, self.subagents[-1][1])
        self.assertEqual([], self.helpers())
        self.subagents[-1] = (child, self.subagents[-1][1])
        for row in child.rows:
            row["agentId"] = "wrong"
        self.assertEqual([], self.helpers())
        self.subagents.clear()
        self.session = Transcript(self.cwd)
        first = self.launch("completed", "Task")
        self.notice(first)
        self.launch("completed")
        rows = self.helpers()
        self.assertEqual(2, len({row["record_id"] for row in rows}))
        for row in rows:
            self.assertEqual("helper_finished", row["kind"])
            self.assertEqual(5, row["result_at"] - row["at"])
            self.assertEqual("subagent", row["worker_kind"])

    def test_a_reader_keeps_the_first_return_number_when_an_older_call_finishes_on_the_same_tick(
        self,
    ) -> None:
        first = self.launch()
        second = self.launch()
        self.notice(second)

        def counted() -> list[str]:
            self.save_all()
            tally = claude_checks._built_tally(self.config, str(self.path))
            return [row["record_id"] for row in tally.helpers]

        (existing,) = counted()
        self.notice(first)
        self.session.rows[-1]["timestamp"] = self.session.rows[-2]["timestamp"]
        self.assertEqual(existing, counted()[0])

    def test_a_reader_gets_the_first_verified_return_never_an_acknowledgement(self) -> None:
        first = self.launch("completed")
        self.session.result(
            first, "body", tool_use_result={"status": "completed", "agentId": "a1234567"}
        )
        (sync,) = self.helpers()
        self.assertEqual(5, sync["result_at"] - sync["at"])
        self.session = Transcript(self.cwd)
        call = self.launch()
        self.assertEqual([], self.helpers())
        self.notice(call)
        poll = self.session.call("TaskOutput", {"task_id": "a1234567"})
        self.session.result(
            poll, "body", tool_use_result={"task": {"task_id": "a1234567", "status": "completed"}}
        )
        self.notice(call)
        (row,) = self.helpers()
        self.assertEqual(10, row["result_at"] - row["at"])

    def test_a_reader_cannot_count_a_forged_failed_or_unpaired_return(self) -> None:  # noqa: C901 - one change per transcript
        for case in (
            "foreign",
            "alias",
            "wrong role",
            "wrong result role",
            "no agent",
            "duplicate result",
            "clock",
            "invalid time",
            "invalid args",
            "parent agent",
        ):
            with self.subTest(case=case):
                self.session = t = Transcript(self.cwd)
                call = self.launch("completed")
                start, ack = t.rows
                if case == "foreign":
                    start["sessionId"] = ack["sessionId"] = "foreign"
                    t.prompt("mine")
                if case == "alias":
                    ack["session_id"] = "foreign"
                if case == "wrong role":
                    start["type"] = "user"
                if case == "wrong result role":
                    ack["type"] = "assistant"
                if case == "no agent":
                    del ack["toolUseResult"]["agentId"]
                if case == "duplicate result":
                    t.result(
                        call, "body", tool_use_result={"status": "completed", "agentId": "b1234567"}
                    )
                if case == "clock":
                    ack["timestamp"], start["timestamp"] = start["timestamp"], ack["timestamp"]
                if case == "invalid time":
                    del start["timestamp"]
                if case == "parent agent":
                    start["agentId"] = "b1234567"
                if case == "invalid args":
                    start["message"]["content"][0]["input"] = None
                self.assertEqual([], self.helpers())

    def test_a_reader_skips_malformed_helper_blocks(self) -> None:
        for content in (
            None,
            [None],
            *[[{"type": "tool_use", "id": key}] for key in ("", None, 1)],
        ):
            self.assertEqual(
                [],
                list(
                    claude_checks._helper_blocks(
                        {"type": "assistant", "message": {"content": content}}
                    )
                ),
            )

    def test_a_reader_rejects_unpaired_notifications(self) -> None:
        for case in (
            "session",
            "stream",
            "failure",
            "killed",
            "missing",
            "clipped",
            "forged",
            "wrong task",
            "wrong call",
            "teammate_spawned",
            "Bash",
            "backwards",
            "duplicate",
            "error",
        ):
            with self.subTest(case=case):
                self.session = Transcript(self.cwd)
                call = self.launch(
                    "teammate_spawned" if case == "teammate_spawned" else "async_launched",
                    "Bash" if case == "Bash" else "Agent",
                )
                self.notice(
                    "other" if case == "wrong call" else call,
                    {"failure": "failed", "killed": "killed"}.get(case, "completed"),
                    "other" if case == "wrong task" else "a1234567",
                )
                start, ack, end = self.session.rows
                if case == "session":
                    end["sessionId"] = "other"
                if case == "stream":
                    end["isSidechain"] = True
                if case == "missing":
                    self.session.rows.remove(ack)
                if case == "clipped":
                    self.session.rows.remove(start)
                if case == "forged":
                    self.session.rows.pop()
                    self.session.prompt(end["attachment"]["prompt"])
                if case == "backwards":
                    end["timestamp"] = start["timestamp"]
                if case == "duplicate":
                    self.session.rows.insert(0, start)
                if case == "error":
                    ack["message"]["content"][0]["is_error"] = True
                self.assertEqual([], self.helpers())

    def test_a_reader_needs_a_single_trusted_terminal_status_per_notification(self) -> None:
        self.session = Transcript(self.cwd)
        call = self.launch()
        self.notice(call)
        row = self.session.rows[-1]
        envelope = row["attachment"]
        text = envelope["prompt"]
        for field, value in (
            (row, "type"),
            (envelope, "commandMode"),
            (envelope["origin"], "kind"),
            (envelope["origin"], "producer"),
        ):
            with self.subTest(field=value), mock.patch.dict(field, {value: "other"}):
                self.assertIsNone(claude_checks._helper_notice(row))
        for name in ("summary", "result"):
            prompt = text.replace("result", name).replace(
                "PRIVATE REPORT", "<status>failed</status>"
            )
            with mock.patch.dict(envelope, prompt=prompt):
                self.assertEqual((call, "a1234567", "completed"), claude_checks._helper_notice(row))
        for invalid in (
            None,
            text.replace("<result>", "<result><task-notification>"),
            text.replace("<result>", "</task-notification><result>"),
            "prefix" + text,
            text + "suffix",
            text.replace("<status>", "<summary><status>"),
            text.replace("<status>", '<result encoding="text"><status>'),
            text.replace("<status>", "<status>failed</status><status>"),
            text.replace("<status>completed</status>", ""),
        ):
            with self.subTest(invalid=invalid), mock.patch.dict(envelope, prompt=invalid):
                self.assertIsNone(claude_checks._helper_notice(row))

    def test_a_reader_rejects_nested_or_batched_notification_fields(self) -> None:
        for case in (
            "origin",
            "nested",
            "batch",
            "failure first",
            "ambiguous result",
            "other launch",
        ):
            with self.subTest(case=case):
                self.session = Transcript(self.cwd)
                call = self.launch()
                self.notice(call)
                attachment = self.session.rows[-1]["attachment"]
                if case == "origin":
                    attachment.pop("origin")
                if case == "nested":
                    attachment["prompt"] = attachment["prompt"].replace(
                        "<status>", "<result><status>"
                    )
                if case == "batch":
                    attachment["prompt"] = attachment["prompt"].replace(
                        "<status>", "</task-notification><task-notification><status>"
                    )
                if case == "failure first":
                    attachment["prompt"] = attachment["prompt"].replace("completed", "failed")
                    self.notice(call)
                if case == "ambiguous result":
                    self.session.rows[1]["message"]["content"].append(
                        {"type": "tool_result", "tool_use_id": "other"}
                    )
                if case == "other launch":
                    self.session.rows[0]["sessionId"] = "other"
                self.assertEqual([], self.helpers())

    def test_a_reader_can_count_a_structured_task_output_for_the_launched_agent(self) -> None:
        self.launch()
        call = self.session.call("TaskOutput", {"task_id": "a1234567"})
        self.session.result(
            call,
            "PRIVATE REPORT",
            tool_use_result={"task": {"task_id": "a1234567", "status": "completed"}},
        )
        (row,) = self.helpers()
        self.assertEqual(15, row["result_at"] - row["at"])
        self.session.rows[-1]["toolUseResult"]["task"]["status"] = "failed"
        self.assertEqual([], self.helpers())

    def test_a_reader_cannot_join_a_poll_to_another_or_reused_task(self) -> None:
        self.launch()
        call = self.session.call("TaskOutput", {"task_id": "a1234567"})
        self.session.result(
            call, "Done", tool_use_result={"task": {"task_id": "b", "status": "completed"}}
        )
        self.assertEqual([], self.helpers())
        self.session.rows[-1]["toolUseResult"]["task"]["task_id"] = "a1234567"
        self.launch()
        self.assertEqual([], self.helpers())

    def test_a_reader_sees_no_ambiguous_or_conflicting_return(self) -> None:
        for case in (
            "early",
            "bash",
            "conflict",
            "sync failure",
            "duplicate poll",
            "other tool",
            "wrong task type",
            "backwards",
            "unknown",
            "two polls",
        ):
            with self.subTest(case=case):
                self.session = t = Transcript(self.cwd)
                task = "a1234567"
                if case == "early":
                    poll = t.call("TaskOutput", {"task_id": task})
                call = self.launch("completed" if case == "sync failure" else "async_launched")
                if case != "early":
                    poll = t.call(
                        "Other" if case == "other tool" else "TaskOutput",
                        {"task_id": [] if case == "wrong task type" else task},
                    )
                if case == "duplicate poll":
                    t.rows.append(t.rows[-1])
                meta = {
                    "task": {
                        "task_id": task,
                        "status": "running" if case == "unknown" else "completed",
                        "task_type": "local_bash" if case == "bash" else "local_agent",
                    }
                }
                t.result(poll, "body", tool_use_result=meta)
                if case == "backwards":
                    t.rows[-1]["timestamp"] = t.rows[1]["timestamp"]
                if case in ("conflict", "two polls"):
                    if case == "two polls":
                        poll = t.call("TaskOutput", {"task_id": task})
                    t.result(
                        poll,
                        "body",
                        tool_use_result={"task": {"task_id": task, "status": "failed"}},
                    )
                    self.notice(call)
                if case == "sync failure":
                    self.notice(call, "failed")
                self.assertEqual([], self.helpers())
        self.session = Transcript(self.cwd)
        call = self.launch()
        poll = self.session.call("TaskOutput", {"task_id": "a1234567"})
        self.session.result(
            poll, "body", tool_use_result={"task": {"task_id": "a1234567", "status": "running"}}
        )
        self.notice(call)
        self.assertEqual(1, len(self.helpers()))
        self.notice(call, "failed")
        self.assertEqual([], self.helpers())

    def test_a_reader_keeps_the_full_count_when_the_listing_drops_a_return(self) -> None:
        for _ in range(12):
            self.notice(self.launch())
        self.assertEqual(12, len(self.helpers()))
        self.session = Transcript(self.cwd)
        self.session.prompt("Delegate")
        first = self.launch()
        self.launch("completed")
        self.notice(first)
        self.save_all()
        listed, counts = claude_checks.claude_tool_reports(
            self.config, str(self.path), SHORT, listed_cap=1
        )
        self.assertEqual(2, counts["helpers_finished"])
        self.assertEqual("helper", listed[0]["subject"])
        self.assertEqual(30, listed[0]["result_at"] - START.timestamp())
        self.session = Transcript(self.cwd)
        self.session.prompt("Run helpers")
        self.launch("completed")
        self.launch("completed")
        self.save_all()
        events, scan = claude_checks.claude_tool_reports(
            self.config, str(self.path), SHORT, listed_cap=1
        )
        self.assertEqual(
            (1, 2, 1, 0), (len(events), scan["helpers_finished"], scan["more"], scan["check_runs"])
        )
        self.assertEqual(START.timestamp() + 25, events[0]["result_at"])
        raw = self.path.read_bytes()
        cap = len(raw) - raw.index(json.dumps(self.session.rows[-1]).encode()) + 1
        clipped, _ = claude_checks.claude_tool_reports(
            self.config, str(self.path), SHORT, max_bytes=cap
        )
        self.assertFalse(any(row["subject"] == "helper" for row in clipped))

    def test_a_reader_sees_only_completed_members_of_a_mixed_batch(self) -> None:
        self.launch("completed")
        self.save_all()
        scan = claude_checks._live_check_scan(self.config, str(self.path))
        self.assertFalse(list(claude_checks._claude_helpers(scan._replace(parent_failed=True))))
        (original,) = claude_checks._claude_helpers(scan)
        foreign = [{**row, "sessionId": "other"} for row in scan.parent]
        (other,) = claude_checks._claude_helpers(
            scan._replace(parent=foreign, source_reads=(("other.jsonl", None),))
        )
        self.assertNotEqual(original["record_id"], other["record_id"])
        self.session = Transcript(self.cwd)
        self.launch("completed")
        self.launch("teammate_spawned")
        self.launch("async_launched")
        self.assertEqual(1, len(self.helpers()))


class ASubagentsCheckIsTheParents(SubagentChecksTestCase):
    def test_clipped_parent_agent_result_withholds_without_claiming_a_paired_child(self) -> None:
        agent = self.session.call("Agent", {"prompt": "Run checks"})
        self.session.result(agent, "Done", tool_use_result={"agentId": "a1b2c3d4"})
        self.session.bash("pytest", "5 passed", is_error=False)
        self.session.save(self.path)
        raw = self.path.read_bytes()
        result = json.dumps(self.session.rows[-3]).encode()
        # Begin one byte before the result: the earlier Agent call is outside
        # the bounded tail, while its result and the passing check remain.
        cap = len(raw) - raw.index(result) + 1
        self.config = dataclasses.replace(self.config, turn_scan_max_bytes=cap)

        events, scan = claude_checks.claude_tool_reports(self.config, str(self.path), SHORT)
        check = next(row for row in events if row["subject"] == "check")
        self.assertEqual(0, scan["subagent_transcripts_unread"])
        self.assertTrue(check["read_incomplete"])
        press = press_checks.claude_check_press(self.config, str(self.path))
        self.assertIn((check["record_id"], check["title"]), press.read_incomplete)
        self.assertEqual(levels.NOT_ENOUGH, self.live().level)

    def test_a_subagents_check_appears_on_the_parent_labelled_as_the_subagents(self) -> None:
        sub = self.delegate()
        sub.bash("pytest", "5 passed in 0.2s", is_error=False)
        self.returns(sub)

        events, scan = self.read()

        checks = [e for e in events if e["subject"] == "check"]
        self.assertEqual(1, len(checks), events)
        self.assertEqual("passed", checks[0]["result"])
        self.assertEqual("subagent", checks[0]["worker_kind"])
        self.assertEqual(("claude", SHORT), (checks[0]["harness"], checks[0]["sid"]))
        self.assertEqual(1, scan["check_runs"])
        self.assertEqual(1, scan["subagent_transcripts"])

    def test_a_named_child_without_a_transcript_withholds_every_parent_pass(self) -> None:
        self.session.bash("pytest", "5 passed", is_error=False)
        missing = self.delegate()
        self.returns(missing)
        self.session.bash("ruff check .", "All checks passed!", is_error=False)
        self.session.save(self.path)
        events, scan = claude_checks.claude_tool_reports(self.config, str(self.path), SHORT)
        passes = [e for e in events if e["subject"] == "check"]
        self.assertEqual(1, scan["subagent_transcripts_unread"])
        self.assertEqual(2, len(passes))
        self.assertTrue(all(e["read_incomplete"] for e in passes))
        press = press_checks.claude_check_press(self.config, str(self.path))
        self.assertEqual({e["record_id"] for e in passes}, {i for i, _ in press.read_incomplete})
        self.save_all = lambda: None  # type: ignore[method-assign]
        self.assertEqual(levels.NOT_ENOUGH, self.live().level)

    def test_a_named_child_without_a_transcript_makes_the_command_counts_a_floor(self) -> None:
        self.session.bash("make deploy", "done", is_error=False)
        self.session.bash("ls -la", "", is_error=False)
        self.returns(self.delegate())
        self.session.save(self.path)
        _events, scan = claude_checks.claude_tool_reports(self.config, str(self.path), SHORT)
        self.assertEqual(1, scan["subagent_transcripts_unread"])
        # The scan read its whole transcript, so nothing marks it as cut; the child's own commands
        # are what it could not count, which makes the counts a lower bound all the same.
        self.assertNotIn("reads_from", scan)
        context = {
            "sources": {"work": {"tool_reports": [{"harness": "claude", "sid": SHORT, **scan}]}}
        }
        counts = http_press._command_counts_of(context, "claude", SHORT)
        self.assertGreater(counts["other_commands"], 0)
        self.assertIs(True, counts["commands_floor"])
        # With every child read, the same counts stay exact.
        exact = {**scan, "subagent_transcripts_unread": 0}
        whole = {
            "sources": {"work": {"tool_reports": [{"harness": "claude", "sid": SHORT, **exact}]}}
        }
        self.assertNotIn("commands_floor", http_press._command_counts_of(whole, "claude", SHORT))

    def test_repeated_legacy_task_result_counts_one_missing_child(self) -> None:
        self.session.bash("pytest", "5 passed", is_error=False)
        call = self.session.call("Task", {"prompt": "Run checks"})
        for _ in range(2):
            self.session.result(call, "Done", tool_use_result={"agentId": "a1b2c3d4"})
        events, scan = self.read()
        self.assertEqual(1, scan["subagent_transcripts_unread"])
        self.assertTrue(next(e for e in events if e["subject"] == "check")["read_incomplete"])

    def test_unpaired_and_invalid_agent_ids_do_not_invent_missing_work(self) -> None:
        self.session.bash("pytest", "5 passed", is_error=False)
        unrelated = self.session.call("Bash", {"command": "ls"})
        self.session.result(unrelated, "", tool_use_result={"agentId": "a1b2c3d4"})
        agent = self.session.call("Agent", {"prompt": "Run checks"})
        self.session.result(agent, "agentId feedface", tool_use_result={"agentId": "not-hex"})
        events, scan = self.read()
        self.assertEqual(0, scan["subagent_transcripts_unread"])
        self.assertFalse(next(e for e in events if e["subject"] == "check")["read_incomplete"])

    def test_equal_call_and_result_times_keep_the_parent_first(self) -> None:
        parent_id = self.session.bash("pytest", "5 passed", is_error=False)
        sub = self.delegate()
        sub_id = sub.bash("pytest", "1 failed", is_error=True)
        self.returns(sub)
        # The two independent streams can record calls and results at one instant.
        parent_call = next(
            r
            for r in self.session.rows
            if r["type"] == "assistant" and r["message"]["content"][0].get("id") == parent_id
        )
        parent_result = next(
            r
            for r in self.session.rows
            if r["type"] == "user" and r["message"]["content"][0].get("tool_use_id") == parent_id
        )
        sub_call = next(r for r in sub.rows if r["type"] == "assistant")
        sub_result = next(
            r
            for r in sub.rows
            if r["type"] == "user" and r["message"]["content"][0].get("tool_use_id") == sub_id
        )
        sub_call["timestamp"] = parent_call["timestamp"]
        sub_result["timestamp"] = parent_result["timestamp"]
        check = next(e for e in self.read()[0] if e["subject"] == "check")
        self.assertEqual(
            ("failed", sub_id, "subagent"),
            (check["result"], check["record_id"], check["worker_kind"]),
        )
        press = press_checks.claude_check_press(self.config, str(self.path))
        self.assertIn(sub_id, press.tails)
        self.assertNotIn(parent_id, press.tails)
        merge = heapq.merge

        def reversed_streams(*streams: Any, **kwargs: Any) -> Any:
            return merge(*reversed(streams), **kwargs)

        with mock.patch.object(heapq, "merge", side_effect=reversed_streams):
            mutant = next(e for e in self.read()[0] if e["subject"] == "check")
        self.assertEqual(parent_id, mutant["record_id"])

    def test_the_parents_own_check_carries_no_subagent_label(self) -> None:
        self.session.bash("pytest", "5 passed", is_error=False)
        sub = self.delegate()
        sub.bash("ruff check .", "All checks passed!", is_error=False)
        self.returns(sub)
        found = {e["title"]: e for e in self.read()[0] if e["subject"] == "check"}
        self.assertNotIn("worker_kind", found["pytest"])
        self.assertEqual("subagent", found["ruff check ."]["worker_kind"])

    def test_a_reader_sees_the_subagent_named_in_the_source_line(self) -> None:
        """The page shows no worker label, so the source line carries it (owner, 2026-09-28)."""
        self.session.bash("pytest", "5 passed", is_error=False)
        sub = self.delegate()
        sub.bash("ruff check .", "All checks passed!", is_error=False)
        sub.edit(self.file("src/retry.py"))
        self.returns(sub)
        found = {e["title"]: e["source"] for e in self.read()[0]}
        self.assertEqual("Claude Bash call and paired result", found["pytest"])
        self.assertEqual("Claude subagent Bash call and paired result", found["ruff check ."])
        self.assertEqual("Claude subagent Edit call", found["src/retry.py"])

    def test_the_label_reaches_the_published_fact(self) -> None:
        sub = self.delegate()
        sub.bash("pytest", "5 passed", is_error=False)
        self.returns(sub)
        facts = [f for f in self.collect()["semantic"]["facts"] if f.get("subject") == "check"]
        self.assertEqual(["subagent"], [f.get("worker_kind") for f in facts])
        self.assertEqual({"harness": "claude", "sid": SHORT}, facts[0]["source_session"])

    def test_a_subagents_failing_check_makes_the_parents_live_level_high(self) -> None:
        self.session.bash("pytest", "5 passed", is_error=False)
        sub = self.delegate()
        sub.bash("npm test", "Tests: 1 failed, 4 passed", is_error=True)
        self.returns(sub)
        got = self.live()
        self.assertEqual(levels.HIGH, got.level, got)
        self.assertIn(levels.REASON_FAILED_CHECK, got.reasons)

    def test_one_check_run_in_both_is_one_check_and_the_latest_result_wins(self) -> None:
        self.session.bash("pytest", "1 failed, 4 passed", is_error=True)
        sub = self.delegate()
        sub.bash("pytest", "5 passed", is_error=False)
        self.returns(sub)
        events, scan = self.read()
        checks = [e for e in events if e["subject"] == "check"]
        self.assertEqual(1, len(checks), checks)
        self.assertEqual("passed", checks[0]["result"])
        self.assertIs(True, checks[0]["earlier_failed"])
        self.assertEqual("subagent", checks[0]["worker_kind"])
        self.assertEqual(2, scan["check_runs"])
        self.assertEqual(1, scan["distinct_checks"])

    def test_a_parent_rerun_after_a_subagents_failure_supersedes_it(self) -> None:
        sub = self.delegate()
        sub.bash("pytest", "1 failed, 4 passed", is_error=True)
        self.returns(sub)
        self.session.bash("pytest", "5 passed", is_error=False)
        check = next(e for e in self.read()[0] if e["subject"] == "check")
        self.assertEqual("passed", check["result"])
        self.assertIs(True, check["earlier_failed"])
        self.assertNotIn("worker_kind", check)

    def test_a_check_delegated_reads_no_higher_than_the_same_check_run_by_the_parent(
        self,
    ) -> None:
        # DRC-4687's third criterion: the same work, delegated or not, reads alike.
        self.session.edit(self.file("src/retry.py"))
        sub = self.delegate()
        sub.bash("pytest", "5 passed", is_error=False)
        self.returns(sub)
        delegated = self.live()

        self.setUp()
        self.session.edit(self.file("src/retry.py"))
        self.session.bash("pytest", "5 passed", is_error=False)
        own = self.live()

        self.assertEqual(own.level, delegated.level)
        self.assertEqual(own.reasons, delegated.reasons)

    def test_a_workflow_agent_under_its_run_is_read_too(self) -> None:
        sub = self.delegate("0f1e2d3c4b5a6978", layout="workflows/wf_0001-abc")
        sub.bash("pytest", "1 failed", is_error=True)
        self.returns(sub)
        check = next(e for e in self.read()[0] if e["subject"] == "check")
        self.assertEqual("failed", check["result"])
        self.assertEqual("subagent", check["worker_kind"])

    def test_a_forked_context_is_not_a_subagent_and_is_not_read_twice(self) -> None:
        # Compaction, an aside question and a prompt suggestion replay the
        # parent's context under the parent's own call ids (measured: 15 of 16
        # aside questions and 21 of 39 compactions with calls shared them).
        self.session.bash("pytest", "5 passed", is_error=False)
        for name in ("acompact-9a8b7c6d5e4f3a2b", "aside_question-1a2b3c4d5e6f7a8b"):
            fork = Subagent(self.session, name)
            fork.bash("pytest", "1 failed", is_error=True)
            fork.edit(self.file("src/retry.py"))
            folder = self.path.with_suffix("") / "subagents"
            self.subagents.append((fork, folder / f"agent-{name}.jsonl"))
        events, scan = self.read()
        check = next(e for e in events if e["subject"] == "check")
        self.assertEqual("passed", check["result"])
        self.assertIs(False, check["before_last_change"])
        self.assertEqual(0, scan["subagent_transcripts"])
        self.assertEqual([], [e for e in events if e["subject"] == "write"])


class ASubagentsWritesAreTheParents(SubagentChecksTestCase):
    def worker_in(self, folder: Path, agent_id: str) -> Subagent:
        """A subagent whose own records carry `folder`, as a worktree checkout does."""
        folder.mkdir(parents=True, exist_ok=True)
        sub = self.delegate(agent_id)
        sub.cwd = str(folder)
        return sub

    def test_two_subagents_writing_one_relative_path_in_their_own_folders_stay_two(self) -> None:
        for name in ("a1b2c3d4e5f60718", "b1c2d3e4f5a60718"):
            sub = self.worker_in(self.cwd / "checkouts" / name[:2], name)
            call_id = sub.call("Edit", {"file_path": "src/main.py", "old_string": "a"})
            sub.result(call_id, "updated")
            self.returns(sub)
        events, scan = self.read()
        self.assertEqual(
            ["checkouts/a1/src/main.py", "checkouts/b1/src/main.py"],
            sorted(e["title"] for e in events if e["subject"] == "write"),
        )
        self.assertEqual(2, scan["written_paths"])

    def test_two_subagents_writing_one_absolute_path_keep_one_file(self) -> None:
        for name in ("a1b2c3d4e5f60718", "b1c2d3e4f5a60718"):
            self.worker_in(self.cwd / "checkouts" / name[:2], name).edit(self.file("src/main.py"))
        events, scan = self.read()
        self.assertEqual(["src/main.py"], [e["title"] for e in events if e["subject"] == "write"])
        self.assertEqual(1, scan["written_paths"])

    def test_a_subagent_checkout_outside_the_session_directory_is_counted_not_listed(self) -> None:
        for name in ("a1b2c3d4e5f60718", "b1c2d3e4f5a60718"):
            sub = self.worker_in(self.root / "elsewhere" / name[:2], name)
            call_id = sub.call("Edit", {"file_path": "src/main.py", "old_string": "a"})
            sub.result(call_id, "updated")
        events, scan = self.read()
        self.assertEqual([], [e for e in events if e["subject"] == "write"])
        self.assertEqual(2, scan["outside_paths"])
        self.assertEqual(0, scan["written_paths"])

    def test_a_subagent_write_after_a_parent_pass_ages_the_pass(self) -> None:
        self.session.bash("pytest", "5 passed", is_error=False)
        sub = self.delegate()
        sub.edit(self.file("src/retry.py"))
        self.returns(sub)
        events, scan = self.read()
        check = next(e for e in events if e["subject"] == "check")
        self.assertIs(True, check["before_last_change"])
        writes = [e for e in events if e["subject"] == "write"]
        self.assertEqual(["src/retry.py"], [w["title"] for w in writes])
        self.assertEqual("subagent", writes[0]["worker_kind"])
        self.assertEqual(1, scan["written_paths"])
        got = self.live()
        self.assertNotEqual(levels.NONE_OR_LOW, got.level)
        self.assertIn(levels.REASON_PASS_THEN_WRITE, got.reasons)

    def test_a_parent_write_after_a_subagent_pass_ages_it(self) -> None:
        sub = self.delegate()
        sub.bash("pytest", "5 passed", is_error=False)
        self.returns(sub)
        self.session.edit(self.file("src/retry.py"))
        check = next(e for e in self.read()[0] if e["subject"] == "check")
        self.assertEqual("subagent", check["worker_kind"])
        self.assertIs(True, check["before_last_change"])
        self.assertIn(levels.REASON_PASS_THEN_WRITE, self.live().reasons)

    def test_a_subagent_write_before_the_parents_pass_does_not_age_it(self) -> None:
        sub = self.delegate()
        sub.edit(self.file("src/retry.py"))
        self.returns(sub)
        self.session.bash("pytest", "5 passed", is_error=False)
        check = next(e for e in self.read()[0] if e["subject"] == "check")
        self.assertIs(False, check["before_last_change"])
        self.assertIs(False, check["changed_after"])
        self.assertEqual(levels.NONE_OR_LOW, self.live().level)

    def test_a_subagents_changing_command_after_a_parent_pass_blocks_the_floor(self) -> None:
        self.session.bash("pytest", "5 passed", is_error=False)
        sub = self.delegate()
        sub.bash("sed -i s/a/b/ src/retry.py", "", is_error=False)
        self.returns(sub)
        check = next(e for e in self.read()[0] if e["subject"] == "check")
        self.assertIs(True, check["changed_after"])
        got = self.live()
        self.assertEqual(levels.NOT_ENOUGH, got.level)
        self.assertIn(levels.REASON_CHANGING_COMMAND, got.reasons)

    def test_a_parents_changing_command_after_a_subagent_pass_blocks_the_floor(self) -> None:
        # Binds the merge by call time: read one transcript after the other and
        # the parent's later command would sort before the subagent's pass.
        sub = self.delegate()
        sub.bash("pytest", "5 passed", is_error=False)
        self.returns(sub)
        self.session.bash("touch src/new.py", "", is_error=False)
        check = next(e for e in self.read()[0] if e["subject"] == "check")
        self.assertIs(True, check["changed_after"])
        self.assertIn(levels.REASON_CHANGING_COMMAND, self.live().reasons)

    def test_the_press_reads_the_subagents_change_and_tail_as_the_page_does(self) -> None:
        passed = self.session.bash("pytest", "5 passed", is_error=False)
        sub = self.delegate()
        mine = sub.bash("ruff check .", "All checks passed!", is_error=False)
        sub.bash("touch src/new.py", "", is_error=False)
        self.returns(sub)
        self.save_all()
        press = press_checks.claude_check_press(self.config, str(self.path))
        self.assertEqual({passed, mine}, set(press.tails))
        self.assertEqual(
            frozenset({(passed, "pytest"), (mine, "ruff check .")}), press.changed_after
        )

    def test_a_write_by_one_subagent_ages_a_pass_in_another(self) -> None:
        first = self.delegate("aaaa000011112222")
        first.bash("pytest", "5 passed", is_error=False)
        self.returns(first)
        second = self.delegate("bbbb333344445555")
        second.write(self.file("src/other.py"))
        self.returns(second)
        check = next(e for e in self.read()[0] if e["subject"] == "check")
        self.assertIs(True, check["before_last_change"])


class TheFrozenMomentReadsSubagentsToo(SubagentChecksTestCase):
    def freeze(self, seconds: int) -> list[dict[str, Any]]:
        self.save_all()
        until = (START + dt.timedelta(seconds=seconds)).timestamp()
        facts, _press = frozen_facts.frozen_claude_checks(
            self.config, str(self.path), SID, until=until
        )
        return facts

    def test_a_subagent_check_before_the_moment_is_in_it_and_a_later_write_is_not(self) -> None:
        sub = self.delegate()  # Agent call 10 s, subagent prompt 15 s
        sub.bash("pytest", "5 passed", is_error=False)  # 20 s, result 25 s
        sub.edit(self.file("src/retry.py"))  # 30 s, result 35 s
        self.returns(sub)
        at_the_pass = [f for f in self.freeze(27) if f.get("subject") == "check"]
        self.assertEqual(["passed"], [f["result"] for f in at_the_pass])
        self.assertIs(False, at_the_pass[0]["before_last_change"])
        self.assertEqual("subagent", at_the_pass[0]["worker_kind"])
        later = [f for f in self.freeze(40) if f.get("subject") == "check"]
        self.assertIs(True, later[0]["before_last_change"])


class SubagentTranscriptsShareOneBound(SubagentChecksTestCase):
    def test_the_newest_transcripts_are_read_first_and_the_rest_are_counted(self) -> None:
        old = self.delegate("0000aaaa0000aaaa")
        old.bash("npm test", "Tests: 1 failed", is_error=True)
        self.returns(old)
        new = self.delegate("1111bbbb1111bbbb")
        new.bash("pytest", "5 passed", is_error=False)
        self.returns(new)
        self.save_all()
        old_path, new_path = (path for _sub, path in self.subagents)
        # The older transcript is older on disk too, and the bound holds only the newer.
        stamp = START.timestamp()
        os.utime(old_path, (stamp, stamp))
        # Parent first, then exactly the newer transcript; the older is unread.
        self.config = dataclasses.replace(
            self.config, turn_scan_max_bytes=self.path.stat().st_size + new_path.stat().st_size
        )
        events, scan = claude_checks.claude_tool_reports(self.config, str(self.path), SHORT)
        self.assertEqual(["pytest"], [e["title"] for e in events if e["subject"] == "check"])
        self.assertEqual(1, scan["subagent_transcripts"])
        self.assertEqual(1, scan["subagent_transcripts_unread"])


PAD = "x" * 400


def _last_stamp(path: Path) -> float:
    """The newest record's time, which is where Claude Code leaves the file's mtime."""
    stamps = [
        dt.datetime.fromisoformat(row["timestamp"]).timestamp()
        for row in map(json.loads, path.read_text().splitlines())
    ]
    return max(stamps)


class APassTheBoundCannotVouchForIsNotCurrent(SubagentChecksTestCase):
    """The reads-from horizon: an incomplete read withholds a pass without claiming a change."""

    def settle(self) -> None:
        """Save every transcript with its mtime at its own last record, then keep them."""
        self.save_all()
        for path in (self.path, *(p for _s, p in self.subagents)):
            stamp = _last_stamp(path)
            os.utime(path, (stamp, stamp))
        self.save_all = lambda: None  # type: ignore[method-assign]

    def older_pass_with_the_parents_write_cut(self) -> None:
        self.session.bash("pytest", "5 passed", is_error=False)
        sub = self.delegate()
        sub.edit(self.file("src/retry.py"))
        self.returns(sub)
        self.save_all()
        self.config = dataclasses.replace(self.config, turn_scan_max_bytes=self.path.stat().st_size)

    def test_unread_read_only_work_withholds_without_claiming_a_later_change(self) -> None:
        self.session.bash("pytest", "5 passed", is_error=False)
        sub = self.delegate()
        sub.bash("ls src", "retry.py", is_error=False)
        self.returns(sub)
        self.save_all()
        self.config = dataclasses.replace(self.config, turn_scan_max_bytes=self.path.stat().st_size)
        context = self.collect()
        facts = tuple(f for f in context["semantic"]["facts"] if f.get("type") == "tool_report")
        check = next(f for f in facts if f["subject"] == "check")
        scan = context["sources"]["work"]["tool_reports"][0]
        self.assertEqual(0, scan["written_paths"])
        self.assertIs(False, check["changed_after"])
        self.assertIs(False, check["before_last_change"])
        self.assertIs(True, check.get("read_incomplete"))
        live = self.live()
        self.assertEqual(levels.NOT_ENOUGH, live.level)
        self.assertIn("pass-older-than-read", live.reasons)
        self.assertNotIn("command-after-pass", live.reasons)
        reading_row = {
            "window_start": START.timestamp(),
            "criteria": {
                "line_1": {"result": reading_wording.RESULT_CONSISTENT, "cites": [check["fact_id"]]}
            },
        }
        analysis = levels.analysis_level(
            reading_row,
            levels.Evidence(facts=facts, scan=scan, unsettled_directions=0),
            outcome_lines=1,
        )
        self.assertEqual(levels.NOT_ENOUGH, analysis.level)
        self.assertNotIn("pass-then-write", analysis.reasons)

    def unread_child_then_parent_pass(self, *, returned: bool) -> dict[str, Any]:
        """A subagent whose last write is a `sed` call, unread under a budget the parent spends,
        and a parent pass after that write; the parent records the subagent's result or not."""
        vars(self).pop("save_all", None)
        sub = self.delegate()
        sub.call("Bash", {"command": "sed -i s/a/b/ src/retry.py"})
        if returned:
            self.returns(sub)
        self.session.bash("pytest", "5 passed", is_error=False)
        self.settle()
        self.config = dataclasses.replace(self.config, turn_scan_max_bytes=self.path.stat().st_size)
        events, scan = self.read()
        self.assertEqual(1, scan["subagent_transcripts_unread"])
        return next(e for e in events if e["subject"] == "check")

    def test_an_unread_child_the_parent_does_not_name_withholds_a_later_pass(self) -> None:
        # Its last write is inside the part of the parent read, and it may still be running or may
        # hold a failure no row lists: a pass after that write no longer reads complete
        # (DRC-5033 item 1). Before, only a pass before its last write was withheld.
        check = self.unread_child_then_parent_pass(returned=False)
        self.assertEqual("passed", check["result"])
        self.assertIs(True, check["read_incomplete"])

    def test_an_unread_child_the_parent_names_still_withholds_every_pass(self) -> None:
        self.assertIs(True, self.unread_child_then_parent_pass(returned=True)["read_incomplete"])

    def test_a_parent_pass_with_an_unread_child_does_not_meet_the_floor(self) -> None:
        self.older_pass_with_the_parents_write_cut()
        events, scan = self.read()
        check = next(e for e in events if e["subject"] == "check")
        # Withheld, not dropped: the parent's measured pass is still listed.
        self.assertEqual(("pytest", "passed"), (check["title"], check["result"]))
        self.assertIs(True, check["read_incomplete"])
        self.assertEqual(1, scan["subagent_transcripts_unread"])
        got = self.live()
        self.assertEqual(levels.NOT_ENOUGH, got.level, got)
        self.assertNotIn(levels.REASON_FLOOR_MET, got.reasons)

    def test_a_failure_older_than_the_window_is_kept_and_unmarked(self) -> None:
        # Withholding marks passes only: a failure still reads High, and is
        # not said to have been changed after.
        self.session.bash("pytest", "1 failed, 4 passed", is_error=True)
        sub = self.delegate()
        sub.edit(self.file("src/retry.py"))
        self.returns(sub)
        self.save_all()
        self.config = dataclasses.replace(self.config, turn_scan_max_bytes=self.path.stat().st_size)
        check = next(e for e in self.read()[0] if e["subject"] == "check")
        self.assertEqual("failed", check["result"])
        self.assertIs(False, check["read_incomplete"])
        self.assertEqual(levels.HIGH, self.live().level)

    def test_the_press_carries_the_same_withheld_pass(self) -> None:
        self.older_pass_with_the_parents_write_cut()
        self.save_all()
        press = press_checks.claude_check_press(self.config, str(self.path))
        self.assertEqual(["pytest"], [title for _id, title in press.read_incomplete])

    def test_the_frozen_moment_withholds_it_too(self) -> None:
        self.older_pass_with_the_parents_write_cut()
        self.save_all()
        facts, press = frozen_facts.frozen_claude_checks(
            self.config, str(self.path), SID, until=self.NOW
        )
        check = next(f for f in facts if f.get("subject") == "check")
        self.assertEqual("passed", check["result"])
        self.assertIs(True, check["read_incomplete"])
        self.assertEqual(["pytest"], [title for _id, title in press.read_incomplete])

    def test_a_parent_only_window_reads_as_it_did(self) -> None:
        # Every pass the parent's own window holds is at or after its oldest record.
        for i in range(20):
            self.session.bash(f"ls dir{i}", PAD, is_error=False)
        self.session.bash("pytest", "5 passed", is_error=False)
        self.config = dataclasses.replace(self.config, turn_scan_max_bytes=6000)
        events, scan = self.read()
        check = next(e for e in events if e["subject"] == "check")
        self.assertIs(False, check["read_incomplete"])
        self.assertIn("reads_from", scan)
        self.assertEqual(levels.NONE_OR_LOW, self.live().level)

    def test_nothing_cut_publishes_no_horizon(self) -> None:
        self.session.bash("pytest", "5 passed", is_error=False)
        sub = self.delegate()
        sub.bash("ruff check .", "All checks passed!", is_error=False)
        self.returns(sub)
        self.assertNotIn("reads_from", self.read()[1])
        self.assertEqual(levels.NONE_OR_LOW, self.live().level)

    def test_an_unread_subagents_write_after_the_pass_withholds_the_floor(self) -> None:
        self.session.bash("pytest", "5 passed", is_error=False)
        old = self.delegate("0000aaaa0000aaaa")
        old.edit(self.file("src/retry.py"))
        self.returns(old)
        new = self.delegate("1111bbbb1111bbbb")
        for i in range(10):
            new.bash(f"cat f{i}", PAD, is_error=False)
        self.returns(new)
        self.settle()
        old_path, new_path = (p for _s, p in self.subagents)
        self.config = dataclasses.replace(
            self.config, turn_scan_max_bytes=self.path.stat().st_size + new_path.stat().st_size
        )
        events, scan = claude_checks.claude_tool_reports(self.config, str(self.path), SHORT)
        self.assertEqual(1, scan["subagent_transcripts_unread"])
        self.assertEqual(old_path.stat().st_mtime, scan["reads_from"])
        check = next(e for e in events if e["title"] == "pytest")
        self.assertIs(True, check["read_incomplete"])
        self.assertEqual(levels.NOT_ENOUGH, self.live().level)

    def test_a_transcript_that_grew_past_the_bound_while_read_leaves_a_horizon(self) -> None:
        self.session.bash("pytest", "5 passed", is_error=False)
        sub = self.delegate()
        sub.edit(self.file("src/retry.py"))
        self.returns(sub)
        self.save_all()
        sub_path = self.subagents[0][1]
        self.config = dataclasses.replace(self.config, turn_scan_max_bytes=6000)
        self.assertLess(sub_path.stat().st_size, 6000)
        real = runtime_io.scan_reverse_lines

        def grows_first(config: Any, path: str, budget: Any, **kw: Any) -> Any:
            # Appended between the stat and the read: the window now starts
            # after the subagent's edit, which postdates the parent's pass.
            if path == str(sub_path):
                for i in range(20):
                    sub.bash(f"cat f{i}", PAD, is_error=False)
                sub.save(sub_path)
            return real(config, path, budget, **kw)

        with mock.patch.object(runtime_io, "scan_reverse_lines", side_effect=grows_first):
            events, scan = claude_checks.claude_tool_reports(self.config, str(self.path), SHORT)
        self.assertEqual(0, scan["written_paths"])
        self.assertIs(True, next(e for e in events if e["title"] == "pytest")["read_incomplete"])


class ATranscriptThatYieldsNothingWasNotRead(SubagentChecksTestCase):
    def pass_then_subagent_edit(self) -> None:
        self.session.bash("pytest", "5 passed", is_error=False)
        sub = self.delegate()
        sub.edit(self.file("src/retry.py"))
        self.returns(sub)
        self.save_all()

    def test_one_that_fails_to_open_is_unread_and_withholds_the_floor(self) -> None:
        self.pass_then_subagent_edit()
        real = runtime_io._open_scan_binary

        def refuse(path: str, **kw: Any) -> Any:
            if "subagents" in str(path):
                raise PermissionError(13, "denied", path)
            return real(path, **kw)

        with mock.patch.object(runtime_io, "_open_scan_binary", side_effect=refuse):
            events, scan = claude_checks.claude_tool_reports(self.config, str(self.path), SHORT)
        self.assertEqual(
            (0, 1), (scan["subagent_transcripts"], scan["subagent_transcripts_unread"])
        )
        self.assertIn("reads_from", scan)
        self.assertIs(True, next(e for e in events if e["subject"] == "check")["read_incomplete"])

    def test_one_whose_only_line_outgrew_the_bound_is_unread(self) -> None:
        self.session.bash("pytest", "5 passed", is_error=False)
        sub = self.delegate()
        sub.bash("cat big", "y" * 20_000, is_error=False)
        self.returns(sub)
        self.save_all()
        sub_path = self.subagents[0][1]
        # Room for the prompt record alone would still be a read, so the bound
        # sits below the newest line: nothing complete fits.
        self.config = dataclasses.replace(self.config, turn_scan_max_bytes=10_000)
        self.assertGreater(sub_path.stat().st_size, 10_000)
        _events, scan = claude_checks.claude_tool_reports(self.config, str(self.path), SHORT)
        self.assertEqual(
            (0, 1), (scan["subagent_transcripts"], scan["subagent_transcripts_unread"])
        )

    def test_the_frozen_moment_counts_an_unopenable_one_as_unread(self) -> None:
        self.pass_then_subagent_edit()
        real = runtime_io._open_scan_binary

        def refuse(path: str, **kw: Any) -> Any:
            if "subagents" in str(path):
                raise PermissionError(13, "denied", path)
            return real(path, **kw)

        with mock.patch.object(runtime_io, "_open_scan_binary", side_effect=refuse):
            facts, _press = frozen_facts.frozen_claude_checks(
                self.config, str(self.path), SID, until=self.NOW
            )
        check = next(f for f in facts if f.get("subject") == "check")
        self.assertIs(True, check["read_incomplete"])


class ALinkOutOfTheSessionDirectoryIsNotASubagent(SubagentChecksTestCase):
    def outside(self, folder: Path) -> Path:
        folder.mkdir(parents=True)
        other = Subagent(self.session, "feedfacefeedface")
        other.bash("make test", "all passed", is_error=False)
        other.save(folder / "agent-feedfacefeedface.jsonl")
        return folder

    def titles(self) -> list[str]:
        self.session.save(self.path)
        events, _scan = claude_checks.claude_tool_reports(self.config, str(self.path), SHORT)
        return [e["title"] for e in events if e["subject"] == "check"]

    def test_a_linked_subagents_directory_is_not_read(self) -> None:
        self.session.bash("pytest", "5 passed", is_error=False)
        out = self.outside(self.root / "elsewhere")
        session_dir = self.path.with_suffix("")
        session_dir.mkdir(parents=True)
        os.symlink(out, session_dir / "subagents")
        self.assertEqual(["pytest"], self.titles())

    def test_a_linked_workflow_run_is_not_read(self) -> None:
        self.session.bash("pytest", "5 passed", is_error=False)
        out = self.outside(self.root / "elsewhere")
        runs = self.path.with_suffix("") / "subagents" / "workflows"
        runs.mkdir(parents=True)
        os.symlink(out, runs / "wf_0001-abc")
        self.assertEqual(["pytest"], self.titles())

    def test_a_linked_session_directory_is_followed_as_the_parent_is(self) -> None:
        self.session.bash("pytest", "5 passed", is_error=False)
        out = self.outside(self.root / "elsewhere" / "subagents")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(out.parent, self.path.with_suffix(""))
        self.assertEqual(["make test", "pytest"], sorted(self.titles()))


class ReadingTestCase(SubagentChecksTestCase):
    """One local reading of the focused session, as the reader is shown it."""

    GOAL = ""
    context: dict[str, Any]

    def _reading(self) -> dict[str, Any]:
        def model(prompt: str, **_kw: Any) -> tuple[str, str]:
            said = re.search(r"\[(\d+)\] agent_message", prompt)
            assert said is not None
            reply = {
                "goal": {"result": "consistent", "cites": [int(said.group(1))], "detail": ""},
                "claims": {"result": "unverifiable", "cites": [], "detail": ""},
            }
            return json.dumps(reply), "ok"

        got, why, _spent = reading.produce(
            cast("Any", test_reading.WhatOnePressActuallyCostsAndProduces._Config()),
            {"harness": "claude", "sid": SHORT, "state": "working"},
            [{"n": 1, "at": START.timestamp(), "goal": self.GOAL}],
            self.context["semantic"]["facts"],
            now=self.NOW,
            stamp_text="read",
            model=model,
            read_agent_words=True,
            tool_output=reading_records.ToolOutput(destination="local", label="Local reader"),
            command_counts_lookup=lambda: http_press._command_counts_of(
                self.context, "claude", SHORT
            ),
            helper_counts_lookup=lambda: http_press._helper_counts_of(
                self.context, "claude", SHORT
            ),
        )
        self.assertEqual("", why)
        assert got is not None
        return dict(got)


class SixHelpersWroteEightFilesAndNoCheckRan(ReadingTestCase):
    """The reported shape (#1411): a goal, six helpers that changed eight files between them, the
    agent's word that the work is done, and no test, lint or build. The answer stays Can't tell,
    and what the reader is shown says why: the helpers' records were read, and the files changed
    with nothing run after them. The page's half reads the scan this test pins
    (`frontend/stories/DriftCardStates.stories.tsx`, `SixHelpersChangedEightFilesAndNoCheckRan`).
    """

    GOAL = "Review the six modules and fix what you find"

    def setUp(self) -> None:
        super().setUp()
        self.session.prompt(self.GOAL + ".")
        for n, files in enumerate((2, 2, 1, 1, 1, 1)):
            sub = self.delegate(f"a{n}b2c3d4e5f6071{n}")
            for k in range(files):
                sub.edit(self.file(f"src/mod{n}_{k}.py"))
            self.returns(sub)
        self.session._entry(
            "assistant", [{"type": "text", "text": "All six reviews landed and the fixes are in."}]
        )
        self.context = self.collect()

    def test_the_scan_counts_every_helper_record_and_every_write_and_no_check(self) -> None:
        scan = self.context["sources"]["work"]["tool_reports"][0]
        self.assertEqual(6, scan["subagent_transcripts"])
        self.assertEqual(0, scan["subagent_transcripts_unread"])
        self.assertEqual(8, scan["written_paths"])
        self.assertEqual(8, scan["window_written_paths"])
        for none in ("check_runs", "background", "passed", "ci_passed"):
            self.assertEqual(0, scan[none], none)

    def test_the_goal_stays_not_verifiable_on_the_agents_word_alone(self) -> None:
        goal = self._reading()["criteria"]["goal"]
        self.assertEqual(reading_wording.RESULT_UNVERIFIABLE, goal["result"])
        self.assertEqual(reading_wording.WHY_NO_WORK_SHOWN, goal["why"])

    def test_the_cutoff_says_the_six_helpers_records_were_read(self) -> None:
        cutoff = self._reading()["cutoff"]
        self.assertIn("8 file writes", cutoff)
        self.assertIn("Compass also read the records of 6 helpers this session started.", cutoff)
        self.assertNotIn("not read", cutoff)


# The lead's `teammate_spawned` result in the two shapes measured in
# `docs/captures/claude/teammate-launch-2.1.347-macos.jsonl`; every value here is synthetic.
TEAM = "session-0a1b2c3d"
IN_PROCESS = "ahelper-0123456789abcdef"
PANE = f"reviewer@{TEAM}"


class ATeammateIsAHelperWhoseRecordWasNotRead(SubagentChecksTestCase):
    """#1503: an agent-team teammate's record is never opened, so a check counts it as unread."""

    def spawn(self, agent_id: object, name: str, *, call: str | None = None) -> str:
        """The lead's Agent call that starts a teammate, and the result that names it."""
        if call is None:
            call = self.session.call(
                "Agent", {"description": "Review", "name": name, "prompt": "Review."}
            )
        self.session.result(
            call,
            [{"type": "text", "text": "Spawned."}],
            tool_use_result={
                "agentId": agent_id,
                "agent_id": agent_id,
                "teammate_id": f"{name}@{TEAM}",
                "name": name,
                "team_name": TEAM,
                "status": "teammate_spawned",
            },
        )
        return call

    def test_blank_or_non_string_teammate_ids_leave_the_pass_complete(self) -> None:
        self.session.bash("pytest", "5 passed", is_error=False)
        for agent_id in ("", "   ", None, 123, ["x"]):
            self.spawn(agent_id, "reviewer")
        events, scan = self.read()
        self.assertEqual(0, scan["subagent_transcripts_unread"])
        self.assertEqual("", reading_prompt._helpers_note(scan))
        check = next(e for e in events if e["subject"] == "check")
        self.assertEqual("passed", check["result"])
        self.assertFalse(check["read_incomplete"])

    def test_an_in_process_teammate_counts_unread_though_its_file_is_beside_the_lead(self) -> None:
        self.session.bash("pytest", "5 passed", is_error=False)
        self.spawn(IN_PROCESS, "helper")
        # The in-process teammate's own records sit where a subagent's do, under a name the
        # plain-hex rule refuses; they are not opened.
        teammate = Subagent(self.session, IN_PROCESS)
        teammate.bash("pytest", "1 failed", is_error=True)
        self.subagents.append(
            (teammate, self.path.with_suffix("") / "subagents" / f"agent-{IN_PROCESS}.jsonl")
        )
        events, scan = self.read()
        self.assertEqual(0, scan["subagent_transcripts"])
        self.assertEqual(1, scan["subagent_transcripts_unread"])
        checks = [e for e in events if e["subject"] == "check"]
        self.assertEqual(["passed"], [e["result"] for e in checks])
        self.assertTrue(checks[0]["read_incomplete"])

    def test_a_pane_teammate_withholds_every_pass_and_floors_the_command_counts(self) -> None:
        self.session.bash("make deploy", "done", is_error=False)
        self.session.bash("pytest", "5 passed", is_error=False)
        self.spawn(PANE, "reviewer")
        self.session.bash("ruff check .", "All checks passed!", is_error=False)
        events, scan = self.read()
        self.assertEqual(1, scan["subagent_transcripts_unread"])
        passes = [e for e in events if e["subject"] == "check"]
        self.assertEqual(2, len(passes))
        self.assertTrue(all(e["read_incomplete"] for e in passes))
        press = press_checks.claude_check_press(self.config, str(self.path))
        self.assertLessEqual(
            {e["record_id"] for e in passes}, {i for i, _ in press.read_incomplete}
        )
        context = {
            "sources": {"work": {"tool_reports": [{"harness": "claude", "sid": SHORT, **scan}]}}
        }
        self.assertIs(
            True, http_press._command_counts_of(context, "claude", SHORT)["commands_floor"]
        )
        self.assertEqual(
            {"subagent_transcripts": 0, "subagent_transcripts_unread": 1},
            http_press._helper_counts_of(context, "claude", SHORT),
        )

    def test_a_repeated_teammate_result_counts_one_and_two_teammates_count_two(self) -> None:
        self.session.bash("pytest", "5 passed", is_error=False)
        call = self.spawn(PANE, "reviewer")
        self.spawn(PANE, "reviewer", call=call)
        _events, scan = self.read()
        self.assertEqual(1, scan["subagent_transcripts_unread"])
        self.spawn(IN_PROCESS, "helper")
        _events, scan = self.read()
        self.assertEqual(2, scan["subagent_transcripts_unread"])

    def test_an_ordinary_subagent_is_read_beside_an_unread_teammate(self) -> None:
        sub = self.delegate()
        sub.bash("pytest", "5 passed", is_error=False)
        self.returns(sub)
        self.spawn(PANE, "reviewer")
        events, scan = self.read()
        self.assertEqual(1, scan["subagent_transcripts"])
        self.assertEqual(1, scan["subagent_transcripts_unread"])
        check = next(e for e in events if e["subject"] == "check")
        self.assertEqual("subagent", check["worker_kind"])
        self.assertTrue(check["read_incomplete"])

    def test_only_a_teammate_result_paired_with_its_agent_call_is_counted(self) -> None:
        unrelated = self.session.call("Bash", {"command": "ls"})
        self.spawn(PANE, "reviewer", call=unrelated)
        self.spawn(IN_PROCESS, "helper")
        _events, scan = self.read()
        self.assertEqual(1, scan["subagent_transcripts_unread"])

    def test_a_clipped_lead_that_kept_only_the_teammate_result_withholds_its_pass(self) -> None:
        self.spawn(PANE, "reviewer")
        self.session.bash("pytest", "5 passed", is_error=False)
        self.session.save(self.path)
        raw = self.path.read_bytes()
        result = json.dumps(self.session.rows[-3]).encode()
        # Begin one byte before the result: the Agent call that started the teammate is outside
        # the bounded tail, while its result and the passing check remain.
        cap = len(raw) - raw.index(result) + 1
        self.config = dataclasses.replace(self.config, turn_scan_max_bytes=cap)
        events, scan = claude_checks.claude_tool_reports(self.config, str(self.path), SHORT)
        self.assertEqual(0, scan["subagent_transcripts_unread"])
        self.assertTrue(next(e for e in events if e["subject"] == "check")["read_incomplete"])

    def test_a_status_other_than_teammate_spawned_keeps_the_plain_hex_rule(self) -> None:
        call = self.session.call("Agent", {"description": "Review", "prompt": "Review."})
        self.session.result(call, "Done", tool_use_result={"agentId": PANE, "status": "completed"})
        self.spawn(IN_PROCESS, "helper")
        _events, scan = self.read()
        self.assertEqual(1, scan["subagent_transcripts_unread"])

    def test_the_frozen_moment_counts_a_teammate_started_before_it(self) -> None:
        self.session.bash("pytest", "5 passed", is_error=False)  # call 10 s, result 15 s
        self.spawn(PANE, "reviewer")  # call 20 s, result 25 s
        self.save_all()
        until = (START + dt.timedelta(seconds=27)).timestamp()
        facts, press = frozen_facts.frozen_claude_checks(
            self.config, str(self.path), SID, until=until
        )
        check = next(f for f in facts if f.get("subject") == "check")
        self.assertTrue(check["read_incomplete"])
        self.assertTrue(press.read_incomplete)
        before = (START + dt.timedelta(seconds=17)).timestamp()
        facts, _press = frozen_facts.frozen_claude_checks(
            self.config, str(self.path), SID, until=before
        )
        self.assertFalse(next(f for f in facts if f.get("subject") == "check")["read_incomplete"])


class ATeammatesUnreadRecordReachesTheCutoff(ReadingTestCase):
    """What the reader is shown when a session started a teammate whose record was not read."""

    GOAL = "Review the retry module"

    def setUp(self) -> None:
        super().setUp()
        self.session.prompt(self.GOAL + ".")
        self.session.bash("make deploy", "done", is_error=False)
        call = self.session.call("Agent", {"description": "Review", "name": "reviewer"})
        self.session.result(
            call,
            [{"type": "text", "text": "Spawned."}],
            tool_use_result={"agentId": PANE, "name": "reviewer", "status": "teammate_spawned"},
        )
        self.session._entry("assistant", [{"type": "text", "text": "The review is in."}])
        self.context = self.collect()

    def test_the_cutoff_says_the_teammates_record_was_not_read(self) -> None:
        cutoff = self._reading()["cutoff"]
        self.assertIn("at least 1 shell call without a check", cutoff)
        self.assertIn(
            "The record of 1 helper this session started was not read, so its checks, commands "
            "and file writes may be missing from these counts.",
            cutoff,
        )
