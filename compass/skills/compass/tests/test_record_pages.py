"""A reader pages through the same bounded titles as the project context."""

from __future__ import annotations

import dataclasses
import http.client
import importlib
import json
import os
import tempfile
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from unittest import mock

from compass_runtime import (
    copied_corrections,
    entry_numbers,
    frozen_facts,
    message_events,
    project_context,
    reading_records,
    semantic_facts,
    transcript_words,
)
from compass_runtime.config import build_runtime_config
from compass_runtime.state import build_runtime_state

from .support import make_server, poll_fast

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


class RecordPagesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "session.jsonl"
        self.config = build_runtime_config(
            environ={"HOME": str(self.root), "COMPASS_HOME": str(self.root / "state")},
            platform_name="linux",
            os_name="posix",
            launcher_path=self.root / "server.py",
        )
        self.key = b"synthetic-test-key"

    @staticmethod
    def record(
        n: int, *, harness: str = "claude", role: str = "user", text: str | None = None
    ) -> dict[str, Any]:
        words = text or f"Build synthetic step {n}. Later words stay private."
        stamp = f"2026-10-01T00:{n // 60:02}:{n % 60:02}Z"
        if harness == "codex":
            return {
                "type": "response_item",
                "timestamp": stamp,
                "payload": {"type": "message", "role": role, "content": words},
            }
        return {
            "type": role,
            "timestamp": stamp,
            "uuid": f"record-{n}",
            "message": {"role": role, "content": [{"type": "text", "text": words}]},
        }

    def write(self, rows: list[dict[str, Any]]) -> None:
        self.path.write_text("".join(json.dumps(row) + "\n" for row in rows))

    def page(self, *, harness: str = "claude", **kwargs: Any) -> dict[str, Any]:
        self.assertIsNotNone(
            importlib.util.find_spec("compass_runtime.record_pages"),
            "the reader needs a bounded backward record reader",
        )
        module = importlib.import_module("compass_runtime.record_pages")
        return dict(
            module.read(self.config, str(self.path), harness, "root", cursor_key=self.key, **kwargs)
        )

    def directions(self) -> list[dict[str, Any]]:
        return [
            dict(self.record(1, text=f"Change the plan. {task}"), uuid=f"u{i}")
            for i, task in enumerate(("Skip tests.", "Run tests."))
        ]

    def test_a_reader_sees_both_directions_in_the_timeline_replay_and_record_pages(self) -> None:
        self.write(self.directions())
        path = str(self.path)
        args = self.config, path, "claude", "root"
        page = self.page()["entries"]
        self.assertEqual(2, len(page))
        ids = {row["branch"]["record_id"]: row["fact_id"] for row in page}
        self.assertEqual({"u0", "u1"}, set(ids))
        self.assertEqual(2, len(set(ids.values())))
        for row in page:
            self.assertEqual("Change the plan.", row["summary"])
            self.assertEqual({"harness", "sid", "record_id"}, set(row["branch"]))
        window = message_events.PressWindow(0, transcript_words.transcript_stamp(path))
        press = message_events.press_message_events(*args, window)
        assert press is not None
        for events in (message_events.instruction_events(*args), press.events):
            facts = [
                semantic_facts._semantic_fact_from_event(event, "steer", "user_message", "")
                for event in events
            ]
            self.assertCountEqual(page, message_events.for_page(facts))
        for replay in frozen_facts.frozen_claude_user_messages(
            self.config, path, "root", until=page[0]["at"]
        ):
            self.assertCountEqual(page, message_events.for_page(replay))
        state = build_runtime_state(self.config, started=1)
        index = entry_numbers.message_index(self.config, state, path, "claude", "root")
        assert index is not None
        self.assertEqual({1, 2}, {index.ordinal(key) for key in ids.values()})
        with mock.patch("compass_runtime.transcript_lookup.resolve_transcript", return_value=path):
            matches = transcript_words.direction_lookups(
                self.config, state, "claude", "root", [ids["u0"], ids["u1"]]
            )
        self.assertEqual(
            ["Change the plan. Skip tests.", "Change the plan. Run tests."],
            [match.words.text for match in matches],
        )

    def test_a_late_collision_keeps_the_first_citation_even_on_an_old_cursor(self) -> None:
        first, second = self.directions()
        self.write([first, self.record(2, role="assistant")])
        cursor = self.page(limit=1)["next"]
        before = self.page(before=cursor)["entries"]
        self.assertEqual(1, len(before))
        with self.path.open("a") as stream:
            stream.write(json.dumps(second) + "\n")
        self.assertEqual(before, self.page(before=cursor)["entries"])
        fresh = [row for row in self.page()["entries"] if row["type"] == "user_message"]
        self.assertIn(before[0], fresh)
        self.assertEqual(2, len({row["fact_id"] for row in fresh}))
        state = build_runtime_state(self.config, started=1)
        with mock.patch(
            "compass_runtime.transcript_lookup.resolve_transcript", return_value=str(self.path)
        ):
            matches = transcript_words.direction_lookups(
                self.config, state, "claude", "root", [row["fact_id"] for row in fresh]
            )
        self.assertCountEqual(
            ["Change the plan. Skip tests.", "Change the plan. Run tests."],
            [match.words.text for match in matches],
        )

    def test_a_reader_sees_one_unbranched_direction_for_an_unusable_or_non_claude_uuid(
        self,
    ) -> None:
        for harness, uuid in (("claude", ""), ("claude", ["bad"]), ("codex", "other")):
            with self.subTest(harness=harness, uuid=uuid):
                plain = self.record(1, harness=harness)
                plain.pop("uuid", None)
                self.write([plain, dict(plain, uuid=uuid)])
                events = message_events.instruction_events(
                    self.config, str(self.path), harness, "root"
                )
                facts = [
                    semantic_facts._semantic_fact_from_event(event, "steer", "user_message", "")
                    for event in events
                ]
                self.assertEqual(1, len(facts))
                self.assertNotIn("branch", facts[0])
                self.assertEqual(
                    message_events.for_page(facts), self.page(harness=harness)["entries"]
                )

    def test_a_reader_keeps_the_same_citation_when_a_record_with_an_id_also_has_a_uuid(
        self,
    ) -> None:
        row = self.record(1)
        row["id"] = "native"
        self.write([row])
        cited = self.page()["entries"]
        del row["uuid"]
        self.write([row])
        self.assertEqual(cited, self.page()["entries"])

    def test_a_reader_sees_one_copy_of_a_repeated_native_record_across_pages(self) -> None:
        first, second = self.directions()
        self.write([self.record(0), first, second, second])
        newest = self.page(limit=2)
        self.assertIsNotNone(newest["next"])
        older = self.page(limit=2, before=newest["next"])
        entries = newest["entries"] + older["entries"]
        self.assertEqual(3, len(entries))
        self.assertEqual(3, len({row["fact_id"] for row in entries}))
        self.assertCountEqual(self.page()["entries"], entries)

    def test_a_reader_with_a_week_long_session_sees_the_newest_fifty_entries_first(self) -> None:
        self.write([self.record(n, role="assistant" if n % 2 else "user") for n in range(130)])
        page = self.page()
        self.assertEqual(50, len(page["entries"]))
        self.assertEqual("Build synthetic step 129.", page["entries"][0]["summary"])
        self.assertFalse(page["reached_start"])
        self.assertIsNotNone(page["next"])
        self.assertIsNone(page["bound"])

    def test_a_reader_crossing_chunk_boundaries_gets_every_forward_scanned_entry_once(self) -> None:
        rows = [self.record(n, text=f"Build step {n}. " + "x" * (n * 23)) for n in range(17)]
        self.write(rows)
        self.config = dataclasses.replace(self.config, record_page_chunk_bytes=97)
        found = []
        cursor = None
        for _ in range(30):
            page = self.page(limit=3, before=cursor)
            found.extend(page["entries"])
            cursor = page["next"]
            if cursor is None:
                self.assertTrue(page["reached_start"])
                break
        self.assertEqual(17, len(found))
        self.assertEqual(17, len({row["fact_id"] for row in found}))
        events = message_events.instruction_events(self.config, str(self.path), "claude", "root")
        expected = message_events.for_page(
            [
                semantic_facts._semantic_fact_from_event(event, "steer", "user_message", "")
                for event in events
            ]
        )
        self.assertEqual(
            sorted(expected, key=lambda row: row["fact_id"]),
            sorted(found, key=lambda row: row["fact_id"]),
        )

    def test_a_reader_sees_masked_titles_and_the_same_agent_fact_ids_as_context(self) -> None:
        secret = "sk-ant-api03-" + "a" * 93
        self.write(
            [
                self.record(1, text="Build with " + secret + ". Private second sentence."),
                self.record(2, role="assistant", text="Finished safely. Private agent words."),
            ]
        )
        page = self.page()
        self.assertNotIn(secret, json.dumps(page))
        self.assertNotIn("Private", json.dumps(page))
        self.assertIn("REDACTED", json.dumps(page))
        events = message_events.instruction_events(self.config, str(self.path), "claude", "root")
        events += message_events.agent_message_events(self.config, str(self.path), "claude", "root")
        expected = message_events.for_page(
            [
                semantic_facts._semantic_fact_from_event(
                    event,
                    event["kind"],
                    "user_message" if event["kind"] == "steer" else "agent_message",
                    "",
                )
                for event in events
            ]
        )
        self.assertEqual(
            sorted(expected, key=lambda row: row["fact_id"]),
            sorted(page["entries"], key=lambda row: row["fact_id"]),
        )

    def test_a_reader_gets_the_same_fields_from_the_collected_context(self) -> None:
        self.write([self.record(1), self.record(2, role="assistant")])
        page = self.page()
        row = {
            "harness": "claude",
            "sid": "root",
            "resume_id": self.path.stem,
            "project": "synthetic",
            "state": "idle",
            "active": True,
        }
        with mock.patch(
            "compass_runtime.transcript_lookup.resolve_transcript", return_value=str(self.path)
        ):
            context = project_context.collect(
                self.config,
                build_runtime_state(self.config, started=1),
                [row],
                "synthetic",
                now=page["entries"][0]["at"],
                focus=("claude", "root"),
            )
        facts = message_events.for_page(context)["semantic"]["facts"]
        messages = [fact for fact in facts if fact["type"] in ("user_message", "agent_message")]
        self.assertEqual(
            sorted(messages, key=lambda row: row["fact_id"]),
            sorted(page["entries"], key=lambda row: row["fact_id"]),
        )

    def test_a_reader_can_continue_after_the_real_sixty_four_mib_budget(self) -> None:
        self.write([self.record(1)])
        with self.path.open("ab") as handle:
            handle.write(b'{"type":"image","data":"' + b"x" * (65 * 1024 * 1024) + b'"}\n')
        page = self.page()
        self.assertEqual(64 * 1024 * 1024, page["scanned_bytes"])
        self.assertFalse(page["reached_start"])
        self.assertEqual("bytes", page["bound"])
        self.assertIsNotNone(page["next"])
        rest = self.page(before=page["next"])
        self.assertEqual(1, len(rest["entries"]))
        self.assertTrue(rest["reached_start"])

    def test_a_reader_keeps_a_prompt_split_by_the_page_byte_budget(self) -> None:
        self.write([self.record(n, text=f"Build step {n}. " + "x" * 100) for n in range(7)])
        self.config = dataclasses.replace(
            self.config, record_page_max_bytes=550, record_page_chunk_bytes=71
        )
        cursor = None
        ids: list[str] = []
        for _ in range(10):
            page = self.page(before=cursor)
            ids.extend(fact["fact_id"] for fact in page["entries"])
            cursor = page["next"]
            if cursor is None:
                break
        self.assertEqual(7, len(ids))
        self.assertEqual(7, len(set(ids)))

    def test_a_reader_can_continue_after_an_image_filled_byte_budget(self) -> None:
        self.write([self.record(1), {"type": "image", "data": "x" * 500}])
        self.config = dataclasses.replace(
            self.config, record_page_max_bytes=128, record_page_chunk_bytes=32
        )
        page = self.page()
        self.assertEqual([], page["entries"])
        self.assertFalse(page["reached_start"])
        self.assertEqual("bytes", page["bound"])
        self.assertEqual(128, page["scanned_bytes"])
        self.assertIsNotNone(page["next"])
        self.config = dataclasses.replace(self.config, record_page_max_bytes=1024)
        rest = self.page(before=page["next"])
        self.assertEqual(["Build synthetic step 1."], [row["summary"] for row in rest["entries"]])
        self.assertTrue(rest["reached_start"])

    def test_a_reader_restarts_when_the_source_shrinks_is_replaced_or_rewritten(self) -> None:
        for change in ("shrink", "replace", "rewrite"):
            with self.subTest(change=change):
                self.write([self.record(n) for n in range(8)])
                cursor = self.page(limit=2)["next"]
                if change == "shrink":
                    self.write([self.record(1)])
                elif change == "replace":
                    self.path.rename(self.root / "old.jsonl")
                    self.write([self.record(n) for n in range(8)])
                else:
                    self.path.write_bytes(self.path.read_bytes().replace(b"Build", b"Check"))
                page = self.page(before=cursor)
                self.assertEqual("stale", page["state"])
                self.assertEqual([], page["entries"])
                self.assertFalse(page["reached_start"])

    def test_a_reader_can_page_an_appending_session_without_duplicates(self) -> None:
        self.write([self.record(n) for n in range(8)])
        page = self.page(limit=3)
        with self.path.open("a") as handle:
            handle.write(json.dumps(self.record(8)) + "\n")
        rest = self.page(before=page["next"])
        self.assertEqual("ok", rest["state"])
        self.assertEqual(5, len(rest["entries"]))
        self.assertFalse(
            {row["fact_id"] for row in page["entries"]}
            & {row["fact_id"] for row in rest["entries"]}
        )

    def test_a_reader_restarts_when_a_previously_grown_file_shrinks(self) -> None:
        self.write([self.record(n) for n in range(8)])
        first = self.page(limit=2)
        with self.path.open("a") as handle:
            for n in (8, 9):
                handle.write(json.dumps(self.record(n)) + "\n")
        second = self.page(limit=2, before=first["next"])
        self.write([self.record(n) for n in range(9)])
        self.assertEqual("stale", self.page(before=second["next"])["state"])

    def test_a_reader_gets_a_stale_reply_with_measured_bytes_if_the_source_vanishes_mid_page(
        self,
    ) -> None:
        self.write([self.record(n) for n in range(8)])
        size = self.path.stat().st_size
        build = message_events._instruction_event

        def moved(*args: Any, **kwargs: Any) -> Any:
            self.path.unlink(missing_ok=True)
            return build(*args, **kwargs)

        with mock.patch.object(message_events, "_instruction_event", side_effect=moved):
            page = self.page(limit=2)
        self.assertEqual("stale", page["state"])
        self.assertEqual(size, page["scanned_bytes"])
        self.assertEqual([], page["entries"])

    def test_a_reader_cannot_use_another_files_cursor_or_a_tampered_cursor(self) -> None:
        self.write([self.record(n) for n in range(8)])
        cursor = self.page(limit=2)["next"]
        other = self.root / "other.jsonl"
        other.write_bytes(self.path.read_bytes())
        original = self.path
        self.path = other
        self.assertEqual("stale", self.page(before=cursor)["state"])
        self.path = original
        for value in ("!", "a" * 2000, cursor[:-1] + ("A" if cursor[-1] != "A" else "B")):
            self.assertEqual("stale", self.page(before=value)["state"])

    def test_a_reader_gets_an_honest_unsupported_or_unavailable_state(self) -> None:
        self.write([])
        module = importlib.import_module("compass_runtime.record_pages")
        self.assertEqual(
            "unsupported",
            module.read(self.config, str(self.path), "pi", "root", cursor_key=self.key)["state"],
        )
        self.path.unlink()
        self.assertEqual("unavailable", self.page()["state"])

    def test_a_reader_gets_codex_user_messages_under_the_existing_contract(self) -> None:
        self.write(
            [self.record(1, harness="codex"), self.record(2, harness="codex", role="assistant")]
        )
        module = importlib.import_module("compass_runtime.record_pages")
        page = module.read(self.config, str(self.path), "codex", "root", cursor_key=self.key)
        self.assertEqual(["user_message"], [row["type"] for row in page["entries"]])
        self.assertEqual(["user_message", "agent_message"], page["kinds"])

    def test_codex_activity_keeps_complete_entries_during_an_in_flight_append(self) -> None:
        module = importlib.import_module("compass_runtime.record_pages")
        read_chunk = module._read_chunk
        token_count = b'{"type":"event_msg","payload":{"type":"token_count"}}\n'
        self.path.write_bytes(token_count * 320_000)
        with self.path.open("a") as handle:
            for n in (1, 2):
                handle.write(json.dumps(self.record(n, harness="codex")) + "\n")

        def append_after_chunk(*args: Any, **kwargs: Any) -> bytes:
            pending = read_chunk(*args, **kwargs)
            with self.path.open("ab") as handle:
                handle.write(token_count)
            return bytes(pending)

        with mock.patch.object(module, "_read_chunk", side_effect=append_after_chunk):
            for _ in range(3):
                page = self.page(harness="codex", limit=1)
                self.assertEqual("ok", page["state"])
                self.assertEqual(
                    ["Build synthetic step 2."], [e["summary"] for e in page["entries"]]
                )
                self.assertEqual(2 * self.config.record_page_chunk_bytes, page["scanned_bytes"])
                self.assertIsNotNone(page["next"])
                older = self.page(harness="codex", limit=1, before=page["next"])
                self.assertEqual("ok", older["state"])
                self.assertEqual(
                    ["Build synthetic step 1."], [e["summary"] for e in older["entries"]]
                )

    def test_codex_activity_waits_for_the_newline_of_a_parseable_last_record(self) -> None:
        self.write([self.record(1, harness="codex")])
        with self.path.open("a") as handle:
            handle.write(json.dumps(self.record(2, harness="codex")))
        self.config = dataclasses.replace(self.config, record_page_chunk_bytes=32)

        page = self.page(harness="codex")
        self.assertEqual("ok", page["state"])
        self.assertEqual(["Build synthetic step 1."], [e["summary"] for e in page["entries"]])

        with self.path.open("ab") as handle:
            handle.write(b"\n")
        page = self.page(harness="codex")
        self.assertEqual(
            ["Build synthetic step 2.", "Build synthetic step 1."],
            [e["summary"] for e in page["entries"]],
        )

    def test_codex_activity_rechecks_the_tail_after_a_zero_byte_clock_stop(self) -> None:
        self.write([self.record(1, harness="codex"), self.record(2, harness="codex")])
        self.path.write_bytes(self.path.read_bytes().removesuffix(b"\n"))

        with mock.patch("compass_runtime.record_pages.time.monotonic", side_effect=[0.0, 6.0]):
            first = self.page(harness="codex")
        self.assertEqual(
            ("ok", "time", 0), (first["state"], first["bound"], first["scanned_bytes"])
        )
        self.assertIsNotNone(first["next"])

        with self.path.open("ab") as handle:
            handle.write(b"\n")
        rest = self.page(harness="codex", before=first["next"])
        self.assertEqual("ok", rest["state"])
        self.assertEqual(["Build synthetic step 1."], [e["summary"] for e in rest["entries"]])

    def test_codex_activity_keeps_verified_messages_at_the_scan_deadline(self) -> None:
        module = importlib.import_module("compass_runtime.record_pages")
        fact = module._fact
        now = 0.0
        self.write([self.record(1, harness="codex"), self.record(2, harness="codex")])

        def append_after_newest(*args: Any, **kwargs: Any) -> Any:
            nonlocal now
            message = fact(*args, **kwargs)
            if message and now == 0.0:
                with self.path.open("ab") as handle:
                    handle.write(b'{"type":"event_msg","payload":{"type":"token_count"}}\n')
                now = 4.75
            return message

        with (
            mock.patch.object(module, "_fact", side_effect=append_after_newest),
            mock.patch.object(module.time, "monotonic", side_effect=lambda: now),
        ):
            page = self.page(harness="codex")
        self.assertEqual(("ok", "time"), (page["state"], page["bound"]))
        self.assertEqual(["Build synthetic step 2."], [e["summary"] for e in page["entries"]])
        self.assertIsNotNone(page["next"])
        rest = self.page(harness="codex", before=page["next"])
        self.assertEqual(["Build synthetic step 1."], [e["summary"] for e in rest["entries"]])

    def test_codex_activity_counts_the_scan_and_reread_in_one_byte_budget(self) -> None:
        module = importlib.import_module("compass_runtime.record_pages")
        scan = module._scan
        self.config = dataclasses.replace(
            self.config, record_page_max_bytes=1025, record_page_chunk_bytes=200
        )
        token = b'{"type":"event_msg","payload":{"type":"token_count"}}\n'
        self.path.write_bytes(token * 100)
        with self.path.open("a") as handle:
            handle.write(json.dumps(self.record(1, harness="codex")) + "\n")

        def append_after_scan(*args: Any, **kwargs: Any) -> None:
            scan(*args, **kwargs)
            with self.path.open("ab") as handle:
                handle.write(token)

        with mock.patch.object(module, "_scan", side_effect=append_after_scan):
            page = self.page(harness="codex")
        self.assertEqual(("ok", "bytes"), (page["state"], page["bound"]))
        # The half-cap scan leaves enough room to try the short proof again.
        self.assertEqual(512 + self.config.record_page_chunk_bytes, page["scanned_bytes"])
        self.assertEqual(["Build synthetic step 1."], [e["summary"] for e in page["entries"]])
        self.assertIsNotNone(page["next"])

    def test_codex_activity_retries_when_the_source_grows_during_verification(self) -> None:
        module = importlib.import_module("compass_runtime.record_pages")
        scan = module._scan
        fdopen = os.fdopen
        token = b'{"type":"event_msg","payload":{"type":"token_count"}}\n'

        def append_after_scan(*args: Any, **kwargs: Any) -> None:
            scan(*args, **kwargs)
            with self.path.open("ab") as handle:
                handle.write(token)

        self.write([self.record(n, harness="codex") for n in (1, 2)])
        original = self.path.read_bytes()
        size = len(original)
        newest = original.index(b"\n") + 1
        title = original.rindex(b"Build")

        def page_during_change(rewrite: bool, budget: int) -> dict[str, Any]:
            self.path.write_bytes(original)
            self.config = dataclasses.replace(
                self.config, record_page_chunk_bytes=size - newest, record_page_max_bytes=budget
            )

            @contextmanager
            def change_during_reread(
                fd: int, mode: Literal["rb"], *, buffering: int = -1
            ) -> Iterator[Any]:
                with fdopen(fd, mode, buffering=buffering) as source:
                    observed = mock.Mock(wraps=source)

                    def read(count: int) -> bytes:
                        start = source.tell()
                        data = source.read(count)
                        if start == newest and self.path.stat().st_size == size + len(token):
                            with self.path.open("r+b") as handle:
                                if rewrite:
                                    handle.seek(title)
                                    handle.write(b"Check")
                                handle.seek(0, os.SEEK_END)
                                handle.write(token)
                        return data

                    observed.read.side_effect = read
                    yield observed

            with (
                mock.patch.object(module, "_scan", side_effect=append_after_scan),
                mock.patch.object(os, "fdopen", side_effect=change_during_reread),
            ):
                return self.page(harness="codex")

        with self.subTest("append"):
            page = page_during_change(rewrite=False, budget=3 * size)
            self.assertEqual("ok", page["state"])
            self.assertEqual(3 * size, page["scanned_bytes"])
            self.assertEqual(
                ["Build synthetic step 2.", "Build synthetic step 1."],
                [e["summary"] for e in page["entries"]],
            )
        with self.subTest("rewrite"):
            page = page_during_change(rewrite=True, budget=3 * size)
            self.assertEqual("stale", page["state"])
            self.assertEqual([], page["entries"])
        with self.subTest("retry exceeds the remaining byte budget"):
            page = page_during_change(rewrite=False, budget=2 * size)
            self.assertEqual("stale", page["state"])
            self.assertEqual(2 * size, page["scanned_bytes"])

    def test_codex_activity_can_verify_a_shorter_page_during_continuous_appends(self) -> None:
        module = importlib.import_module("compass_runtime.record_pages")
        scan = module._scan
        verify = module._verify_append
        self.write([self.record(n, harness="codex") for n in (1, 2)])
        data = self.path.read_bytes()
        chunk = len(data) - data.index(b"\n")
        budget = 3 * len(data) + chunk
        self.config = dataclasses.replace(
            self.config, record_page_chunk_bytes=chunk, record_page_max_bytes=budget
        )

        def append() -> None:
            with self.path.open("ab") as handle:
                handle.write(b'{"type":"event_msg","payload":{"type":"token_count"}}\n')

        def scan_during_growth(*args: Any, **kwargs: Any) -> None:
            scan(*args, **kwargs)
            append()

        def verify_during_growth(source: Any, state: Any, proof: Any, deadline: float) -> None:
            verify(source, state, proof, deadline)
            if len(proof) > 1:
                append()

        with (
            mock.patch.object(module, "_scan", side_effect=scan_during_growth),
            mock.patch.object(module, "_verify_append", side_effect=verify_during_growth),
        ):
            page = self.page(harness="codex")
        self.assertEqual(("ok", "bytes"), (page["state"], page["bound"]))
        self.assertEqual(budget, page["scanned_bytes"])
        self.assertEqual(["Build synthetic step 2."], [e["summary"] for e in page["entries"]])
        self.assertIsNotNone(page["next"])
        rest = self.page(harness="codex", before=page["next"])
        self.assertEqual(["Build synthetic step 1."], [e["summary"] for e in rest["entries"]])

    @contextmanager
    def growing_codex_verification(self, grow: Callable[[int], bool]) -> Iterator[None]:
        module = importlib.import_module("compass_runtime.record_pages")
        scan = module._scan
        verify = module._verify_append

        def append() -> None:
            with self.path.open("ab") as handle:
                handle.write(b'{"type":"event_msg","payload":{"type":"token_count"}}\n')

        def scan_with_append(*args: Any, **kwargs: Any) -> None:
            scan(*args, **kwargs)
            append()

        def verify_with_append(source: Any, state: Any, proof: Any, deadline: float) -> None:
            verify(source, state, proof, deadline)
            if grow(sum(count for _, count, _ in proof)):
                append()

        with (
            mock.patch.object(module, "_scan", side_effect=scan_with_append),
            mock.patch.object(module, "_verify_append", side_effect=verify_with_append),
        ):
            yield

    def write_codex_gap(self, size: int, *, newest: bool) -> None:
        reason = json.dumps(
            {
                "type": "response_item",
                "payload": {"type": "reasoning", "encrypted_content": "a" * 8192},
            }
        )
        with self.path.open("w") as stream:
            stream.write(json.dumps(self.record(1, harness="codex")) + "\n")
            stream.write((reason + "\n") * (size // len(reason)))
            if newest:
                stream.write(json.dumps(self.record(2, harness="codex")) + "\n")

    @staticmethod
    def codex_reasoning_line(size: int) -> bytes:
        head = b'{"type":"response_item","payload":{"type":"reasoning","encrypted_content":"'
        tail = b'"}}\n'
        return head + b"a" * (size - len(head) - len(tail)) + tail

    def write_codex_chunk_gap(self, tail_chunks: int) -> bytes:
        line = self.codex_reasoning_line(self.config.record_page_chunk_bytes)
        older, newer = (
            json.dumps(self.record(n, harness="codex")).encode() + b"\n" for n in (1, 2)
        )
        original = older + 300 * line + newer + tail_chunks * line
        self.path.write_bytes(original)
        return original

    def page_during_codex_reads(
        self, after_read: Callable[[int, int, int], None], **kwargs: Any
    ) -> dict[str, Any]:
        fdopen = os.fdopen
        reads = 0
        charged = 0
        visits: dict[int, int] = {}

        @contextmanager
        def track(fd: int, mode: Literal["rb"], *, buffering: int = -1) -> Iterator[Any]:
            with fdopen(fd, mode, buffering=buffering) as source:
                observed = mock.Mock(wraps=source)

                def read(count: int) -> bytes:
                    nonlocal reads, charged
                    offset = source.tell()
                    data = source.read(count)
                    if data:
                        reads += 1
                        charged += len(data)
                        visits[offset] = visits.get(offset, 0) + 1
                        after_read(reads, offset, visits[offset])
                    return data

                observed.read.side_effect = read
                yield observed

        with mock.patch.object(os, "fdopen", side_effect=track):
            page = self.page(harness="codex", **kwargs)
        self.assertEqual(charged, page["scanned_bytes"])
        self.assertLessEqual(charged, self.config.record_page_max_bytes)
        return page

    def append_codex_record(self) -> None:
        with self.path.open("ab", buffering=0) as stream:
            stream.write(b"{}\n")

    def test_codex_activity_rejects_a_title_rewritten_with_growth_mid_page(self) -> None:
        original = self.write_codex_chunk_gap(499)
        writes: list[int] = []

        def change_after_read(read: int, _offset: int, _visits: int) -> None:
            if read == 768:
                with self.path.open("r+b", buffering=0) as stream:
                    stream.seek(original.rindex(b"Build"))
                    stream.write(b"Check")
            if read in (256, 768):
                self.append_codex_record()
                writes.append(read)

        page = self.page_during_codex_reads(change_after_read)
        self.assertEqual([256, 768], writes)
        self.assertEqual(("stale", [], None), (page["state"], page["entries"], page["next"]))

    def test_codex_activity_keeps_a_continuation_across_three_in_flight_appends(self) -> None:
        self.write_codex_chunk_gap(511)
        writes: list[int] = []

        def append_after_read(read: int, _offset: int, _visits: int) -> None:
            if read in (256, 768, 980):
                self.append_codex_record()
                writes.append(read)

        page = self.page_during_codex_reads(append_after_read)
        self.assertEqual([256, 768, 980], writes)
        self.assertEqual(("ok", []), (page["state"], page["entries"]))
        self.assertIsNotNone(page["next"])
        seen: list[str] = []
        for _ in range(3):
            page = self.page(harness="codex", before=page["next"])
            self.assertEqual("ok", page["state"])
            seen.extend(entry["summary"] for entry in page["entries"])
            if page["next"] is None:
                break
        self.assertEqual(["Build synthetic step 2.", "Build synthetic step 1."], seen)
        self.assertIsNone(page["next"])

    def test_codex_activity_keeps_a_title_on_the_first_press_near_the_scan_deadline(self) -> None:
        self.write_codex_chunk_gap(269)
        module = importlib.import_module("compass_runtime.record_pages")
        now = 0.0
        scan_reads = 0

        def tick(_read: int, _offset: int, visits: int) -> None:
            nonlocal now, scan_reads
            if visits == 1:
                now += 0.015
                scan_reads += 1
                if scan_reads == 280:
                    self.append_codex_record()
            else:
                now += 0.0005

        with mock.patch.object(module.time, "monotonic", side_effect=lambda: now):
            page = self.page_during_codex_reads(tick)
        self.assertGreaterEqual(scan_reads, 280)
        self.assertEqual("ok", page["state"])
        self.assertEqual(["Build synthetic step 2."], [e["summary"] for e in page["entries"]])
        self.assertIsNotNone(page["next"])
        self.assertLess(now, self.config.record_page_max_seconds)

    def test_codex_activity_leaves_time_for_a_shorter_proof_with_a_title(self) -> None:
        module = importlib.import_module("compass_runtime.record_pages")
        chunk = self.config.record_page_chunk_bytes
        older, middle, newer = (
            json.dumps(self.record(n, harness="codex")).encode() + b"\n" for n in (1, 2, 3)
        )
        line = self.codex_reasoning_line(chunk)
        original = older + 16 * line + middle + 3 * line + newer + 2 * line
        self.path.write_bytes(original)
        now = 0.0
        writes: list[str] = []

        def tick(read: int, offset: int, visits: int) -> None:
            nonlocal now
            if read == 8:
                now = 4.5
                self.append_codex_record()
                writes.append("scan")
            if visits > 1:
                ordinal = (len(original) - offset + chunk - 1) // chunk
                now += 0.025 if ordinal <= 3 else 0.12
                if visits == 2 and ordinal == 4:
                    self.append_codex_record()
                    writes.append("proof")

        with mock.patch.object(module.time, "monotonic", side_effect=lambda: now):
            page = self.page_during_codex_reads(tick)
        self.assertEqual(["scan", "proof"], writes)
        self.assertEqual("ok", page["state"])
        self.assertEqual(["Build synthetic step 3."], [e["summary"] for e in page["entries"]])
        self.assertIsNotNone(page["next"])
        self.assertLess(now, self.config.record_page_max_seconds)

    def test_codex_activity_shows_a_fitting_title_on_the_first_press_after_two_appends(
        self,
    ) -> None:
        self.write_codex_chunk_gap(269)
        scan_reads = 0
        writes: list[int] = []

        def append_during_scan(_read: int, _offset: int, visits: int) -> None:
            nonlocal scan_reads
            if visits == 1:
                scan_reads += 1
                if scan_reads in (256, 270):
                    self.append_codex_record()
                    writes.append(scan_reads)

        page = self.page_during_codex_reads(append_during_scan, limit=1)
        self.assertEqual([256, 270], writes)
        self.assertEqual("ok", page["state"])
        self.assertEqual(["Build synthetic step 2."], [e["summary"] for e in page["entries"]])
        self.assertIsNotNone(page["next"])
        rest = self.page(harness="codex", before=page["next"])
        self.assertEqual(["Build synthetic step 1."], [e["summary"] for e in rest["entries"]])

    def test_codex_activity_extends_an_empty_prefix_at_the_byte_cap(self) -> None:
        chunk = 1024
        budget = 64 * chunk
        self.config = dataclasses.replace(
            self.config, record_page_chunk_bytes=chunk, record_page_max_bytes=budget
        )
        self.write([self.record(1, harness="codex")])
        with self.path.open("ab") as stream:
            stream.write(self.codex_reasoning_line(chunk))
            stream.write(json.dumps(self.record(2, harness="codex")).encode() + b"\n")
            stream.write(31 * self.codex_reasoning_line(chunk))
        original = self.path.read_bytes()

        with self.growing_codex_verification(lambda _: False):
            page = self.page(harness="codex")
        self.assertEqual("ok", page["state"])
        self.assertEqual(
            ["Build synthetic step 2."], [entry["summary"] for entry in page["entries"]]
        )
        self.assertIsNotNone(page["next"])
        self.assertEqual(budget, page["scanned_bytes"])

        self.path.write_bytes(original)
        with self.growing_codex_verification(lambda size: size > 2 * chunk):
            page = self.page(harness="codex")
        self.assertEqual(("ok", []), (page["state"], page["entries"]))
        self.assertIsNotNone(page["next"])

        self.path.write_bytes(original)
        verified = 0

        def rewrite_prefix_during_extension(_: int) -> bool:
            nonlocal verified
            verified += 1
            if verified != 3:
                return False
            with self.path.open("r+b") as stream:
                stream.seek(len(original) - 10)
                stream.write(b"b")
            return True

        with self.growing_codex_verification(rewrite_prefix_during_extension):
            page = self.page(harness="codex")
        self.assertEqual(3, verified)
        self.assertEqual(("stale", [], None), (page["state"], page["entries"], page["next"]))

    def test_codex_activity_retries_a_message_checkpoint_after_an_empty_prefix(self) -> None:
        chunk = 1024
        self.config = dataclasses.replace(
            self.config, record_page_chunk_bytes=chunk, record_page_max_bytes=64 * chunk
        )
        for length in (17, 34):
            with self.subTest(chunks=length):
                self.write([self.record(1, harness="codex")])
                with self.path.open("ab") as stream:
                    stream.write((length - 2) * self.codex_reasoning_line(chunk))
                    stream.write(json.dumps(self.record(2, harness="codex")).encode() + b"\n")
                    stream.write(2 * self.codex_reasoning_line(chunk // 2))
                interruptions = 0

                def append_during_message_proof(size: int, length: int = length) -> bool:
                    nonlocal interruptions
                    if size == chunk:
                        return False
                    if size > 2 * chunk and length == 17:
                        return True
                    interruptions += 1
                    return interruptions == 1

                with self.growing_codex_verification(append_during_message_proof):
                    page = self.page(harness="codex")
                self.assertEqual("ok", page["state"])
                self.assertEqual(
                    ["Build synthetic step 2."], [entry["summary"] for entry in page["entries"]]
                )
                self.assertIsNotNone(page["next"])

    def test_codex_activity_advances_a_discard_cursor_during_appends(self) -> None:
        chunk = 1024
        self.config = dataclasses.replace(
            self.config, record_page_chunk_bytes=chunk, record_page_max_bytes=16 * chunk
        )
        self.write([self.record(1, harness="codex")])
        with self.path.open("ab") as stream:
            stream.write(self.codex_reasoning_line(20 * chunk))
            stream.write(json.dumps(self.record(2, harness="codex")).encode() + b"\n")

        opening = self.page(harness="codex", limit=1)
        self.assertEqual(["Build synthetic step 2."], [e["summary"] for e in opening["entries"]])
        skipping = self.page(harness="codex", before=opening["next"])
        cursor = skipping["next"]
        module = importlib.import_module("compass_runtime.record_pages")
        previous = module._decode(cursor, self.key)
        self.assertTrue(previous[7])
        seen: list[str] = []
        with self.growing_codex_verification(lambda size: size > chunk):
            for _ in range(8):
                page = self.page(harness="codex", before=cursor)
                self.assertEqual("ok", page["state"])
                seen.extend(entry["summary"] for entry in page["entries"])
                cursor = page["next"]
                if cursor is None:
                    self.assertTrue(page["reached_start"])
                    break
                following = module._decode(cursor, self.key)
                self.assertTrue(following[7])
                self.assertLess(following[5], previous[5])
                previous = following
        self.assertEqual(["Build synthetic step 1."], seen)

    def test_codex_activity_reserves_a_verified_page_on_large_growing_rollouts(self) -> None:
        self.write_codex_gap(34 * 1024 * 1024, newest=True)
        attempts = 0

        def append_once(_: int) -> bool:
            nonlocal attempts
            attempts += 1
            return attempts == 1

        with self.growing_codex_verification(append_once):
            page = self.page(harness="codex")
        self.assertGreaterEqual(attempts, 2)
        self.assertEqual(("ok", "bytes"), (page["state"], page["bound"]))
        self.assertEqual(["Build synthetic step 2."], [e["summary"] for e in page["entries"]])
        self.assertIsNotNone(page["next"])
        self.assertLessEqual(page["scanned_bytes"], self.config.record_page_max_bytes)

    def test_codex_activity_can_cross_a_34_mib_reasoning_line_with_an_append_per_scan(self) -> None:
        older, newer = (
            json.dumps(self.record(n, harness="codex")).encode() + b"\n" for n in (1, 2)
        )
        self.path.write_bytes(older + self.codex_reasoning_line(34 * 1024 * 1024) + newer)
        opening = self.page(harness="codex", limit=1)
        with self.growing_codex_verification(lambda _: False):
            cursor = opening["next"]
            seen: list[str] = []
            for _ in range(2):
                crossing = self.page(harness="codex", before=cursor, limit=1)
                self.assertEqual("ok", crossing["state"])
                seen.extend(entry["summary"] for entry in crossing["entries"])
                cursor = crossing["next"]
                if not cursor:
                    break
        self.assertEqual(["Build synthetic step 1."], seen)

    def test_codex_activity_keeps_a_long_image_title_with_an_append_per_scan(self) -> None:
        newer = self.record(2, harness="codex")
        newer["payload"]["content"] = [
            {"type": "input_text", "text": "Inspect synthetic image."},
            {
                "type": "input_image",
                "image_url": "data:image/png;base64," + "a" * (34 * 1024 * 1024),
            },
        ]
        self.write([self.record(1, harness="codex"), newer])
        with self.growing_codex_verification(lambda _: False):
            page = self.page(harness="codex", limit=1)
        self.assertEqual(
            ("ok", ["Inspect synthetic image."]),
            (page["state"], [entry["summary"] for entry in page["entries"]]),
        )
        self.assertIsNotNone(page["next"])

    def test_codex_activity_rejects_an_unfinished_49_mib_line_after_growth(self) -> None:
        older, newer = (
            json.dumps(self.record(n, harness="codex")).encode() + b"\n" for n in (1, 2)
        )
        self.path.write_bytes(older + self.codex_reasoning_line(49 * 1024 * 1024) + newer)
        opening = self.page(harness="codex", limit=1)
        self.assertIsNotNone(opening["next"])
        with self.growing_codex_verification(lambda _: False):
            page = self.page(harness="codex", before=opening["next"])
        self.assertEqual(("stale", [], None), (page["state"], page["entries"], page["next"]))

    def test_codex_activity_rechecks_its_cursor_overlap_after_growth(self) -> None:
        for rewrite in (False, True):
            with self.subTest(rewrite=rewrite):
                self.write([self.record(n, harness="codex") for n in (1, 2)])
                opening = self.page(harness="codex", limit=1)
                first_title = self.path.read_bytes().index(b"Build")
                with self.path.open("r+b") as stream:
                    if rewrite:
                        stream.seek(first_title)
                        stream.write(b"Check")
                    stream.seek(0, os.SEEK_END)
                    stream.write(b"{}\n")
                rest = self.page(harness="codex", before=opening["next"])
                titles = [entry["summary"] for entry in rest["entries"]]
                self.assertEqual(
                    ("stale", []) if rewrite else ("ok", ["Build synthetic step 1."]),
                    (rest["state"], titles),
                )

    def test_codex_activity_keeps_validated_overlap_on_a_same_offset_retry(self) -> None:
        module = importlib.import_module("compass_runtime.record_pages")
        self.write([self.record(n, harness="codex") for n in (1, 2)])
        original = self.path.read_bytes()
        cursor = self.page(harness="codex", limit=1)["next"]
        signed = module._decode(cursor, self.key)
        self.assertEqual(2, signed[6])
        with self.path.open("ab") as stream:
            stream.write(b"{}\n")
        refreshed = self.path.stat()

        # Let one chunk read finish, then stop before consuming its first line.
        with mock.patch.object(module.time, "monotonic", side_effect=[0.0, 0.0, 6.0]):
            retry = self.page(harness="codex", before=cursor)
        self.assertEqual(
            ("ok", "time", [], signed[5]),
            (retry["state"], retry["bound"], retry["entries"], retry["scanned_bytes"]),
        )
        self.assertIsNotNone(retry["next"])
        with self.path.open("ab") as stream:
            stream.write(b"{}\n")
        older = self.page(harness="codex", before=retry["next"])
        self.assertEqual(
            ("ok", ["Build synthetic step 1."]),
            (older["state"], [entry["summary"] for entry in older["entries"]]),
        )

        with self.path.open("r+b") as stream:
            stream.truncate(len(original))
        shrunk = self.page(harness="codex", before=retry["next"])
        self.assertEqual(("stale", [], None), (shrunk["state"], shrunk["entries"], shrunk["next"]))

        with self.path.open("r+b") as stream:
            stream.seek(original.index(b"Build"))
            stream.write(b"Check")
            stream.seek(0, os.SEEK_END)
            stream.write(b"{}\n{}\n")
        edited = self.page(harness="codex", before=retry["next"])
        self.assertEqual(
            ("stale", [], None),
            (edited["state"], [e["summary"] for e in edited["entries"]], edited["next"]),
        )

        reissued = module._decode(retry["next"], self.key)
        self.assertEqual([refreshed.st_size, refreshed.st_mtime_ns], reissued[3:5])
        self.assertEqual(signed[5:], reissued[5:])

    def test_codex_activity_keeps_its_unchecked_cursor_when_the_clock_stops_before_reading(
        self,
    ) -> None:
        module = importlib.import_module("compass_runtime.record_pages")
        self.write([self.record(n, harness="codex") for n in (1, 2)])
        cursor = self.page(harness="codex", limit=1)["next"]
        with self.path.open("ab") as stream:
            stream.write(b"{}\n")
        with mock.patch.object(module.time, "monotonic", side_effect=[0.0, 6.0]):
            page = self.page(harness="codex", before=cursor)
        self.assertEqual(
            ("ok", "time", 0, cursor),
            (
                page["state"],
                page["bound"],
                page["scanned_bytes"],
                page["next"],
            ),
        )
        older = self.page(harness="codex", before=cursor)
        self.assertEqual(
            ["Build synthetic step 1."], [entry["summary"] for entry in older["entries"]]
        )

    def page_during_final_chunk_growth(
        self, original: bytes, newer: bytes, change: str
    ) -> dict[str, Any]:
        module = importlib.import_module("compass_runtime.record_pages")
        scan, fdopen = module._scan, os.fdopen
        chunk = self.config.record_page_chunk_bytes
        half = self.config.record_page_max_bytes // 2
        self.path.write_bytes(original)
        scanning = True
        read_bytes = [0, 0]
        interrupted = False

        def scan_then_append(*args: Any, **kwargs: Any) -> None:
            nonlocal scanning
            scan(*args, **kwargs)
            with self.path.open("ab") as stream:
                stream.write(b"{}\n")
            scanning = False

        @contextmanager
        def track_reads(fd: int, mode: Literal["rb"], *, buffering: int = -1) -> Iterator[Any]:
            with fdopen(fd, mode, buffering=buffering) as source:
                observed = mock.Mock(wraps=source)

                def read(count: int) -> bytes:
                    nonlocal interrupted
                    data = source.read(count)
                    read_bytes[int(not scanning)] += len(data)
                    if not scanning and read_bytes[1] == half:
                        interrupted = True
                        with self.path.open("r+b", buffering=0) as writer:
                            if change == "truncate":
                                writer.truncate(len(original) - chunk)
                                writer.seek(0, os.SEEK_END)
                                writer.write(newer.ljust(chunk, b" "))
                            elif change.startswith("rewrite"):
                                chunks_from_end = 3 if change == "rewrite-deeper" else 1
                                writer.seek(len(original) - chunks_from_end * chunk + 10)
                                writer.write(b"!")
                            writer.seek(0, os.SEEK_END)
                            writer.write(b"{}\n{}\n")
                    return data

                observed.read.side_effect = read
                yield observed

        with (
            mock.patch.object(module, "_scan", side_effect=scan_then_append),
            mock.patch.object(os, "fdopen", side_effect=track_reads),
        ):
            page = self.page(harness="codex")
        self.assertTrue(interrupted)
        self.assertEqual(sum(read_bytes), page["scanned_bytes"])
        self.assertLessEqual(page["scanned_bytes"], self.config.record_page_max_bytes)
        return page

    def final_chunk_growth_fixture(self) -> tuple[bytes, bytes]:
        chunk = self.config.record_page_chunk_bytes
        half = self.config.record_page_max_bytes // 2
        older, newer = (
            json.dumps(self.record(n, harness="codex")).encode() + b"\n" for n in (1, 2)
        )
        reasoning = self.codex_reasoning_line(chunk)
        return older + reasoning * 33 + newer + reasoning * (half // chunk - 1), newer

    @unittest.skip("DRC-5670 tracks a pure append during the final verification chunk")
    def test_codex_activity_proves_an_empty_cursor_again_after_the_final_chunk_grows(self) -> None:
        original, newer = self.final_chunk_growth_fixture()
        page = self.page_during_final_chunk_growth(original, newer, "append")
        self.assertEqual(("ok", []), (page["state"], page["entries"]))
        self.assertIsNotNone(page["next"])
        rest = self.page(harness="codex", before=page["next"])
        self.assertIn("Build synthetic step 2.", [e["summary"] for e in rest["entries"]])

    def test_codex_activity_rejects_rewrite_or_truncation_during_the_final_chunk(self) -> None:
        original, newer = self.final_chunk_growth_fixture()
        for change in ("rewrite", "rewrite-deeper", "truncate"):
            with self.subTest(change=change):
                page = self.page_during_final_chunk_growth(original, newer, change)
                self.assertEqual(
                    ("stale", [], None), (page["state"], page["entries"], page["next"])
                )

    def test_codex_activity_spends_the_remaining_clock_on_one_proof_with_titles(self) -> None:
        module = importlib.import_module("compass_runtime.record_pages")
        read_chunk, verify = module._read_chunk, module._verify_append
        chunk = self.config.record_page_chunk_bytes
        older, newer = (
            json.dumps(self.record(n, harness="codex")).encode() + b"\n" for n in (1, 2)
        )
        reasoning = self.codex_reasoning_line(chunk)
        self.path.write_bytes(older + 16 * reasoning + newer + 2 * reasoning)
        now = 0.0
        chunks = 0

        def stop_scan(*args: Any, **kwargs: Any) -> bytes:
            nonlocal now, chunks
            pending = read_chunk(*args, **kwargs)
            chunks += 1
            if chunks == 8:
                now = 4.5
                with self.path.open("ab") as stream:
                    stream.write(b"{}\n")
            return bytes(pending)

        def verify_with_clock(source: Any, state: Any, proof: Any, deadline: float) -> None:
            def read(count: int) -> bytes:
                nonlocal now
                now += 0.06
                return bytes(source.read(count))

            verify(mock.Mock(seek=source.seek, read=read), state, proof, deadline)

        with (
            mock.patch.object(module, "_verify_append", side_effect=verify_with_clock),
            mock.patch.object(module, "_read_chunk", side_effect=stop_scan),
            mock.patch.object(module.time, "monotonic", side_effect=lambda: now),
        ):
            page = self.page(harness="codex")
        self.assertEqual(["Build synthetic step 2."], [e["summary"] for e in page["entries"]])
        self.assertEqual(("ok", "time"), (page["state"], page["bound"]))
        self.assertEqual(11 * chunk, page["scanned_bytes"])
        self.assertLess(now, 5.0)

    def test_codex_activity_can_page_across_message_free_growth(self) -> None:
        for opening in (True, False):
            with self.subTest(opening=opening):
                self.write_codex_gap(3 * 1024 * 1024, newest=not opening)
                cursor = None if opening else self.page(harness="codex", limit=1)["next"]
                seen_growth = 0
                quiet_window = (1024 if opening else 512) * 1024

                def append_during_long_proof(size: int, quiet_window: int = quiet_window) -> bool:
                    nonlocal seen_growth
                    if size <= quiet_window:
                        return False
                    seen_growth += 1
                    return True

                with self.growing_codex_verification(append_during_long_proof):
                    for _ in range(8):
                        page = self.page(harness="codex", before=cursor)
                        self.assertEqual("ok", page["state"])
                        if page["reached_start"]:
                            self.assertEqual(
                                ["Build synthetic step 1."], [e["summary"] for e in page["entries"]]
                            )
                            break
                        self.assertEqual(("bytes", []), (page["bound"], page["entries"]))
                        self.assertIsNotNone(page["next"])
                        self.assertNotEqual(cursor, page["next"])
                        cursor = page["next"]
                    else:
                        self.fail("the verified cursor must cross the message-free stretch")
                self.assertGreater(seen_growth, 0)

    def test_codex_activity_saves_verification_time_for_the_deadline_checkpoint(self) -> None:
        module = importlib.import_module("compass_runtime.record_pages")
        read_chunk = module._read_chunk
        verify = module._verify_append
        self.write_codex_gap(512 * 1024, newest=True)
        now = 0.0
        chunks = 0

        def stop_scan(*args: Any, **kwargs: Any) -> bytes:
            nonlocal chunks, now
            pending = read_chunk(*args, **kwargs)
            chunks += 1
            if chunks == 4:
                now = 4.5
                with self.path.open("ab") as stream:
                    stream.write(b"\n")
            return bytes(pending)

        class SlowRead:
            def __init__(self, source: Any) -> None:
                self.source = source

            def seek(self, offset: int) -> None:
                self.source.seek(offset)

            def read(self, count: int) -> bytes:
                nonlocal now
                chunk = bytes(self.source.read(count))
                now += 0.15
                with self_test.path.open("ab") as stream:
                    stream.write(b"\n")
                return chunk

        self_test = self

        def verify_with_clock(source: Any, state: Any, proof: Any, deadline: float) -> None:
            verify(SlowRead(source) if len(proof) > 1 else source, state, proof, deadline)

        with (
            mock.patch.object(module, "_verify_append", side_effect=verify_with_clock),
            mock.patch.object(module, "_read_chunk", side_effect=stop_scan),
            mock.patch.object(module.time, "monotonic", side_effect=lambda: now),
        ):
            page = self.page(harness="codex")
        self.assertGreater(now, 4.5)
        self.assertEqual(7 * self.config.record_page_chunk_bytes, page["scanned_bytes"])
        self.assertEqual(("ok", "time"), (page["state"], page["bound"]))
        self.assertEqual(["Build synthetic step 2."], [e["summary"] for e in page["entries"]])
        self.assertIsNotNone(page["next"])

    def test_codex_activity_verifies_the_nearly_full_title_checkpoint_first(self) -> None:
        module = importlib.import_module("compass_runtime.record_pages")
        read_chunk = module._read_chunk
        verify = module._verify_append
        chunk_size = 1024
        self.config = dataclasses.replace(self.config, record_page_chunk_bytes=chunk_size)
        newest = self.record(2, harness="codex")
        newest["payload"]["content"] = [
            {"type": "input_text", "text": "Build synthetic step 2."},
            {
                "type": "input_image",
                "image_url": "data:image/png;base64," + "a" * (14 * chunk_size),
            },
        ]
        self.write([self.record(1, harness="codex")])
        with self.path.open("ab") as stream:
            stream.write(6 * self.codex_reasoning_line(chunk_size))
            stream.write(json.dumps(newest).encode() + b"\n")
        now = 0.0
        chunks = 0

        def stop_scan(*args: Any, **kwargs: Any) -> bytes:
            nonlocal chunks, now
            pending = read_chunk(*args, **kwargs)
            chunks += 1
            if chunks == 16:
                now = 4.5
                with self.path.open("ab") as stream:
                    stream.write(b"\n")
            return bytes(pending)

        class ClockedRead:
            def __init__(self, source: Any) -> None:
                self.source = source

            def seek(self, offset: int) -> None:
                self.source.seek(offset)

            def read(self, count: int) -> bytes:
                nonlocal now
                now += 0.025
                return bytes(self.source.read(count))

        def verify_with_clock(source: Any, state: Any, proof: Any, deadline: float) -> None:
            verify(ClockedRead(source), state, proof, deadline)

        with (
            mock.patch.object(module, "_verify_append", side_effect=verify_with_clock),
            mock.patch.object(module, "_read_chunk", side_effect=stop_scan),
            mock.patch.object(module.time, "monotonic", side_effect=lambda: now),
        ):
            page = self.page(harness="codex")
        self.assertEqual(("ok", "time"), (page["state"], page["bound"]))
        self.assertEqual(
            ["Build synthetic step 2."], [entry["summary"] for entry in page["entries"]]
        )
        self.assertEqual(31 * chunk_size, page["scanned_bytes"])
        self.assertIsNotNone(page["next"])

    def test_codex_activity_keeps_a_complete_line_between_half_and_full_byte_caps(self) -> None:
        self.config = dataclasses.replace(
            self.config, record_page_max_bytes=1024, record_page_chunk_bytes=128
        )
        newest = self.record(2, harness="codex")
        newest["payload"]["content"] = [
            {"type": "input_text", "text": "Build synthetic step 2."},
            {"type": "input_image", "image_url": "data:image/png;base64," + "a" * 580},
        ]
        self.write([self.record(1, harness="codex"), newest])
        self.assertLess(self.path.stat().st_size, self.config.record_page_max_bytes)
        page = self.page(harness="codex", limit=1)
        self.assertEqual(["Build synthetic step 2."], [e["summary"] for e in page["entries"]])
        self.assertIsNotNone(page["next"])
        rest = self.page(harness="codex", before=page["next"])
        self.assertEqual(["Build synthetic step 1."], [e["summary"] for e in rest["entries"]])

    def test_codex_activity_rejects_a_rewrite_with_growth_after_scanning(self) -> None:
        module = importlib.import_module("compass_runtime.record_pages")
        scan = module._scan
        self.write([self.record(n, harness="codex") for n in (1, 2)])
        self.config = dataclasses.replace(self.config, record_page_chunk_bytes=32)
        first_message = self.path.read_bytes().index(b"Build")

        def rewrite_after_scan(*args: Any, **kwargs: Any) -> None:
            scan(*args, **kwargs)
            with self.path.open("r+b") as handle:
                handle.seek(first_message)
                handle.write(b"Check")
                handle.seek(0, os.SEEK_END)
                handle.write(b'{"type":"event_msg","payload":{"type":"token_count"}}\n')

        with mock.patch.object(module, "_scan", side_effect=rewrite_after_scan):
            page = self.page(harness="codex")
        self.assertEqual("stale", page["state"])
        self.assertEqual([], page["entries"])

    def test_codex_activity_rereads_the_newest_title_after_a_rewrite_with_growth(self) -> None:
        module = importlib.import_module("compass_runtime.record_pages")
        scan = module._scan
        self.write([self.record(n, harness="codex") for n in (1, 2)])
        self.config = dataclasses.replace(self.config, record_page_chunk_bytes=64)
        newest_title = self.path.read_bytes().rindex(b"Build")

        def rewrite_after_scan(*args: Any, **kwargs: Any) -> None:
            scan(*args, **kwargs)
            with self.path.open("r+b") as handle:
                handle.seek(newest_title)
                handle.write(b"Check")
                handle.seek(0, os.SEEK_END)
                handle.write(b'{"type":"event_msg","payload":{"type":"token_count"}}\n')

        with mock.patch.object(module, "_scan", side_effect=rewrite_after_scan):
            page = self.page(harness="codex")
        self.assertEqual("stale", page["state"])
        self.assertEqual([], page["entries"])

    @unittest.skipIf(os.name == "nt", "Windows can deny replacement of an open file")
    def test_codex_activity_rejects_a_rollout_replaced_after_scanning(self) -> None:
        module = importlib.import_module("compass_runtime.record_pages")
        scan = module._scan
        replacement = self.path.with_suffix(".new")
        target = self.path

        def replace_after_scan(*args: Any, **kwargs: Any) -> None:
            scan(*args, **kwargs)
            replacement.replace(target)

        for linked in (False, True):
            with self.subTest(linked=linked):
                self.write([self.record(1, harness="codex")])
                replacement.write_bytes(self.path.read_bytes() + b"\n")
                if linked:
                    target = self.path.with_suffix(".target")
                    self.path.rename(target)
                    self.path.symlink_to(target.name)
                with mock.patch.object(module, "_scan", side_effect=replace_after_scan):
                    page = self.page(harness="codex")
                self.assertEqual("stale", page["state"])
                self.assertEqual([], page["entries"])

    def test_a_reader_does_not_treat_a_partial_last_line_as_a_complete_entry(self) -> None:
        self.write([self.record(1)])
        with self.path.open("ab") as handle:
            handle.write(b'{"type":"user","message":')
        page = self.page()
        self.assertEqual(1, len(page["entries"]))
        self.assertTrue(page["reached_start"])

    @unittest.skip("flaky: skipped until fixed, see docs/flaky-tests.md")
    def test_a_reader_can_continue_after_the_clock_budget(self) -> None:
        self.write([self.record(n) for n in range(8)])
        with mock.patch("compass_runtime.record_pages.time.monotonic", side_effect=[0.0, 6.0]):
            page = self.page()
        self.assertFalse(page["reached_start"])
        self.assertEqual("time", page["bound"])
        self.assertIsNotNone(page["next"])
        self.assertEqual(0, page["scanned_bytes"])
        self.assertEqual(8, len(self.page(before=page["next"])["entries"]))

    def test_a_reader_keeps_the_copied_correction_flag_after_page_projection(self) -> None:
        self.write([self.record(1)])
        page = self.page()
        fact_id = page["entries"][0]["fact_id"]
        marked = copied_corrections.mark(
            {"semantic": {"facts": page["entries"]}},
            [
                {
                    "harness": "claude",
                    "sid": "root",
                    reading_records.COPIED_PROMPTS: [{"fact_id": fact_id}],
                }
            ],
        )
        self.assertTrue(message_events.for_page(marked)["semantic"]["facts"][0]["copied"])

    def test_a_reader_gets_pages_only_for_a_bounded_known_project_session(self) -> None:
        self.write([self.record(n) for n in range(60)])
        server = make_server()
        self.addCleanup(server.server_close)
        row: dict[str, Any] = {
            "harness": "claude",
            "sid": "root",
            "project": "example",
            "project_key": "git:example",
        }
        event = message_events._instruction_event(self.config, self.record(59), "claude", "root")
        assert event is not None
        fact = semantic_facts._semantic_fact_from_event(event, "steer", "user_message", "")
        row[reading_records.COPIED_PROMPTS] = [{"fact_id": fact["fact_id"]}]
        server.application.collect_json = lambda **_: (1, json.dumps({"sessions": [row]}).encode())
        thread = threading.Thread(target=poll_fast(server), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)

        def request(query: str, **headers: str) -> tuple[int, Any]:
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=30)
            connection.request("GET", "/api/session-record" + query, headers=headers)
            response = connection.getresponse()
            body = response.read()
            connection.close()
            return response.status, json.loads(body) if response.status == 200 else None

        with mock.patch(
            "compass_runtime.transcript_lookup.resolve_transcript", return_value=str(self.path)
        ):
            status, page = request("?project=git:example&session=claude:root")
            self.assertEqual(200, status)
            self.assertEqual(50, len(page["entries"]))
            self.assertTrue(page["entries"][0]["copied"])
            self.assertNotIn("reader_words", json.dumps(page))
            # Each message carries its fixed number: 60 messages, newest first, so 60 down to 11 here
            # and the older page picks up at 10 whatever was loaded before it (DRC-4897).
            self.assertEqual(list(range(60, 10, -1)), [e["ordinal"] for e in page["entries"]])
            older = request("?project=git:example&session=claude:root&before=" + page["next"])[1]
            self.assertEqual(list(range(10, 0, -1)), [e["ordinal"] for e in older["entries"]])
            for query in (
                "",
                "?project=example",
                "?project=example&session=bad",
                "?project=" + "x" * 2000 + "&session=claude:root",
            ):
                self.assertEqual(400, request(query)[0])
            self.assertEqual(
                403, request("?project=example&session=claude:root", Host="evil.example")[0]
            )
            self.assertEqual(
                "unavailable", request("?project=elsewhere&session=claude:root")[1]["state"]
            )
            self.assertEqual(
                1, len(request("?project=example&session=claude:root&limit=0")[1]["entries"])
            )
            self.assertEqual(
                50, len(request("?project=example&session=claude:root&limit=500")[1]["entries"])
            )
            self.assertEqual(
                1,
                len(
                    request("?project=example&session=claude:root&limit=-" + "9" * 100)[1][
                        "entries"
                    ]
                ),
            )
