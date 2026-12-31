"""The cases every reader in the kit passes: a bad store costs no more than the sessions in it.

A harness reader opens files another program writes. To put one through these
cases, add one subclass of `ReaderCases` and `RuntimeTestCase` here. The
subclass is a fixture builder and nothing else: the cases, the collection and
the assertions are shared.

The builder contract. `root` is an empty directory the builder owns, and a
`Written` is one session to put there: its id, title, last prompt and the time
of its last activity. Titles and prompts must reach the store exactly as given.

`harness`
    The registry key.
`stores(root)`
    Which store settings point where, as `support.store_patch` takes them. It
    creates nothing, so the paths do not exist yet in the no-store case.
`write(root, *sessions)`
    A healthy store holding these sessions, stamped with each one's `when`. A
    tool that records helpers writes one helper per session, named after the
    session's title, in whatever file the tool keeps it in.
`write_empty(root)`
    The store as the tool leaves it before the first session.
`write_alone(root, session)`
    Add `session` so that one file holds it and nothing else, and return that
    file. A tool that keeps everything in one database writes a second database.
`cut_last_record(root, session)`
    Append a record to the session that stops half-way, as a writer interrupted
    mid-line leaves it. A database appends a last row whose payload is cut.
`add_wrong_type_records(root, session)`
    Append well-formed records whose values have the wrong types. Damage the
    records, and a helper's file where there is one, but not the session's
    title.
`write_newer_format(root, session)`
    Add `session` in a layout no release of the tool writes yet, beside
    whatever `write` already put there.

What a damaged session may lose. It stays listed with its title. Its last
prompt is the one from the last whole record, or it is blank and the row says
history went unread (`source_gaps`). The second is what the OpenCode reader
does: the cut record could be a newer prompt, so it shows none.

The key case uses the made-up key from `redaction_fixtures`, the one
`test_redaction_canary.py` plants. The canary follows it through every route for
every registry harness. The case here writes it into one reader's own store and
reads the reader's rows as returned, because the board sweeps every row again
and that sweep would hide a reader that skipped masking.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest import mock

from compass_runtime import notifications, sessions

from .fixtures import STORE_CONSTANTS
from .redaction_fixtures import BODY, MARKER
from .support import REGISTRY, RuntimeTestCase, build_app, runtime, store_patch

if TYPE_CHECKING:
    from collections.abc import Callable

NOW = 1_700_000_000.0
# Every reader without a builder. A new harness is in neither set, which fails
# the test below until it has a builder.
LEFT_OUT = frozenset(
    {"claude", "codex", "pi", "omp", "gemini", "antigravity", "copilot", "cursor", "goose"}
)
_KEY_PIECE = BODY[:8].lower()


@dataclasses.dataclass(frozen=True)
class Written:
    sid: str
    title: str
    prompt: str
    when: float


HEALTHY = Written("ses_healthy", "Healthy session", "Keep the healthy one", NOW - 10)
VICTIM = Written("ses_victim", "Damaged session", "Look at the damaged one", NOW - 20)


# The type checker sees the assertions. unittest sees a plain class, so it never
# runs the cases without a builder.
if TYPE_CHECKING:
    from .support import RuntimeTestCase as _Mixin
else:
    _Mixin = object


class ReaderCases(_Mixin):
    """The shared cases. Mixed into a builder, never run on its own."""

    harness: str
    stores: Callable[[Path], dict[str, str]]
    write: Callable[..., None]
    write_empty: Callable[[Path], None]
    write_alone: Callable[[Path, Written], Path]
    cut_last_record: Callable[[Path, Written], None]
    add_wrong_type_records: Callable[[Path, Written], None]
    write_newer_format: Callable[[Path, Written], None]

    def reader(self, collect: Callable[..., Any]) -> Callable[..., Any]:
        """The collector under test. The broken readers below override it."""
        return collect

    def _root(self) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return Path(tmp.name)

    @contextlib.contextmanager
    def _pointed_at(self, root: Path) -> Any:
        empty = self._root()
        # Every other store points nowhere, so a harness installed on the
        # developer's machine cannot reach the result.
        patches = {name: str(empty / name) for name in STORE_CONSTANTS}
        patches.update(self.stores(root))
        with (
            store_patch(**patches),
            mock.patch.object(notifications, "notify_mac"),
            mock.patch.object(time, "time", lambda: NOW),
        ):
            yield

    def _collector_rows(self, root: Path) -> list[dict[str, Any]]:
        """What the reader itself returns, before the board's own sweep over every row."""
        spec = next(spec for spec in REGISTRY if spec.key == self.harness)
        with self._pointed_at(root):
            config, state = runtime()
            return list(self.reader(spec.collect)(config, state, NOW, 24.0, False))

    def _publish(self, root: Path, *, show_all: bool = False) -> tuple[dict[str, Any], str]:
        """The published JSON for one collection over `root`, and its raw text."""
        with self._pointed_at(root):
            app = build_app()
            app.harnesses = tuple(
                dataclasses.replace(spec, collect=self.reader(spec.collect))
                if spec.key == self.harness
                else spec
                for spec in app.harnesses
            )
            text = app.collect_json(show_all=show_all)[1].decode()
        return json.loads(text), text

    def _listed(self, data: dict[str, Any]) -> dict[str, dict[str, Any]]:
        return {row["sid"]: row for row in data["sessions"] if row["harness"] == self.harness}

    def _status(self, data: dict[str, Any]) -> dict[str, Any]:
        return next(entry for entry in data["harnesses"] if entry["key"] == self.harness)

    def _assert_whole(self, rows: dict[str, dict[str, Any]], session: Written) -> None:
        self.assertIn(session.sid, rows)
        row = rows[session.sid]
        self.assertEqual((session.title, session.prompt), (row["title"], row["last_prompt"]))

    def _assert_one_record_lost(self, damage: Callable[[Path, Written], None]) -> None:
        root = self._root()
        self.write(root, HEALTHY, VICTIM)
        damage(root, VICTIM)
        data, _ = self._publish(root)
        rows = self._listed(data)
        self.assertIsNone(self._status(data)["error"])
        self._assert_whole(rows, HEALTHY)
        self.assertIn(VICTIM.sid, rows)
        row = rows[VICTIM.sid]
        self.assertEqual(VICTIM.title, row["title"])
        if row["last_prompt"] != VICTIM.prompt:
            self.assertEqual("", row["last_prompt"] or "")
            # Not just any gap: every OpenCode row already publishes "block state".
            self.assertIn(sessions.UNREAD_HISTORY, row["source_gaps"], "withheld and not said")

    def test_no_store_means_no_rows_and_no_error(self) -> None:
        data, _ = self._publish(self._root() / "never-made")
        self.assertEqual({}, self._listed(data))
        self.assertIsNone(self._status(data)["error"])

    def test_an_empty_store_means_no_rows_and_no_error(self) -> None:
        root = self._root()
        self.write_empty(root)
        data, _ = self._publish(root)
        self.assertEqual({}, self._listed(data))
        self.assertIsNone(self._status(data)["error"])

    def test_an_unreadable_file_costs_only_the_sessions_in_it(self) -> None:
        if sys.platform == "win32" or os.geteuid() == 0:
            self.skipTest("this account can read a file with no permissions")
        root = self._root()
        self.write(root, HEALTHY)
        locked = self.write_alone(root, VICTIM)
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o600)
        data, text = self._publish(root)
        self._assert_whole(self._listed(data), HEALTHY)
        self.assertNotIn(VICTIM.title, text)
        self.assertNotIn(VICTIM.prompt, text)

    def test_a_cut_off_last_record_costs_only_that_record(self) -> None:
        self._assert_one_record_lost(self.cut_last_record)

    def test_a_record_of_the_wrong_type_costs_only_that_record(self) -> None:
        self._assert_one_record_lost(self.add_wrong_type_records)

    def test_a_newer_format_costs_only_the_session_written_in_it(self) -> None:
        root = self._root()
        self.write(root, HEALTHY)
        self.write_newer_format(root, VICTIM)
        data, _ = self._publish(root)
        self._assert_whole(self._listed(data), HEALTHY)

    def test_a_key_in_the_title_and_the_last_prompt_is_masked(self) -> None:
        keyed = Written("ses_keyed", f"Rotate {MARKER} today", f"Use {MARKER} once", NOW - 10)
        root = self._root()
        self.write(root, keyed)
        returned = json.dumps(self._collector_rows(root))
        self.assertIn(keyed.sid, returned)
        self.assertNotIn(_KEY_PIECE, returned.lower(), "the reader returned the key unmasked")
        data, text = self._publish(root)
        self.assertNotIn(_KEY_PIECE, text.lower())
        row = self._listed(data)[keyed.sid]
        self.assertIn("REDACTED", row["title"])
        self.assertIn("REDACTED", row["last_prompt"])

    def test_a_session_older_than_the_window_is_listed_only_with_show_all(self) -> None:
        old = dataclasses.replace(VICTIM, when=NOW - 48 * 3600)
        root = self._root()
        self.write(root, HEALTHY, old)
        self.assertEqual({HEALTHY.sid}, set(self._listed(self._publish(root)[0])))
        self.assertEqual(
            {HEALTHY.sid, old.sid}, set(self._listed(self._publish(root, show_all=True)[0]))
        )


def _append(path: Path, text: str, when: float) -> None:
    with path.open("a", encoding="utf-8") as out:
        out.write(text)
    os.utime(path, (when, when))


class DroidReaderTest(ReaderCases, RuntimeTestCase):
    """Droid: one JSONL transcript per session. It records no helpers."""

    harness = "droid"

    def stores(self, root: Path) -> dict[str, str]:
        return {"FACTORY_PROJECTS": str(root)}

    def _path(self, root: Path, session: Written) -> Path:
        return root / "proj" / f"{session.sid}.jsonl"

    def _stamp(self, session: Written) -> str:
        return datetime.fromtimestamp(session.when, tz=UTC).isoformat()

    def write(self, root: Path, *sessions: Written) -> None:
        self.write_empty(root)
        for session in sessions:
            records = [
                {
                    "type": "session_start",
                    "id": session.sid,
                    "sessionTitle": session.title,
                    "cwd": "/w/proj",
                },
                {
                    "type": "message",
                    "timestamp": self._stamp(session),
                    "message": {"role": "user", "content": session.prompt},
                },
            ]
            _append(
                self._path(root, session),
                "".join(json.dumps(record) + "\n" for record in records),
                session.when,
            )

    def write_empty(self, root: Path) -> None:
        (root / "proj").mkdir(parents=True, exist_ok=True)

    def write_alone(self, root: Path, session: Written) -> Path:
        self.write(root, session)
        return self._path(root, session)

    def cut_last_record(self, root: Path, session: Written) -> None:
        _append(
            self._path(root, session),
            '{"type": "message", "message": {"role": "user", "content": "never fin',
            session.when,
        )

    def add_wrong_type_records(self, root: Path, session: Written) -> None:
        stamp = self._stamp(session)
        records: list[Any] = [
            {"type": "message", "timestamp": 12, "message": "not a message"},
            {"type": "message", "timestamp": {"at": 1}, "message": {"role": "user", "content": 7}},
            {"type": "message", "timestamp": stamp, "message": {"role": ["user"], "content": {}}},
            {
                "type": "message",
                "timestamp": stamp,
                "message": {"role": "user", "content": [{"type": "text", "text": 5}, None]},
            },
            {"type": "message", "timestamp": stamp, "message": {"role": "assistant", "content": 3}},
            ["not", "a", "record"],
            41,
        ]
        _append(
            self._path(root, session),
            "".join(json.dumps(record) + "\n" for record in records),
            session.when,
        )

    # A known defect, older than the kit: one transcript the account can't read
    # raises PermissionError out of the Droid collector, and every Droid session
    # goes with it. Remove this override with the fix.
    @unittest.expectedFailure
    def test_an_unreadable_file_costs_only_the_sessions_in_it(self) -> None:
        super().test_an_unreadable_file_costs_only_the_sessions_in_it()

    def write_newer_format(self, root: Path, session: Written) -> None:
        records = [
            {"type": "session_v9", "sessionId": session.sid, "name": session.title},
            {"type": "turn_v9", "input": {"text": session.prompt}},
        ]
        _append(
            self._path(root, session),
            "".join(json.dumps(record) + "\n" for record in records),
            session.when,
        )


class OpenCodeReaderTest(ReaderCases, RuntimeTestCase):
    """OpenCode: one SQLite database, a helper being a child `session` row."""

    harness = "opencode"

    def stores(self, root: Path) -> dict[str, str]:
        return {"OPENCODE_DATA": str(root)}

    @contextlib.contextmanager
    def _database(self, path: Path) -> Any:
        path.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.closing(sqlite3.connect(path)) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS session (id TEXT, parent_id TEXT, directory TEXT,"
                " title TEXT, time_updated INTEGER, time_archived INTEGER, model TEXT)"
            )
            for table, parent in (
                ("message", "session_id"),
                ("part", "message_id TEXT, session_id"),
            ):
                db.execute(
                    f"CREATE TABLE IF NOT EXISTS {table} (id TEXT PRIMARY KEY, {parent} TEXT,"
                    " time_created INTEGER, time_updated INTEGER, data TEXT)"
                )
            yield db
            db.commit()

    def _insert(self, path: Path, session: Written) -> None:
        millis = int(session.when * 1000)
        with self._database(path) as db:
            for sid, parent in ((session.sid, None), (f"{session.sid}-helper", session.sid)):
                db.execute(
                    "INSERT INTO session VALUES (?, ?, '/w/proj', ?, ?, NULL, NULL)",
                    (sid, parent, session.title, millis),
                )
            db.execute(
                "INSERT INTO message VALUES (?, ?, ?, ?, ?)",
                (f"msg-{session.sid}", session.sid, millis, millis, json.dumps({"role": "user"})),
            )
            db.execute(
                "INSERT INTO part VALUES (?, ?, ?, ?, ?, ?)",
                (
                    f"prt-{session.sid}",
                    f"msg-{session.sid}",
                    session.sid,
                    millis,
                    millis,
                    json.dumps({"type": "text", "text": session.prompt}),
                ),
            )

    def write(self, root: Path, *sessions: Written) -> None:
        for session in sessions:
            self._insert(root / "opencode.db", session)

    def write_empty(self, root: Path) -> None:
        with self._database(root / "opencode.db"):
            pass

    def write_alone(self, root: Path, session: Written) -> Path:
        self._insert(root / "opencode-alone.db", session)
        return root / "opencode-alone.db"

    def cut_last_record(self, root: Path, session: Written) -> None:
        later = int(session.when * 1000) + 1
        with self._database(root / "opencode.db") as db:
            db.execute(
                "INSERT INTO message VALUES ('msg-cut', ?, ?, ?, ?)",
                (session.sid, later, later, '{"role": "us'),
            )

    def add_wrong_type_records(self, root: Path, session: Written) -> None:
        later = int(session.when * 1000) + 1
        with self._database(root / "opencode.db") as db:
            for number, data in enumerate(("[1, 2]", '{"role": 5}', 41, b"\xff")):
                db.execute(
                    "INSERT INTO message VALUES (?, ?, ?, ?, ?)",
                    (f"msg-odd-{number}", session.sid, later + number, "soon", data),
                )
            db.execute(
                "INSERT INTO part VALUES ('prt-odd', ?, ?, ?, 'soon', ?)",
                (f"msg-{session.sid}", session.sid, later, '{"type": "text", "text": 5}'),
            )
            db.execute(
                "UPDATE session SET model = 9, time_updated = 'soon' WHERE parent_id = ?",
                (session.sid,),
            )

    def write_newer_format(self, root: Path, session: Written) -> None:
        with contextlib.closing(sqlite3.connect(root / "opencode-next.db")) as db:
            db.execute("CREATE TABLE session_v9 (id TEXT, name TEXT)")
            db.execute("INSERT INTO session_v9 VALUES (?, ?)", (session.sid, session.title))
            db.commit()


class EveryNewReaderJoinsTest(unittest.TestCase):
    def test_every_harness_has_a_builder_or_predates_the_kit(self) -> None:
        joined = {case.harness for case in ReaderCases.__subclasses__()}
        self.assertEqual({spec.key for spec in REGISTRY}, joined | LEFT_OUT)


class AReaderThatBreaksTheRuleFailsTest(RuntimeTestCase):
    """The kit is only worth what it refuses, so it is run against two bad readers."""

    def _run(self, reader: type[ReaderCases], case: str) -> unittest.TestResult:
        result = unittest.TestResult()
        reader(case).run(result)
        return result

    def test_a_reader_that_raises_on_a_bad_record_fails(self) -> None:
        class Raises(DroidReaderTest):
            def reader(self, collect: Callable[..., Any]) -> Callable[..., Any]:
                def read(config: Any, *args: Any) -> Any:
                    for root in config.store_roots["droid.projects"]:
                        for path in Path(root).glob("*/*.jsonl"):
                            for line in path.read_text(encoding="utf-8").splitlines():
                                json.loads(line)
                    return collect(config, *args)

                return read

        result = self._run(Raises, "test_a_cut_off_last_record_costs_only_that_record")
        self.assertEqual((1, []), (len(result.failures), result.errors), result.failures)

    def test_a_reader_that_skips_masking_fails(self) -> None:
        class Unmasked(DroidReaderTest):
            def reader(self, collect: Callable[..., Any]) -> Callable[..., Any]:
                def read(config: Any, *args: Any) -> Any:
                    rows = collect(config, *args)
                    for row in rows:
                        root = config.store_roots["droid.projects"][0]
                        path = Path(root) / "proj" / f"{row['sid']}.jsonl"
                        lines = path.read_text(encoding="utf-8").splitlines()
                        row["title"] = json.loads(lines[0])["sessionTitle"]
                    return rows

                return read

        result = self._run(Unmasked, "test_a_key_in_the_title_and_the_last_prompt_is_masked")
        self.assertEqual((1, []), (len(result.failures), result.errors), result.failures)


if __name__ == "__main__":
    unittest.main()
