"""A study test sees the same parser stamp with or without the test memo."""

from __future__ import annotations

import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from typing import TYPE_CHECKING
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
if TYPE_CHECKING:
    from tests import parser_digest_memo as memo
else:
    import parser_digest_memo as memo

import codex_case_sources as sources
import mark_abstention as marker


class ParserDigestMemoTest(unittest.TestCase):
    def setUp(self) -> None:
        self.skill = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.runtime = self.skill / "compass_runtime"
        shutil.copytree(
            Path(marker._SKILL, "compass_runtime"),
            self.runtime,
            ignore=shutil.ignore_patterns("__pycache__", "web"),
        )
        self.real_marker = marker.parser_digest
        self.real = sources.parser_digest
        memo.install()
        self.addCleanup(memo.uninstall)

    def test_a_reader_sees_the_current_stamp_after_a_named_file_is_replaced(self) -> None:
        with mock.patch.object(marker, "_SKILL", str(self.skill)):
            for name in ("../outside.py", "sample.inc", "inside.py"):
                with mock.patch.object(marker, "_PARSER_FILES", ("records.py", name)):
                    path = self.runtime / name
                    path.write_text("x = 1")
                    before = marker.parser_digest(), sources.parser_digest()
                    replacement = self.skill / "next"
                    replacement.write_text("x = 2")
                    replacement.replace(path)
                    for old, real, current in (
                        (before[0], self.real_marker, marker.parser_digest),
                        (before[1], self.real, sources.parser_digest),
                    ):
                        with self.subTest(name=name, parser=real.__module__):
                            expected = real()
                            self.assertNotEqual(old, expected)
                            self.assertEqual(current(), expected)

    def test_a_reader_sees_changes_to_files_only_the_codex_parser_reads(self) -> None:
        with mock.patch.object(marker, "_SKILL", str(self.skill)):
            before = sources.parser_digest()
            (self.runtime / "records.py").write_text("changed = True\n")
            after = self.real()
            self.assertNotEqual(before, after)
            self.assertEqual(after, sources.parser_digest())

    def test_a_reader_sees_an_extra_parser_edit_through_a_linked_folder(self) -> None:
        collectors = self.runtime / "collectors"
        target = collectors.rename(self.skill / "linked")
        try:
            collectors.symlink_to(target, target_is_directory=True)
        except OSError as error:
            self.skipTest(str(error))
        with mock.patch.object(marker, "_SKILL", str(self.skill)):
            before = sources.parser_digest()
            (collectors / "codex.py").write_text("changed = True\n")
            after = self.real()
            self.assertNotEqual(before, after)
            self.assertEqual(after, sources.parser_digest())

    def test_a_reader_sees_the_stamp_of_the_replacement_marker(self) -> None:
        before = sources.parser_digest()
        (self.runtime / "records.py").write_text("changed = True\n")
        replacement = types.SimpleNamespace(**{**vars(marker), "_SKILL": str(self.skill)})
        with mock.patch.object(sources, "marker", replacement):
            after = self.real()
            self.assertNotEqual(before, after)
            self.assertEqual(after, sources.parser_digest())
