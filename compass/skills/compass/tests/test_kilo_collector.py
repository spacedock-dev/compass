"""Kilo Code sessions on the board and in `--sessions`, from its own store.

Kilo keeps OpenCode's 1.x layout, so the reading code is OpenCode's. These cases
are about what differs: where the store is, whose name a row carries, and that
Compass leaves the folder holding it as it found it.
"""

from __future__ import annotations

import contextlib
import os
import sqlite3
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from compass_runtime import cli, store_coverage, terminal_sessions
from compass_runtime import config as runtime_config
from compass_runtime import io as runtime_io
from compass_runtime.collectors import goose, kilo

from . import kilo_fixture
from .fixtures import STORE_CONSTANTS, build_goose, build_opencode
from .support import RuntimeTestCase, build_app, runtime, store_patch

NOW = 1_700_000_000.0
SID = kilo_fixture.session_id("parent")
HELPER = kilo_fixture.session_id("helper")


def populate(path: Path, *, when: float = NOW - 10, title: str = "Fix the queue retries") -> None:
    """One session with a prompt, a reply and one helper."""
    with kilo_fixture.store(path) as db:
        kilo_fixture.add_session(db, SID, when=when, title=title)
        kilo_fixture.add_prompt(db, SID, "Make the retries stop", when=when - 30)
        kilo_fixture.add_reply(db, SID, when=when - 20)
        kilo_fixture.add_session(db, HELPER, when=when, title="Read the worker", parent=SID)


class KiloTestCase(RuntimeTestCase):
    """Every store points into one temporary folder, so no installed tool is read."""

    def setUp(self) -> None:
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.database = self.root / "kilo" / "kilo.db"

    @contextlib.contextmanager
    def pointed_at(self, *databases: Path, **others: str) -> Any:
        patches: dict[str, Any] = {name: str(self.root / "none" / name) for name in STORE_CONSTANTS}
        patches["KILO_DB"] = tuple(str(path) for path in databases or (self.database,))
        patches.update(others)
        with store_patch(**patches), mock.patch.object(time, "time", lambda: NOW):
            yield

    def publish(self, *databases: Path, show_all: bool = False, **others: str) -> dict[str, Any]:
        with self.pointed_at(*databases, **others):
            return dict(build_app().collect(show_all=show_all))

    def rows(self, data: dict[str, Any], key: str = "kilo") -> dict[str, dict[str, Any]]:
        return {row["sid"]: row for row in data["sessions"] if row["harness"] == key}

    def harness(self, data: dict[str, Any], key: str = "kilo") -> dict[str, Any]:
        return next(entry for entry in data["harnesses"] if entry["key"] == key)


class KiloRowTest(KiloTestCase):
    def test_a_reader_sees_a_kilo_session_with_its_folder_title_last_prompt_model_and_helper(
        self,
    ) -> None:
        populate(self.database)

        data = self.publish()

        row = self.rows(data)[SID]
        self.assertEqual("Kilo Code", self.harness(data)["label"])
        self.assertEqual("w/proj", row["project"])
        self.assertEqual("Fix the queue retries", row["title"])
        self.assertEqual("Make the retries stop", row["last_prompt"])
        self.assertEqual(kilo_fixture.MODEL, row["model"])
        self.assertEqual(["Read the worker"], [agent["name"] for agent in row["subagents"]])
        self.assertEqual("working", row["state"])
        self.assertIsNone(row["rate_per_min"], "the output rate is not read")

    def test_a_reader_sees_a_working_kilo_turn_with_an_estimate(self) -> None:
        with kilo_fixture.store(self.database) as db:
            kilo_fixture.add_session(db, SID, when=NOW - 5)
            kilo_fixture.add_prompt(db, SID, "One", when=NOW - 600, tag="1")
            kilo_fixture.add_reply(db, SID, when=NOW - 480, tag="1")
            kilo_fixture.add_prompt(db, SID, "Two", when=NOW - 30, tag="2")
            kilo_fixture.add_reply(db, SID, when=NOW - 20, tag="2")

        turn = self.rows(self.publish())[SID]["turn"]

        self.assertEqual(("30s", "1m"), (turn["elapsed_h"], turn["eta_h"]))

    def test_a_reader_sees_a_kilo_session_and_its_helper_in_the_terminal_list(self) -> None:
        populate(self.database)

        text = "\n".join(terminal_sessions.render_sessions(self.publish()))

        self.assertIn("Kilo Code", text)
        self.assertIn("Fix the queue retries", text)
        self.assertIn("1 subagent", text)

    def test_a_reader_with_both_tools_sees_each_session_under_its_own_name(self) -> None:
        populate(self.database)
        opencode_root = self.root / "opencode"
        build_opencode(opencode_root, NOW - 10, "ses_opencode", "An OpenCode session")

        data = self.publish(OPENCODE_DATA=str(opencode_root))

        self.assertEqual([SID], list(self.rows(data)))
        self.assertEqual(["ses_opencode"], list(self.rows(data, "opencode")))
        self.assertEqual("OpenCode", self.harness(data, "opencode")["label"])

    def test_a_reader_is_told_to_check_kilo_when_its_sessions_cannot_be_listed(self) -> None:
        populate(self.database)
        with kilo_fixture.store(self.database) as db:
            db.execute("UPDATE session SET id = '' WHERE id = ?", (HELPER,))

        data = self.publish()

        entry = self.harness(data)
        self.assertEqual(
            "Compass can't list all Kilo Code sessions. Check your sessions in Kilo Code.",
            entry["error"],
        )
        self.assertEqual("check_kilo", entry["next_step"])
        self.assertIn(SID, self.rows(data), "the readable session stays listed")
        self.assertIsNone(self.harness(data, "opencode")["error"])

    @unittest.skipIf(sys.platform == "win32" or os.geteuid() == 0, "this account can read any file")
    def test_a_retry_for_one_kilo_database_does_not_hide_the_check_step_for_another(self) -> None:
        populate(self.database)
        with kilo_fixture.store(self.database) as db:
            db.execute("UPDATE session SET id = '' WHERE id = ?", (HELPER,))
        locked = self.root / "other" / "kilo.db"
        populate(locked)
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o600)

        for order in ((self.database, locked), (locked, self.database)):
            with self.subTest(first=order[0].parent.name):
                entry = self.harness(self.publish(*order))

                self.assertEqual("check_kilo", entry["next_step"])

    def test_a_reader_is_told_kilo_sessions_went_unread_when_its_store_is_locked(self) -> None:
        populate(self.database)
        with contextlib.closing(sqlite3.connect(self.database)) as writer:
            writer.execute("BEGIN EXCLUSIVE")

            entry = self.harness(self.publish())

        self.assertEqual("refresh_board", entry["next_step"])
        self.assertIn("all Kilo Code sessions", entry["error"])

    @unittest.skipIf(sys.platform == "win32" or os.geteuid() == 0, "this account can read any file")
    def test_a_reader_is_told_kilo_sessions_went_unread_when_its_store_will_not_open(
        self,
    ) -> None:
        populate(self.database)
        self.database.chmod(0)
        self.addCleanup(self.database.chmod, 0o600)

        entry = self.harness(self.publish())

        self.assertEqual("refresh_board", entry["next_step"])
        self.assertIn("all Kilo Code sessions", entry["error"])

    def test_a_reader_is_told_to_check_kilo_when_its_session_table_cannot_be_read(self) -> None:
        self.database.parent.mkdir(parents=True)
        with contextlib.closing(sqlite3.connect(self.database)) as db:
            db.execute("CREATE TABLE session (unknown TEXT)")
            db.execute("INSERT INTO session VALUES ('x')")
            db.commit()

        entry = self.harness(self.publish())

        self.assertEqual("check_kilo", entry["next_step"])
        self.assertTrue(
            entry["error"].endswith("Check your sessions in Kilo Code."), entry["error"]
        )

    def test_a_kilo_session_with_no_folder_is_filed_under_kilo(self) -> None:
        with kilo_fixture.store(self.database) as db:
            kilo_fixture.add_session(db, SID, when=NOW - 10, directory="")

        self.assertEqual("kilo", self.rows(self.publish())[SID]["project"])

    @unittest.skipIf(sys.platform == "win32", "Windows has no POSIX folder modes")
    def test_the_folder_holding_a_kilo_database_keeps_its_permissions(self) -> None:
        """`KILO_DB` may name a file in the reader's home, so its folder is not ours to change."""
        populate(self.database)
        folder = self.database.parent
        folder.chmod(0o755)

        with self.pointed_at():
            config, state = runtime()
            for tracked in (False, True):
                with (
                    self.subTest(work_map_coverage=tracked),
                    store_coverage.capture(enabled=tracked),
                ):
                    self.assertTrue(kilo.discover(config, state))
                    self.assertTrue(kilo.collect(config, state, NOW, 24.0, False))
                    self.assertEqual(0o755, stat.S_IMODE(os.stat(folder).st_mode))

    @unittest.skipIf(sys.platform == "win32", "POSIX folder modes")
    def test_the_folder_holding_a_goose_database_is_still_made_private(self) -> None:
        """Only Kilo's folder is left alone. Goose's is opened the same way, by file path."""
        other = self.root / "goose"
        other.mkdir(parents=True)
        build_goose(other, NOW - 10, "goose-s1", "Goose work")
        other.chmod(0o755)

        with store_patch(GOOSE_DB=str(other / "sessions.db")):
            config, state = runtime()
            self.assertTrue(goose.discover(config, state))

        self.assertEqual(0o700, stat.S_IMODE(os.stat(other).st_mode))


class KiloWithoutSqliteTest(unittest.TestCase):
    def test_a_python_without_sqlite_says_kilo_sessions_cannot_be_read(self) -> None:
        said: list[str] = []
        with (
            mock.patch.object(runtime_io, "sqlite_available", return_value=False),
            # Returning no page stops the start right after the warning.
            mock.patch.object(cli, "prepare_frontend", lambda config, _args: (config, None)),
            mock.patch.object(runtime_io, "diag", lambda message, _sink: said.append(message)),
        ):
            self.assertEqual(1, cli.main([]))

        self.assertIn("Kilo Code", " ".join(said))


class KiloStorePathTest(unittest.TestCase):
    """Where Compass looks: Kilo's data folder, and `KILO_DB` when Compass has it."""

    def roots(self, environ: dict[str, str], platform_name: str = "darwin") -> list[str]:
        home = r"C:\Users\ada" if platform_name == "win32" else "/home/ada"
        return runtime_config.resolve_store_roots(
            platform_name=platform_name, environ=environ, home=home
        )["kilo.db"]

    def test_a_reader_with_no_settings_is_read_from_kilos_data_folder(self) -> None:
        self.assertEqual(["/home/ada/.local/share/kilo/kilo.db"], self.roots({}))

    def test_a_reader_with_a_moved_data_home_is_read_from_there(self) -> None:
        self.assertEqual(["/xdg/kilo/kilo.db"], self.roots({"XDG_DATA_HOME": "/xdg"}))

    def test_a_reader_with_kilo_db_set_also_sees_desktop_and_vs_code_sessions(self) -> None:
        self.assertEqual(
            ["/tmp/mine.db", "/home/ada/.local/share/kilo/kilo.db"],
            self.roots({"KILO_DB": "/tmp/mine.db"}),
        )

    def test_a_reader_with_a_relative_kilo_db_sees_the_file_in_kilos_folder(self) -> None:
        # From Kilo's source at 7.11.3, not from a capture.
        self.assertEqual(
            ["/home/ada/.local/share/kilo/mine.db", "/home/ada/.local/share/kilo/kilo.db"],
            self.roots({"KILO_DB": "mine.db"}),
        )

    def test_a_reader_with_an_in_memory_or_blank_kilo_db_keeps_the_default(self) -> None:
        for value in (":memory:", "  ", ""):
            with self.subTest(value=value):
                self.assertEqual(
                    ["/home/ada/.local/share/kilo/kilo.db"], self.roots({"KILO_DB": value})
                )

    def test_a_reader_on_windows_is_also_read_from_the_dot_local_folder(self) -> None:
        self.assertIn(
            r"C:\Users\ada\.local\share\kilo\kilo.db",
            self.roots({"XDG_DATA_HOME": r"D:\data"}, "win32"),
        )


if __name__ == "__main__":
    unittest.main()
