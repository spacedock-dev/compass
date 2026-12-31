from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any

from compass_runtime import observation, paseo
from compass_runtime.collectors import omp

from .fixtures import _iso, _jsonl
from .support import build_app, make_runtime

NOW = 1_800_000_000.0


def header(sid: str, **extra: Any) -> dict[str, Any]:
    return {
        "type": "session",
        "version": 3,
        "cwd": "/work/app",
        "id": sid,
        "timestamp": _iso(NOW - 300),
        **extra,
    }


def message(entry: str, parent: str | None, role: str, at: float, **extra: Any) -> dict[str, Any]:
    return {
        "type": "message",
        "id": entry,
        "parentId": parent,
        "timestamp": _iso(at),
        "message": {"role": role, **extra},
    }


class OmpSessionTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config, self.state = make_runtime(store_roots={"omp.sessions": (tmp.name,)})
        self.path = Path(tmp.name) / "-work-app" / "time_main.jsonl"

    def collect(self, now: float = NOW) -> list[dict[str, Any]]:
        return omp.collect(self.config, self.state, now, 24, False)

    def test_the_reader_sees_the_renamed_session_without_reopening_a_finished_turn(self) -> None:
        events = [
            {"type": "title", "title": "Before"},
            header("main"),
            message("a", None, "user", NOW - 30, content="Review this change"),
            message(
                "b",
                "a",
                "assistant",
                NOW - 20,
                stopReason="stop",
                provider="p",
                model="m",
                usage={"output": 100},
            ),
            {
                "type": "model_usage",
                "id": "c",
                "parentId": "b",
                "timestamp": _iso(NOW),
                "usage": {"output": 9999},
            },
        ]
        _jsonl(self.path, events, NOW)
        self.assertTrue(omp.discover(self.config, self.state))
        (row,) = self.collect()
        self.assertEqual(
            ("omp", "main", "Before", "work/app"),
            (row["harness"], row["sid"], row["title"], row["project"]),
        )
        self.assertEqual(
            ("idle", NOW - 20, 10), (row["state"], row["last_activity"], row["rate_per_min"])
        )
        self.assertEqual("Review this change", row["last_prompt"])
        with self.path.open("r+b") as f:
            f.write(json.dumps({"type": "title", "title": "Edited"}).encode())
        os.utime(self.path, (NOW + 1, NOW + 1))
        (renamed,) = self.collect(NOW + 1)
        self.assertEqual(
            ("Edited", "idle", NOW - 20),
            (renamed["title"], renamed["state"], renamed["last_activity"]),
        )

    def test_a_model_switch_and_branch_change_use_only_the_active_conversation(self) -> None:
        _jsonl(
            self.path,
            [
                header("main"),
                {
                    "type": "model_change",
                    "model": "vendor/family/model",
                    "id": "m",
                    "parentId": None,
                },
                message("a", "m", "user", NOW - 5, content="First"),
                message(
                    "b",
                    "a",
                    "assistant",
                    NOW - 1,
                    stopReason="stop",
                    model="old",
                    usage={"output": 100},
                ),
            ],
            NOW,
        )
        self.assertEqual("old", self.collect()[0]["model"])
        with self.path.open("a") as f:
            f.write(json.dumps(message("c", "m", "user", NOW, content="Instead")) + "\n")
        os.utime(self.path, (NOW, NOW))
        (row,) = self.collect()
        self.assertEqual(
            ("vendor", "family/model", "Instead"),
            (row["provider"], row["model"], row["last_prompt"]),
        )
        self.assertEqual(
            ("working", "thinking", 0), (row["state"], row["state_detail"], row["rate_per_min"])
        )

    def test_a_nested_worker_can_keep_a_quiet_parent_visible_but_a_fork_cannot(self) -> None:
        _jsonl(
            self.path,
            [
                header("main"),
                message("request", None, "user", NOW - 90030, content="Run tests"),
                message("a", "request", "assistant", NOW - 90000, stopReason="stop"),
            ],
            NOW - 90000,
        )
        directory = self.path.with_suffix("")
        child = directory / "Editor.jsonl"
        _jsonl(
            child,
            [
                header("work", parentSession=str(self.path), forkTrigger="task"),
                message("a", None, "assistant", NOW - 200, stopReason="stop"),
            ],
            NOW - 200,
        )
        _jsonl(
            child.with_suffix("") / "Tests.jsonl",
            [
                header("tests", parentSession="work"),
                message(
                    "b",
                    None,
                    "assistant",
                    NOW - 120,
                    stopReason="toolUse",
                    model="small",
                    content=[{"type": "toolCall", "name": "bash"}],
                ),
            ],
            NOW - 120,
        )
        _jsonl(directory / "changes.jsonl", [{"type": "change"}], NOW)
        _jsonl(directory / "other.jsonl", [header("foreign", parentSession="elsewhere")], NOW)
        _jsonl(
            directory / "fork.jsonl",
            [header("copy", parentSession="main", forkTrigger="fork")],
            NOW,
        )
        _jsonl(
            self.path.with_name("fork.jsonl"),
            [header("fork", parentSession="main", forkTrigger="fork")],
            NOW,
        )
        rows = {row["sid"]: row for row in self.collect()}
        self.assertEqual({"main", "fork"}, set(rows))
        row = rows["main"]
        self.assertIsNone(row["turn"])
        self.assertEqual(
            ("working", "running 1 subagent", NOW - 120),
            (row["state"], row["state_detail"], row["last_activity"]),
        )
        live, stopped = row["subagents"]
        self.assertEqual(
            ("Tests", "Editor", 2, "small"),
            (live["name"], live["parent"], live["depth"], live["model"]),
        )
        self.assertFalse(stopped["active"])
        self.assertTrue(all(r["state"] == "idle" for r in self.collect(NOW + 901)))

    def test_only_a_new_reader_prompt_retires_a_missed_dismissal(self) -> None:
        sid = "abcdef12-3456-7890-abcd-ef1234567890"
        app = build_app()
        app.overlays = coordinator = observation.Observation(app, clock=lambda: NOW - 60)
        self.assertEqual(
            "accepted",
            coordinator.submit("omp", {"v": 1, "event": "input_requested", "session_id": sid}),
        )

        def waiting() -> bool:
            (row,) = self.collect()
            app._apply_overlays([row], now=NOW)
            return row.get("state") == "needs_input"

        records = [
            header(sid),
            message("a", None, "user", NOW - 90, content="Review this"),
            message("b", "a", "toolResult", NOW - 20, content="A parallel call returned"),
        ]
        _jsonl(self.path, records, NOW)
        self.assertTrue(waiting())
        records.append(message("c", "b", "user", NOW, content="Resume"))
        _jsonl(self.path, records, NOW)
        self.assertFalse(waiting())

    def test_paseo_counts_the_last_parent_write_not_just_the_prompt(self) -> None:
        _jsonl(
            self.path,
            [
                header("main", timestamp=_iso(NOW - 1900)),
                message("a", None, "user", NOW - 1895, content="Review"),
                message("b", "a", "assistant", NOW - 100, stopReason="stop"),
            ],
            NOW,
        )
        (row,) = self.collect()
        times = paseo._session_times(row, {"generated": NOW}, row["state"])
        self.assertEqual(1800, times["start_to_last_activity_seconds"])

    def test_an_agent_submitted_plan_does_not_replace_the_readers_request(self) -> None:
        _jsonl(
            self.path,
            [
                header("main"),
                message("a", None, "user", NOW - 200, content="Fix the menu"),
                message("b", "a", "user", NOW, attribution="agent", content="Apply this plan"),
            ],
            NOW,
        )
        (row,) = self.collect()
        self.assertEqual(("Fix the menu", NOW), (row["last_prompt"], row["last_activity"]))

    def test_a_partial_header_retries_and_a_corrupt_sibling_does_not_hide_the_session(self) -> None:
        _jsonl(self.path, [{"type": "title", "title": "New"}], NOW)
        self.assertFalse(omp.discover(self.config, self.state))
        self.path.with_name("bad.jsonl").write_bytes(b"\xff\n")
        with self.path.open("a") as f:
            f.write(json.dumps(header("main")) + "\n")
        os.utime(self.path, (NOW, NOW))
        self.assertEqual("New", self.collect()[0]["title"])
