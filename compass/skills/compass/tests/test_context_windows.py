from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from compass_runtime import context_windows
from compass_runtime import io as runtime_io

from .support import make_runtime


class LearnedContextWindowsTest(unittest.TestCase):
    def setUp(self) -> None:
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.config, _ = make_runtime(state_home=home, state_dir=Path(home))
        self.path = Path(home) / context_windows.FILENAME
        key = context_windows.route_key("claude", "claude-sonnet-5-5", "Anthropic")
        assert key is not None
        self.key = key

    def test_a_reader_does_not_share_a_limit_with_another_model_or_destination(self) -> None:
        self.report(200_000)
        for provider, model, destination in (
            ("claude", "claude-sonnet-5", "Anthropic"),
            ("claude", "claude-sonnet-5-5", "gateway.example"),
            ("codex", "claude-sonnet-5-5", "Anthropic"),
            ("claude", "claude-sonnet-5-5", ""),
        ):
            with self.subTest(provider=provider, model=model, destination=destination):
                key = context_windows.route_key(provider, model, destination)
                self.assertIsNone(context_windows.lookup(self.config, key))
        self.assertIsNone(context_windows.route_key("codex", "claude-sonnet-5-5", "Anthropic"))
        self.assertIsNone(context_windows.route_key("claude", "claude-sonnet-5-5", ""))

    def test_a_reader_keeps_the_lower_observation_until_a_larger_input_succeeds(self) -> None:
        self.report(200_000)
        self.report(300_000, at=300)
        self.assertEqual((200_000, 100), context_windows.lookup(self.config, self.key))
        self.report(180_000, at=400)
        context_windows.observe(
            self.config, self.key, at=500, limit=None, successful_estimate=180_000
        )
        self.assertEqual((180_000, 400), context_windows.lookup(self.config, self.key))

    def test_a_reader_keeps_the_saved_limit_while_another_writer_holds_the_lock(self) -> None:
        self.report(200_000)
        with runtime_io.held_file_lock(
            str(self.path) + ".lock", wait=0, root=self.config.state_home
        ) as held:
            self.assertEqual(runtime_io.LOCK_HELD, held)
            self.report(180_000)
        self.assertEqual((200_000, 100), context_windows.lookup(self.config, self.key))

    def test_a_reader_ignores_damaged_or_oversized_state(self) -> None:
        valid = [self.key, 200_000, 100]
        for value in (
            [[self.key, True, 100]],
            [[self.key, 0, 100]],
            [[self.key, 1_000_000_000, 100]],
            [[self.key, 200_000, "100"]],
            [[self.key, 200_000, 253_402_300_800]],
            [[self.key, 200_000, 100, "private words"]],
            [valid, valid],
            [valid, *[[index, 200_000, 100] for index in range(32)]],
        ):
            with self.subTest(value=value):
                self.path.write_text(json.dumps(value), encoding="utf-8")
                self.assertIsNone(context_windows.lookup(self.config, self.key))
        self.path.write_text(json.dumps([valid]) + " " * 4096, encoding="utf-8")
        self.assertIsNone(context_windows.lookup(self.config, self.key))

    @unittest.skipIf(os.name == "nt", "POSIX mode and link fixture")
    def test_a_reader_ignores_linked_state_and_writes_owner_only(self) -> None:
        self.report(200_000)
        self.assertEqual(0o600, stat.S_IMODE(self.path.stat().st_mode))
        other = self.path.with_name("other.json")
        other.hardlink_to(self.path)
        self.assertIsNone(context_windows.lookup(self.config, self.key))
        self.path.unlink()
        self.path.symlink_to(other)
        self.assertIsNone(context_windows.lookup(self.config, self.key))
        self.report(180_000)
        self.assertTrue(self.path.is_symlink())

    def report(self, limit: int, *, at: int = 100) -> None:
        context_windows.observe(self.config, self.key, at=at, limit=limit, successful_estimate=None)
