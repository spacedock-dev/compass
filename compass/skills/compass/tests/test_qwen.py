"""Qwen Code sessions on the board, from files with the shapes Qwen Code 0.35.1 wrote.

The shapes are in `docs/captures/qwen/store-shapes-0.35.1-macos.jsonl`, the rewind's chain of
records in `docs/captures/qwen/hook-timing-and-rewind-0.35.1-macos.jsonl`. Three details come from
Qwen's 0.35.1 source and not from a session: a helper's transcript is its meta file's name with
`.jsonl`, `pid_ns` is a number on Linux, and a tool result's `provenance` is `tool_result`.
"""

from __future__ import annotations

import dataclasses
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from compass_runtime import process_facts, store_coverage
from compass_runtime.collectors import qwen

from .fixtures import _iso, _jsonl
from .qwen_records import (
    SID,
    answered,
    helper_meta,
    helper_said,
    record,
    said,
    system,
    tool_done,
)
from .redaction_fixtures import BODY, MARKER
from .support import make_runtime

NOW = 1_800_000_000.0
OTHER = "7c9e6679-7425-40de-944b-e07fc1f90ae7"
CAPTURES = Path(__file__).parents[4] / "docs/captures/qwen"
REWIND = CAPTURES / "hook-timing-and-rewind-0.35.1-macos.jsonl"
BRANCH = CAPTURES / "hook-order-and-branch-0.35.1-macos.jsonl"


class QwenStoreTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "projects"
        self.config, self.state = make_runtime()
        self.config = dataclasses.replace(
            self.config, store_roots={"qwen.projects": (str(self.root),)}
        )
        self.project = self.root / "-work-app"
        self.path = self.project / "chats" / f"{SID}.jsonl"

    def write(self, *entries: dict[str, Any], when: float = NOW) -> None:
        _jsonl(self.path, list(entries), when)

    def append(self, *entries: dict[str, Any], when: float = NOW) -> None:
        with self.path.open("a", encoding="utf-8") as out:
            out.writelines(json.dumps(entry) + "\n" for entry in entries)
        os.utime(self.path, (when, when))

    def collect(self, now: float = NOW, *, show_all: bool = False) -> list[dict[str, Any]]:
        return qwen.collect(self.config, self.state, now, 24, show_all)

    def row(self, now: float = NOW) -> dict[str, Any]:
        (row,) = self.collect(now)
        return row

    def helper(
        self, agent: str, *, status: str = "running", last: float = NOW - 5, **extra: Any
    ) -> Path:
        path = self.project / "subagents" / SID / f"agent-{agent}.meta.json"
        meta = helper_meta(agent, SID, NOW - 60, **{"status": status, **extra})
        _jsonl(path, [meta], NOW - 60)
        _jsonl(path.with_name(f"agent-{agent}.jsonl"), [helper_said(last)], last)
        return path


class QwenRowTest(QwenStoreTest):
    def test_someone_running_qwen_code_sees_the_folder_title_prompt_model_and_helper_of_a_session(
        self,
    ) -> None:
        self.write(
            said("a", None, NOW - 300, "Fix the menu"),
            system("b", "a", NOW - 299, "file_history_snapshot"),
            answered("c", "b", NOW - 100, 40),
            said("d", "c", NOW - 50, "Now the footer"),
            answered("e", "d", NOW - 40, 300),
            tool_done("f", "e", NOW - 30),
        )
        self.helper("one")
        self.assertTrue(qwen.discover(self.config, self.state))
        row = self.row()
        self.assertEqual(
            ("qwen", SID, "work/app", "Fix the menu", "Now the footer", "qwen3-coder"),
            tuple(row[k] for k in ("harness", "sid", "project", "title", "last_prompt", "model")),
        )
        self.assertEqual(("working", "running 1 subagent"), (row["state"], row["state_detail"]))
        # 340 tokens over the ten-minute window.
        self.assertEqual(34, row["rate_per_min"])
        self.assertEqual((NOW - 300, NOW - 50), (row["started_at"], row["prompt_at"]))
        self.assertEqual((NOW - 5, NOW - 30), (row["last_activity"], row["own_activity"]))
        self.assertIsNotNone(row["turn"])
        (helper,) = row["subagents"]
        self.assertEqual(
            {
                "name": "Task of one",
                "model": "qwen3-small",
                "started_at": NOW - 60,
                "active": True,
                "parent": None,
                "parent_name": None,
                "depth": 1,
            },
            helper,
        )

    def test_a_tool_that_finished_is_not_shown_as_still_running(self) -> None:
        self.write(
            said("a", None, NOW - 9, "Fix the menu"),
            answered("b", "a", NOW - 8, 1),
            tool_done("c", "b", NOW - 7),
        )
        self.assertEqual("thinking", self.row()["state_detail"])
        self.append(answered("d", "c", NOW - 6, 1))
        self.assertEqual("generating…", self.row()["state_detail"])

    def test_a_record_qwen_adds_to_a_parked_session_does_not_make_it_look_busy(self) -> None:
        self.write(said("a", None, NOW - 200, "Hi"), answered("b", "a", NOW - 190, 1))
        self.append(system("c", "b", NOW - 1, "file_history_snapshot"))
        row = self.row()
        self.assertEqual(("idle", NOW - 190), (row["state"], row["last_activity"]))

    def test_a_session_with_no_messages_yet_is_not_shown_as_working(self) -> None:
        self.write(system("a", None, NOW - 1, "file_history_snapshot"))
        row = self.row()
        self.assertEqual(("idle", "awaiting your message"), (row["state"], row["state_detail"]))

    def test_a_quiet_session_is_not_shown_as_working(self) -> None:
        self.write(said("a", None, NOW - 200, "Hi"), answered("b", "a", NOW - 190, 1))
        self.assertEqual("idle", self.row()["state"])

    def test_a_message_qwen_wrote_for_itself_is_not_shown_as_the_readers_prompt(self) -> None:
        note = said("b", "a", NOW - 20, "Scheduled run")
        for provenance in ("system", None, ["real_user"]):
            with self.subTest(provenance=provenance):
                own = {**note, "provenance": provenance}
                if provenance is None:
                    del own["provenance"]
                self.write(said("a", None, NOW - 30, "Fix the menu"), own)
                row = self.row()
                self.assertEqual("Fix the menu", row["last_prompt"])
                self.assertEqual(NOW - 30, row["prompt_at"])
                self.path.unlink()

    def test_a_record_type_compass_does_not_know_costs_the_reader_nothing_after_it(self) -> None:
        unknown = system("b", "a", NOW - 20, "made_up_subtype")
        for kind in ("system", "made_up_type", 7, ["user"]):
            with self.subTest(kind=kind):
                self.write(
                    said("a", None, NOW - 30, "Fix the menu"),
                    {**unknown, "type": kind},
                    said("c", "b", NOW - 10, "Now the footer"),
                )
                row = self.row()
                self.assertEqual("Fix the menu", row["title"])
                self.assertEqual("Now the footer", row["last_prompt"])
                self.path.unlink()

    def test_a_record_with_a_damaged_link_does_not_cut_off_the_conversation_before_it(self) -> None:
        self.write(
            said("a", None, NOW - 30, "Fix the menu"),
            {**said("b", "a", NOW - 20, "Damaged"), "parentUuid": ["a"]},
        )
        row = self.row()
        self.assertEqual(("Fix the menu", "Fix the menu"), (row["title"], row["last_prompt"]))

    def test_a_damaged_figure_costs_the_reader_only_that_figure(self) -> None:
        # An unbounded JSON number would raise out of the rate and take every Qwen row with it.
        self.write(said("a", None, NOW - 30, "Fix the menu"), answered("b", "a", NOW - 20, 100))
        damaged: tuple[Any, ...] = (10**400, float("inf"), -900, True, "9", None, {})
        for number, tokens in enumerate(damaged):
            before = f"n{number - 1}" if number else "b"
            self.append(answered(f"n{number}", before, NOW - 10, tokens))
        self.assertEqual(10, self.row()["rate_per_min"])

    def test_a_key_in_a_title_a_prompt_or_a_helpers_task_is_masked_before_it_leaves_the_reader(
        self,
    ) -> None:
        self.write(said("a", None, NOW - 30, f"Rotate {MARKER} today"))
        self.helper("one", description=f"Try {MARKER} once")
        row = self.row()
        self.assertNotIn(BODY[:8].lower(), json.dumps(row).lower())
        for shown in (row["title"], row["last_prompt"], row["subagents"][0]["name"]):
            self.assertIn("REDACTED", shown)

    def test_a_first_message_too_long_to_read_as_a_header_does_not_hide_the_session(self) -> None:
        pasted = "Fix the menu\n" + "x" * (self.config.first_line_json_cap_bytes + 10)
        self.write(
            said("a", None, NOW - 30, pasted), system("b", "a", NOW - 29, "file_history_snapshot")
        )
        self.assertTrue(qwen.discover(self.config, self.state))
        self.assertEqual(("Fix the menu", "work/app"), (self.row()["title"], self.row()["project"]))

    def test_a_file_that_is_not_a_session_neither_shows_nor_hides_one(self) -> None:
        self.write(said("a", None, NOW - 30, "Fix the menu"))
        chats = self.path.parent
        _jsonl(chats / f"{OTHER}.jsonl", [said("a", None, NOW, "Another name")], NOW)
        (chats / "bad.jsonl").write_bytes(b"\xff\n[1]\n{\n")
        (chats / "empty.jsonl").touch()
        self.assertEqual([SID], [row["sid"] for row in self.collect()])

    def test_a_newer_copy_that_cannot_be_read_does_not_hide_the_session(self) -> None:
        self.write(said("a", None, NOW - 30, "Fix the menu"), when=NOW - 30)
        copy = self.root / "-work-other" / "chats" / self.path.name
        _jsonl(copy, [{"schema": 9}], NOW)
        self.assertEqual("Fix the menu", self.row()["title"])

    def test_a_session_whose_dates_cannot_be_read_is_still_listed(self) -> None:
        self.write({**said("a", None, NOW, "Fix the menu"), "timestamp": 12}, when=NOW - 30)
        row = self.row()
        self.assertEqual(("Fix the menu", NOW - 30), (row["title"], row["last_activity"]))

    def test_a_folder_that_cannot_be_a_path_does_not_hide_every_qwen_session(self) -> None:
        for cwd in ("/work/a\0b", "/work/\ud800x"):
            with self.subTest(cwd=ascii(cwd)):
                self.write({**said("a", None, NOW - 30, "Fix the menu"), "cwd": cwd})
                good = self.path.with_name(f"{OTHER}.jsonl")
                _jsonl(good, [{**said("a", None, NOW, "Other"), "sessionId": OTHER}], NOW)
                rows = {row["sid"]: row for row in self.collect()}
                self.assertEqual({SID, OTHER}, set(rows))
                self.assertEqual(
                    ("Fix the menu", "qwen"), (rows[SID]["title"], rows[SID]["project"])
                )
                self.path.unlink()

    def test_a_time_in_the_future_neither_hides_a_session_nor_claims_work(self) -> None:
        ahead = NOW + 86_400
        self.write(
            said("a", None, NOW - 300, "Fix the menu"),
            answered("b", "a", NOW - 290, 40),
            {**said("c", "b", ahead, "Now the footer"), "parentUuid": "b"},
            when=NOW - 200,
        )
        row = self.row()
        self.assertEqual((NOW - 290, "idle"), (row["own_activity"], row["state"]))
        self.assertEqual(("Now the footer", None), (row["last_prompt"], row["prompt_at"]))
        self.write(said("a", None, ahead, "Fix the menu"), when=NOW - 200)
        row = self.row()
        self.assertEqual((NOW - 200, None), (row["last_activity"], row["started_at"]))

    def test_a_session_too_long_for_one_read_still_shows_its_first_words_and_its_last(self) -> None:
        self.config = dataclasses.replace(
            self.config, turn_scan_max_bytes=2_000, reverse_chunk_bytes=512
        )
        middle = [
            answered(f"n{i}", f"n{i - 1}" if i else "a", NOW - 100 + i / 10, 1) for i in range(60)
        ]
        self.write(
            said("a", None, NOW - 200, "Fix the menu"),
            *middle,
            said("z", "n59", NOW - 5, "Now the footer"),
        )
        self.assertGreater(self.path.stat().st_size, 4 * self.config.turn_scan_max_bytes)
        row = self.row()
        self.assertEqual(("Fix the menu", "Now the footer"), (row["title"], row["last_prompt"]))
        self.assertEqual((6, []), (row["rate_per_min"], row["source_gaps"]))

    def test_a_session_whose_conversation_cannot_be_read_says_so(self) -> None:
        # Its first record is cut, so nothing after it leads back to a beginning.
        self.write(said("a", None, NOW - 30, "Fix the menu"))
        self.assertEqual([], self.row()["source_gaps"])
        # Kept, not deleted: Linux gives a deleted file's inode to the next one, which then reads
        # as the first with a line added.
        self.path.rename(self.path.with_suffix(".old"))
        self.write(said("b", "a", NOW - 20, "Now the footer"))
        self.assertEqual(["message history", "token accounting"], self.row()["source_gaps"])

    def test_a_session_older_than_the_window_shows_only_when_asked_for(self) -> None:
        old = NOW - 48 * 3600
        self.write(said("a", None, old, "Fix the menu"), when=old)
        self.assertEqual([], self.collect())
        self.assertEqual([SID], [row["sid"] for row in self.collect(show_all=True)])

    def test_reading_a_session_leaves_the_folders_permissions_as_qwen_set_them(self) -> None:
        self.write(said("a", None, NOW - 30, "Fix the menu"))
        self.root.chmod(0o755)
        helpers = self.helper("one").parent
        helpers.chmod(0o755)
        qwen.discover(self.config, self.state)
        self.collect()
        qwen.question_abandoned(self.config, self.state, SID, 1, NOW)
        self.assertEqual(0o755, self.root.stat().st_mode & 0o777)
        self.assertEqual(0o755, helpers.stat().st_mode & 0o777)

    def test_a_locked_session_costs_only_itself_and_leaves_the_list_marked_incomplete(self) -> None:
        if sys.platform == "win32" or os.geteuid() == 0:
            self.skipTest("this account can read a file with no permissions")
        self.write(said("a", None, NOW - 30, "Fix the menu"))
        locked = self.path.with_name(f"{OTHER}.jsonl")
        _jsonl(locked, [{**said("a", None, NOW, "Hidden"), "sessionId": OTHER}], NOW)
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o600)
        with store_coverage.capture(enabled=True) as coverage:
            rows = self.collect()
        self.assertEqual([SID], [row["sid"] for row in rows])
        self.assertTrue(coverage.incomplete)


class QwenRewindTest(QwenStoreTest):
    def captured(self) -> list[dict[str, Any]]:
        """The captured chain, with words and token counts added so each branch can be told apart.

        The rewind capture holds only the links. Usage has the shape the store capture gives it.
        """
        lines = REWIND.read_text(encoding="utf-8").splitlines()
        chain = next(r["chain"] for r in map(json.loads, lines) if r["record"] == "rewind")
        out = []
        for link in chain:
            index = link["i"]
            parent = None if link["parent"] is None else f"r{link['parent']}"
            entry = record(f"r{index}", parent, link["type"], NOW - 100 + index)
            entry["provenance"] = link["provenance"]
            if link["type"] == "user":
                entry["message"] = {"role": "user", "parts": [{"text": f"Prompt {index}"}]}
            elif link["type"] == "assistant":
                entry.update(
                    model=f"m{index}", usageMetadata={"candidatesTokenCount": 10 ** (index // 3)}
                )
            else:
                entry["subtype"] = link["subtype"]
            out.append(entry)
        return out

    def assert_rewound(self, row: dict[str, Any]) -> None:
        self.assertEqual(("Prompt 0", "Prompt 11"), (row["title"], row["last_prompt"]))
        # Records 3 and 13 stand: 10 and 10,000 tokens. Record 6, 100 tokens, was rewound.
        self.assertEqual((1001, "m13"), (row["rate_per_min"], row["model"]))
        self.assertEqual(NOW - 89, row["prompt_at"])

    def test_a_turn_the_reader_rewound_adds_nothing_to_the_title_prompt_or_output_rate(
        self,
    ) -> None:
        self.write(*self.captured())
        self.assert_rewound(self.row())

    def test_a_rewind_made_while_the_board_is_open_drops_the_abandoned_turn(self) -> None:
        chain = self.captured()
        self.write(*chain[:9])
        before = self.row()
        self.assertEqual(("Prompt 4", 11), (before["last_prompt"], before["rate_per_min"]))
        self.append(chain[9])
        self.assertEqual(("Prompt 0", 1), (self.row()["last_prompt"], self.row()["rate_per_min"]))
        self.append(*chain[10:])
        self.assert_rewound(self.row())


class QwenBranchTest(QwenStoreTest):
    """`/branch` copies the parent's records, with their old times and a `forkedFrom` field."""

    def captured(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """The branch's file as captured: what it copied, then what it wrote itself.

        The capture holds the seconds of one minute, and only the fields' names. The words, links
        and token counts are added. Its last record's time is of the next minute.
        """
        lines = map(json.loads, BRANCH.read_text(encoding="utf-8").splitlines())
        kept = [r for r in lines if r["case"] == "branch, session file" and r["session"] == "s4"]
        out: list[dict[str, Any]] = []
        for index, line in enumerate(kept):
            at = NOW - 100 + float(line["time_s"]) + (60 if index == len(kept) - 1 else 0)
            entry = record(f"r{index}", f"r{index - 1}" if index else None, line["type"], at)
            entry["provenance"] = line["provenance"]
            if line["forkedFrom_keys"]:
                entry["forkedFrom"] = dict.fromkeys(line["forkedFrom_keys"], OTHER)
            if line["type"] == "user":
                entry["message"] = {"role": "user", "parts": [{"text": f"Prompt {index}"}]}
            if line["usage"]:
                entry.update(model="m", usageMetadata={"candidatesTokenCount": 10 ** (index // 2)})
            out.append(entry)
        return [e for e in out if "forkedFrom" in e], [e for e in out if "forkedFrom" not in e]

    def test_a_branched_session_does_not_count_its_parents_work_as_its_own(self) -> None:
        copied, own = self.captured()
        self.write(*copied, *own)
        row = self.row()
        self.assertEqual(("Prompt 0", "Prompt 5"), (row["title"], row["last_prompt"]))
        # Record 8 is the branch's own, 10,000 tokens. The copied reply was 10.
        self.assertEqual(1000, row["rate_per_min"])
        stamp = (0, 0, self.path.stat().st_size, 0)
        info = qwen._scan(self.config, self.state, str(self.path), {"stamp": stamp}, NOW)
        self.assertEqual([], info["turn"]["durations"])
        self.assertEqual(NOW - 100 + 31.193, info["turn"]["turn_start"])

    def test_a_session_branched_a_moment_ago_is_quiet_and_keeps_its_words(self) -> None:
        copied, _ = self.captured()
        self.write(*copied, when=NOW - 1)
        row = self.row()
        self.assertEqual(("Prompt 0", "Prompt 0"), (row["title"], row["last_prompt"]))
        self.assertEqual(("idle", NOW - 1), (row["state"], row["last_activity"]))
        self.assertEqual((0, None, None), (row["rate_per_min"], row["prompt_at"], row["turn"]))
        self.assertIsNone(row["started_at"], "that is when the parent started")


class QwenHelperTest(QwenStoreTest):
    def test_a_helper_left_running_by_a_killed_session_is_not_shown_as_working(self) -> None:
        self.write(said("a", None, NOW - 900, "Fix the menu"), when=NOW - 900)
        self.helper("one", last=NOW - 800, createdAt=_iso(NOW - 850))
        row = self.row()
        self.assertEqual("idle", row["state"])
        self.assertFalse(row["subagents"][0]["active"])
        self.assertEqual(NOW - 800, row["last_activity"])

    def test_a_helper_that_finished_a_moment_ago_is_not_shown_as_working(self) -> None:
        self.write(said("a", None, NOW - 900, "Fix the menu"), when=NOW - 900)
        for status in ("completed", "failed", None, ["running"]):
            with self.subTest(status=status):
                self.helper("one", status=status)  # type: ignore[arg-type]
                self.assertFalse(self.row()["subagents"][0]["active"])

    def test_a_helper_with_nothing_written_yet_is_listed_without_a_store_warning(self) -> None:
        self.write(said("a", None, NOW - 30, "Fix the menu"))
        meta = self.helper("one", createdAt=_iso(NOW - 600))
        meta.with_name("agent-one.jsonl").unlink()
        with store_coverage.capture(enabled=True) as coverage:
            (row,) = self.collect()
        self.assertFalse(row["subagents"][0]["active"])
        self.assertFalse(coverage.incomplete)

    @unittest.skipIf(sys.platform == "win32", "needs POSIX links")
    def test_nothing_behind_a_link_in_a_qwen_folder_reaches_the_board(self) -> None:
        elsewhere = self.root.parent / "elsewhere"
        elsewhere.mkdir()

        def link(path: Path) -> None:
            # A copy: a file already read is not opened again while its inode and dates stand.
            other = elsewhere / path.name
            other.write_bytes(path.read_bytes())
            path.unlink()
            path.symlink_to(other)

        self.write(said("a", None, NOW - 30, "Fix the menu"))
        with self.subTest("a helper's own record"):
            meta = self.helper("one")
            self.assertEqual(["Task of one"], [one["name"] for one in self.row()["subagents"]])
            link(meta)
            row = self.row()
            self.assertEqual(([], ["message history"]), (row["subagents"], row["source_gaps"]))
            meta.unlink()
            meta.with_name("agent-one.jsonl").unlink()
        with self.subTest("a helper's transcript"):
            meta = self.helper("two", last=NOW - 5, createdAt=_iso(NOW - 600))
            log = meta.with_name("agent-two.jsonl")
            self.assertTrue(self.row()["subagents"][0]["active"])
            link(log)
            row = self.row()
            self.assertEqual(NOW - 30, row["last_activity"])
            self.assertEqual(
                (False, ["message history"]), (row["subagents"][0]["active"], row["source_gaps"])
            )
        with self.subTest("a session's transcript"):
            link(self.path)
            self.assertEqual([], self.collect())
            self.assertEqual([], self.collect(show_all=True))
            self.assertFalse(qwen.discover(self.config, self.state))

    def test_a_session_with_a_helper_compass_could_not_read_says_so(self) -> None:
        self.write(said("a", None, NOW - 30, "Fix the menu"))
        self.helper("one", status="completed").with_name("agent-one.jsonl").unlink()
        self.assertEqual([], self.row()["source_gaps"], "a finished helper's log is not needed")

        def no_log(meta: Path) -> None:
            meta.with_name(meta.name.replace(".meta.json", ".jsonl")).unlink()

        def no_dates(meta: Path) -> None:
            _jsonl(meta.with_name(meta.name.replace(".meta.json", ".jsonl")), [{"v": 9}], NOW)

        def cut_and_no_log(meta: Path) -> None:
            no_log(meta)
            meta.write_text("{")

        damage: dict[str, Any] = {
            "no log": (no_log, {}),
            "a log in another format": (no_dates, {}),
            "no meta file": (Path.unlink, {}),
            "a cut meta file": (lambda meta: meta.write_text("{"), {}),
            "a cut meta file and no log": (cut_and_no_log, {}),
            "a meta file in another format": (lambda meta: meta.write_text('{"id": 1}'), {}),
            "another session's": (lambda _: None, {"parentSessionId": OTHER}),
            "a parent that is not there": (lambda _: None, {"parentAgentId": "gone"}),
            "its own parent": (lambda _: None, {"parentAgentId": "two"}),
            "a damaged parent": (lambda _: None, {"parentAgentId": {}}),
        }
        for name, (harm, extra) in damage.items():
            with self.subTest(name):
                meta = self.helper("two", **extra)
                self.assertTrue(meta.exists())
                harm(meta)
                row = self.row()
                self.assertEqual("Fix the menu", row["title"])
                self.assertEqual(["message history"], row["source_gaps"])
        if sys.platform != "win32" and os.geteuid():
            log = self.helper("two").with_name("agent-two.jsonl")
            self.assertEqual([], self.row()["source_gaps"])
            log.chmod(0)
            self.addCleanup(log.chmod, 0o600)
            os.utime(log, (NOW - 1, NOW - 1))
            self.assertEqual(["message history"], self.row()["source_gaps"])

    def test_a_helper_that_died_with_the_session_is_not_running_after_the_next_prompt(self) -> None:
        self.write(said("a", None, NOW - 80, "Fix the menu"), said("b", "a", NOW - 10, "Carry on"))
        for background, last, running in (
            (False, NOW - 40, False),
            (False, NOW - 5, True),
            (True, NOW - 40, True),
        ):
            with self.subTest(background=background, last=last):
                self.helper("one", last=last, isBackgrounded=background)
                self.helper("two", last=last, isBackgrounded=False, parentAgentId="one")
                roster = self.row()["subagents"]
                self.assertEqual([running, running], [helper["active"] for helper in roster])

    def test_a_working_helper_keeps_a_quiet_session_on_the_board(self) -> None:
        old = NOW - 30 * 3600
        self.write(said("a", None, old, "Fix the menu"), when=old)
        self.helper("one")
        row = self.row()
        self.assertEqual(("working", NOW - 5), (row["state"], row["last_activity"]))
        self.assertIsNone(row["turn"])

    def test_a_helper_of_a_helper_is_shown_under_the_one_that_started_it(self) -> None:
        self.write(said("a", None, NOW - 30, "Fix the menu"))
        self.helper("one")
        self.helper("two", parentAgentId="one")
        self.helper("loop", parentAgentId="loop")
        roster = {agent["name"]: agent for agent in self.row()["subagents"]}
        nested = roster["Task of two"]
        self.assertEqual(("Task of one", 2), (nested["parent_name"], nested["depth"]))
        self.assertEqual(1, roster["Task of loop"]["depth"])

    def test_a_damaged_or_foreign_helper_file_costs_only_that_helper(self) -> None:
        self.write(said("a", None, NOW - 30, "Fix the menu"))
        self.helper("one")
        self.helper("foreign", parentSessionId=OTHER)
        self.helper("bad").write_text("{", encoding="utf-8")
        self.helper(
            "odd",
            description=7,
            subagentName=None,
            createdAt=[],
            persistedCliFlags="x",
            parentAgentId={},
        )
        self.assertEqual(
            {("Task of one", "qwen3-small"), ("helper", None)},
            {(agent["name"], agent["model"]) for agent in self.row()["subagents"]},
        )


class QwenQuestionTest(QwenStoreTest):
    """Whether a question still on the board was left by a process that is gone."""

    PID = 4242
    HOST = "desk.local"

    def setUp(self) -> None:
        super().setUp()
        for patch in (
            mock.patch.object(socket, "gethostname", return_value=self.HOST),
            mock.patch.object(qwen, "_pid_namespace", return_value=None),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def runtime_file(self, project: str = "-work-app", **changes: Any) -> Path:
        shape = {
            "schema_version": 1,
            "pid": self.PID,
            "proc_start": None,
            "pid_ns": None,
            "session_id": SID,
            "work_dir": "/work/app",
            "hostname": self.HOST,
            "started_at": NOW - 600.5,
            "qwen_version": "0.35.1",
            **changes,
        }
        path = self.root / project / "chats" / f"{SID}.runtime.json"
        _jsonl(path, [shape], NOW - 600)
        return path

    def look(
        self,
        *,
        exists: bool | None,
        started: float | None = None,
        command: str = "node",
        asked_at: float = NOW,
        opened: int = 1,
    ) -> bool:
        """One collection's answer about the question that arrived as event `opened`."""
        seen = None if started is None else (command, started)
        with (
            mock.patch.object(process_facts, "process_exists", return_value=exists) as probe,
            mock.patch.object(process_facts, "running", return_value=seen),
        ):
            answer = qwen.question_abandoned(self.config, self.state, SID, opened, asked_at)
        if probe.called:
            probe.assert_called_with(self.PID)
        return answer

    def test_a_question_left_by_a_killed_process_is_abandoned(self) -> None:
        self.runtime_file()
        self.assertFalse(self.look(exists=True, started=NOW - 600))
        self.assertTrue(self.look(exists=False))

    def test_a_question_stays_when_its_process_was_never_seen_alive(self) -> None:
        # Qwen leaves the file naming a second terminal's process after that one has quit, while
        # the first goes on asking.
        self.runtime_file()
        self.assertFalse(self.look(exists=False))
        self.assertFalse(self.look(exists=False))

    def test_a_process_seen_alive_for_one_question_says_nothing_about_the_next(self) -> None:
        self.runtime_file()
        self.assertFalse(self.look(exists=True, started=NOW - 600))
        self.assertFalse(self.look(exists=False, opened=2))

    def test_a_question_stays_when_compass_cannot_tell_which_process_asked(self) -> None:
        unproven: dict[str, dict[str, Any]] = {
            "another session": {"session_id": OTHER},
            "another machine": {"hostname": "server"},
            "no machine": {"hostname": None},
            "another container": {"pid_ns": 4026531836},
            "no pid": {"pid": None},
            "a pid that is not a number": {"pid": "4242"},
            "a pid that is true": {"pid": True},
            "no start": {"started_at": None},
            "a start that is not a number": {"started_at": float("nan")},
            "a start past any clock": {"started_at": 10**400},
        }

        def stays(alive_at: float | None = NOW - 600) -> None:
            self.assertFalse(self.look(exists=True, started=alive_at))
            self.assertFalse(self.look(exists=False))

        stays()
        for name, changes in unproven.items():
            with self.subTest(name):
                self.runtime_file(**changes)
                stays()
        for text in ("", "{", "[]", "[" * 100_000):
            with self.subTest(text=text[:2]):
                self.runtime_file().write_text(text, encoding="utf-8")
                stays()
        self.runtime_file()
        with self.subTest("its start is unreadable"):
            stays(None)
        with self.subTest("another program has its number"):
            stays(NOW - 400)
        with self.subTest("it started after the question"):
            self.runtime_file(started_at=NOW + 1)
            stays(NOW + 1)
        self.runtime_file()
        self.assertFalse(self.look(exists=None, started=NOW - 600), "the lookup failed")
        self.assertFalse(self.look(exists=False))

    def test_a_long_question_stays_while_its_process_is_alive(self) -> None:
        self.runtime_file()
        self.assertFalse(self.look(exists=True, started=NOW - 600))
        self.assertFalse(self.look(exists=True, started=NOW - 600))
        self.assertFalse(self.look(exists=None), "the lookup failed")
        self.assertFalse(self.look(exists=True, started=None), "its start is unreadable")
        # A computer whose clock is moved forward can report the same process as started later.
        self.assertFalse(self.look(exists=True, started=NOW + 3600))
        self.assertFalse(self.look(exists=True, started=NOW - 600, command="qwen"))

    def test_a_question_is_abandoned_when_another_program_has_taken_the_dead_process_number(
        self,
    ) -> None:
        self.runtime_file()
        self.assertFalse(self.look(exists=True, started=NOW - 600))
        self.assertTrue(self.look(exists=True, started=NOW - 400, command="vim"))

    def test_a_question_stays_when_two_folders_name_a_process_for_the_session(self) -> None:
        self.runtime_file()
        self.runtime_file("-work-other")
        self.assertFalse(self.look(exists=True, started=NOW - 600))
        self.assertFalse(self.look(exists=False))

    def test_the_same_container_is_recognised_by_its_namespace(self) -> None:
        self.runtime_file(pid_ns=4026531836)
        with mock.patch.object(qwen, "_pid_namespace", return_value=4026531836):
            self.assertFalse(self.look(exists=True, started=NOW - 600))
        self.assertTrue(self.look(exists=False))

    def test_a_real_process_is_seen_alive_and_then_gone(self) -> None:
        if sys.platform == "win32":
            self.skipTest("a finished child's number is reported as unknown there")

        def abandoned() -> bool:
            return qwen.question_abandoned(self.config, self.state, SID, 1, now + 1)

        child = subprocess.Popen(
            [sys.executable, "-c", "input()"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL
        )
        try:
            now = time.time()
            self.runtime_file(pid=child.pid, started_at=now)
            self.assertFalse(abandoned())
            seen = process_facts.running(child.pid)
            assert seen is not None
            self.assertAlmostEqual(now, seen[1], delta=5)
        finally:
            child.kill()
            child.communicate()
        self.assertTrue(abandoned())


class ProcessStartTest(unittest.TestCase):
    def started(self, printed: str) -> float | None:
        with mock.patch.object(process_facts, "process_identity", return_value=(1, "x", printed)):
            seen = process_facts.running(9)
        return None if seen is None else seen[1]

    def test_an_unreadable_start_is_unknown(self) -> None:
        self.assertIsNone(self.started("jeu. 31 déc. 13:58:40 2026"))
        with mock.patch.object(process_facts, "process_identity", return_value=None):
            self.assertIsNone(process_facts.running(9))

    def test_the_hour_a_clock_change_repeats_is_read_as_its_first_pass(self) -> None:
        if not hasattr(time, "tzset"):
            self.skipTest("no tzset here")
        self.addCleanup(time.tzset)
        with mock.patch.dict(os.environ, {"TZ": "America/New_York"}):
            time.tzset()
            # 01:30 happened twice on this day: at 05:30 UTC, then at 06:30 UTC.
            self.assertEqual(1793511000.0, self.started("Sun Nov  1 01:30:00 2026"))
            self.assertEqual(1798743520.0, self.started("Thu Dec 31 13:58:40 2026"))


if __name__ == "__main__":
    unittest.main()
