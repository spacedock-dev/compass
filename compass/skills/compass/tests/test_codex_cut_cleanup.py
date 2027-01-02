from __future__ import annotations

import contextlib
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from compass_runtime import (
    cli,
    frozen_facts,
    model_runners,
)

from .support import make_config


@unittest.skipUnless(os.name == "posix", "directory leases require POSIX")
class CodexCutCleanupTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = make_config()
        self.enterContext(mock.patch.object(tempfile, "gettempdir", return_value=tmp.name))

    def start(self) -> None:
        with (
            mock.patch.object(model_runners, "sweep_claude_scratch") as scratch,
            mock.patch.object(model_runners, "sweep_reading_workdirs"),
        ):
            cli.prepare_serving(
                mock.Mock(),
                mock.Mock(config=self.config),
                mock.Mock(daemon=True, interaction_origin_session=None),
                None,
            )
        # Starting also clears what an interrupted reading left behind.
        scratch.assert_called_once_with(self.config)

    def old(self, folder: Path) -> None:
        for path in [*folder.rglob("*"), folder]:
            if not path.is_symlink():
                os.utime(path, (1, 1))

    def cut(self) -> Path:
        folder = Path(tempfile.mkdtemp(prefix="compass-codex-cut-"))
        for i in ("0", "1"):
            child = folder / i
            child.mkdir(mode=0o700)
            leaf = child / "rollout-synthetic.jsonl"
            leaf.touch(mode=0o600)
        self.old(folder)
        return folder

    def test_a_reader_restarting_clears_abandoned_copies_but_keeps_active_ones(self) -> None:
        stale = self.cut()
        source = self.root / "rollout-synthetic.jsonl"
        source.write_bytes(b"{}\n")
        with frozen_facts.frozen_codex_sources(self.config, str(source), until=10) as (path, _):
            self.old(Path(path).parents[1])
            self.start()
            self.assertFalse(stale.exists())
            self.assertTrue(Path(path).exists())
        self.assertFalse(Path(path).exists())

    def test_a_readers_neighboring_and_recent_files_survive_restart(self) -> None:
        recent, extra, linked, public = (self.cut() for _ in range(4))
        os.utime(recent, None)
        (extra / "1" / "extra").touch()
        self.old(extra)
        link = linked / "1" / "rollout-synthetic.jsonl"
        link.unlink()
        link.symlink_to(extra / "1" / "extra")
        self.old(linked)
        public.chmod(0o755)
        self.start()
        for folder in (recent, extra, linked, public):
            self.assertTrue((folder / "0" / "rollout-synthetic.jsonl").exists())

    def test_a_reader_keeps_foreign_linked_misnamed_and_misnumbered_copies(self) -> None:
        foreign = self.cut()
        with mock.patch.object(os, "geteuid", return_value=os.geteuid() + 1):
            self.start()
        self.assertTrue((foreign / "0" / "rollout-synthetic.jsonl").exists())
        linked, misnamed, gap, other = (self.cut() for _ in range(4))
        (self.root / "another").hardlink_to(linked / "0" / "rollout-synthetic.jsonl")
        (misnamed / "1" / "rollout-synthetic.jsonl").rename(misnamed / "1" / "notes.jsonl")
        (gap / "1").rename(gap / "2")
        other = other.rename(self.root / "compass-codex-cut-other")
        for folder in (linked, misnamed, gap, other):
            self.old(folder)
        self.start()
        for folder in (linked, misnamed, gap, other):
            self.assertTrue((folder / "0" / "rollout-synthetic.jsonl").exists())

    def test_a_reader_keeps_replacements_at_every_step_of_cleanup(self) -> None:
        for changed in range(4):
            with self.subTest(changed=changed):
                folder = self.cut()
                leaf = folder / "0" / "rollout-synthetic.jsonl"
                (folder / "1" / leaf.name).unlink()
                (folder / "1").rmdir()
                self.old(folder)
                answers = [True] * 4
                answers[changed] = False
                with mock.patch.object(os.path, "samestat", side_effect=answers):
                    self.start()
                self.assertTrue(folder.exists())
                self.assertEqual(leaf.exists(), changed < 3)
                folder.rename(self.root / str(changed))

    def test_a_reader_clears_three_copies_but_a_crowded_temp_folder_bounds_cleanup(self) -> None:
        folder = self.cut()
        (folder / "2").mkdir(mode=0o700)
        self.old(folder)
        self.start()
        self.assertFalse(folder.exists())
        candidate = SimpleNamespace(name="compass-codex-cut-abcdefgh")
        other = SimpleNamespace(name="other")
        for entries, expected in (([other] * 16383 + [candidate] * 2, 1), ([candidate] * 129, 128)):
            with (
                mock.patch.object(
                    os, "scandir", return_value=contextlib.nullcontext(iter(entries))
                ),
                mock.patch.object(frozen_facts, "_remove_old_cut") as remove,
            ):
                self.start()
            self.assertEqual(remove.call_count, expected)

    def test_a_reader_keeps_a_cut_with_more_than_256_children(self) -> None:
        folder = self.cut()
        entries = [SimpleNamespace(name=str(i)) for i in range(257)]
        with (
            mock.patch.object(
                os,
                "scandir",
                side_effect=[
                    contextlib.nullcontext(iter([SimpleNamespace(name=folder.name)])),
                    contextlib.nullcontext(iter(entries)),
                ],
            ),
            mock.patch.object(frozen_facts, "_cut_leaf") as inspect_leaf,
        ):
            self.start()
        self.assertEqual(inspect_leaf.call_count, 0)
        self.assertTrue((folder / "0" / "rollout-synthetic.jsonl").exists())
