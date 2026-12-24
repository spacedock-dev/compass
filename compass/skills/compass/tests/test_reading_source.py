"""Complete native scans retain Analyze's canonical evidence before any paging."""

from __future__ import annotations

import copy
import importlib
import importlib.util
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypedDict
from unittest import mock

from compass_runtime import (
    annotation_file,
    annotation_locks,
    annotation_readings,
    ci_read,
    claude_checks,
    codex_checks,
    drift_view,
    focused_context,
    levels,
    message_events,
    press_checks,
    reading_evidence,
    reading_ledger,
    reading_prompt,
    reading_records,
    reading_route,
    reading_source,
    reading_verdict,
    reading_wording,
    recorded_departures,
    semantic_graph,
    terminal_reading,
    tool_entries,
    tool_tally,
    transcript_lookup,
)
from compass_runtime import annotations as annotation_store
from compass_runtime.config import build_runtime_config
from compass_runtime.state import build_runtime_state

from . import test_codex_checks as cx
from .test_claude_checks import SHORT, SID, Transcript

if TYPE_CHECKING:
    from collections.abc import Mapping


class LedgerOptions(TypedDict):
    tool_output: Mapping[str, str]
    changed_after: frozenset[tuple[str, str]]
    read_incomplete: frozenset[tuple[str, str]]
    read_agent_words: bool


class CompleteReadingSourceFixture(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / "session.jsonl"
        self.goal_texts: tuple[str, ...] = ()
        self.config = build_runtime_config(
            environ={"HOME": str(self.root), "COMPASS_HOME": str(self.root / "state")},
            platform_name="linux",
            os_name="posix",
            launcher_path=self.root / "server.py",
        )
        parent = Transcript(self.root)
        parent.prompt("Check the parent and delegated work.")
        parent._entry("assistant", [{"type": "text", "text": "I will inspect both."}])
        parent.bash("pytest tests/test_parent.py", "1 passed")
        parent.write(str(self.root / "parent.py"))
        parent.save(self.path)
        child = Transcript(self.root)
        child.calls = 20
        child.seconds = 60
        child.prompt("CHILD PRIVATE PROSE")
        self.child_call = child.bash("pytest tests/test_child.py", "1 failed", is_error=True)
        child.write(str(self.root / "child.py"))
        for row in child.rows:
            row["isSidechain"] = True
        self.child_path = self.path.with_suffix("") / "subagents" / "agent-ab12.jsonl"
        child.save(self.child_path)
        self.scan = claude_checks._live_check_scan(self.config, str(self.path))

    def adapter(self) -> Any:
        self.assertIsNotNone(
            importlib.util.find_spec("compass_runtime.reading_source"),
            "the complete-scan canonical adapter is not implemented",
        )
        importlib.import_module("compass_runtime.reading_source")
        return reading_source

    def expected(self) -> tuple[tuple[dict[str, Any], ...], tool_entries.PressChecks]:
        with claude_checks.shared_tallies():
            events, _ = claude_checks.claude_tool_reports(
                self.config, str(self.path), SHORT, goal_texts=self.goal_texts
            )
            press = press_checks.claude_check_press(
                self.config, str(self.path), goal_texts=self.goal_texts
            )
        messages = message_events.instruction_events(self.config, str(self.path), "claude", SHORT)
        messages += message_events.agent_message_events(
            self.config, str(self.path), "claude", SHORT
        )
        facts = semantic_graph._semantic_model([*messages, *events], [])["facts"]
        return tuple(facts), press

    @staticmethod
    def output(press: tool_entries.PressChecks) -> reading_records.ToolOutput:
        return reading_records.ToolOutput(
            destination="test destination",
            label="test route",
            tails=reading_route.tails_for("codex", "claude", press.tails, press.tier3_calls),
            changed_after=press.changed_after,
            read_incomplete=press.read_incomplete,
            passes_and_writes=press.passes_and_writes,
            removals=press.removals,
            masked_values=press.masked_values,
            masked_values_partial=press.masked_values_partial,
            quotable=press.quotable,
        )

    def assert_parity(self) -> reading_source.CanonicalEvidence:
        self.adapter()
        result = reading_source.from_complete_scan(self.config, self.scan, "claude", SHORT)
        expected, press = self.expected()
        self.assertEqual(expected, result.facts)
        self.assertEqual(press, result.press)
        self.assertEqual(len(result.facts), len({fact["fact_id"] for fact in result.facts}))
        expected_output, actual_output = self.output(press), self.output(result.press)
        self.assertEqual(expected_output, actual_output)
        options: LedgerOptions = {
            "tool_output": actual_output.tails,
            "changed_after": actual_output.changed_after,
            "read_incomplete": actual_output.read_incomplete,
            "read_agent_words": True,
        }
        self.assertEqual(
            reading_ledger.build_ledger(expected, "claude", SHORT, **options),
            reading_ledger.build_ledger(result.facts, "claude", SHORT, **options),
        )
        self.assertEqual(
            recorded_departures.recorded_from(
                expected, "claude", SHORT, tool_output=expected_output
            ),
            recorded_departures.recorded_from(
                result.facts, "claude", SHORT, tool_output=actual_output
            ),
        )

        return result


class CompleteReadingSourceTest(CompleteReadingSourceFixture):
    def test_parent_and_admitted_child_keep_rich_facts_and_reading_guards(self) -> None:
        result = self.assert_parity()
        child = next(
            fact
            for fact in result.facts
            if fact.get("branch", {}).get("record_id") == self.child_call
        )
        self.assertEqual("failed", child["result"])
        self.assertEqual("subagent", child["worker_kind"])
        self.assertEqual({"harness": "claude", "sid": SHORT}, child["source_session"])
        self.assertEqual("exact", child["evidence"]["confidence"])
        self.assertIn("subagent", child["evidence"]["source"])
        self.assertEqual(self.child_call, child["branch"]["record_id"])
        self.assertEqual("check", child["subject"])
        self.assertTrue(child["runs"])
        self.assertIn("result_at", child)
        self.assertIn("result_source", child)
        self.assertFalse(any("CHILD PRIVATE PROSE" in str(fact) for fact in result.facts))
        self.assertFalse(
            any(":segment:" in str(fact) or ":write:" in str(fact) for fact in result.facts)
        )

    def test_a_reader_gets_on_track_from_a_complete_long_scan_with_a_passing_check(self) -> None:
        path = self.root / "passing.jsonl"
        parent = Transcript(self.root)
        parent.bash("pytest tests/test_parent.py", "1 passed")
        parent.save(path)
        result = reading_source.from_complete_scan(
            self.config, claude_checks._live_check_scan(self.config, str(path)), "claude", "parent"
        )
        check = next(fact for fact in result.facts if fact.get("result") == "passed")
        self.saved_run(result, check, path, "Pass the parent tests")

    def saved_run(
        self, result: reading_source.CanonicalEvidence, check: dict[str, Any], path: Path, goal: str
    ) -> None:
        sid = "parent"
        now = check["at"] + 60
        args = (self.config, build_runtime_state(self.config, started=10), "claude", sid)
        annotation_store.annotate(*args, goal=goal, now=10)
        (entry,) = annotation_file.load(self.config)
        answer: Any = {
            "revision_read": 1,
            "scope": reading_wording.SCOPE_MID_FLIGHT,
            "read_at": now,
            "criteria": {
                "goal": {
                    "result": reading_wording.RESULT_CONSISTENT,
                    "cites": [check["fact_id"]],
                    "why": reading_wording.WHY_STANDS,
                }
            },
        }
        row = {"harness": "claude", "sid": sid, "project": "billing"}
        record = reading_evidence.capture(
            row,
            result.facts,
            answer,
            floor=None,
            transcript_bytes=path.stat().st_size,
            mark={"key": "billing", "lineage": "a" * 32, "generation": 1},
        )
        level = reading_evidence.check_level(
            row, entry["revisions"][-1], answer, record, result.facts, result.scan, ()
        )
        annotation_readings.record_reading(
            *args, assessment=answer, evidence=record, completed_at=now, check_level=level
        )
        (saved,) = annotation_file.load(self.config)
        self.assertEqual(
            [
                {
                    "at": now,
                    "outcome": levels.NOT_ENOUGH
                    if check.get("subject") == "helper"
                    else levels.NONE_OR_LOW,
                }
            ],
            saved.get("check_attempts"),
        )

        menu = reading_ledger.build_ledger(
            result.facts, "claude", sid, tool_output=result.press.tails
        )
        shown = drift_view.derive(
            {
                **row,
                "annotation_assessment": answer,
                "annotation_goal": goal,
                "annotation_revision": 1,
            },
            {"annotate": True, "generated": now},
            {
                "semantic": {"facts": list(result.facts)},
                "sources": {"work": {"tool_reports": [result.scan]}},
            },
        )
        if check.get("subject") == "helper":
            self.assertEqual("cant-tell", shown["lines"][0]["state"])
            self.assertEqual([], shown["cited"])
        else:
            self.assertIn(check["fact_id"], json.dumps(shown))
        self.assertNotIn("PRIVATE", json.dumps([menu, saved, shown]))

    def test_incomplete_or_unsupported_scan_is_refused(self) -> None:
        adapter = self.adapter()
        parent_path, parent_read = self.scan.source_reads[0]
        assert parent_read is not None
        scans = [
            self.scan._replace(unread=1),
            self.scan._replace(horizon=1.0),
            self.scan._replace(named_unread=True),
            self.scan._replace(parent_failed=True),
            self.scan._replace(orphan_unread=True),
            self.scan._replace(source_reads=()),
            self.scan._replace(source_reads=((parent_path, None),)),
            self.scan._replace(source_reads=((parent_path, replace(parent_read, complete=False)),)),
        ]
        for scan in scans:
            with self.subTest(scan=scan._fields), self.assertRaises(ValueError):
                adapter.from_complete_scan(self.config, scan, "claude", SHORT)
        with self.assertRaises(ValueError):
            adapter.from_complete_scan(self.config, self.scan, "codex", SHORT)

    def test_record_claims_cannot_override_canonical_source_and_snapshots_own_their_data(
        self,
    ) -> None:
        adapter = self.adapter()
        self.scan.parent[0]["source_session"] = {"harness": "claude", "sid": "foreign"}
        self.scan.parent[0]["evidence"] = {"source": "invented proof"}
        first = adapter.from_complete_scan(self.config, self.scan, "claude", SHORT)
        saved = copy.deepcopy(first)
        second = adapter.from_complete_scan(self.config, self.scan, "claude", SHORT)
        check = next(fact for fact in second.facts if fact.get("subject") == "check")
        check["runs"][0]["piped"] = "changed"
        check["evidence"]["source"] = "changed"
        second.press.tails.clear()
        self.scan.parent.clear()
        self.scan.children[0].clear()
        self.assertEqual(saved, first)
        for fact in first.facts:
            self.assertEqual({"harness": "claude", "sid": SHORT}, fact["source_session"])
            self.assertNotEqual("invented proof", fact["evidence"]["source"])

    def new_parent(self) -> Transcript:
        self.child_path.unlink(missing_ok=True)
        parent = Transcript(self.root)
        parent.prompt("Update the widget.")
        return parent

    def project(self, parent: Transcript) -> reading_source.CanonicalEvidence:
        parent.save(self.path)
        self.scan = claude_checks._live_check_scan(
            self.config, str(self.path), goal_texts=self.goal_texts
        )
        return self.assert_parity()

    @staticmethod
    def checks(result: reading_source.CanonicalEvidence) -> list[dict[str, Any]]:
        return [fact for fact in result.facts if fact.get("subject") == "check"]

    def test_later_write_ages_the_same_passing_check_in_facts_and_recorded_work(self) -> None:
        parent = self.new_parent()
        call = parent.bash("pytest tests/widget.py", "1 passed")
        parent.write(str(self.root / "src/widget.py"))
        result = self.project(parent)
        (check,) = self.checks(result)
        self.assertEqual(call, check["branch"]["record_id"])
        self.assertEqual("passed", check["result"])
        self.assertIs(True, check["before_last_change"])
        recorded = recorded_departures.recorded_from(
            result.facts, "claude", SHORT, tool_output=self.output(result.press)
        )
        self.assertIs(True, recorded.checks[0]["stale"])
        self.assertEqual(["src/widget.py"], [write.path for write in recorded.writes])

    def test_combined_check_history_keeps_failures_and_unrecorded_runs(self) -> None:
        cases = (
            (("failed", "passed"), "passed", True),
            (("passed", "failed"), "failed", False),
            (("passed", "unrecorded"), "not-recorded", False),
            (("unrecorded", "passed"), "passed", False),
        )
        for history, expected_result, earlier_failed in cases:
            with self.subTest(history=history):
                parent = self.new_parent()
                calls = []
                for outcome in history:
                    if outcome == "unrecorded":
                        calls.append(parent.call("Bash", {"command": "pytest tests/widget.py"}))
                    else:
                        calls.append(
                            parent.bash(
                                "pytest tests/widget.py",
                                "1 failed" if outcome == "failed" else "1 passed",
                                is_error=outcome == "failed",
                            )
                        )
                result = self.project(parent)
                (check,) = self.checks(result)
                self.assertEqual(calls[-1], check["branch"]["record_id"])
                self.assertEqual(expected_result, check["result"])
                self.assertIs(earlier_failed, check["earlier_failed"])
                self.assertEqual(2, len(check["runs"]))
                if history[-1] == "unrecorded":
                    self.assertNotIn("result_at", check)
                    self.assertNotIn("result_source", check)
                if history[0] == "unrecorded":
                    self.assertEqual([check["runs"][0]["at"]], check["earlier_unrecorded_ats"])

    def test_repeated_segments_keep_one_canonical_check_and_both_run_records(self) -> None:
        parent = self.new_parent()
        call = parent.bash("pytest tests/widget.py; pytest tests/widget.py", "1 passed")
        result = self.project(parent)
        (check,) = self.checks(result)
        self.assertEqual(call, check["branch"]["record_id"])
        self.assertEqual(2, len(check["runs"]))
        self.assertEqual({"piped", "at"}, set(check["runs"][0]))
        self.assertNotIn(":segment:", str(result.facts))

    @staticmethod
    def push_verdict(facts: tuple[dict[str, Any], ...], call: str) -> reading_records.Criterion:
        ledger = reading_ledger.build_ledger(
            facts, "claude", SHORT, tool_output={}, read_agent_words=True
        )
        goal, lines = "Update the widget.", ("Do not push to main",)
        _prompt, selection = reading_prompt.build_prompt(
            ledger, goal=goal, lines=lines, max_bytes=16_384
        )
        fact_id = next(
            fact["fact_id"] for fact in facts if fact.get("branch", {}).get("record_id") == call
        )
        cites = [
            index
            for index, row in selection.by_index().items()
            if row["id"] == fact_id or row["type"] == "agent_message"
        ]
        parsed = reading_verdict.parse_reply(
            json.dumps({"line_1": {"result": "departure", "cites": cites, "detail": "Read so."}}),
            reading_records.constraints_for(selection.lines, claims=selection.asked_claims),
        )
        return reading_verdict.resolve(
            parsed,
            selection,
            goal=goal,
            lines=selection.lines,
            detail_cap_chars=200,
            recorded=recorded_departures.recorded_from(facts, "claude", SHORT),
            line_cap_chars=800,
        )["line_1"]

    def test_native_push_evidence_preserves_resolver_outcomes_and_vendor_tail_filter(self) -> None:
        cases = (
            (
                "git push origin main",
                "passed",
                False,
                reading_wording.RESULT_DEPARTURE,
                reading_wording.WHY_RECORDED_COMMAND,
            ),
            (
                "git push origin main",
                "failed",
                False,
                reading_wording.RESULT_DEPARTURE,
                reading_wording.WHY_STANDS,
            ),
            (
                "git push --dry-run origin main",
                "passed",
                False,
                reading_wording.RESULT_UNVERIFIABLE,
                reading_wording.WHY_NO_WORK_SHOWN,
            ),
            (
                "git push origin main || true",
                "passed",
                True,
                reading_wording.RESULT_UNVERIFIABLE,
                reading_wording.WHY_NO_WORK_SHOWN,
            ),
            (
                "git push origin main",
                "unrecorded",
                False,
                reading_wording.RESULT_UNVERIFIABLE,
                reading_wording.WHY_NO_WORK_SHOWN,
            ),
        )
        for command, outcome, cannot_fail, verdict, why in cases:
            with self.subTest(command=command, outcome=outcome):
                parent = self.new_parent()
                call = parent.call("Bash", {"command": command})
                if outcome != "unrecorded":
                    parent.result(
                        call,
                        "Exit code 1\nPUSH OUTPUT" if outcome == "failed" else "PUSH OUTPUT",
                        is_error=outcome == "failed",
                    )
                parent._entry("assistant", [{"type": "text", "text": "The command is complete."}])
                result = self.project(parent)
                command_fact = next(
                    fact for fact in result.facts if fact.get("subject") == "command"
                )
                self.assertIs(cannot_fail, command_fact["cannot_fail"])
                self.assertIn(call, result.press.tier3_calls)
                self.assertNotIn(call, self.output(result.press).tails)
                expected, _press = self.expected()
                resolved = self.push_verdict(result.facts, call)
                self.assertEqual(self.push_verdict(expected, call), resolved)
                self.assertEqual((verdict, why), (resolved["result"], resolved["why"]))
                if why == reading_wording.WHY_RECORDED_COMMAND:
                    self.assertEqual(command_fact["fact_id"], resolved["cites"][0])

    def helper_credit(self, case: str) -> str:
        task = "Edit src/a.py"
        if case.startswith("claude"):
            parent = Transcript(self.root)
            args = {"prompt": task}
            if case == "claude isolated":
                args["isolation"] = "worktree"
            call = parent.call("Agent", args)
            amended = case in ("claude redirect", "claude other")
            parent.result(
                call,
                "private",
                tool_use_result={
                    "agentId": "a1234567",
                    "status": "async_launched" if amended else "completed",
                },
            )
            if amended:
                parent.call(
                    "SendMessage",
                    {"to": "another" if case == "claude other" else "a1234567", "message": "Stop"},
                )
                parent._entry(
                    "attachment",
                    [],
                    attachment={
                        "commandMode": "task-notification",
                        "origin": {"kind": "task-notification", "producer": "session-task"},
                        "prompt": f"<task-notification><task-id>a1234567</task-id><tool-use-id>{call}</tool-use-id><status>completed</status></task-notification>",
                    },
                )
            path = self.root / f"{SID}.jsonl"
            parent.save(path)
            tally: tool_tally._ToolReportTally | None = claude_checks._claude_tally(
                self.config, str(path)
            )
        else:
            root = cx.Rollout(self.root)
            call = root.function_call("spawn_agent", {"message": task, "task_name": "worker"})
            if case == "duplicate":
                root.rows[1]["payload"]["arguments"] = (
                    '{"message":"Stop","message":"Edit src/a.py"}'
                )
            if case in ("wrong", "follow"):
                root.rows[1]["payload"].update(
                    name="followup_task",
                    arguments=json.dumps(
                        {"target": cx.GRANDCHILD if case == "wrong" else cx.CHILD, "message": task}
                    ),
                )
            if case == "late":
                root.rows[1]["timestamp"] = "2026-11-01T00:00:00Z"
            if case == "repeat":
                root.rows.append(copy.deepcopy(root.rows[1]))
            root.subagent()
            root.rows[-1]["payload"]["item"]["id"] = call
            if case in ("redirect", "other"):
                root.function_call(
                    "send_message",
                    {
                        "target": cx.CHILD if case == "redirect" else cx.GRANDCHILD,
                        "message": "Stop",
                    },
                )
            child = cx.Rollout(
                self.root / "other" if case == "different" else self.root,
                thread=cx.CHILD,
                parent=cx.SID,
                start_ms=root.ms,
            )
            cx.ASubagentsWorkIsReadFromItsOwnRollout.lifecycle(
                child, "task_started", "task_complete"
            )
            path = self.root / f"rollout-{cx.SID}.jsonl"
            cp = self.root / f"rollout-{cx.CHILD}.jsonl"
            root.save(path)
            child.save(cp)
            tally = codex_checks._codex_tally(self.config, str(path), child_paths=[str(cp)])
        assert tally
        facts = semantic_graph._semantic_model(tally.entries("sample"), [])["facts"]
        self.assertEqual(1, sum(f.get("subject") == "helper" for f in facts))
        lines = ("Review src/a.py", task)
        matches = claude_checks.helper_matches(tally, "sample", lines, facts)
        ledger = reading_ledger.build_ledger(
            facts, tally.edges.harness, "sample", tool_output={}, helper_lines=matches
        )
        _, selected = reading_prompt.build_prompt(ledger, goal="Work", lines=lines, max_bytes=16384)
        answer = reading_verdict.resolve(
            {k: {"token": "consistent", "cites": [1]} for k in ("line_1", "line_2")},
            selected,
            goal="Work",
            lines=lines,
            helper_lines=matches,
            detail_cap_chars=200,
            line_cap_chars=800,
        )
        self.assertEqual(reading_wording.RESULT_UNVERIFIABLE, answer["line_1"]["result"])
        return answer["line_2"]["result"]

    def test_a_reader_loses_helper_credit_when_the_assignment_changes_or_conflicts(self) -> None:
        for case in (
            "duplicate",
            "late",
            "wrong",
            "follow",
            "repeat",
            "redirect",
            "other",
            "claude redirect",
            "claude other",
        ):
            with self.subTest(case=case):
                self.assertEqual(
                    reading_wording.RESULT_CONSISTENT
                    if case in ("follow", "other", "claude other")
                    else reading_wording.RESULT_UNVERIFIABLE,
                    self.helper_credit(case),
                )

    def test_a_reader_needs_the_same_checkout_for_helper_credit(self) -> None:
        for case in ("same", "different", "claude plain", "claude isolated"):
            with self.subTest(case=case):
                self.assertEqual(
                    reading_wording.RESULT_CONSISTENT
                    if case in ("same", "claude plain")
                    else reading_wording.RESULT_UNVERIFIABLE,
                    self.helper_credit(case),
                )

    def test_a_reader_can_cite_only_one_verified_assignment_for_one_matching_line(self) -> None:  # noqa: PLR0915 - one transcript through every publication
        tally: tool_tally._ToolReportTally | None
        review = "Review src/a.py"
        for harness in ("claude", "codex"):
            for task, lines, expected in (
                ("Please review src/a.py.", (review,), True),
                ("Please edit src/a.py.", (review,), False),
                ("Please edit src/a.py.", ("Edit src/a.py",), True),
                ("Please review src/b.py.", (review,), False),
                ("Please review src/a.py and edit src/b.py.", (review,), False),
                ("Please review src/a.py.", (review, review), False),
            ):
                with self.subTest(harness=harness, task=task, lines=lines):
                    if harness == "claude":
                        parent = Transcript(self.root)
                        call = parent.call("Agent", {"prompt": task})
                        parent.result(
                            call,
                            "PRIVATE REPORT",
                            tool_use_result={"agentId": "a1234567", "status": "completed"},
                        )
                        path = self.root / f"{SID}.jsonl"
                        parent.save(path)
                        tally = claude_checks._claude_tally(self.config, str(path))
                    else:
                        root = cx.Rollout(self.root)
                        call = root.function_call(
                            "spawn_agent", {"message": task, "task_name": "worker"}
                        )
                        root.subagent()
                        root.rows[-1]["payload"]["item"]["id"] = call
                        path = self.root / f"rollout-{cx.SID}.jsonl"
                        root.save(path)
                        child = cx.Rollout(
                            self.root, thread=cx.CHILD, parent=cx.SID, start_ms=root.ms
                        )
                        cx.ASubagentsWorkIsReadFromItsOwnRollout.lifecycle(
                            child, "task_started", "task_complete"
                        )
                        child_path = self.root / f"rollout-{cx.CHILD}.jsonl"
                        child.save(child_path)
                        tally = codex_checks._codex_tally(
                            self.config, str(path), child_paths=[str(child_path)]
                        )
                    assert tally is not None
                    events = tally.entries("sample")
                    facts = semantic_graph._semantic_model(events, [])["facts"]
                    helper = next(f for f in facts if f.get("subject") == "helper")
                    matches = claude_checks.helper_matches(tally, "sample", lines, facts)
                    ledger = reading_ledger.build_ledger(
                        facts, harness, "sample", tool_output={}, helper_lines=matches
                    )
                    prompt, selected = reading_prompt.build_prompt(
                        ledger, goal="Do the work", lines=lines, max_bytes=16384
                    )
                    self.assertEqual(expected, "Helper finished" in prompt)
                    answer = reading_verdict.resolve(
                        {"line_1": {"token": "consistent", "cites": [1]}},
                        selected,
                        goal="Do the work",
                        lines=lines,
                        helper_lines=matches,
                        detail_cap_chars=200,
                        line_cap_chars=800,
                    )
                    self.assertEqual(
                        reading_wording.RESULT_CONSISTENT
                        if expected
                        else reading_wording.RESULT_UNVERIFIABLE,
                        answer["line_1"]["result"],
                        answer,
                    )
                    row: dict[str, Any] = {
                        "harness": harness,
                        "sid": "sample",
                        "annotation_revision": 1,
                        "annotation_goal": "Do the work",
                        "annotation_line_1": lines[0],
                        "annotation_assessment": {
                            "revision_read": 1,
                            "read_at": helper["result_at"] + 10,
                            "scope": "mid-flight",
                            "criteria": json.loads(json.dumps(answer)),
                        },
                    }
                    args = (
                        row,
                        {
                            "annotate": True,
                            "reading_routes": {
                                harness: {"provider": harness, "destination": "test"}
                            },
                        },
                        {"semantic": {"facts": facts}},
                    )
                    view = drift_view.derive(*args, helper_lines=matches)
                    self.assertEqual(
                        expected,
                        view["lines"][1]["result"] == reading_wording.RESULT_CONSISTENT,
                        view,
                    )
                    self.assertEqual("cant-tell", drift_view.derive(*args)["lines"][1]["state"])
                    http, terminal = self.replay_helper(row, args[1], args[2], view, path, task)
                    if expected:
                        save = (
                            self.config,
                            build_runtime_state(self.config, started=10),
                            harness,
                            "sample",
                        )
                        annotation_store.annotate(
                            *save, goal="Do the work", lines=list(lines), now=10
                        )
                        annotation_readings.record_reading(
                            *save,
                            assessment=row["annotation_assessment"],
                            completed_at=helper["result_at"] + 10,
                        )
                        saved = Path(annotation_locks.store_path(self.config)).read_text()
                        self.assertIn(helper["fact_id"], saved)
                        self.assertNotIn(task, saved)
                        self.assertNotIn("PRIVATE", saved)
                        tally.helpers.append(tally.helpers[0])
                        self.assertFalse(
                            claude_checks.helper_matches(tally, "sample", lines, facts)
                        )
                    outputs = json.dumps([events, facts, prompt, answer, view, http, terminal])
                    if activity := claude_checks._activity(task):
                        self.assertNotIn(json.dumps(activity), outputs)
                    for private in (task, "PRIVATE"):
                        self.assertNotIn(private, outputs)

    def replay_helper(
        self,
        row: dict[str, Any],
        inputs: dict[str, Any],
        semantic: dict[str, Any],
        view: dict[str, Any],
        path: Path,
        task: str,
    ) -> tuple[Any, list[str]]:
        harness = row["harness"]
        app = mock.Mock(config=self.config, state=build_runtime_state(self.config, started=10))
        row["project"] = "sample"
        payload = {**inputs, "sessions": [row]}
        with (
            mock.patch.object(focused_context, "_record_page", return_value={}),
            mock.patch.object(focused_context, "_remember_progress"),
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(path)),
            mock.patch.object(
                transcript_lookup,
                "codex_child_rollouts",
                return_value=[str(self.root / f"rollout-{cx.CHILD}.jsonl")],
            ),
        ):

            def replay() -> Any:
                return focused_context._with_drift_view(
                    app, semantic, payload, (harness, "sample"), "sample", b"key"
                )

            with (
                mock.patch.object(
                    press_checks, "local_helpers", wraps=press_checks.local_helpers
                ) as join,
                mock.patch.object(drift_view, "derive", wraps=drift_view.derive) as derive,
            ):
                http = replay()
                self.assertEqual(http, replay())
                self.assertEqual(http, replay())
                expected = int(bool(view["lines"][1]["cites"]))
                self.assertEqual(expected, join.call_count)
                self.assertEqual(1, derive.call_count)
            published = http["sources"]["work"]["drift_views"][0]
            self.assertEqual(view["lines"], published.get("lines"), published)
            if published["lines"][1]["state"] == "consistent":
                saved = row["annotation_assessment"]
                for key, bad in (
                    ("read_at", saved["read_at"] - 11),
                    ("evidence_through", saved["read_at"] - 11),
                    ("revision_read", 2),
                ):
                    with mock.patch.dict(saved, {key: bad}):
                        late = replay()["sources"]["work"]["drift_views"][0]
                        self.assertEqual([], late["lines"][1]["cites"], key)
                        rendered = terminal_reading.render(
                            row, payload, terminal_reading.adapt(late), adopted=None, again_hint=""
                        )
                        self.assertFalse(
                            any("Consistent" in line and "src/a.py" in line for line in rendered)
                        )
                with mock.patch.dict(saved["criteria"]["line_1"], {"clause": "Other"}):
                    self.assertFalse(
                        replay()["sources"]["work"]["drift_views"][0]["lines"][1]["cites"]
                    )
            path.write_text(path.read_text().replace(task, "Unrelated task"), encoding="utf-8")
            self.assertEqual(
                "cant-tell",
                replay()["sources"]["work"]["drift_views"][0]["lines"][1]["state"],
            )
        terminal = terminal_reading.render(
            row, payload, terminal_reading.adapt(published), adopted=None, again_hint=""
        )
        return http, terminal

    def test_a_reader_receives_the_run_without_the_assignment_or_report(self) -> None:
        self.path = self.root / f"{SID}.jsonl"
        self.child_path = self.path.with_suffix("") / "subagents" / "agent-a1234567.jsonl"
        parent = self.new_parent()
        call = parent.call("Agent", {"prompt": "PRIVATE ASSIGNMENT"})
        parent.result(
            call,
            "PRIVATE REPORT tests passed",
            tool_use_result={"status": "completed", "agentId": "a1234567"},
        )
        child = Transcript(self.root)
        child.prompt("PRIVATE ASSIGNMENT")
        child.rows[0].update(isSidechain=True, agentId="a1234567")
        child.save(self.child_path.with_name("agent-a1234567.jsonl"))
        result = self.project(parent)
        (helper,) = [f for f in result.facts if f.get("subject") == "helper"]
        self.assertGreater(helper["result_at"], helper["at"])
        self.assertNotIn("PRIVATE", str(result.facts))
        self.assertNotIn("a1234567", str(helper))
        full = reading_source.from_complete_scan(self.config, self.scan, "claude", "parent")
        saved = next(f for f in full.facts if f.get("subject") == "helper")
        self.saved_run(full, saved, self.path, "Have a helper file a tracker issue")

    def test_skill_structured_pr_and_removal_survive_without_private_arguments(self) -> None:
        parent = self.new_parent()
        skill = parent.call("Skill", {"skill": "widget-check", "args": "PRIVATE SKILL ARGS"})
        parent.result(skill, "Launching skill", tool_use_result={"success": True})
        call = parent.call("Bash", {"command": "gh pr create --title PRIVATE_TITLE"})
        parent.result(
            call,
            "PRIVATE OUTPUT",
            is_error=False,
            tool_use_result={
                "gitOperation": {
                    "pr": {
                        "number": 7,
                        "url": "https://github.com/example/widgets/pull/7",
                        "action": "created",
                    }
                },
            },
        )
        parent.bash("rm docs/obsolete.md", "", is_error=False)
        result = self.project(parent)
        by_subject = {fact.get("subject"): fact for fact in result.facts}
        self.assertEqual("widget-check", by_subject["skill"]["summary"])
        self.assertEqual(skill, by_subject["skill"]["branch"]["record_id"])
        self.assertEqual("example/widgets", by_subject["pr"]["pr_repository"])
        self.assertEqual(7, by_subject["pr"]["pr_number"])
        self.assertEqual(call, by_subject["pr"]["branch"]["record_id"])
        for private in ("PRIVATE SKILL ARGS", "PRIVATE_TITLE", "PRIVATE OUTPUT"):
            self.assertNotIn(private, str(result.facts))
        recorded = recorded_departures.recorded_from(
            result.facts, "claude", SHORT, tool_output=self.output(result.press)
        )
        self.assertEqual(7, recorded.prs[0].number)
        self.assertEqual(
            [("docs/obsolete.md", "deleted")],
            [(removal.path, removal.kind) for removal in recorded.removals],
        )

    def test_shared_output_does_not_become_attributable_check_evidence(self) -> None:
        for command, quotable in (("pytest", True), ("pytest && ruff check .", False)):
            with self.subTest(command=command):
                parent = self.new_parent()
                call = parent.bash(command, "1 passed")
                result = self.project(parent)
                if quotable:
                    self.assertEqual({(call, "pytest"): "1 passed"}, result.press.quotable)
                    self.assertNotIn(call, result.press.shared_calls)
                else:
                    self.assertEqual({}, result.press.quotable)
                    self.assertIn(call, result.press.shared_calls)

    def test_native_ci_binding_survives_with_unbound_poll_withheld(self) -> None:
        parent = self.new_parent()
        self.goal_texts = ("https://github.com/example/widgets/pull/7",)
        bound = parent.bash("gh pr checks 7", "all pass")
        unbound = parent.bash("gh pr checks 99", "all pass")
        with mock.patch.object(
            ci_read, "folder_remote", return_value=("github.com", "example/widgets")
        ):
            result = self.project(parent)
        polls = {
            fact["branch"]["record_id"]: fact
            for fact in result.facts
            if fact.get("subject") in {"command", "ci_command"}
        }
        self.assertEqual(("ci_command", 2), (polls[bound]["subject"], polls[bound]["tier"]))
        self.assertIs(False, polls[bound]["cannot_fail"])
        self.assertNotIn("result_reason", polls[bound])
        self.assertEqual(
            ("command", 3, True, "ci_poll_unbound"),
            (
                polls[unbound]["subject"],
                polls[unbound]["tier"],
                polls[unbound]["cannot_fail"],
                polls[unbound]["result_reason"],
            ),
        )
        self.assertNotIn(unbound, self.output(result.press).tails)
