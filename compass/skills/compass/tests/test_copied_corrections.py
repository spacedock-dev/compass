"""A copied correction coming back unedited is recognised as Compass's words (DRC-4678).

Item 9 of
[DEC-24](docs/design-reading-a-session.md#dec-24-your-intent-is-a-drafted-goal-and-a-checklist-and-a-correction-is-yours-to-copy),
built to the owner's rulings of 2026-09-28. The server records a digest of the exact text the
reader copied; a later Claude Code user message whose raw text has the same digest, under one
normalisation applied to both sides, is `derived`: not a person's evidence, not a later direction,
never adopted. The normalisation is what the live paste capture on Claude Code 2.1.283 measured
the input box doing to a paste: CRLF and CR become LF, a tab becomes four spaces, and a short
paste loses its trailing whitespace.

Every text here is placeholder prose.
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import http.client
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

from compass_runtime import aggregate, drift_view, http_api, observer, project_context
from compass_runtime import annotations as annotation_store
from compass_runtime import copied_corrections as copies
from compass_runtime import io as runtime_io
from compass_runtime import reading as runtime_reading
from compass_runtime import sessions as runtime_sessions
from compass_runtime.config import build_runtime_config
from compass_runtime.state import build_runtime_state

from .support import make_server, serve_until_closed
from .test_annotations_shared_home import _HOLD_LOCK
from .test_claude_checks import SHORT, START, Transcript
from .test_history import isolated_environment, no_instance, run_one_shot_cli

FIRST = "Add retry with backoff to the webhook handler."
NOW = START.timestamp() + 3600

# What the reader copied from Compass's box: over 112 characters, three lines, a tab, CRLF line
# ends and trailing whitespace, which is what a clipboard can hand back.
COPIED = (
    "Steer back to your intent: ship the placeholder parser and nothing else.\r\n"
    "\tLine 1 is not shown yet: the parser tests at #3 failed at 14:02.\r\n"
    "Keep the lexer as it is, and rerun the parser tests before anything else.  \n"
)
# What Claude Code 2.1.283 stored for that paste (paste4678, cases 2, 3 and 7): LF line ends, the
# tab as exactly four spaces, the trailing whitespace of a short paste gone.
STORED = (
    "Steer back to your intent: ship the placeholder parser and nothing else.\n"
    "    Line 1 is not shown yet: the parser tests at #3 failed at 14:02.\n"
    "Keep the lexer as it is, and rerun the parser tests before anything else."
)
OWN = "Actually, rename the placeholder lexer before the parser tests run again."


def _row(**extra: Any) -> dict[str, Any]:
    row: dict[str, Any] = dict(runtime_sessions.base_session("claude", SHORT, "billing"))
    row.update(
        {
            "project": "billing",
            "state": "working",
            "active": True,
            "last_activity": NOW,
            "first_prompt": FIRST,
            "first_prompt_at": START.timestamp() + 5,
        }
    )
    row.update(extra)
    return row


def _paste(session: Transcript, text: str) -> float:
    """A user record whose content is the plain string Claude Code writes for a paste."""
    row = session._entry("user", [])
    row["message"]["content"] = text
    return START.timestamp() + session.seconds


class NormalisationTest(unittest.TestCase):
    """The owner's rule, applied to both sides before hashing."""

    def test_the_capture_cases_digest_alike(self) -> None:
        self.assertEqual(copies.digest(COPIED), copies.digest(STORED))

    def test_each_rewrite_the_input_box_makes_is_undone(self) -> None:
        cases = (
            ("CRLF", "first\r\nsecond", "first\nsecond"),
            ("lone CR", "first\rsecond", "first\nsecond"),
            ("tab", "stands\tagainst", "stands    against"),
            ("trailing whitespace", "short paste  \t\n\n", "short paste"),
            ("leading whitespace", "\n  indented", "indented"),
        )
        for label, pasted, stored in cases:
            with self.subTest(case=label):
                self.assertEqual(copies.digest(pasted), copies.digest(stored))

    def test_an_edit_is_a_different_digest(self) -> None:
        self.assertNotEqual(copies.digest(STORED), copies.digest(STORED + " now"))
        self.assertNotEqual(copies.digest(STORED), copies.digest(STORED.replace("14:02", "14:03")))
        # A tab is four spaces, not one: a fixed width, as the capture measured.
        self.assertNotEqual(copies.digest("a\tb"), copies.digest("a b"))


class _Store(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        cwd = self.root / "work" / "billing"
        cwd.mkdir(parents=True)
        self.path = self.root / "claude" / "projects" / "-work-billing" / f"{SHORT}-full.jsonl"
        self.config = build_runtime_config(
            environ={"HOME": str(self.root), "COMPASS_HOME": str(self.root / "state")},
            platform_name="linux",
            os_name="posix",
            launcher_path=self.root / "server.py",
            store_root_overrides={"claude.projects": str(self.root / "claude" / "projects")},
        )
        self.state = build_runtime_state(self.config, started=NOW)
        patcher = mock.patch.object(observer.CodexGoalModel, "__call__", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.session = Transcript(cwd)
        self.session.prompt(FIRST)
        self.session.bash("pytest", "5 passed")
        self.session.save(self.path)

    def position(self) -> copies.Position:
        position = copies.transcript_position(self.config, self.state, "claude", SHORT)
        assert position is not None
        return position

    def ledger(self) -> dict[tuple[str, str], copies.Held]:
        held = copies.load(self.config)
        assert held is not None
        return held

    def register(self, text: str = COPIED, *, now: float, sid: str = SHORT) -> str:
        return copies.register(self.config, "claude", sid, text, now=now, position=self.position())

    def append_prompt(self, text: str) -> float:
        at = _paste(self.session, text)
        with self.path.open("ab") as stream:
            stream.write(json.dumps(self.session.rows[-1]).encode() + b"\n")
        return at

    def append_progress(self) -> None:
        with self.path.open("ab") as stream:
            stream.write(b'{"type":"progress"}\n')

    def facts(self) -> list[dict[str, Any]]:
        context = project_context.collect(
            self.config, self.state, [_row()], "billing", now=NOW, focus=("claude", SHORT)
        )
        return list(context["semantic"]["facts"])

    def user_facts(self) -> list[dict[str, Any]]:
        return [fact for fact in self.facts() if fact.get("type") == "user_message"]

    def matched(self) -> tuple[dict[str, Any], ...]:
        found = copies.matched(self.config, self.state, "claude", SHORT)
        assert found is not None
        return found


class CopyStoreTest(_Store):
    def test_a_full_9700_character_correction_is_accepted(self) -> None:
        for char in ("x", "界", "😀"):
            with self.subTest(char=char):
                self.assertTrue(self.register(char * 9700, now=100.0))

    def test_a_copy_is_stored_once_and_a_second_registration_changes_nothing(self) -> None:
        self.assertEqual(copies.OUTCOME_STORED, self.register(now=100.0))
        self.assertEqual(copies.OUTCOME_UNCHANGED, self.register(now=200.0))
        held = self.ledger()[("claude", SHORT)].copies
        self.assertEqual(1, len(held))
        # The first copy's time stands: a second registration cannot move where it matches from.
        self.assertEqual(100.0, held[0]["copied_at"])
        self.assertEqual(copies.digest(COPIED), held[0]["digest"])

    def test_eight_digests_per_session_and_the_oldest_goes(self) -> None:
        for n in range(10):
            self.register(f"Correction number {n} for the placeholder parser.", now=100.0 + n)
        held = self.ledger()[("claude", SHORT)].copies
        self.assertEqual(copies.COPIES_PER_SESSION, len(held))
        self.assertEqual(8, copies.COPIES_PER_SESSION)
        self.assertEqual([102.0 + n for n in range(8)], [copy["copied_at"] for copy in held])
        on_disk = json.loads(Path(copies.store_path(self.config)).read_text(encoding="utf-8"))
        self.assertEqual(8, len(on_disk["entries"][0]["copies"]))

    def test_the_store_holds_digests_only_and_is_owner_only(self) -> None:
        self.register(now=100.0)
        path = Path(copies.store_path(self.config))
        raw = path.read_text(encoding="utf-8")
        self.assertNotIn("placeholder parser", raw)
        self.assertNotIn("Steer back", raw)
        if sys.platform != "win32":
            self.assertEqual(0o600, stat.S_IMODE(os.stat(path).st_mode))

    def test_recopy_before_refresh_replaces_a_rewritten_boundary(self) -> None:
        self.assertEqual(copies.OUTCOME_STORED, self.register(now=NOW))
        before = self.path.read_bytes()
        self.path.write_bytes(before.replace(b"5 passed", b"5 failed", 1))
        self.assertEqual(copies.OUTCOME_STORED, self.register(now=NOW + 1))
        at = self.append_prompt(STORED)
        self.assertEqual([at], [match["at"] for match in self.matched()])

    def test_recopy_after_the_paste_keeps_the_valid_earliest_boundary(self) -> None:
        self.assertEqual(copies.OUTCOME_STORED, self.register(now=NOW))
        at = self.append_prompt(STORED)
        self.assertEqual(copies.OUTCOME_UNCHANGED, self.register(now=NOW + 1))
        self.assertEqual([at], [match["at"] for match in self.matched()])

    def test_rewrite_between_the_boundary_stat_and_read_declines_the_copy(self) -> None:
        self.append_prompt(STORED)
        before = self.path.read_bytes()
        real = os.fstat

        def rewrite(fd: int) -> os.stat_result:
            info = real(fd)
            self.path.write_bytes(b" " * len(before) + b"\n" + before)
            return info

        local_os = mock.Mock(wraps=os)
        local_os.fstat.side_effect = lambda fd: (
            rewrite(fd) if local_os.fstat.call_count == 1 else real(fd)
        )
        with mock.patch.object(copies, "os", local_os):
            position = copies.transcript_position(self.config, self.state, "claude", SHORT)
        self.assertEqual(
            copies.OUTCOME_REFUSED,
            copies.register(self.config, "claude", SHORT, COPIED, now=NOW, position=position),
        )
        self.assertEqual((), self.matched())

    def test_replacing_the_path_during_capture_declines_the_copy(self) -> None:
        before = self.path.read_bytes()
        original = copies._claude_user_record

        def replace(raw: bytes) -> bool:
            changed = self.path.with_suffix(".new")
            changed.write_bytes(before)
            changed.replace(self.path)
            return original(raw)

        local_os = mock.Mock(wraps=os)
        # The old descriptor can still report its original stamp after a path replacement.
        local_os.fstat.return_value = self.path.stat()
        with (
            mock.patch.object(copies, "os", local_os),
            mock.patch.object(copies, "_claude_user_record", side_effect=replace),
        ):
            self.assertIsNone(copies.transcript_position(self.config, self.state, "claude", SHORT))

    def test_capture_does_not_anchor_an_incomplete_user_record(self) -> None:
        original = self.position()
        self.append_prompt(OWN)
        self.path.write_bytes(self.path.read_bytes()[:-1])
        self.assertEqual(original.last_user, self.position().last_user)

    def test_what_cannot_be_a_copied_correction_is_refused_and_writes_nothing(self) -> None:
        cases: tuple[tuple[str, Any, str], ...] = (
            ("empty", "   \n\t ", "claude"),
            ("not a string", ["x"], "claude"),
            ("over 2,000 characters", "x" * (copies.CORRECTION_CAP_CHARS + 1), "claude"),
            ("a harness whose messages are not read", COPIED, "codex"),
        )
        for label, text, harness in cases:
            with self.subTest(case=label):
                self.assertEqual(
                    copies.OUTCOME_REFUSED,
                    copies.register(
                        self.config, harness, SHORT, text, now=100.0, position=self.position()
                    ),
                )
        self.assertEqual(
            copies.OUTCOME_REFUSED,
            copies.register(self.config, "claude", SHORT, COPIED, now=100.0, position=None),
        )
        self.assertFalse(os.path.lexists(copies.store_path(self.config)))
        self.assertEqual(
            copies.OUTCOME_STORED,
            self.register("x" * copies.CORRECTION_CAP_CHARS, now=100.0),
        )

    def test_nothing_is_stored_with_annotations_off(self) -> None:
        self.config = dataclasses.replace(self.config, annotations_enabled=False)
        self.assertEqual(copies.OUTCOME_REFUSED, self.register(now=100.0))
        self.assertFalse(os.path.lexists(copies.store_path(self.config)))

    def test_the_store_keeps_the_sessions_copied_from_most_recently(self) -> None:
        self.config = dataclasses.replace(self.config, annotation_max_sessions=2)
        for n, sid in enumerate(("first", "second", "third")):
            copies.register(
                self.config, "claude", sid, COPIED, now=100.0 + n, position=self.position()
            )
        self.assertEqual({("claude", "second"), ("claude", "third")}, set(self.ledger()))

    def test_a_copy_waits_for_another_dashboards_lock_and_stores_nothing_without_it(self) -> None:
        lock = copies.store_path(self.config) + ".lock"
        os.makedirs(os.path.dirname(lock), exist_ok=True)
        holder = subprocess.Popen(
            [sys.executable, "-c", _HOLD_LOCK, str(Path(copies.__file__).parents[1]), lock, "hold"],
            stdout=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(holder.wait, 10)
        self.addCleanup(holder.kill)
        assert holder.stdout is not None
        self.assertEqual(runtime_io.LOCK_HELD, holder.stdout.readline().strip())
        with mock.patch.object(copies, "_LOCK_WAIT_SECONDS", 0.2):
            self.assertEqual(copies.OUTCOME_UNWRITABLE, self.register(now=100.0))
        self.assertFalse(os.path.lexists(copies.store_path(self.config)))

    def test_the_store_at_its_full_bound_reads_back_whole(self) -> None:
        # Every value at its widest: a sid at the key cap, times with every digit a float prints,
        # and the largest inode and offset a 64-bit stat gives.
        sessions = self.config.annotation_max_sessions
        moment = 1790000000.1234567
        held = {
            ("claude", f"{n:0{copies._KEY_CAP_CHARS}d}"): copies.Held(
                tuple(
                    {
                        "digest": f"{n:032x}{c:032x}",
                        "copied_at": moment + c,
                        "ino": 2**64 - 1,
                        "offset": 2**63 - 1,
                        "folded": "d" * 64,
                        "boundary": {"device": 2**64 - 1, "end": 2**63 - 1, "prefix": "e" * 64},
                        "last_user": (2**63 - 2, "f" * 64),
                    }
                    for c in range(copies.COPIES_PER_SESSION)
                ),
                tuple(
                    {"fact_id": f"fact:{n:08x}{m:08x}", "at": moment + m, "copied_at": moment + m}
                    for m in range(copies.MATCHES_PER_SESSION)
                ),
            )
            for n in range(sessions)
        }
        self.assertEqual(copies.OUTCOME_STORED, copies._write(self.config, held, print))
        size = os.path.getsize(copies.store_path(self.config))
        # A quarter of the cap spare for future fields.
        self.assertLess(size, copies._READ_CAP_BYTES * 3 // 4)
        loaded = self.ledger()
        self.assertEqual(sessions, len(loaded))
        self.assertEqual(held, loaded)

    def test_forget_deletes_the_store(self) -> None:
        self.assertFalse(copies.forget(self.config))
        self.register(now=100.0)
        self.assertTrue(copies.forget(self.config))
        self.assertEqual({}, copies.load(self.config))


class MatchingTest(_Store):
    def test_malformed_ledger_entries_are_unavailable(self) -> None:
        self.register(now=NOW)
        path = Path(copies.store_path(self.config))
        data = json.loads(path.read_bytes())
        entry = data["entries"][0]
        for damaged in (
            {**data, "v": 2},
            {**data, "entries": [None]},
            {**data, "entries": [{**entry, "sid": ""}]},
            {**data, "entries": [{**entry, "copies": None}]},
            {**data, "entries": [{**entry, "matches": None}]},
            {**data, "entries": [{**entry, "copies": [None]}]},
            {**data, "entries": [{**entry, "matches": [None]}]},
            {**data, "entries": [entry, entry]},
        ):
            with self.subTest(damaged=damaged):
                path.write_text(json.dumps(damaged), encoding="utf-8")
                self.assertIsNone(copies.load(self.config))
        raw = json.dumps(data).encode()
        path.write_bytes(raw + b" " * (copies._READ_CAP_BYTES + 1 - len(raw)))
        self.assertIsNone(copies.load(self.config))

    def test_a_damaged_boundary_is_not_a_legacy_copy(self) -> None:
        self.register(now=NOW)
        path = Path(copies.store_path(self.config))
        saved = json.loads(path.read_bytes())
        entry = saved["entries"][0]
        original = entry["copies"][0]
        for damaged in (
            {**original, "boundary": {**original["boundary"], "end": original["offset"] + 1}},
            {key: value for key, value in original.items() if key != "last_user"},
            {**original, "last_user": [original["offset"] + 1, "a" * 64]},
        ):
            with self.subTest(damaged=damaged):
                entry["copies"] = [damaged]
                path.write_text(json.dumps(saved), encoding="utf-8")
                self.assertIsNone(copies.load(self.config))

    def test_a_changed_waiting_digest_invalidates_the_scan_cache(self) -> None:
        self.register(OWN, now=NOW)
        at = self.append_prompt(STORED)
        self.assertEqual((), self.matched())
        path = Path(copies.store_path(self.config))
        saved = json.loads(path.read_bytes())
        stored = saved["entries"][0]["copies"][0]
        stored.update(digest=copies.digest(COPIED), folded=copies.folded_digest(COPIED))
        path.write_text(json.dumps(saved), encoding="utf-8")
        self.assertEqual([at], [match["at"] for match in self.matched()])

    def test_incomplete_anchor_cannot_prove_a_copy_even_with_the_right_digest(self) -> None:
        self.append_prompt(OWN)
        content = self.path.read_bytes()[:-1]
        self.path.write_bytes(content)
        pos = self.position()
        anchor_at = content.rfind(b"\n") + 1
        false_anchor = (anchor_at, hashlib.sha256(content[anchor_at:]).hexdigest())
        copies.register(
            self.config,
            "claude",
            SHORT,
            COPIED,
            now=NOW,
            position=pos._replace(last_user=false_anchor),
        )
        self.append_progress()
        at = self.append_prompt(STORED)
        self.assertNotIn(at, [match["at"] for match in self.matched()])

    def test_nonmatching_appends_read_only_new_bytes(self) -> None:
        padding = b'{"type":"progress","data":"' + b"x" * (1 << 20) + b'"}\n'
        with self.path.open("ab") as stream:
            stream.write(padding)
        self.register(now=NOW)
        with self.path.open("ab") as stream:
            stream.write(padding)
        self.assertEqual((), self.matched())
        with (
            mock.patch.object(copies, "_prefixes", wraps=copies._prefixes) as proof,
            mock.patch.object(copies, "_scan", wraps=copies._scan) as scan,
        ):
            for _ in range(3):
                self.append_progress()
                self.assertEqual((), self.matched())
            proof.assert_not_called()
        self.assertLess(sum(call.args[4] - call.args[3] for call in scan.call_args_list), 1000)
        self.assertTrue(self.ledger()[("claude", SHORT)].copies)
        self.path.write_bytes(self.path.read_bytes().replace(b"5 passed", b"5 failed", 1))
        at = self.append_prompt(STORED)
        self.assertNotIn(at, [match["at"] for match in self.matched()])
        self.assertNotIn(("claude", SHORT), self.ledger())

    def test_same_size_edit_invalidates_a_warm_copy_with_its_anchor_unchanged(self) -> None:
        before = self.path.read_bytes()
        edited = before.replace(b"5 passed", b"5 failed", 1)
        self.assertNotEqual(before, edited)
        original = self.path.stat()
        self.register(now=NOW)
        self.assertEqual((), self.matched())
        self.path.write_bytes(edited)
        os.utime(self.path, ns=(original.st_atime_ns, original.st_mtime_ns))
        current = self.path.stat()
        self.assertEqual(
            (original.st_ino, original.st_size, original.st_mtime_ns),
            (current.st_ino, current.st_size, current.st_mtime_ns),
        )
        self.assertEqual((), self.matched())
        self.append_prompt(STORED)
        self.assertEqual((), self.matched())
        self.assertNotIn(("claude", SHORT), self.ledger())

    def test_an_inconsistent_anchor_with_a_valid_prefix_cannot_mark_the_paste(self) -> None:
        self.register(now=NOW)
        self.assertEqual((), self.matched())
        path = Path(copies.store_path(self.config))
        stored = json.loads(path.read_text(encoding="utf-8"))
        stored["entries"][0]["copies"][0]["last_user"][1] = "f" * 64
        path.write_text(json.dumps(stored), encoding="utf-8")
        self.append_prompt(STORED)
        self.assertEqual((), self.matched())
        self.assertNotIn(("claude", SHORT), self.ledger())

    def test_copy_proof_requires_both_parts_of_the_file_identity(self) -> None:
        position = self.position()
        for changed in (
            position._replace(ino=position.ino + 1),
            position._replace(
                boundary={**position.boundary, "device": position.boundary["device"] + 1}
            ),
        ):
            with self.subTest(position=changed):
                self.assertEqual(
                    copies.OUTCOME_STORED,
                    copies.register(
                        self.config, "claude", SHORT, COPIED, now=NOW, position=changed
                    ),
                )
                self.assertEqual((), self.matched())
                self.assertNotIn(("claude", SHORT), self.ledger())

    def test_a_prefix_cut_short_expires_the_waiting_copy(self) -> None:
        self.register(now=NOW)
        original = self.path.read_bytes()
        self.path.write_bytes(original[:-1])
        self.assertEqual((), self.matched())
        self.assertNotIn(("claude", SHORT), self.ledger())
        _paste(self.session, STORED)
        self.session.save(self.path)
        self.assertEqual((), self.matched())

    def test_prefix_verification_reads_large_transcripts_in_bounded_chunks(self) -> None:
        with self.path.open("ab") as stream:
            stream.write(b" " * ((2 << 20) + 1) + b"\n")
        self.register(now=NOW)
        offset = self.path.stat().st_size
        at = self.append_prompt(STORED)
        prefix = copies._prefixes

        def bounded_prefix(handle: Any, ends: Any) -> Any:
            counted = mock.Mock(wraps=handle)
            result = prefix(counted, ends)
            sizes = [call.args[0] for call in counted.read.call_args_list]
            self.assertGreater(len(sizes), 1)
            self.assertTrue(all(0 < size <= 1 << 20 for size in sizes))
            self.assertEqual(offset, sum(sizes))
            counted.readline.assert_not_called()
            return result

        with mock.patch.object(copies, "_prefixes", side_effect=bounded_prefix) as checked:
            self.assertEqual([at], [match["at"] for match in self.matched()])
        checked.assert_called_once()

    def test_a_replaced_candidate_after_its_prefix_is_verified_is_not_recognised(self) -> None:
        self.register(now=NOW)
        self.append_prompt(STORED)
        proof = copies._copy_proof

        def replace_candidate(*args: Any) -> bool:
            valid = proof(*args)
            transcript = self.path.read_bytes()
            changed = transcript.replace(b"placeholder parser", b"replacement parser", 1)
            self.assertNotEqual(transcript, changed)
            self.assertEqual(len(transcript), len(changed))
            self.path.write_bytes(changed)
            return valid

        with mock.patch.object(copies, "_copy_proof", side_effect=replace_candidate):
            self.assertEqual((), self.matched())
        self.assertEqual((), self.matched())

    def test_a_paste_on_a_cache_hit_is_read_before_publishing_absence(self) -> None:
        self.register(now=NOW)
        self.assertEqual((), self.matched())
        local_os = mock.Mock(wraps=os)
        real = os.fstat
        pasted: list[float] = []

        def append_after_stat(fd: int) -> os.stat_result:
            info = real(fd)
            if not pasted:
                pasted.append(self.append_prompt(STORED))
            return info

        local_os.fstat.side_effect = append_after_stat
        with mock.patch.object(copies, "os", local_os):
            found = self.matched()
        self.assertEqual(1, len(pasted))
        self.assertEqual(pasted, [match["at"] for match in found])

    def test_a_rewrite_during_the_candidate_scan_withholds_the_match(self) -> None:
        self.register(now=NOW)
        _paste(self.session, STORED)
        self.session.save(self.path)
        original = self.path.read_bytes()
        scan = copies._messages

        def scan_then_rewrite(*args: Any) -> Any:
            messages = scan(*args)
            self.path.write_bytes(original.replace(b"5 passed", b"5 failed", 1))
            return messages

        with mock.patch.object(copies, "_messages", side_effect=scan_then_rewrite):
            self.assertEqual((), self.matched())
        self.assertEqual((), self.matched())

    def test_a_truncated_copy_ledger_is_unavailable_and_cannot_be_overwritten(self) -> None:
        self.register(now=NOW)
        path = Path(copies.store_path(self.config))
        truncated = path.read_bytes()[:-1]
        path.write_bytes(truncated)
        self.assertIsNone(copies.load(self.config))
        self.assertIsNone(copies.matched(self.config, self.state, "claude", SHORT))
        row = _row()
        copies.attach(self.config, self.state, [row])
        self.assertIsNone(row["copied_prompts"])
        self.assertEqual(copies.OUTCOME_UNWRITABLE, self.register(now=NOW + 1))
        self.assertEqual(truncated, path.read_bytes())

    def test_an_unreadable_copy_ledger_is_not_an_empty_store(self) -> None:
        self.register(now=NOW)
        original = runtime_io.open_regular
        path = copies.store_path(self.config)

        def denied(name: Any, **kwargs: Any) -> int:
            if os.fspath(name) == path:
                raise PermissionError(path)
            return original(name, **kwargs)

        with mock.patch.object(runtime_io, "open_regular", side_effect=denied):
            self.assertIsNone(copies.load(self.config))
            self.assertIsNone(copies.matched(self.config, self.state, "claude", SHORT))
            self.assertEqual(copies.OUTCOME_UNWRITABLE, self.register(now=NOW + 1))

    def test_a_claude_copy_waiting_without_a_prefix_proof_expires_on_update(self) -> None:
        initial = self.path.stat()
        legacy: copies.Copy = {
            "digest": copies.digest(COPIED),
            "folded": copies.folded_digest(COPIED),
            "copied_at": NOW - 1,
            "ino": initial.st_ino,
            "offset": initial.st_size,
        }
        path = Path(copies.store_path(self.config))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "v": 1,
                    "entries": [
                        {"harness": "claude", "sid": SHORT, "copies": [legacy], "matches": []}
                    ],
                }
            ),
            encoding="utf-8",
        )
        self.assertEqual((legacy,), self.ledger()[("claude", SHORT)].copies)
        _paste(self.session, STORED)
        with self.path.open("ab") as stream:
            stream.write(json.dumps(self.session.rows[-1]).encode() + b"\n")
        self.assertEqual((), self.matched())
        self.assertNotIn(("claude", SHORT), self.ledger())

    def test_refresh_does_not_reread_an_unchanged_transcript_prefix(self) -> None:
        self.register(now=NOW)
        row = _row()
        copies.attach(self.config, self.state, [row])
        with mock.patch.object(copies, "_scan", wraps=copies._scan) as scan:
            refreshed = _row()
            copies.attach(self.config, self.state, [refreshed])
            self.assertEqual(row["copied_prompts"], refreshed["copied_prompts"])
            scan.assert_not_called()

    def test_each_changed_stamp_field_invalidates_a_warm_transcript_cache(self) -> None:
        self.register(now=NOW)
        info = self.path.stat()
        for field in ("st_size", "st_mtime_ns", "st_ctime_ns"):
            with self.subTest(field=field):
                self.assertEqual((), self.matched())
                changed = SimpleNamespace(
                    st_dev=info.st_dev,
                    st_ino=info.st_ino,
                    st_size=info.st_size,
                    st_mtime_ns=info.st_mtime_ns,
                    st_ctime_ns=info.st_ctime_ns,
                )
                setattr(changed, field, getattr(info, field) + 1)
                local_os = mock.Mock(wraps=os)
                local_os.fstat.return_value = changed
                local_os.stat.return_value = changed
                with (
                    mock.patch.object(copies, "os", local_os),
                    mock.patch.object(copies, "_scan", wraps=copies._scan) as scan,
                ):
                    self.assertEqual((), self.matched())
                    scan.assert_called()

    def test_a_large_append_keeps_a_later_paste_in_the_opening_range(self) -> None:
        self.config = dataclasses.replace(self.config, direction_scan_max_bytes=2048)
        self.register(now=NOW)
        self.assertEqual((), self.matched())
        pasted_at = self.append_prompt(" ".join(STORED.split()))
        with self.path.open("ab") as stream:
            stream.write(b'{"type":"progress","data":"' + b"x" * 4096 + b'"}\n')
        self.assertEqual([pasted_at], [match["at"] for match in self.matched()])

    def test_claude_keeps_a_later_reflowed_match_after_an_unrelated_message(self) -> None:
        self.register(now=NOW)
        _paste(self.session, OWN)
        at = _paste(self.session, " ".join(STORED.split()))
        self.session.save(self.path)
        self.assertEqual([at], [match["at"] for match in self.matched()])

    def test_a_reader_restarting_a_long_session_does_not_adopt_a_copied_correction_from_the_opening_range(
        self,
    ) -> None:
        copied_position = self.position()
        copied_at = START.timestamp() + self.session.seconds + 1
        pasted_at = _paste(self.session, STORED)
        self.session.save(self.path)
        padding = json.dumps({"type": "progress", "data": "x" * (1024 * 1024)}).encode() + b"\n"
        for size in (40, 100):
            with self.subTest(size=size):
                self.session.save(self.path)
                copies.forget(self.config)
                copies.register(
                    self.config, "claude", SHORT, COPIED, now=copied_at, position=copied_position
                )
                with self.path.open("ab") as handle:
                    for _ in range(size):
                        handle.write(padding)
                restarted = build_runtime_state(self.config, started=NOW)
                matches = copies.matched(self.config, restarted, "claude", SHORT)
                assert matches is not None
                self.assertEqual([pasted_at], [entry["at"] for entry in matches])
                row = _row()
                copies.attach(self.config, restarted, [row])
                app = aggregate.Application(
                    self.config,
                    restarted,
                    (),
                    native_notifier=lambda _p: "",
                    popup_notifier=lambda _t, _b: None,
                    diagnostic_sink=lambda _m: None,
                    clock=lambda: NOW,
                )
                facts = http_api._prompt_facts(app, row, [])
                self.assertFalse(any(fact["at"] == pasted_at for fact in facts))

    """The collector half: each user message's digest from its raw text, before any clipping."""

    def test_an_exact_paste_after_the_copy_is_recognised_and_a_different_message_is_not(
        self,
    ) -> None:
        copied_at = START.timestamp() + self.session.seconds + 1
        self.register(now=copied_at)
        pasted_at = _paste(self.session, STORED)
        own_at = _paste(self.session, OWN)
        self.session.save(self.path)
        by_at = {float(fact["at"]): fact for fact in self.user_facts()}
        # The published summary is clipped at 112 characters; the digest was not.
        self.assertLessEqual(len(str(by_at[pasted_at]["summary"])), 112)
        self.assertGreater(len(STORED), 112)
        self.assertEqual(
            ({"fact_id": by_at[pasted_at]["fact_id"], "at": pasted_at},), self.matched()
        )
        self.assertNotIn(own_at, [entry["at"] for entry in self.matched()])

    def test_a_paste_before_the_copy_is_the_readers_own(self) -> None:
        _paste(self.session, STORED)
        self.session.save(self.path)
        self.register(now=START.timestamp() + self.session.seconds + 1)
        self.assertEqual((), self.matched())

    def test_a_digest_never_registered_matches_nothing(self) -> None:
        self.register("A different correction altogether.", now=START.timestamp())
        _paste(self.session, STORED)
        self.session.save(self.path)
        self.assertEqual((), self.matched())
        self.assertEqual((), copies.matched(self.config, self.state, "claude", "someone"))

    def test_a_digest_is_used_once_and_registering_it_again_matches_nothing_more(self) -> None:
        self.register(now=START.timestamp() + self.session.seconds + 1)
        first = _paste(self.session, STORED)
        self.session.save(self.path)
        self.assertEqual(copies.OUTCOME_UNCHANGED, self.register(now=first + 1))
        second = _paste(self.session, STORED)
        self.session.save(self.path)
        self.assertEqual([first], [entry["at"] for entry in self.matched()])
        self.assertNotIn(second, [entry["at"] for entry in self.matched()])

    def test_an_edited_paste_is_the_readers_own_words(self) -> None:
        self.register(now=START.timestamp() + self.session.seconds + 1)
        _paste(self.session, STORED + " now")
        _paste(self.session, "now.")
        self.session.save(self.path)
        self.assertEqual((), self.matched())

    def test_text_edited_in_compasss_box_before_copying_matches_what_was_copied(self) -> None:
        edited = COPIED.replace("rerun the parser tests", "rerun only the lexer tests")
        self.register(edited, now=START.timestamp() + self.session.seconds + 1)
        at = _paste(
            self.session, STORED.replace("rerun the parser tests", "rerun only the lexer tests")
        )
        self.session.save(self.path)
        self.assertEqual([at], [entry["at"] for entry in self.matched()])

    def test_a_long_paste_keeps_its_trailing_newlines_and_still_matches(self) -> None:
        # A collapsed paste keeps its own trailing whitespace (paste4678, case 9).
        self.register(now=START.timestamp() + self.session.seconds + 1)
        at = _paste(self.session, STORED + "\n\n")
        self.session.save(self.path)
        self.assertEqual([at], [entry["at"] for entry in self.matched()])

    def test_a_message_longer_than_the_bound_never_matches_its_prefix(self) -> None:
        text = "y" * copies.CORRECTION_CAP_CHARS
        self.register(text, now=START.timestamp() + self.session.seconds + 1)
        _paste(self.session, text + "z" * 9000)
        self.session.save(self.path)
        self.assertEqual((), self.matched())


class _App(_Store):
    now = NOW

    def app(self, **row: Any) -> aggregate.Application:
        def collect(
            config: Any, state: Any, now: float, window_hours: float, show_all: bool
        ) -> list[dict[str, Any]]:
            del config, state, now, window_hours, show_all
            return [_row(**row)]

        spec = aggregate.HarnessSpec(
            key="claude", label="Claude", discover=lambda *_: True, collect=collect
        )
        return aggregate.Application(
            self.config,
            self.state,
            (spec,),
            native_notifier=lambda _p: "",
            popup_notifier=lambda _t, _b: None,
            diagnostic_sink=lambda _m: None,
            clock=lambda: self.now,
        )

    def pasted(self) -> tuple[float, float]:
        self.register(now=START.timestamp() + self.session.seconds + 1)
        pasted_at = _paste(self.session, STORED)
        own_at = _paste(self.session, OWN)
        self.session.save(self.path)
        return pasted_at, own_at


class TreatedAsCompassAssistedTest(_App):
    """Adoption, rule 7 and DEC-16 read one mark, so the three stay one rule."""

    def test_the_row_publishes_the_recognised_message_and_every_row_carries_the_key(self) -> None:
        pasted_at, _ = self.pasted()
        rows = self.app().collect(show_all=True)["sessions"]
        self.assertEqual([pasted_at], [entry["at"] for entry in rows[0]["copied_prompts"]])
        self.assertEqual([], runtime_sessions.base_session("claude", "x", "p")["copied_prompts"])

    def test_the_facts_the_reading_reads_mark_it_derived_and_the_others_stay_yours(self) -> None:
        pasted_at, own_at = self.pasted()
        application = self.app()
        row = application.collect(show_all=True)["sessions"][0]
        facts = http_api._facts_of(http_api._session_context(application, row))
        authors = {
            float(fact["at"]): runtime_reading.author_of(fact)
            for fact in facts
            if fact.get("type") == "user_message"
        }
        self.assertEqual(runtime_reading.AUTHOR_DERIVED, authors[pasted_at])
        self.assertEqual(runtime_reading.AUTHOR_PERSON, authors[own_at])

    def test_the_window_for_typed_words_does_not_open_at_a_copied_correction(self) -> None:
        pasted_at, own_at = self.pasted()
        application = self.app()
        row = application.collect(show_all=True)["sessions"][0]
        facts = http_api._facts_of(http_api._session_context(application, row))
        # Saved between the paste and the reader's own message: the window opens at the reader's
        # previous message, never at the paste.
        start = runtime_reading.typed_window_start(facts, "claude", SHORT, pasted_at + 1)
        self.assertLess(start, pasted_at)
        self.assertEqual(own_at, runtime_reading.typed_window_start(facts, "claude", SHORT, NOW))

    def test_a_copied_correction_is_never_adopted_or_the_floor_for_a_later_direction(
        self,
    ) -> None:
        pasted_at, _ = self.pasted()
        latest = {"label": "asked", "text": STORED[:80], "at": pasted_at}
        row = self.app(first_prompt="", first_prompt_at=None, instruction=latest).collect(
            show_all=True
        )["sessions"][0]
        self.assertEqual(("", None), annotation_store.prompt_candidate(row, "latest-prompt"))
        self.assertIsNone(annotation_store.direction_floor(None, row))
        # The same row with nothing copied adopts the latest prompt as before.
        plain = {**row, "copied_prompts": []}
        self.assertEqual(
            (STORED[:80], pasted_at), annotation_store.prompt_candidate(plain, "latest-prompt")
        )


LINE = STORED.split("\n", maxsplit=1)[0]
# Enough later transcript to push a message out of the shortened tail these tests read.
BULK = "x" * 1500


class DurableRecognitionTest(_App):
    """A recognised message stays recognised: the tail moving on, a clock stepping back, or a
    paste the tail never held does not change what it was (DRC-4678 review, matching F1)."""

    def setUp(self) -> None:
        super().setUp()
        self.config = dataclasses.replace(self.config, tail_bytes=8192)

    def push_out_of_the_tail(self) -> None:
        for _ in range(20):
            self.session.bash("cat build.log", BULK)
        self.session.save(self.path)
        self.assertNotIn(LINE, "".join(runtime_io.read_tail(self.config, str(self.path))))

    def test_a_recognised_paste_pushed_past_the_tail_stays_recognised_and_is_never_adopted(
        self,
    ) -> None:
        self.register(now=START.timestamp() + self.session.seconds + 1)
        pasted_at = _paste(self.session, STORED)
        self.session.save(self.path)
        latest = {"label": "asked", "text": LINE, "at": pasted_at}
        app = self.app(first_prompt="", first_prompt_at=None, instruction=latest)
        before = app.collect(show_all=True)["sessions"][0]["copied_prompts"]
        self.assertEqual([pasted_at], [entry["at"] for entry in before])
        self.push_out_of_the_tail()
        self.state.snapshot.clear()
        row = app.collect(show_all=True)["sessions"][0]
        self.assertEqual(before, row["copied_prompts"])
        self.assertEqual(("", None), annotation_store.prompt_candidate(row, "latest-prompt"))
        self.assertIsNone(annotation_store.direction_floor(None, row))
        # Whatever still publishes the message, history included, publishes it as Compass's.
        fact = {
            "type": "user_message",
            "fact_id": before[0]["fact_id"],
            "at": pasted_at,
            "source_session": {"harness": "claude", "sid": SHORT},
        }
        marked = copies.mark({"semantic": {"facts": [fact]}}, [row])
        self.assertIs(True, marked["semantic"]["facts"][0].get("copied"))

    def test_a_paste_the_tail_never_held_is_recognised(self) -> None:
        self.register(now=START.timestamp() + self.session.seconds + 1)
        pasted_at = _paste(self.session, STORED)
        self.push_out_of_the_tail()
        self.assertEqual([pasted_at], [entry["at"] for entry in self.matched()])

    def test_same_inode_rewrite_does_not_move_an_earlier_reader_message_past_the_copy(self) -> None:
        own_at = _paste(self.session, STORED)
        self.session.save(self.path)
        boundary = self.path.stat()
        position = copies.transcript_position(self.config, self.state, "claude", SHORT)
        self.assertEqual(
            copies.OUTCOME_STORED,
            copies.register(self.config, "claude", SHORT, COPIED, now=NOW, position=position),
        )
        initial = self.path.read_bytes()
        padding = b" " * boundary.st_size + b"\n"
        self.path.write_bytes(padding + initial)
        self.assertEqual(boundary.st_ino, self.path.stat().st_ino)
        self.assertEqual((), self.matched())
        row = _row()
        copies.attach(self.config, self.state, [row])
        context = copies.mark({"semantic": {"facts": self.user_facts()}}, [row])
        earlier = next(fact for fact in context["semantic"]["facts"] if fact["at"] == own_at)
        self.assertEqual(runtime_reading.AUTHOR_PERSON, runtime_reading.author_of(earlier))
        self.assertEqual(copies.OUTCOME_STORED, self.register(now=NOW + 1))
        with self.path.open("ab") as handle:
            pasted_at = _paste(self.session, STORED)
            handle.write(json.dumps(self.session.rows[-1]).encode() + b"\n")
        self.assertEqual([pasted_at], [match["at"] for match in self.matched()])

    def test_a_clock_stepped_back_never_marks_a_message_written_before_the_copy(self) -> None:
        typed_at = _paste(self.session, STORED)
        self.session.save(self.path)
        # The copy's clock reads earlier than the message already in the transcript.
        self.register(now=typed_at - 600)
        self.assertEqual((), self.matched())

    def test_a_paste_after_the_copy_is_recognised_though_the_clock_stepped_back(self) -> None:
        self.register(now=START.timestamp() + 86400)
        pasted_at = _paste(self.session, STORED)
        self.session.save(self.path)
        self.assertEqual([pasted_at], [entry["at"] for entry in self.matched()])

    def test_dropping_the_oldest_waiting_copy_never_unmarks_a_recognised_message(self) -> None:
        self.register(now=START.timestamp() + self.session.seconds + 1)
        pasted_at = _paste(self.session, STORED)
        self.session.save(self.path)
        self.assertEqual([pasted_at], [entry["at"] for entry in self.matched()])
        for n in range(copies.COPIES_PER_SESSION):
            self.register(f"Probe number {n} for the placeholder parser.", now=NOW + n)
        self.assertEqual([pasted_at], [entry["at"] for entry in self.matched()])
        held = self.ledger()[("claude", SHORT)]
        self.assertEqual(copies.COPIES_PER_SESSION, len(held.copies))
        self.assertEqual([pasted_at], [match["at"] for match in held.matches])

    def test_recognised_messages_are_bounded_per_session_and_the_oldest_goes(self) -> None:
        self.assertEqual(32, copies.MATCHES_PER_SESSION)
        pasted: list[float] = []
        for n in range(copies.MATCHES_PER_SESSION + 1):
            text = f"Correction {n}: rerun the placeholder parser tests."
            self.register(text, now=START.timestamp() + self.session.seconds + 1)
            pasted.append(_paste(self.session, text))
            self.session.save(self.path)
            self.matched()
        self.assertEqual(pasted[1:], [entry["at"] for entry in self.matched()])
        on_disk = json.loads(Path(copies.store_path(self.config)).read_text(encoding="utf-8"))
        self.assertEqual(copies.MATCHES_PER_SESSION, len(on_disk["entries"][0]["matches"]))
        self.assertNotIn("rerun the placeholder", json.dumps(on_disk))


class AdoptionByFactIdTest(_App):
    """Adoption refuses the copied message itself, never a typed one that shares its time
    (DRC-4678 review, Codex 1)."""

    def shared_moment(self) -> tuple[float, float]:
        self.register(now=START.timestamp() + self.session.seconds + 1)
        pasted_at = _paste(self.session, STORED)
        self.session.seconds -= 5
        own_at = _paste(self.session, OWN)
        self.session.save(self.path)
        self.assertEqual(pasted_at, own_at)
        return pasted_at, own_at

    def row(self, text: str, at: float) -> dict[str, Any]:
        latest = {"label": "asked", "text": text, "at": at}
        app = self.app(first_prompt="", first_prompt_at=None, instruction=latest)
        row: dict[str, Any] = app.collect(show_all=True)["sessions"][0]
        return row

    def test_growth_during_recognition_keeps_a_match_without_relabelling_own_words(self) -> None:
        pasted_at, own_at = self.shared_moment()
        scan = copies._messages

        def scan_then_append(*args: Any, **kwargs: Any) -> Any:
            messages = scan(*args, **kwargs)
            self.append_progress()
            return messages

        with mock.patch.object(copies, "_messages", side_effect=scan_then_append):
            for _ in range(2):
                row = self.row(OWN, own_at)
                self.assertEqual([pasted_at], [entry["at"] for entry in row["copied_prompts"]])
                self.assertEqual([], row["copied_prompts"][0]["quoted_as"])
                self.assertEqual(
                    (OWN, own_at), annotation_store.prompt_candidate(row, "latest-prompt")
                )

    def test_a_typed_prompt_sharing_a_pasted_corrections_time_is_still_adoptable(self) -> None:
        pasted_at, own_at = self.shared_moment()
        row = self.row(OWN, own_at)
        self.assertEqual([pasted_at], [entry["at"] for entry in row["copied_prompts"]])
        self.assertEqual([], row["copied_prompts"][0]["quoted_as"])
        self.assertEqual((OWN, own_at), annotation_store.prompt_candidate(row, "latest-prompt"))

    def test_the_pasted_correction_at_that_time_is_still_refused(self) -> None:
        pasted_at, _ = self.shared_moment()
        row = self.row(LINE, pasted_at)
        self.assertEqual(["instruction"], row["copied_prompts"][0]["quoted_as"])
        self.assertEqual(("", None), annotation_store.prompt_candidate(row, "latest-prompt"))

    def test_a_line_no_message_explains_falls_back_to_refusing_by_time(self) -> None:
        pasted_at, _ = self.shared_moment()
        row = self.row("A line no message in the transcript renders to.", pasted_at)
        self.assertEqual(("", None), annotation_store.prompt_candidate(row, "latest-prompt"))


class FirstPromptTest(_App):
    """The first-prompt arm is reachable only where the transcript held no user message when the
    copy was made; there, a pasted first prompt is refused as the latest one is."""

    def test_a_pasted_first_prompt_is_never_adopted(self) -> None:
        self.session = Transcript(self.root / "work" / "billing")
        self.path.write_bytes(b"")
        self.register(now=START.timestamp())
        pasted_at = _paste(self.session, STORED)
        self.session.save(self.path)
        row = self.app(first_prompt=LINE, first_prompt_at=pasted_at).collect(show_all=True)[
            "sessions"
        ][0]
        self.assertEqual(["first_prompt"], row["copied_prompts"][0]["quoted_as"])
        self.assertEqual(("", None), annotation_store.prompt_candidate(row, "first-prompt"))
        plain = {**row, "copied_prompts": []}
        self.assertEqual(
            (LINE, pasted_at), annotation_store.prompt_candidate(plain, "first-prompt")
        )


class MarkTest(unittest.TestCase):
    def test_marking_one_session_never_marks_another(self) -> None:
        def fact(sid: str) -> dict[str, Any]:
            return {
                "type": "user_message",
                "fact_id": "fact:0123456789abcdef",
                "source_session": {"harness": "claude", "sid": sid},
            }

        copied = [{"fact_id": "fact:0123456789abcdef", "at": 1.0}]
        rows: list[dict[str, Any]] = [
            {"harness": "claude", "sid": "one", "copied_prompts": copied},
            {"harness": "claude", "sid": "two", "copied_prompts": []},
        ]
        marked = copies.mark({"semantic": {"facts": [fact("one"), fact("two")]}}, rows)
        flags = [item.get("copied") for item in marked["semantic"]["facts"]]
        self.assertEqual([True, None], flags)


class CopiedRouteTest(_App):
    """`POST /api/correction/copied` over a real socket."""

    ROUTE = "/api/correction/copied"

    @contextlib.contextmanager
    def serving(self) -> Any:
        httpd = make_server(application=self.app())
        thread = serve_until_closed(httpd)
        try:
            yield httpd.server_port
        finally:
            httpd.shutdown()
            thread.join(timeout=5)

    @staticmethod
    def post(
        port: int,
        payload: Any,
        *,
        headers: dict[str, str] | None = None,
        declared: str | None = None,
        path: str = ROUTE,
    ) -> tuple[int, dict[str, Any]]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            if declared is None:
                conn.request(
                    "POST",
                    path,
                    body=json.dumps(payload).encode(),
                    headers={"Content-Type": "application/json", **(headers or {})},
                )
            else:
                conn.putrequest("POST", path)
                conn.putheader("Content-Length", declared)
                conn.endheaders()
            response = conn.getresponse()
            body = response.read()
        finally:
            conn.close()
        try:
            return response.status, json.loads(body)
        except ValueError:
            return response.status, {}

    def body(self, **over: Any) -> dict[str, Any]:
        return {"harness": "claude", "sid": SHORT, "text": COPIED, **over}

    def test_appending_during_annotation_cannot_save_a_paste(self) -> None:
        self.register(now=NOW - 1)
        path = Path(copies.store_path(self.config))
        waiting = path.read_bytes()
        at = self.append_prompt(STORED)
        fact_id = next(f["fact_id"] for f in self.user_facts() if f["at"] == at)
        app = self.app(instruction={"label": "asked", "text": LINE, "at": at})
        scan = copies._messages

        def scan_then_append(*args: Any, **kwargs: Any) -> Any:
            messages = scan(*args, **kwargs)
            self.append_progress()
            return messages

        with (
            mock.patch.object(self, "app", return_value=app),
            self.serving() as port,
            mock.patch.object(copies, "_messages", side_effect=scan_then_append),
        ):
            target = {"harness": "claude", "sid": SHORT, "expected_revision": 0}
            for fields in (
                {"adopt": "latest-prompt", "expected_prompt": LINE, "expected_prompt_at": at},
                {
                    "adopt": "chosen-prompt",
                    "prompt_fact": fact_id,
                    "expected_prompt": STORED,
                    "expected_prompt_at": at,
                },
            ):
                with self.subTest(fields=fields):
                    path.write_bytes(waiting)
                    _, body = self.post(port, {**target, **fields}, path="/api/annotate")
                    self.assertEqual("refused", body["outcome"])

    def test_a_paste_after_a_warm_board_cannot_be_saved_as_an_outcome(self) -> None:
        self.register(now=NOW - 1)
        self.assertEqual(
            "stored",
            annotation_store.annotate(
                self.config,
                self.state,
                "claude",
                SHORT,
                goal="Finish the lexer",
                now=START.timestamp(),
            ),
        )
        app = self.app()
        app.collect_json(show_all=False)
        at = self.append_prompt(STORED)
        fact_id = next(f["fact_id"] for f in self.user_facts() if f["at"] == at)
        scan = copies._messages

        def scan_then_append(*args: Any, **kwargs: Any) -> Any:
            messages = scan(*args, **kwargs)
            self.append_progress()
            return messages

        with (
            mock.patch.object(self, "app", return_value=app),
            self.serving() as port,
            mock.patch.object(copies, "_messages", side_effect=scan_then_append),
        ):
            _, body = self.post(
                port,
                {
                    "harness": "claude",
                    "sid": SHORT,
                    "expected_revision": 1,
                    "add_direction": fact_id,
                    "text": STORED,
                },
                path="/api/annotate",
            )
            self.assertEqual("refused", body["outcome"])

    def test_a_copy_through_the_route_recognises_the_paste_that_follows(self) -> None:
        with self.serving() as port:
            status, answer = self.post(port, self.body())
        self.assertEqual((200, {"ok": True}), (status, answer))
        self.assertEqual(NOW, self.ledger()[("claude", SHORT)].copies[0]["copied_at"])

    def test_a_correction_at_the_cap_in_four_byte_characters_registers(self) -> None:
        # Escaped by `json.dumps` as surrogate pairs, the widest JSON spells a character: 12 bytes
        # each, four times the old shared body bound.
        text = "\U0001f600" * copies.CORRECTION_CAP_CHARS
        for wide in (text, "中" * copies.CORRECTION_CAP_CHARS):
            with self.subTest(first=wide[0]), self.serving() as port:
                self.assertEqual((200, {"ok": True}), self.post(port, self.body(text=wide)))
        self.assertEqual(2, len(self.ledger()[("claude", SHORT)].copies))

    def test_the_body_bound_is_derived_from_the_cap(self) -> None:
        widest = json.dumps(
            {
                "harness": "\U0001f600" * 64,
                "sid": "\U0001f600" * 64,
                "text": "\U0001f600" * copies.CORRECTION_CAP_CHARS,
            }
        ).encode()
        self.assertLessEqual(len(widest), copies.COPY_BODY_CAP_BYTES)
        self.assertEqual(
            12 * (copies.CORRECTION_CAP_CHARS + 2 * 64) + 256, copies.COPY_BODY_CAP_BYTES
        )

    def test_a_second_registration_answers_the_same_body_and_stores_nothing_new(self) -> None:
        with self.serving() as port:
            self.post(port, self.body())
            status, answer = self.post(port, self.body())
        self.assertEqual((200, {"ok": True}), (status, answer))
        self.assertEqual(1, len(self.ledger()[("claude", SHORT)].copies))

    def test_an_unknown_session_answers_one_body_and_stores_nothing(self) -> None:
        with self.serving() as port:
            unknown = self.post(port, self.body(sid="unknown-session"))
            other = self.post(port, self.body(harness="codex"))
        self.assertEqual((200, {"ok": True}), unknown)
        self.assertEqual((200, {"ok": True}), other)
        self.assertFalse(os.path.lexists(copies.store_path(self.config)))

    def test_every_accepted_registration_answers_one_body(self) -> None:
        with self.serving() as port:
            answers = {
                self.post(port, self.body())[1].__repr__(),
                self.post(port, self.body())[1].__repr__(),
                self.post(port, self.body(text="A new text."))[1].__repr__(),
                self.post(port, self.body(sid="unknown-session"))[1].__repr__(),
                self.post(port, self.body(harness="codex"))[1].__repr__(),
            }
        self.assertEqual({repr({"ok": True})}, answers)

    def test_a_forged_cross_origin_copy_is_refused_and_stores_nothing(self) -> None:
        cases = (
            ("cross-site origin", {"Origin": "http://evil.example"}),
            ("another local port", {"Origin": "http://127.0.0.1:1"}),
            ("rebound host", {"Host": "evil.example"}),
            ("cross-site fetch", {"Sec-Fetch-Site": "cross-site"}),
            ("same-site fetch", {"Sec-Fetch-Site": "same-site"}),
            ("document navigation", {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}),
        )
        with self.serving() as port:
            for label, headers in cases:
                with self.subTest(shape=label):
                    status, answer = self.post(port, self.body(), headers=headers)
                    self.assertEqual(403, status)
                    self.assertNotIn("registered", answer)
            self.assertEqual(
                413,
                self.post(port, None, declared=str(copies.COPY_BODY_CAP_BYTES + 1))[0],
            )
            for bad in (
                self.body(text=["x"]),
                self.body(text=""),
                self.body(text="x" * (copies.CORRECTION_CAP_CHARS + 1)),
                self.body(sid=7),
                {"harness": "claude"},
            ):
                with self.subTest(body=str(bad)[:40]):
                    self.assertEqual(400, self.post(port, bad)[0])
        self.assertFalse(os.path.lexists(copies.store_path(self.config)))

    def test_a_body_that_is_not_an_object_is_refused(self) -> None:
        with self.serving() as port:
            for bad in ([1, 2], "x", [self.body()]):
                with self.subTest(body=str(bad)[:40]):
                    self.assertEqual(400, self.post(port, bad)[0])
        self.assertFalse(os.path.lexists(copies.store_path(self.config)))

    def test_a_store_that_cannot_be_written_answers_503(self) -> None:
        # A directory where the store's file belongs: the rename over it fails.
        os.makedirs(copies.store_path(self.config))
        with self.serving() as port:
            self.assertEqual((503, {"ok": False}), self.post(port, self.body()))

    def test_the_copy_is_timed_when_it_arrives_not_after_the_board_is_collected(self) -> None:
        arrived = self.now
        looked_up = http_api._RequestHandler._session_row

        def slow(handler: Any, harness: str, sid: str) -> Any:
            self.now = arrived + 60
            return looked_up(handler, harness, sid)

        with (
            mock.patch.object(http_api._RequestHandler, "_session_row", slow),
            self.serving() as port,
        ):
            self.post(port, self.body())
        self.assertEqual(arrived, self.ledger()[("claude", SHORT)].copies[0]["copied_at"])

    def test_the_transcript_is_measured_when_the_copy_arrives(self) -> None:
        # A message written while the lookup collects the board is past the copy.
        self.now = START.timestamp() + self.session.seconds + 1
        looked_up = http_api._RequestHandler._session_row
        pasted: list[float] = []

        def paste_meanwhile(handler: Any, harness: str, sid: str) -> Any:
            pasted.append(_paste(self.session, STORED))
            self.session.save(self.path)
            return looked_up(handler, harness, sid)

        with (
            mock.patch.object(http_api._RequestHandler, "_session_row", paste_meanwhile),
            self.serving() as port,
        ):
            self.post(port, self.body())
        self.assertEqual(pasted, [entry["at"] for entry in self.matched()])

    def test_the_route_answers_503_with_annotations_off(self) -> None:
        self.config = dataclasses.replace(self.config, annotations_enabled=False)
        with self.serving() as port:
            self.assertEqual(503, self.post(port, self.body())[0])

    def test_the_project_context_marks_the_recognised_message_copied(self) -> None:
        self.now = START.timestamp() + self.session.seconds + 1
        with self.serving() as port:
            self.post(port, self.body())
            pasted_at = _paste(self.session, STORED)
            own_at = _paste(self.session, OWN)
            self.session.save(self.path)
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("GET", f"/api/project-context?project=billing&session=claude:{SHORT}")
            context = json.loads(conn.getresponse().read())
            conn.close()
        marks = {
            float(fact["at"]): fact.get("copied")
            for fact in context["semantic"]["facts"]
            if fact.get("type") == "user_message"
        }
        self.assertIs(True, marks[pasted_at])
        self.assertIsNone(marks[own_at])

    def test_a_recognised_message_cannot_be_opened_as_a_later_direction(self) -> None:
        self.now = START.timestamp() + self.session.seconds + 1
        with self.serving() as port:
            self.post(port, self.body())
            pasted_at = _paste(self.session, STORED)
            own_at = _paste(self.session, OWN)
            self.session.save(self.path)
            by_at = {float(fact["at"]): str(fact["fact_id"]) for fact in self.user_facts()}
            pasted = self.post(
                port,
                {"harness": "claude", "sid": SHORT, "fact_id": by_at[pasted_at]},
                path="/api/direction",
            )
            own = self.post(
                port,
                {"harness": "claude", "sid": SHORT, "fact_id": by_at[own_at]},
                path="/api/direction",
            )
        self.assertEqual((200, False), (pasted[0], pasted[1]["ok"]))
        self.assertEqual((200, True, OWN), (own[0], own[1]["ok"], own[1]["text"]))

    def test_an_unavailable_ledger_withholds_unverified_prompts_from_every_consumer(self) -> None:
        self.now = START.timestamp() + self.session.seconds + 1
        self.register(now=self.now)
        pasted_at = self.append_prompt(STORED)
        fact_id = next(fact["fact_id"] for fact in self.user_facts() if fact["at"] == pasted_at)
        path = Path(copies.store_path(self.config))
        path.write_bytes(path.read_bytes()[:-1])
        app = self.app(instruction={"label": "asked", "text": LINE, "at": pasted_at})
        collected = app.collect(show_all=True)
        row = collected["sessions"][0]
        self.assertIsNone(drift_view.intent_draft(collected, row, None))
        self.assertEqual(("", None), annotation_store.prompt_candidate(row, "latest-prompt"))
        target = {"harness": "claude", "sid": SHORT, "expected_revision": 0}
        with mock.patch.object(self, "app", return_value=app), self.serving() as port:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            self.addCleanup(conn.close)
            query = f"?session=claude:{SHORT}&project=billing"
            conn.request("GET", "/api/project-context" + query + "&prompts=1")
            context = json.loads(conn.getresponse().read())
            conn.request("GET", "/api/session-record" + query)
            record = json.loads(conn.getresponse().read())
            self.assertEqual([], context["prompt_choices"])
            for entries in (context["semantic"]["facts"], record["entries"]):
                self.assertFalse(any(f.get("type") == "user_message" for f in entries))
            status, direction = self.post(
                port, {**target, "fact_id": fact_id}, path="/api/direction"
            )
            self.assertEqual((200, False), (status, direction["ok"]))
            for fields in (
                {
                    "adopt": "latest-prompt",
                    "expected_prompt": LINE,
                    "expected_prompt_at": pasted_at,
                },
                {
                    "adopt": "chosen-prompt",
                    "prompt_fact": fact_id,
                    "expected_prompt": STORED,
                    "expected_prompt_at": pasted_at,
                },
                {"add_direction": fact_id, "text": STORED},
                {"settle_through": pasted_at},
            ):
                with self.subTest(fields=fields):
                    _, body = self.post(port, {**target, **fields}, path="/api/annotate")
                    self.assertEqual("refused", body["outcome"])

    def test_a_stale_board_cannot_offer_or_save_a_prompt_after_ledger_damage(self) -> None:
        self.register(now=NOW - 1)
        at = self.append_prompt(OWN)
        fact_id = next(f["fact_id"] for f in self.user_facts() if f["at"] == at)
        self.assertEqual(
            "stored",
            annotation_store.annotate(
                self.config,
                self.state,
                "claude",
                SHORT,
                goal="Finish the lexer",
                now=at - 1,
            ),
        )
        with self.serving() as port:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            self.addCleanup(conn.close)
            conn.request("GET", "/api/data")
            conn.getresponse().read()
            path = Path(copies.store_path(self.config))
            path.write_bytes(path.read_bytes()[:-1])
            query = f"?session=claude:{SHORT}&project=billing"
            conn.request("GET", "/api/project-context" + query + "&prompts=1")
            context = json.loads(conn.getresponse().read())
            conn.request("GET", "/api/session-record" + query)
            record = json.loads(conn.getresponse().read())
            self.assertEqual([], context["prompt_choices"])
            for entries in (context["semantic"]["facts"], record["entries"]):
                self.assertFalse(any(f.get("fact_id") == fact_id for f in entries))
            target = {"harness": "claude", "sid": SHORT, "expected_revision": 1}
            for fields in ({"add_direction": fact_id, "text": OWN}, {"settle_through": at}):
                with self.subTest(fields=fields):
                    _, body = self.post(port, {**target, **fields}, path="/api/annotate")
                    self.assertEqual("refused", body["outcome"])

    def test_a_paste_written_during_the_registration_never_shows_as_the_readers_words(
        self,
    ) -> None:
        # A paste landing after the transcript's end is read and before the copy is stored is in
        # the lookup's own collection, unrecognised; that board must not be served afterwards
        # (DRC-4678 verify, V2: a paste 2 to 10 ms after the press showed as the reader's).
        self.now = START.timestamp() + self.session.seconds + 1
        real = copies.transcript_position
        pasted: list[float] = []

        def position_then_paste(*args: Any) -> copies.Position | None:
            found = real(*args)
            pasted.append(_paste(self.session, STORED))
            self.session.save(self.path)
            return found

        with (
            mock.patch.object(copies, "transcript_position", position_then_paste),
            self.serving() as port,
        ):
            self.assertEqual((200, {"ok": True}), self.post(port, self.body()))
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            # The all-sessions view, which is the board the lookup collected and memoised.
            conn.request("GET", "/api/data?all=1")
            data = json.loads(conn.getresponse().read())
            conn.close()
        rows = [row for row in data["sessions"] if row.get("sid") == SHORT]
        self.assertEqual(pasted, [entry["at"] for entry in rows[0]["copied_prompts"]])

    def test_no_copied_text_reaches_the_payload(self) -> None:
        with self.serving() as port:
            self.post(port, self.body())
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("GET", "/api/data")
            data = conn.getresponse().read().decode("utf-8")
            conn.close()
        self.assertNotIn("rerun the parser tests", data)


class ForgetTest(unittest.TestCase):
    """`--forget` clears the digests: the machine's memory of an act, holding no text."""

    def setUp(self) -> None:
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        self.environ = isolated_environment(state.name, home.name)
        self.config = build_runtime_config(
            environ=self.environ,
            platform_name="linux",
            os_name="posix",
            launcher_path=Path(home.name) / "server.py",
        )

    def said(self, argv: list[str]) -> tuple[int, str]:
        with no_instance(), mock.patch.object(runtime_io, "diag") as diag:
            code = run_one_shot_cli(argv, self.environ)
        return code, " ".join(str(call.args[0]) for call in diag.call_args_list)

    def test_forget_deletes_the_copied_correction_store_and_says_so(self) -> None:
        boundary: copies.Boundary = {"device": 1, "end": 0, "prefix": "a" * 64}
        copies.register(
            self.config,
            "claude",
            SHORT,
            COPIED,
            now=100.0,
            position=copies.Position(1, boundary, None),
        )
        path = copies.store_path(self.config)
        self.assertTrue(os.path.exists(path))
        code, said = self.said(["--forget"])
        self.assertEqual(0, code)
        self.assertFalse(os.path.exists(path))
        self.assertIn(f"deleted {path}", said)
        _, again = self.said(["--forget"])
        self.assertIn(f"no copied-correction store at {path}", again)


if __name__ == "__main__":
    unittest.main()
