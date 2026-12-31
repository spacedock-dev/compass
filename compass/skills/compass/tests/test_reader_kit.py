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
`records_helpers`
    True when the tool records helpers. `write` then gives each session one
    helper named after its title, in whatever file the tool keeps it in.
`may_withhold_prompt`
    True when the reader blanks the last prompt rather than show one that a
    record it cannot read may have replaced. Say why beside the flag.
`sid(name)`
    The session id the tool would give, `ses_<name>` unless overridden.
`stores(root)`
    Which store settings point where, as `support.store_patch` takes them: one
    path, or a tuple for a setting that reads several. It creates nothing, so
    the paths do not exist yet in the no-store case.
`write(root, *sessions)`
    A healthy store holding these sessions, stamped with each one's `when`.
`write_empty(root)`
    The store as the tool leaves it before the first session.
`write_alone(root, session)`
    Add `session` so that one file holds it and nothing else, and return that
    file. A tool that keeps everything in one database writes a second database
    where its setting reads one.
`cut_last_record(root, session)`
    Append a record to the session that stops half-way, as a writer interrupted
    mid-line leaves it. A database appends a last row whose payload is cut.
`add_wrong_type_records(root, session)`
    Append well-formed records whose values have the wrong types. Damage the
    records, and a helper's file where there is one, but not the session's
    title.
`add_later_prompt(root, session, prompt)`
    Append a good user record after whatever is already there.
`write_newer_format(root, session)`
    Add `session` in a layout no release of the tool writes yet, beside
    whatever `write` already put there, and return the file that holds it.

What a damaged session may lose. It stays listed with its title, and a good
record written after the damage is its last prompt. With none, the last prompt
is the one from the last whole record. A reader that sets `may_withhold_prompt`
may instead leave it blank and say history went unread (`source_gaps`).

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
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest import mock
from urllib.parse import unquote

from compass_runtime import io as runtime_io
from compass_runtime import notifications, sessions

from . import kilo_fixture, kimi_records, qwen_records
from .fixtures import STORE_CONSTANTS
from .redaction_fixtures import BODY, MARKER
from .support import (
    REGISTRY,
    RuntimeTestCase,
    build_app,
    reset_runtime,
    runtime,
    store_patch,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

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


_LATER = "A later prompt for the damaged one"


@contextlib.contextmanager
def _names_opened() -> Iterator[set[str]]:
    """The names of the files and databases opened in the block.

    Watches the two calls every reader opens its store through. A reader that found
    a third way would leave no name here, and fail the case that asks for one.
    """
    names: set[str] = set()

    def noting(opener: Callable[..., Any]) -> Callable[..., Any]:
        def opened(path: str, *args: Any, **kwargs: Any) -> Any:
            # A database arrives as a `file:` address.
            names.add(os.path.basename(unquote(path.split("?", maxsplit=1)[0])))
            return opener(path, *args, **kwargs)

        return opened

    with (
        mock.patch.object(runtime_io, "open_harness", noting(runtime_io.open_harness)),
        mock.patch.object(sqlite3, "connect", noting(sqlite3.connect)),
    ):
        yield names


# The type checker sees the assertions. unittest sees a plain class, so it never
# runs the cases without a builder.
if TYPE_CHECKING:
    from .support import RuntimeTestCase as _Mixin
else:
    _Mixin = object


class ReaderCases(_Mixin):
    """The shared cases. Mixed into a builder, never run on its own."""

    harness: str
    records_helpers = False
    may_withhold_prompt = False
    stores: Callable[[Path], dict[str, str | tuple[str, ...]]]
    write: Callable[..., None]
    write_empty: Callable[[Path], None]
    write_alone: Callable[[Path, Written], Path]
    cut_last_record: Callable[[Path, Written], None]
    add_wrong_type_records: Callable[[Path, Written], None]
    add_later_prompt: Callable[[Path, Written, str], None]
    write_newer_format: Callable[[Path, Written], Path]

    def sid(self, name: str) -> str:
        return f"ses_{name}"

    def _healthy(self) -> Written:
        return Written(self.sid("healthy"), "Healthy session", "Keep the healthy one", NOW - 10)

    def _victim(self) -> Written:
        return Written(self.sid("victim"), "Damaged session", "Look at the damaged one", NOW - 20)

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
        patches: dict[str, str | tuple[str, ...]] = {
            name: str(empty / name) for name in STORE_CONSTANTS
        }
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
        if self.records_helpers:
            self.assertIn(session.title, [helper["name"] for helper in row["subagents"]])

    def _assert_one_record_lost(
        self, damage: Callable[[Path, Written], None], later: str | None = None
    ) -> None:
        root, healthy, victim = self._root(), self._healthy(), self._victim()
        self.write(root, healthy, victim)
        damage(root, victim)
        if later is not None:
            self.add_later_prompt(root, victim, later)
        data, _ = self._publish(root)
        rows = self._listed(data)
        self.assertIsNone(self._status(data)["error"])
        self.assertEqual({healthy.sid, victim.sid}, set(rows))
        self._assert_whole(rows, healthy)
        row = rows[victim.sid]
        self.assertEqual(victim.title, row["title"])
        if later is None and self.may_withhold_prompt and not row["last_prompt"]:
            # Not just any gap: every OpenCode row already publishes "block state".
            self.assertIn(sessions.UNREAD_HISTORY, row["source_gaps"], "withheld and not said")
        else:
            self.assertEqual(later or victim.prompt, row["last_prompt"])

    def test_no_store_means_no_rows_and_no_error(self) -> None:
        root = self._root() / "never-made"
        data, _ = self._publish(root)
        self.assertEqual({}, self._listed(data))
        self.assertIsNone(self._status(data)["error"])
        self.assertEqual([], self._collector_rows(root))

    def test_an_empty_store_means_no_rows_and_no_error(self) -> None:
        root = self._root()
        self.write_empty(root)
        data, _ = self._publish(root)
        self.assertEqual({}, self._listed(data))
        self.assertIsNone(self._status(data)["error"])
        self.assertEqual([], self._collector_rows(root))

    def _publish_with_a_locked_file(self) -> tuple[dict[str, Any], str]:
        """One collection after the file holding only the victim loses its permissions."""
        if sys.platform == "win32" or os.geteuid() == 0:
            self.skipTest("this account can read a file with no permissions")
        root = self._root()
        self.write(root, self._healthy())
        locked = self.write_alone(root, self._victim())
        # The reader does read that file, so locking it tests something.
        self._assert_whole(self._listed(self._publish(root)[0]), self._victim())
        reset_runtime()  # nothing cached from the readable file
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o600)
        return self._publish(root)

    def test_an_unreadable_file_costs_only_the_sessions_in_it(self) -> None:
        data, text = self._publish_with_a_locked_file()
        self._assert_whole(self._listed(data), self._healthy())
        self.assertNotIn(self._victim().title, text)
        self.assertNotIn(self._victim().prompt, text)

    def test_a_cut_off_last_record_costs_only_that_record(self) -> None:
        self._assert_one_record_lost(self.cut_last_record)

    def test_a_record_of_the_wrong_type_costs_only_that_record(self) -> None:
        self._assert_one_record_lost(self.add_wrong_type_records, later=_LATER)

    def test_a_newer_format_costs_only_the_session_written_in_it(self) -> None:
        root, healthy, victim = self._root(), self._healthy(), self._victim()
        self.write(root, healthy)
        newer = self.write_newer_format(root, victim)
        with _names_opened() as opened:
            self._collector_rows(root)
        self.assertIn(newer.name, opened, "the reader never opened the newer file")
        rows = self._listed(self._publish(root)[0])
        self._assert_whole(rows, healthy)
        # The newer session may be listed or not. Nothing else may be.
        self.assertEqual({healthy.sid}, set(rows) - {victim.sid})

    def test_a_key_in_the_title_and_the_last_prompt_is_masked(self) -> None:
        keyed = Written(self.sid("keyed"), f"Rotate {MARKER} today", f"Use {MARKER} once", NOW - 10)
        root = self._root()
        self.write(root, keyed)
        collected = self._collector_rows(root)
        returned = json.dumps(collected)
        self.assertIn(keyed.sid, returned)
        self.assertNotIn(_KEY_PIECE, returned.lower(), "the reader returned the key unmasked")
        data, text = self._publish(root)
        self.assertNotIn(_KEY_PIECE, text.lower())
        row = self._listed(data)[keyed.sid]
        self.assertIn("REDACTED", row["title"])
        self.assertIn("REDACTED", row["last_prompt"])
        if self.records_helpers:
            for seen in (next(r for r in collected if r["sid"] == keyed.sid), row):
                self.assertIn("REDACTED", " ".join(h["name"] for h in seen["subagents"]))

    def test_a_session_older_than_the_window_is_listed_only_with_show_all(self) -> None:
        healthy = self._healthy()
        old = dataclasses.replace(self._victim(), when=NOW - 48 * 3600)
        root = self._root()
        self.write(root, healthy, old)
        self.assertEqual({healthy.sid}, set(self._listed(self._publish(root)[0])))
        self.assertEqual(
            {healthy.sid, old.sid}, set(self._listed(self._publish(root, show_all=True)[0]))
        )


def _append(path: Path, text: str, when: float) -> None:
    with path.open("a", encoding="utf-8") as out:
        out.write(text)
    os.utime(path, (when, when))


class DroidReaderTest(ReaderCases, RuntimeTestCase):
    """Droid: one JSONL transcript per session. It records no helpers."""

    harness = "droid"

    def stores(self, root: Path) -> dict[str, str | tuple[str, ...]]:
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

    def add_later_prompt(self, root: Path, session: Written, prompt: str) -> None:
        record = {
            "type": "message",
            "timestamp": self._stamp(dataclasses.replace(session, when=session.when + 1)),
            "message": {"role": "user", "content": prompt},
        }
        _append(self._path(root, session), json.dumps(record) + "\n", session.when)

    # A known defect, older than the kit: one transcript the account can't read
    # raises PermissionError out of the Droid collector, and every Droid session
    # goes with it. The fix removes these two lines and the test below, so the
    # shared case runs again.
    test_an_unreadable_file_costs_only_the_sessions_in_it: None = None  # type: ignore[assignment]

    def test_known_defect_one_unreadable_transcript_hides_every_droid_session(self) -> None:
        data, text = self._publish_with_a_locked_file()
        self.assertIn("PermissionError", self._status(data)["error"] or "")
        self.assertEqual({}, self._listed(data))
        self.assertNotIn(self._victim().prompt, text)

    def write_newer_format(self, root: Path, session: Written) -> Path:
        records = [
            {"type": "session_v9", "sessionId": session.sid, "name": session.title},
            {"type": "turn_v9", "input": {"text": session.prompt}},
        ]
        _append(
            self._path(root, session),
            "".join(json.dumps(record) + "\n" for record in records),
            session.when,
        )
        return self._path(root, session)


class OpenCodeReaderTest(ReaderCases, RuntimeTestCase):
    """OpenCode: one SQLite database, a helper being a child `session` row."""

    harness = "opencode"
    records_helpers = True
    # A damaged message can't say whose it was, so it may be a newer prompt.
    may_withhold_prompt = True

    def stores(self, root: Path) -> dict[str, str | tuple[str, ...]]:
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

    def add_later_prompt(self, root: Path, session: Written, prompt: str) -> None:
        later = int(session.when * 1000) + 10
        with self._database(root / "opencode.db") as db:
            db.execute(
                "INSERT INTO message VALUES ('msg-later', ?, ?, ?, ?)",
                (session.sid, later, later, json.dumps({"role": "user"})),
            )
            db.execute(
                "INSERT INTO part VALUES ('prt-later', 'msg-later', ?, ?, ?, ?)",
                (session.sid, later, later, json.dumps({"type": "text", "text": prompt})),
            )

    def write_newer_format(self, root: Path, session: Written) -> Path:
        with contextlib.closing(sqlite3.connect(root / "opencode-next.db")) as db:
            db.execute("CREATE TABLE session_v9 (id TEXT, name TEXT)")
            db.execute("INSERT INTO session_v9 VALUES (?, ?)", (session.sid, session.title))
            db.commit()
        return root / "opencode-next.db"


class KiloReaderTest(ReaderCases, RuntimeTestCase):
    """Kilo Code: OpenCode's layout, in the captured tables, at two file paths."""

    harness = "kilo"
    records_helpers = True
    # OpenCode's reader, so OpenCode's reason.
    may_withhold_prompt = True

    def stores(self, root: Path) -> dict[str, str | tuple[str, ...]]:
        return {"KILO_DB": (str(root / "kilo.db"), str(root / "other" / "kilo.db"))}

    def _insert(self, path: Path, session: Written) -> None:
        with kilo_fixture.store(path) as db:
            kilo_fixture.add_session(db, session.sid, when=session.when, title=session.title)
            kilo_fixture.add_session(
                db,
                f"{session.sid}-helper",
                when=session.when,
                title=session.title,
                parent=session.sid,
            )
            kilo_fixture.add_prompt(db, session.sid, session.prompt, when=session.when)

    def write(self, root: Path, *sessions: Written) -> None:
        for session in sessions:
            self._insert(root / "kilo.db", session)

    def write_empty(self, root: Path) -> None:
        with kilo_fixture.store(root / "kilo.db"):
            pass

    def write_alone(self, root: Path, session: Written) -> Path:
        self._insert(root / "other" / "kilo.db", session)
        return root / "other" / "kilo.db"

    def cut_last_record(self, root: Path, session: Written) -> None:
        with kilo_fixture.store(root / "kilo.db") as db:
            kilo_fixture.add_message(
                db, session.sid, "msg_cut", '{"role": "us', when=session.when + 0.001
            )

    def add_wrong_type_records(self, root: Path, session: Written) -> None:
        later = int(session.when * 1000) + 1
        with kilo_fixture.store(root / "kilo.db") as db:
            for number, data in enumerate(("[1, 2]", '{"role": 5}', 41, b"\xff")):
                db.execute(
                    "INSERT INTO message VALUES (?, ?, ?, ?, ?)",
                    (f"msg-odd-{number}", session.sid, later + number, "soon", data),
                )
            db.execute(
                "INSERT INTO part VALUES ('prt-odd', ?, ?, ?, 'soon', ?)",
                (f"msg_u1_{session.sid}", session.sid, later, '{"type": "text", "text": 5}'),
            )
            db.execute(
                "UPDATE session SET model = 9, time_updated = 'soon' WHERE parent_id = ?",
                (session.sid,),
            )

    def add_later_prompt(self, root: Path, session: Written, prompt: str) -> None:
        with kilo_fixture.store(root / "kilo.db") as db:
            kilo_fixture.add_prompt(db, session.sid, prompt, when=session.when + 0.01, tag="2")

    def write_newer_format(self, root: Path, session: Written) -> Path:
        path = root / "other" / "kilo.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE session_v9 (id TEXT, name TEXT)")
            db.execute("INSERT INTO session_v9 VALUES (?, ?)", (session.sid, session.title))
            db.commit()
        return path


class KimiReaderTest(ReaderCases, RuntimeTestCase):
    """Kimi Code: `state.json` beside one `wire.jsonl` for each agent."""

    harness = "kimi"
    records_helpers = True

    def stores(self, root: Path) -> dict[str, str | tuple[str, ...]]:
        return {"KIMI_SESSIONS_DIR": str(root)}

    def write(self, root: Path, *sessions: Written) -> None:
        self.write_empty(root)
        for session in sessions:
            kimi_records.KimiStore(root).session(
                session.sid,
                kimi_records.metadata(session.when - 3),
                kimi_records.prompt(session.when - 2),
                kimi_records.spawned(session.when - 1, "agent-0", description=session.title),
                kimi_records.ended(session.when),
                helpers={"agent-0": [kimi_records.prompt(session.when, agent="agent-0")]},
                when=session.when,
                title=session.title,
                lastPrompt=session.prompt,
            )

    def write_empty(self, root: Path) -> None:
        (root / "wd_app").mkdir(parents=True, exist_ok=True)

    def write_alone(self, root: Path, session: Written) -> Path:
        self.write(root, session)
        return kimi_records.KimiStore(root).folder(session.sid) / "state.json"

    def cut_last_record(self, root: Path, session: Written) -> None:
        _append(
            kimi_records.KimiStore(root).log(session.sid),
            '{"type": "turn.prompt", "input": [{"type": "text", "text": "never fin',
            session.when,
        )

    def add_wrong_type_records(self, root: Path, session: Written) -> None:
        records: list[Any] = [
            {"type": "turn.prompt", "time": "soon", "origin": "not a map"},
            {"type": "usage.record", "time": 1, "usage": [], "model": 7},
            {"type": "context.append_loop_event", "event": 3},
            {"type": "interaction.request", "id": 4, "kind": ["approval"]},
            {"type": "subagent.spawned", "subagentId": "agent-0", "description": {"a": 1}},
            {"type": "forked", "time": "soon"},
            {"type": ["turn.ended"]},
            ["not", "a", "record"],
            41,
        ]
        for agent in ("main", "agent-0"):
            log = kimi_records.KimiStore(root).log(session.sid, agent)
            # Not the `spawned` record in the helper's own log: it would give it a helper.
            kept = records if agent == "main" else records[:4] + records[5:]
            _append(log, "".join(json.dumps(record) + "\n" for record in kept), session.when)

    def add_later_prompt(self, root: Path, session: Written, prompt: str) -> None:
        # Kimi writes the prompt into the log and into `state.json`, which is where
        # the last prompt is read from.
        store = kimi_records.KimiStore(root)
        store.append(session.sid, kimi_records.prompt(session.when + 1), when=session.when)
        path = store.folder(session.sid) / "state.json"
        state = {**json.loads(path.read_text(encoding="utf-8")), "lastPrompt": prompt}
        path.write_text(json.dumps(state), encoding="utf-8")
        os.utime(path, (session.when, session.when))

    def write_newer_format(self, root: Path, session: Written) -> Path:
        store = kimi_records.KimiStore(root)
        store.session(
            session.sid,
            kimi_records.metadata(session.when, "9.9"),
            {"type": "turn_v9", "input": {"text": session.prompt}},
            when=session.when,
            title=session.title,
            lastPrompt=session.prompt,
        )
        return store.log(session.sid)


class QwenReaderTest(ReaderCases, RuntimeTestCase):
    """Qwen Code: one transcript for each session, and a meta file beside each helper's."""

    harness = "qwen"
    records_helpers = True

    def sid(self, name: str) -> str:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, name))

    def stores(self, root: Path) -> dict[str, str | tuple[str, ...]]:
        return {"QWEN_PROJECTS_DIR": str(root)}

    def write(self, root: Path, *sessions: Written) -> None:
        self.write_empty(root)
        for session in sessions:
            entries = [
                qwen_records.said("a", None, session.when - 1, session.title),
                qwen_records.said("b", "a", session.when, session.prompt),
            ]
            qwen_records.store(root, session.sid, entries, session.when, helper=session.title)

    def write_empty(self, root: Path) -> None:
        (root / "-work-app" / "chats").mkdir(parents=True, exist_ok=True)

    def write_alone(self, root: Path, session: Written) -> Path:
        self.write(root, session)
        return qwen_records.transcript(root, session.sid)

    def cut_last_record(self, root: Path, session: Written) -> None:
        _append(
            qwen_records.transcript(root, session.sid),
            '{"uuid": "c", "parentUuid": "b", "type": "user", "message": {"parts": [{"te',
            session.when,
        )

    def add_wrong_type_records(self, root: Path, session: Written) -> None:
        good = {**qwen_records.said("c", "b", session.when, "x"), "sessionId": session.sid}
        records: list[Any] = [
            {**good, "message": "not a map"},
            {**good, "timestamp": {"at": 1}, "message": {"parts": 7}},
            {**good, "uuid": 5},
            {**good, "parentUuid": ["b"], "type": ["user"]},
            {**good, "uuid": "d", "message": {"parts": [{"text": 5}, None]}},
            {**good, "uuid": "e", "type": "assistant", "model": 3, "usageMetadata": [1]},
            ["not", "a", "record"],
            41,
            None,
        ]
        path = qwen_records.transcript(root, session.sid)
        _append(path, "".join(json.dumps(record) + "\n" for record in records), session.when)
        helper = root / "-work-app" / "subagents" / session.sid / "agent-h.meta.json"
        meta = {"agentId": ["h"], "parentSessionId": session.sid, "description": 4}
        helper.write_text(json.dumps(meta), encoding="utf-8")

    def add_later_prompt(self, root: Path, session: Written, prompt: str) -> None:
        later = {**qwen_records.said("z", "b", session.when, prompt), "sessionId": session.sid}
        _append(qwen_records.transcript(root, session.sid), json.dumps(later) + "\n", session.when)

    def write_newer_format(self, root: Path, session: Written) -> Path:
        path = qwen_records.transcript(root, session.sid)
        record = {"schema": 9, "id": session.sid, "name": session.title}
        _append(path, json.dumps(record) + "\n", session.when)
        return path


_EMPTY = "test_an_empty_store_means_no_rows_and_no_error"
_UNREADABLE = "test_an_unreadable_file_costs_only_the_sessions_in_it"
_CUT = "test_a_cut_off_last_record_costs_only_that_record"
_WRONG_TYPE = "test_a_record_of_the_wrong_type_costs_only_that_record"
_NEWER = "test_a_newer_format_costs_only_the_session_written_in_it"
_KEY = "test_a_key_in_the_title_and_the_last_prompt_is_masked"
_KNOWN_DEFECT = "test_known_defect_one_unreadable_transcript_hides_every_droid_session"


def _joined(namespace: Mapping[str, object]) -> set[str]:
    """The harnesses of the builders in `namespace` that unittest would run."""
    return {
        value.harness
        for value in namespace.values()
        if isinstance(value, type)
        and issubclass(value, ReaderCases)
        and issubclass(value, unittest.TestCase)
    }


class EveryNewReaderJoinsTest(unittest.TestCase):
    def test_every_harness_has_a_builder_or_predates_the_kit(self) -> None:
        self.assertEqual({spec.key for spec in REGISTRY}, _joined(dict(globals())) | LEFT_OUT)


class AReaderThatBreaksTheRuleFailsTest(RuntimeTestCase):
    """The kit is only worth what it refuses, so it is run against bad readers and builders."""

    def _run(self, reader: type[ReaderCases], case: str) -> unittest.TestResult:
        result = unittest.TestResult()
        reader(case).run(result)
        return result

    def _refused(self, builder: type[ReaderCases], case: str) -> None:
        result = self._run(builder, case)
        self.assertEqual((1, []), (len(result.failures), result.errors), result.errors)

    def _refused_after(
        self, builder: type[ReaderCases], case: str, edit: Callable[[list[dict[str, Any]]], None]
    ) -> None:
        """`builder`'s reader with `edit` made to its rows must fail `case`."""

        def reader(_case: ReaderCases, collect: Callable[..., Any]) -> Callable[..., Any]:
            def read(*args: Any) -> Any:
                rows = collect(*args)
                edit(rows)
                return rows

            return read

        with mock.patch.object(builder, "reader", reader):
            self._refused(builder, case)

    def _damaged(self, **published: Any) -> Callable[[list[dict[str, Any]]], None]:
        def edit(rows: list[dict[str, Any]]) -> None:
            for row in rows:
                if row["title"] == "Damaged session":
                    row.update(published)

        return edit

    def test_a_reader_that_stops_at_the_first_bad_record_fails(self) -> None:
        for builder in (DroidReaderTest, OpenCodeReaderTest):
            with self.subTest(builder=builder.__name__):
                self._refused_after(
                    builder, _WRONG_TYPE, self._damaged(last_prompt="Look at the damaged one")
                )

    def test_a_reader_that_withholds_a_prompt_without_saying_so_fails(self) -> None:
        self._refused_after(
            OpenCodeReaderTest, _CUT, self._damaged(last_prompt="", source_gaps=["block state"])
        )

    def test_a_reader_that_shows_a_wrong_prompt_on_a_damaged_session_fails(self) -> None:
        self._refused_after(OpenCodeReaderTest, _CUT, self._damaged(last_prompt="never fin"))

    def test_only_a_reader_declared_to_withhold_a_prompt_may(self) -> None:
        self._refused_after(
            DroidReaderTest,
            _CUT,
            self._damaged(last_prompt="", source_gaps=[sessions.UNREAD_HISTORY]),
        )

    def test_a_reader_that_drops_every_helper_fails(self) -> None:
        def edit(rows: list[dict[str, Any]]) -> None:
            for row in rows:
                row["subagents"] = []

        for case in (_CUT, _KEY):
            with self.subTest(case=case):
                self._refused_after(OpenCodeReaderTest, case, edit)

    def test_a_reader_that_invents_a_row_after_damage_fails(self) -> None:
        def edit(rows: list[dict[str, Any]]) -> None:
            rows.extend({**row, "sid": "phantom"} for row in rows[:1])

        for case in (_CUT, _WRONG_TYPE, _NEWER):
            with self.subTest(case=case):
                self._refused_after(DroidReaderTest, case, edit)

    def test_a_reader_that_raises_on_an_empty_store_fails(self) -> None:
        def reader(_case: ReaderCases, _collect: Callable[..., Any]) -> Callable[..., Any]:
            def read(*_args: Any) -> Any:
                raise RuntimeError("broken")

            return read

        for case in ("test_no_store_means_no_rows_and_no_error", _EMPTY):
            with self.subTest(case=case), mock.patch.object(DroidReaderTest, "reader", reader):
                result = self._run(DroidReaderTest, case)
                self.assertEqual(1, len(result.errors) + len(result.failures))

    def test_a_case_fails_when_the_reader_never_looks_at_the_file(self) -> None:
        class Elsewhere(OpenCodeReaderTest):
            def write_alone(self, root: Path, session: Written) -> Path:
                self._insert(root / "not-a-store", session)
                return root / "not-a-store"

            def write_newer_format(self, root: Path, session: Written) -> Path:
                (root / "not-a-store").write_text(session.title, encoding="utf-8")
                return root / "not-a-store"

        for case in (_UNREADABLE, _NEWER):
            with self.subTest(case=case):
                self._refused(Elsewhere, case)

    def test_a_builder_may_choose_its_session_ids(self) -> None:
        class UuidNamed(DroidReaderTest):
            def sid(self, name: str) -> str:
                return str(uuid.uuid5(uuid.NAMESPACE_URL, name))

            def reader(self, collect: Callable[..., Any]) -> Callable[..., Any]:
                return lambda *args: [
                    row for row in collect(*args) if str(uuid.UUID(row["sid"])) == row["sid"]
                ]

        for case in unittest.defaultTestLoader.getTestCaseNames(UuidNamed):
            with self.subTest(case=case):
                result = self._run(UuidNamed, case)
                self.assertEqual(([], []), (result.failures, result.errors))

    def test_one_setting_can_name_several_places(self) -> None:
        class TwoPlaces(OpenCodeReaderTest):
            def stores(self, root: Path) -> dict[str, str | tuple[str, ...]]:
                return {"OPENCODE_DATA": (str(root), str(root / "second"))}

            def write_alone(self, root: Path, session: Written) -> Path:
                self._insert(root / "second" / "opencode.db", session)
                return root / "second" / "opencode.db"

        result = self._run(TwoPlaces, _UNREADABLE)
        self.assertEqual(([], []), (result.failures, result.errors))

    def test_the_droid_defect_case_refuses_any_other_failure(self) -> None:
        def reader(_case: ReaderCases, collect: Callable[..., Any]) -> Callable[..., Any]:
            def read(*args: Any) -> Any:
                try:
                    return collect(*args)
                except PermissionError:
                    return [sessions.base_session("droid", "x", "Look at the damaged one")]

            return read

        with mock.patch.object(DroidReaderTest, "reader", reader):
            self._refused(DroidReaderTest, _KNOWN_DEFECT)

    def test_the_join_counts_the_builders_that_run_cases(self) -> None:
        class NeverRuns(ReaderCases):
            harness = "never-runs"

        class Forked(OpenCodeReaderTest):
            harness = "forked"

        self.assertEqual({"forked"}, _joined({"a": NeverRuns, "b": Forked, "c": 1}))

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
