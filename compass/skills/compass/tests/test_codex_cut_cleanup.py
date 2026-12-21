from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from compass_runtime import cli, observer, project_context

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
            mock.patch.object(observer, "sweep_claude_scratch"),
            mock.patch.object(observer, "sweep_reading_workdirs"),
        ):
            cli.prepare_serving(
                mock.Mock(),
                mock.Mock(config=self.config),
                mock.Mock(daemon=True, interaction_origin_session=None),
                None,
            )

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
        with project_context.frozen_codex_sources(self.config, str(source), until=10) as (path, _):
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
