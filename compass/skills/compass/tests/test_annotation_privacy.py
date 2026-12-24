from __future__ import annotations

import contextlib
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from compass_runtime import annotation_file, annotation_locks, annotation_words
from compass_runtime import annotations as notes
from compass_runtime import io as runtime_io
from compass_runtime.redaction import rows

from .support import make_runtime


class AnnotationPrivacyTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.config, self.state = make_runtime(state_home=str(root), state_dir=root)
        self.path = Path(annotation_locks.store_path(self.config))
        self.marker = "violet" + str(73291)
        self.words = "keep " + "password" + "=" + self.marker
        self.raw = json.dumps(self.words)
        self.mask = json.dumps(rows.redact_secrets(self.words), ensure_ascii=False)
        self.source = (
            '{"entries":[{"harness":"pi","sid":"moon","revisions":[{"n":1,"goal":'
            + self.raw
            + "}]}]}"
        )
        self.path.write_text(self.source)

    def test_a_reader_opening_an_old_goal_masks_disk_once_without_a_revision(self) -> None:
        with mock.patch.object(
            runtime_io, "atomic_write_owner_only", wraps=runtime_io.atomic_write_owner_only
        ) as write:
            entries = annotation_file.load(self.config)
            self.assertTrue(self.path.read_text() == self.source.replace(self.raw, self.mask))
            self.assertEqual(1, len(entries[0]["revisions"]))
            self.assertEqual(1, write.call_count)
            annotation_file.refresh(self.config, self.state)
            self.assertEqual(1, write.call_count)

    def test_a_readers_held_rows_and_refused_reading_keep_everything_except_marked_words(
        self,
    ) -> None:
        source = r"""{"entries":[
          {"harness":"pi","sid":"moon","group":X,"revisions":[{"n":1,"output":X,"goal":"ordinary"}],
           "prior_departures":[{"criterion":{"detail":X,"clause":X}}],
           "assessment":{"stamp":X,"cutoff":X,"goal_verdict":{"path":X},
                         "criteria":{"goal":{"detail":X,"clause":X}}}},
          {"harness":"pi","sid":"held","discarded":0,"extra":{"text":"\u0061","x":1e1},
           "revisions":[{"n":1,"n":2,"goal":X,"lines":[{"text":X,"source":"unknown"}]}]},
          {"harness":"pi","sid":"repeat","revisions":[{"n":1,"goal":X},{"n":1,"goal":"different"}]}
        ]}""".replace("X", self.raw)
        self.path.write_text(source)
        entries = annotation_file.refresh(self.config, self.state)
        self.assertTrue(self.path.read_text() == source.replace(self.raw, self.mask))
        self.assertTrue(entries[0].get("refused"))
        self.assertEqual(1, len(entries))
        notes.annotate(self.config, self.state, "pi", "other", goal="keep")
        after = self.path.read_text()
        self.assertFalse(self.marker in after)
        self.assertTrue(r'"text":"\u0061","x":1e1' in after)
        self.assertTrue('"n":1,"n":2' in after)

    def test_a_reader_can_diagnose_without_rewriting_then_retry_a_failed_repair(self) -> None:
        Path(annotation_locks.lock_path(self.config)).touch()
        annotation_file.refresh(self.config, self.state, create_lock=False)
        self.assertTrue(self.path.read_text() == self.source)
        with mock.patch.object(
            runtime_io,
            "held_file_lock",
            return_value=contextlib.nullcontext(runtime_io.LOCK_DENIED),
        ):
            annotation_file.refresh(self.config, self.state)
        self.assertTrue(self.path.read_text() == self.source)
        with (
            mock.patch.object(runtime_io, "atomic_write_owner_only", side_effect=OSError),
            mock.patch("builtins.print"),
        ):
            entries = annotation_file.refresh(self.config, self.state)
            self.assertFalse(self.marker in entries[0]["revisions"][0]["goal"])
        self.assertTrue(self.path.read_text() == self.source)
        annotation_file.refresh(self.config, self.state)
        self.assertFalse(self.marker in self.path.read_text())

    def test_a_readers_competing_save_survives_a_load_time_repair(self) -> None:
        original = annotation_file._read_store

        def raced(_config: object) -> annotation_file._Store:
            store = original(self.config)
            if "moon" in self.path.read_text():
                self.path.write_text(self.source.replace("moon", "star"))
            return store

        with mock.patch.object(annotation_file, "_read_store", side_effect=raced):
            annotation_file.load(self.config)
        self.assertTrue("star" in self.path.read_text())
        self.assertFalse(self.marker in self.path.read_text())

    def test_a_reader_never_loses_a_hold_or_exceeds_the_limit_to_repair_a_note(self) -> None:
        short = self.source.replace(self.marker, self.marker[:8])
        self.path.write_text(short)
        limited = replace(self.config, annotation_read_cap_bytes=len(short.encode()))
        with mock.patch("builtins.print"):
            annotation_file.load(limited)
        self.assertTrue(self.path.read_text() == short)
        conflict = self.source.replace(
            "}]}]}", '},{"n":1,"goal":' + self.raw.replace("violet", "orange") + "}]}]}"
        )
        self.path.write_text(conflict)
        with mock.patch("builtins.print"):
            annotation_file.load(self.config)
        self.assertTrue(self.path.read_text() == conflict)

    def test_a_reader_saving_another_session_cannot_restore_marked_held_text(self) -> None:
        source = self.source.replace(
            '"goal":', '"lines":[{"source":"unknown","text":"keep"}],"goal":'
        )
        self.path.write_text(source)
        notes.annotate(self.config, self.state, "pi", "other", goal="save this")
        self.assertFalse(self.marker in self.path.read_text())
        self.assertTrue("REDACTED" in self.path.read_text())

    def test_a_reader_keeps_an_older_goal_after_repair_and_a_save_near_the_cap(self) -> None:
        config = replace(self.config, annotation_read_cap_bytes=1800)
        for control in (False, True):
            words = "記錄進度" * 50 + " " + self.words
            held = {
                "harness": "pi",
                "sid": "hold",
                "extra": "p" * 200,
                "revisions": [
                    {"n": 1, "goal": rows.redact_secrets(words) if control else words},
                    {"n": 1, "goal": "different"},
                ],
            }
            older = {
                "harness": "pi",
                "sid": "kept",
                "revisions": [{"n": 1, "at": 100, "goal": "older"}],
            }
            self.path.write_text(json.dumps({"entries": [older, held]}, ensure_ascii=False))
            annotation_file.load(config)
            result = notes.annotate(
                config, self.state, "pi", "other", goal="save this too", now=1000
            )
            self.assertTrue(result == annotation_words.OUTCOME_STORED)
            self.assertTrue({r["sid"] for r in annotation_file.load(config)} == {"kept", "other"})
            raw = self.path.read_text()
            self.assertTrue("hold" in raw and self.marker not in raw)
        self.path.write_text(self.source.replace("keep", r"\ud800 keep"))
        annotation_file.load(config)
        self.assertTrue(
            self.marker not in self.path.read_text() and r"\ud800" in self.path.read_text()
        )

    def test_a_reader_gets_one_warning_while_the_same_repair_keeps_retrying(self) -> None:
        conflict = self.source.replace(
            "}]}]}", '},{"n":1,"goal":' + self.raw.replace("violet", "orange") + "}]}]}"
        )
        self.path.write_text(conflict)
        with mock.patch("builtins.print") as notice:
            for _ in range(20):
                annotation_file.refresh(self.config, self.state)
            self.assertEqual(1, notice.call_count)
            self.path.write_text(conflict.replace("moon", "star"))
            annotation_file.refresh(self.config, self.state)
            self.assertEqual(2, notice.call_count)
            self.path.write_text(self.source)
            with mock.patch.object(runtime_io, "atomic_write_owner_only", side_effect=OSError):
                annotation_file.refresh(self.config, self.state)
            annotation_file.refresh(self.config, self.state)
            self.assertFalse(self.marker in self.path.read_text())

    def test_a_reader_loading_without_the_os_lock_leaves_the_file_alone(self) -> None:
        with mock.patch.object(
            runtime_io,
            "held_file_lock",
            return_value=contextlib.nullcontext(runtime_io.LOCK_DENIED),
        ):
            annotation_file.load(self.config)
        self.assertTrue(self.path.read_text() == self.source)
        annotation_file.load(self.config)
        self.assertFalse(self.marker in self.path.read_text())

    def test_a_reader_keeps_the_original_if_a_repair_changes_holds_or_refusal(self) -> None:
        original = annotation_file._read_store(self.config)
        changed = original.entries[0].copy()
        changed["refused"] = True
        for repaired in (original._replace(kept_raw=({},)), original._replace(entries=(changed,))):
            with (
                mock.patch.object(
                    annotation_file, "_parse_entries", side_effect=[original, repaired]
                ),
                mock.patch("builtins.print"),
            ):
                annotation_file.refresh(self.config, self.state)
                self.assertTrue(self.path.read_text() == self.source)
