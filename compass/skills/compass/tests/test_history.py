"""The history store: what this server observed, kept on this machine.

`SECURITY.md`'s "Local history (the session history store)" section is the
contract these tests hold the code to. The bounds are DEC-6's ruling (Linear
DRC-4234), not this file's preferences, and the expected values here are
literals or come from `test_sessions.DECLARED_SESSION_FIELDS` rather than from
`history.py`'s own constants — a test that reads the subject's constants proves
only that the subject is self-consistent.
"""

from __future__ import annotations

import contextlib
import io as std_io
import itertools
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar
from unittest import mock
from urllib.parse import urlencode

from compass_runtime import (
    history,
    notifications,
    project_context,
    terminal_client,
    transcript_lookup,
)
from compass_runtime import io as runtime_io
from compass_runtime import sessions as runtime_sessions
from compass_runtime.config import COMPASS_HOME_ENV, STORE_ENV_VARS
from compass_runtime.redaction import patterns
from compass_runtime.redaction import rows as redaction_rows

from .support import (
    SERVER_PATH,
    handler_sources,
    make_config,
    make_server,
    serve_until_closed,
)
from .support import os_name as support_os_name

if TYPE_CHECKING:
    from compass_runtime.config import RuntimeConfig

# Every field that can carry operator text onto a row. The first four are the
# ones the contract's never-list enumerates; the last four are the nested
# carriers it does not, which the runtime itself enumerates and which a store
# retaining whole rows would retain. AC2 exists because the never-list is
# incomplete against the row.
#
# The Spacedock one is here because AC1 bans the `spacedock` key while nothing
# gave that ban a value to find: a widening that routed a workflow or entity
# title into the existing `project` field would pass AC1 (the key set is
# unchanged) and pass AC2 (no sentinel to look for), which was demonstrated
# with the text on disk and 46 tests green.
# Separated by `_` rather than `-`, and that is the point rather than a style.
# `history._bounded_project` trims a dash-joined label to its last two segments,
# so a sentinel routed into `project` reached the store as `SPACEDOCK-e8` while
# an `assertNotIn` for `SENTINEL-SPACEDOCK-e8` stayed green — the oracle below
# could be defeated by the truncation it is supposed to see through. Neither
# separator the bound splits on appears in these strings, so any prefix of one
# that survives a trim is still a substring of the whole.
SENTINELS = {
    "title": "SENTINEL_TITLE_e1",
    "last_prompt": "SENTINEL_PROMPT_e2",
    "state_detail": "SENTINEL_DETAIL_e3",
    "instruction": "SENTINEL_INSTRUCTION_e4",
    "task_subject": "SENTINEL_TASKSUBJECT_e5",
    "task_active_form": "SENTINEL_ACTIVEFORM_e6",
    "subagent_name": "SENTINEL_SUBAGENT_e7",
    "spacedock_workflow": "SENTINEL_SPACEDOCK_e8",
}


def loaded_row(state: str = "working", *, last_activity: float = 1_000.0) -> dict[str, Any]:
    """A published row carrying operator text in every field that can hold it."""
    row = runtime_sessions.base_session("claude", "sid-1", "recce/compass")
    row.update(
        {
            "state": state,
            "last_activity": last_activity,
            "own_activity": last_activity,
            "title": SENTINELS["title"],
            "last_prompt": SENTINELS["last_prompt"],
            "state_detail": SENTINELS["state_detail"],
            "instruction": {"text": SENTINELS["instruction"], "kind": "plan"},
            "tasks": [
                {
                    "subject": SENTINELS["task_subject"],
                    "activeForm": SENTINELS["task_active_form"],
                    "status": "in_progress",
                }
            ],
            "subagents": [{"name": SENTINELS["subagent_name"], "sid": "child-1"}],
            "spacedock": {
                "role": "first-officer",
                "workflows": [{"label": SENTINELS["spacedock_workflow"], "stages": []}],
            },
        }
    )
    return row


def stub_spec(rows: list[dict[str, Any]]) -> Any:
    """A harness whose collector returns these rows, shaped as a real one shapes."""
    from compass_runtime import harness_registry  # noqa: PLC0415
    from compass_runtime import sessions as rs  # noqa: PLC0415

    def discover(config: Any, state: Any) -> bool:
        del config, state
        return True

    def collect(
        config: Any, state: Any, now: float, window_hours: float, show_all: bool
    ) -> list[dict[str, Any]]:
        del config, state, now, window_hours, show_all
        out = []
        for row in rows:
            session = rs.base_session("claude", row["sid"], "recce/compass")
            session.update(row)
            out.append(session)
        return out

    return harness_registry.HarnessSpec(
        key="claude", label="Claude", discover=discover, collect=collect
    )


def stub_application(
    config: RuntimeConfig,
    rows: list[dict[str, Any]],
    sink: list[str],
    *,
    now: float = 5_000.0,
    lane: bool = True,
) -> Any:
    """An application over one stub harness, built the way the CLI builds one."""
    from compass_runtime import aggregate  # noqa: PLC0415
    from compass_runtime import history as h  # noqa: PLC0415
    from compass_runtime.state import build_runtime_state  # noqa: PLC0415

    state = build_runtime_state(config, started=1_700_000_000.0)
    application = aggregate.Application(
        config,
        state,
        (stub_spec(rows),),
        native_notifier=lambda platform: f"stub@{platform}",
        popup_notifier=lambda *_: None,
        diagnostic_sink=sink.append,
        clock=lambda: now,
    )
    if lane:
        application.history_lane = h.Lane(config, diagnostic_sink=sink.append)
    return application


def seed_claude_transcript(projects: Path, encoded: str, *, when: float) -> Path:
    """One Claude transcript with no `cwd` record anywhere in it.

    The missing `cwd` is the trigger M-1 turns on: `project_from_cwd` returns
    "" and the collector falls back to the encoded directory name. It is also
    what gives `--diagnose` a row to record, which is what M-5's assertions
    need to mean anything.
    """
    from datetime import UTC, datetime  # noqa: PLC0415

    stamp = datetime.fromtimestamp(when, tz=UTC).isoformat()
    transcript = projects / encoded / "a1b2c3d4-0000-0000-0000-000000000000.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text(
        "\n".join(
            json.dumps(record)
            for record in (
                {
                    "type": "user",
                    "uuid": "u1",
                    "timestamp": stamp,
                    "message": {"content": "hello"},
                },
                {
                    "type": "assistant",
                    "timestamp": stamp,
                    "message": {"usage": {"output_tokens": 10}, "content": []},
                },
            )
        )
        + "\n",
        encoding="utf-8",
    )
    os.utime(transcript, (when, when))
    return transcript


def isolated_environment(state_home: str, user_home: str) -> dict[str, str]:
    """Every path-bearing variable pointed somewhere empty.

    `--diagnose` collects, so without this the assertions below would be about
    whichever harnesses the machine running the suite happens to have. The
    arbiter who reproduced the retention finding recorded the trap: redirecting
    `CLAUDE_CONFIG_DIR` alone leaves the real Codex and Droid stores producing
    transitions, and those would write the very file these tests say must not
    exist.
    """
    env = {"HOME": user_home, "USERPROFILE": user_home, COMPASS_HOME_ENV: state_home}
    env.update({name: os.path.join(user_home, name.lower()) for name in STORE_ENV_VARS})
    return env


def no_instance() -> Any:
    """`lifecycle.instance_status` reporting nothing on the port.

    Patched rather than probed, because `--forget` refuses while a dashboard
    answers and the machine running the suite may well have one on the default
    port: without this, whether the delete happens would depend on the
    developer's own dashboard.
    """
    from compass_runtime import lifecycle  # noqa: PLC0415

    return mock.patch.object(
        lifecycle,
        "instance_status",
        return_value={"state": "absent", "port": 4553, "pid": None, "log": ""},
    )


def run_one_shot_cli(argv: list[str], env: dict[str, str]) -> int:
    """One `cli.main()` over an isolated environment, with no socket bound.

    Stdout is captured rather than left to the runner: `--diagnose` prints a
    full store report, and forty lines of it per test buries whatever the suite
    was actually saying.
    """
    import contextlib  # noqa: PLC0415
    import io as std_io  # noqa: PLC0415

    from compass_runtime import cli, http_api  # noqa: PLC0415

    with (
        mock.patch.dict(os.environ, env),
        mock.patch.object(sys, "argv", ["server.py", *argv]),
        # Binding a socket here would be the defect: a one-shot command must
        # exit without ever standing a server up.
        mock.patch.object(http_api, "CompassHTTPServer") as served,
        contextlib.redirect_stdout(std_io.StringIO()),
    ):
        code = cli.main()
    served.assert_not_called()
    return int(code)


class StoredAndPublishedControlsTest(unittest.TestCase):
    def test_stored_labels_and_published_rows_remove_the_same_unsafe_characters(self) -> None:
        characters = "a\0b\u202ec\u2069d"
        self.assertEqual(redaction_rows.safe_text(characters, 256), history._text(characters))


class HistoryStoreTestCase(unittest.TestCase):
    """One temporary state home per test, so no test reads another's store."""

    def setUp(self) -> None:
        self._home = tempfile.TemporaryDirectory()
        self.addCleanup(self._home.cleanup)
        self.state_home = self._home.name
        self.diagnostics: list[str] = []

    def config(self, **changes: Any) -> RuntimeConfig:
        fields: dict[str, Any] = {
            "state_home": self.state_home,
            "state_dir": Path(self.state_home),
            "os_name": support_os_name(),
        }
        fields.update(changes)
        return make_config(**fields)

    def store_bytes(self, config: RuntimeConfig) -> bytes:
        with open(history.store_path(config), "rb") as handle:
            return handle.read()


class NothingPromptDerivedReachesTheStoreTest(HistoryStoreTestCase):
    """AC2: nothing in the store is prompt-derived, proven against a fixture
    that would carry it.

    Read at the bytes rather than at the schema on purpose. A schema assertion
    passes for a store that retains `tasks` and `subagents` wholesale, because
    those keys are themselves published; what the never-list bans is the text
    inside them. Reading the file is the only check that catches a nested
    carrier, which is the exposure triage found the contract's never-list omits.
    """

    def test_no_operator_text_appears_anywhere_in_the_store_bytes(self) -> None:
        config = self.config()
        history.record(config, [loaded_row()], now=1_000.0)
        raw = self.store_bytes(config)
        for field, sentinel in SENTINELS.items():
            with self.subTest(field=field):
                self.assertNotIn(
                    sentinel.encode("utf-8"),
                    raw,
                    f"{field} reached the history store",
                )

    def test_the_store_kept_the_observation_it_was_given(self) -> None:
        # The negative above is satisfiable by a store that writes nothing at
        # all, so it is paired with the positive: the recording cycle really did
        # run and really did keep the transition.
        config = self.config()
        history.record(config, [loaded_row()], now=1_000.0)
        payload = json.loads(self.store_bytes(config))
        self.assertEqual(1, len(payload["entries"]))
        self.assertEqual("working", payload["entries"][0]["state"])


class TheAnnotationBaselineIsAdmittedAndBoundedTest(HistoryStoreTestCase):
    """DEC-15b's first two admissions, end to end.

    The store's rule is that it holds nothing the live snapshot does not
    already serve. These two are served, on every row, and they are the only
    prompt-derived text in the record: what the reader typed one session should
    achieve and what they typed it should produce.
    """

    GOAL = "Capture every screen with live sessions"
    OUTPUT = "Six screenshots, one per screen"

    def annotated(self, state: str = "working", **fields: object) -> dict[str, object]:
        row = loaded_row(state)
        row.update(
            {
                "annotation_goal": self.GOAL,
                "annotation_line_1": self.OUTPUT,
                "annotation_line_1_source": "typed",
                "annotation_revision": 2,
                **fields,
            }
        )
        return row

    def test_the_words_the_reader_typed_reach_the_store_and_come_back(self) -> None:
        config = self.config()
        history.record(config, [self.annotated()], now=1_000.0)
        kept, reset = history.load(config)
        self.assertIsNone(reset)
        self.assertEqual(self.GOAL, kept[0]["annotation_goal"])
        self.assertEqual(self.OUTPUT, kept[0]["annotation_line_1"])
        self.assertEqual(2, kept[0]["annotation_revision"])

    def test_an_unannotated_row_stores_no_sentence_in_place_of_the_words(self) -> None:
        # The row carries an absence reason beside each field. Storing that is
        # storing a string nobody typed, in a store whose rule is that it holds
        # what a source published.
        config = self.config()
        row = loaded_row()
        row["annotation_goal_why"] = "No goal typed for this session."
        history.record(config, [row], now=1_000.0)
        kept, _reset = history.load(config)
        self.assertEqual("", kept[0]["annotation_goal"])
        self.assertNotIn(b"No goal typed", self.store_bytes(config))

    def test_editing_the_goal_records_a_transition_the_state_alone_would_miss(self) -> None:
        # Without the baseline in the transition comparison the store keeps the
        # old words until the session happens to move again, which makes its
        # copy stale by construction.
        config = self.config()
        history.record(config, [self.annotated()], now=1_000.0)
        history.record(
            config,
            [self.annotated(annotation_goal="A different goal", annotation_revision=3)],
            now=1_001.0,
        )
        kept, _reset = history.load(config)
        self.assertEqual(
            [self.GOAL, "A different goal"], [entry["annotation_goal"] for entry in kept]
        )

    def test_a_quiet_board_still_writes_nothing(self) -> None:
        # The widened comparison must not undo the dedupe it joined: the same
        # row twice is still one record.
        config = self.config()
        history.record(config, [self.annotated()], now=1_000.0)
        first = self.store_bytes(config)
        history.record(config, [self.annotated(last_activity=1_500.0)], now=1_500.0)
        self.assertEqual(first, self.store_bytes(config))

    def test_a_tampered_store_cannot_publish_a_container_as_the_goal(self) -> None:
        # This file is one any local process could have replaced, and every
        # field is re-validated on the way in. A mapping here would otherwise
        # reach the board.
        self.write_tampered({"annotation_goal": {"evil": 1}, "annotation_revision": "two"})
        kept, reset = history.load(self.config())
        self.assertIsNone(reset)
        self.assertEqual("", kept[0]["annotation_goal"])
        self.assertIsNone(kept[0]["annotation_revision"])

    def test_a_version_one_store_is_read_rather_than_discarded(self) -> None:
        # The migration, exercised for real now that a bump has happened. A v1
        # record is a v2 record with these three absent, and discarding one
        # would cost a reader fourteen days of history on an upgrade.
        self.assertEqual(4, history.SCHEMA_VERSION)
        self.assertEqual((1, 2, 3, 4), history.READABLE_VERSIONS)
        path = os.path.join(self.state_home, history.STORE_FILENAME)
        with open(path, "w") as handle:
            json.dump(
                {
                    "v": 1,
                    "entries": [
                        {
                            "harness": "claude",
                            "sid": "sid-1",
                            "project": "recce/compass",
                            "state": "working",
                            "last_activity": 1_000.0,
                        }
                    ],
                },
                handle,
            )
        kept, reset = history.load(self.config())
        self.assertIsNone(reset)
        self.assertEqual(1, len(kept))
        self.assertEqual("working", kept[0]["state"])
        self.assertEqual("", kept[0]["annotation_goal"])
        self.assertIsNone(kept[0]["annotation_revision"])

    def write_tampered(self, fields: dict[str, object]) -> None:
        path = os.path.join(self.state_home, history.STORE_FILENAME)
        entry = {
            "harness": "claude",
            "sid": "sid-1",
            "project": "recce/compass",
            "state": "working",
            "last_activity": 1_000.0,
            **fields,
        }
        with open(path, "w") as handle:
            json.dump({"v": history.SCHEMA_VERSION, "entries": [entry]}, handle)


class EveryStoredFieldIsAPublishedFieldTest(HistoryStoreTestCase):
    """AC1: every field in the store is a field the board publishes, and none is
    on the never-list.

    Both expected sets come from outside `history.py`: the published set is
    `test_sessions`'s hand-written declaration, and the ban list is a literal
    here. Reading `history.OBSERVATION_FIELDS` for both sides would prove only
    that the module agrees with itself.
    """

    # The contract's four named carriers plus the three nested ones it omits.
    # `spacedock` is a third nested object with the same exposure.
    BANNED = (
        "title",
        "last_prompt",
        "state_detail",
        "instruction",
        "tasks",
        "subagents",
        "spacedock",
    )

    def published_fields(self) -> frozenset[str]:
        from .test_sessions import DECLARED_SESSION_FIELDS  # noqa: PLC0415

        return frozenset(DECLARED_SESSION_FIELDS)

    def test_the_record_keeps_only_fields_the_board_already_publishes(self) -> None:
        record = history.observation(loaded_row())
        assert record is not None
        self.assertTrue(
            set(record) <= self.published_fields(),
            f"history keeps unpublished fields: {sorted(set(record) - self.published_fields())}",
        )

    def test_the_record_holds_no_operator_text_carrier(self) -> None:
        record = history.observation(loaded_row())
        assert record is not None
        self.assertEqual(frozenset(), frozenset(record) & frozenset(self.BANNED))

    def test_the_declared_field_tuple_is_what_a_record_actually_has(self) -> None:
        # Keeps the tuple the oracle above reads honest against the builder: a
        # field added to one and not the other would otherwise pass both.
        record = history.observation(loaded_row())
        assert record is not None
        self.assertEqual(set(history.OBSERVATION_FIELDS), set(record))

    def test_a_row_keyed_on_a_working_directory_is_not_what_gets_stored(self) -> None:
        # The never-list bans the paths the project label is derived from. The
        # label is kept (D4); a raw cwd is not, and no `cwd` key is published.
        record = history.observation(loaded_row())
        assert record is not None
        self.assertNotIn("cwd", record)
        self.assertEqual("recce/compass", record["project"])


class EvictionTest(HistoryStoreTestCase):
    """AC3: eviction is by age first and the cap cannot resurrect a dropped
    observation."""

    def entries(self, stamps: list[float]) -> list[history.Observation]:
        return [
            history.Observation(
                harness="claude",
                sid=f"s{int(stamp)}",
                project="p/q",
                state="working",
                last_activity=stamp,
                annotation_goal="",
                annotation_revision=None,
            )
            for stamp in stamps
        ]

    def test_records_outside_the_retention_window_are_gone(self) -> None:
        kept = history.evict(
            self.entries([100.0, 5_000.0]),
            now=10_000.0,
            retention_sec=6_000.0,
            max_bytes=1_048_576,
        )
        self.assertEqual([5_000.0], [e["last_activity"] for e in kept])

    def test_inside_the_window_the_size_cap_drops_the_oldest_first(self) -> None:
        # Falsified by a refuse-when-full policy like the dismissal store's,
        # under which the NEWEST records would be the ones missing.
        stamps = [float(x) for x in range(1_000, 1_100)]
        kept = history.evict(
            self.entries(stamps),
            now=1_100.0,
            retention_sec=1_000_000.0,
            max_bytes=400,
        )
        self.assertLess(len(kept), len(stamps))
        surviving = [e["last_activity"] for e in kept]
        self.assertEqual(sorted(surviving), surviving)
        self.assertEqual(max(stamps), surviving[-1], "the newest observation was evicted")
        self.assertNotIn(min(stamps), surviving, "the oldest observation survived the cap")

    def test_raising_the_cap_after_an_age_eviction_brings_nothing_back(self) -> None:
        config = self.config(history_retention_sec=500.0)
        history.record(config, [loaded_row(last_activity=1_000.0)], now=1_000.0)
        # A second collection, far enough on that the first observation is
        # outside the window, which writes the file without it.
        history.record(config, [loaded_row("idle", last_activity=9_000.0)], now=9_000.0)
        after_eviction = self.store_bytes(config)
        raised = self.config(history_retention_sec=500.0, history_max_bytes=8_388_608)
        entries, reset = history.load(raised)
        self.assertIsNone(reset)
        self.assertEqual(after_eviction, self.store_bytes(raised))
        self.assertNotIn(1_000.0, [e["last_activity"] for e in entries])


class OwnerOnlyWriteTest(HistoryStoreTestCase):
    """AC4: the file is created owner-only through a temp file and a rename."""

    @unittest.skipIf(os.name == "nt", "the mode is advisory on Windows")
    def test_the_store_is_owner_only_from_the_open_call(self) -> None:
        config = self.config()
        history.record(config, [loaded_row()], now=1_000.0)
        self.assertEqual(0o600, os.stat(history.store_path(config)).st_mode & 0o777)

    @unittest.skipIf(os.name == "nt", "the mode is advisory on Windows")
    def test_the_directory_is_owner_only(self) -> None:
        home = os.path.join(self.state_home, "nested")
        config = self.config(state_home=home, state_dir=Path(home))
        history.record(config, [loaded_row()], now=1_000.0)
        self.assertEqual(0o700, os.stat(home).st_mode & 0o777)

    def test_the_store_is_written_through_a_temp_file_and_renamed(self) -> None:
        # The atomicity half of AC4 had no oracle at all: writing in place
        # instead of temp-plus-rename passed all 46 tests in this file, and no
        # test in the repository asserted the shape for any store. Spied at the
        # two syscalls, so a simplification of the write path goes red here.
        config = self.config()
        target = history.store_path(config)
        opened: list[tuple[str, int | None]] = []
        renamed: list[tuple[str, str]] = []
        real_open, real_replace = os.open, os.replace

        def spy_open(path: Any, *args: Any, **kwargs: Any) -> int:
            # The mode argument, not merely the path. Recording the path alone
            # left AC4's own named falsifier green: `open()` then `os.chmod`
            # writes the same temp file to the same target, and only the mode
            # passed to the call tells the two apart while the file is on disk.
            mode = kwargs.get("mode", args[1] if len(args) > 1 else None)
            if args[0] & os.O_CREAT:
                opened.append((os.path.join(os.path.dirname(target), str(path)), mode))
            return int(real_open(path, *args, **kwargs))

        def spy_replace(src: Any, dst: Any, **kwargs: Any) -> None:
            renamed.append(
                (
                    os.path.join(os.path.dirname(target), str(src)),
                    os.path.join(os.path.dirname(target), str(dst)),
                )
            )
            real_replace(src, dst, **kwargs)

        with (
            mock.patch.object(os, "open", spy_open),
            mock.patch.object(os, "replace", spy_replace),
        ):
            self.assertTrue(history.save(config, [], diagnostic_sink=self.diagnostics.append))
        self.assertIn((target + ".lock", 0o600), opened)
        opened.remove((target + ".lock", 0o600))
        self.assertEqual(1, len(opened))
        path, mode = opened[0]
        self.assertTrue(path.endswith(".tmp"), path)
        self.assertNotEqual(target, path, "the target was opened directly")
        self.assertEqual(0o600, mode)
        self.assertEqual([(path, target)], renamed)

    def test_a_failed_write_leaves_no_temp_file_behind(self) -> None:
        # The rename fails, not `makedirs`: the old setup made `state_home` a
        # regular file, so `os.makedirs` raised before `os.open` was ever
        # reached and the test passed with zero temp files created and none to
        # clean up. Failing at the rename is the shape that leaves one behind.
        config = self.config()
        with mock.patch.object(os, "replace", side_effect=OSError("no rename")):
            self.assertFalse(
                history.save(
                    config,
                    [
                        history.Observation(
                            harness="claude",
                            sid="sid-1",
                            project="recce/compass",
                            state="working",
                            last_activity=1_000.0,
                            annotation_goal="",
                            annotation_revision=None,
                        )
                    ],
                    diagnostic_sink=self.diagnostics.append,
                ),
            )
        self.assertTrue(any("history store" in line for line in self.diagnostics))
        self.assertFalse(
            [name for name in os.listdir(self.state_home) if name.endswith(".tmp")],
            "the temp file was left behind",
        )
        self.assertFalse(os.path.exists(history.store_path(config)))


class UnreadableStoreIsDiscardedTest(HistoryStoreTestCase):
    """AC5: an unreadable store is discarded, the board starts empty, and the
    reason is distinguishable."""

    def write_store(self, payload: object) -> None:
        with open(os.path.join(self.state_home, history.STORE_FILENAME), "w") as handle:
            handle.write(payload if isinstance(payload, str) else json.dumps(payload))

    def test_corrupt_bytes_start_empty_and_report_a_corruption_reset(self) -> None:
        self.write_store("{not json at all")
        entries, reset = history.load(self.config())
        self.assertEqual((), entries)
        self.assertEqual(history.RESET_UNREADABLE, reset)

    def test_a_version_the_build_cannot_read_reports_a_version_reset(self) -> None:
        # D1: distinguishable from corruption, because a corruption reset may be
        # the user's disk and a version reset is ours.
        self.write_store({"v": history.SCHEMA_VERSION + 1, "entries": []})
        entries, reset = history.load(self.config())
        self.assertEqual((), entries)
        self.assertEqual(history.RESET_VERSION, reset)

    def test_every_version_this_build_names_is_read_rather_than_reset(self) -> None:
        """DEC-15b's admission path, and the reason it is not an equality check.

        Admitting an assessment field bumps the version, and under an equality
        check that bump discarded fourteen days of every existing user's
        history on upgrade. Nothing in the tree would have caught it: the store
        rebuilds itself from the next collection, so a wiped history looks like
        a quiet morning.
        """
        row = {
            "harness": "codex",
            "sid": "s1",
            "project": "compass",
            "state": "idle",
            "last_activity": 100.0,
        }
        for version in history.READABLE_VERSIONS:
            with self.subTest(version=version):
                self.write_store({"v": version, "entries": [row]})
                entries, reset = history.load(self.config())
                self.assertIsNone(reset)
                self.assertEqual(1, len(entries))
        self.assertIn(history.SCHEMA_VERSION, history.READABLE_VERSIONS)

    def test_a_version_that_is_not_a_number_is_refused(self) -> None:
        # `True in (1,)` is true in Python, so a boolean here read as version 1
        # under both this check and the equality check it replaced. This file is
        # one any local process could have written.
        for version in (True, "1", None, [1]):
            with self.subTest(version=version):
                self.write_store({"v": version, "entries": []})
                self.assertEqual(history.RESET_VERSION, history.load(self.config())[1])

    def test_a_store_larger_than_the_cap_is_discarded_unread(self) -> None:
        self.write_store({"v": history.SCHEMA_VERSION, "entries": []})
        entries, reset = history.load(self.config(history_max_bytes=4))
        self.assertEqual((), entries)
        self.assertEqual(history.RESET_UNREADABLE, reset)

    def test_the_two_reset_reasons_are_the_literals_the_header_will_read(self) -> None:
        # D1's distinguishable reason is the recommendation the gate ruled on,
        # and no test pinned either literal: setting `RESET_VERSION` to
        # "unreadable" passed 115 tests across three modules, so the assertion
        # that a corruption reset and a version reset differ could not fail.
        self.assertEqual("unreadable", history.RESET_UNREADABLE)
        self.assertEqual("version", history.RESET_VERSION)
        self.assertNotEqual(history.RESET_UNREADABLE, history.RESET_VERSION)

    def test_no_file_at_all_is_a_first_run_and_not_a_reset(self) -> None:
        # Reporting a reset here would tell a new user their history was lost.
        entries, reset = history.load(self.config())
        self.assertEqual((), entries)
        self.assertIsNone(reset)

    def test_one_malformed_record_does_not_discard_the_others(self) -> None:
        self.write_store(
            {
                "v": history.SCHEMA_VERSION,
                "entries": [
                    {
                        "harness": "claude",
                        "sid": "a",
                        "project": "p",
                        "state": "idle",
                        "last_activity": 5.0,
                    },
                    {"harness": "claude", "sid": "b"},
                ],
            }
        )
        entries, reset = history.load(self.config())
        self.assertIsNone(reset)
        self.assertEqual(["a"], [e["sid"] for e in entries])


class OffMeansOffTest(HistoryStoreTestCase):
    """AC6: with the store off, nothing is written and nothing is read back."""

    def test_nothing_is_written_when_the_store_is_off(self) -> None:
        config = self.config(history_enabled=False)
        history.record(config, [loaded_row()], now=1_000.0)
        self.assertFalse(os.path.exists(history.store_path(config)))

    def test_an_existing_store_is_not_read_back_when_off(self) -> None:
        # Falsified by gating only the write, which would leave the board
        # opening with a memory the user asked it not to keep.
        on = self.config()
        history.record(on, [loaded_row()], now=1_000.0)
        self.assertTrue(os.path.exists(history.store_path(on)))
        entries, reset = history.load(self.config(history_enabled=False))
        self.assertEqual((), entries)
        self.assertIsNone(reset)


class ForgetTest(HistoryStoreTestCase):
    """AC8's file half: `--forget` deletes the store whether or not it is on."""

    def test_the_file_is_removed(self) -> None:
        config = self.config()
        history.record(config, [loaded_row()], now=1_000.0)
        self.assertTrue(history.forget(config))
        self.assertFalse(os.path.exists(history.store_path(config)))

    def test_it_removes_the_file_even_with_the_store_disabled(self) -> None:
        # Falsified by deleting only when enabled: someone who turned the
        # feature off and then asked for the file to go must not be told there
        # was nothing to delete.
        on = self.config()
        history.record(on, [loaded_row()], now=1_000.0)
        self.assertTrue(history.forget(self.config(history_enabled=False)))
        self.assertFalse(os.path.exists(history.store_path(on)))

    def test_deleting_a_store_that_is_not_there_reports_it(self) -> None:
        self.assertFalse(history.forget(self.config()))


class TransitionsAreDerivedTest(HistoryStoreTestCase):
    """The record is a transition, not a sample: what makes the file grow with
    what changed rather than with how often the board was collected."""

    def test_an_unchanged_state_records_nothing_new(self) -> None:
        config = self.config()
        history.record(config, [loaded_row("working", last_activity=1_000.0)], now=1_000.0)
        history.record(config, [loaded_row("working", last_activity=1_100.0)], now=1_100.0)
        entries, _ = history.load(config)
        self.assertEqual(1, len(entries))

    def test_a_changed_state_is_recorded_once(self) -> None:
        config = self.config()
        history.record(config, [loaded_row("working", last_activity=1_000.0)], now=1_000.0)
        history.record(config, [loaded_row("idle", last_activity=1_100.0)], now=1_100.0)
        entries, _ = history.load(config)
        self.assertEqual(["working", "idle"], [e["state"] for e in entries])

    def test_the_baseline_survives_a_restart(self) -> None:
        # The baseline is read from the store rather than from process memory,
        # so the first collection after a restart does not re-record every
        # session's current state as a fresh transition.
        config = self.config()
        history.record(config, [loaded_row("working", last_activity=1_000.0)], now=1_000.0)
        history.record(config, [loaded_row("working", last_activity=2_000.0)], now=2_000.0)
        entries, _ = history.load(config)
        self.assertEqual(1, len(entries))

    def test_a_row_with_no_activity_reading_records_nothing(self) -> None:
        # One-sided on purpose: a 0 stamp is the declared default rather than a
        # measurement, and an observation stamped at the epoch is one age
        # eviction drops on its next pass.
        config = self.config()
        row = loaded_row()
        row["last_activity"] = 0
        history.record(config, [row], now=1_000.0)
        self.assertFalse(os.path.exists(history.store_path(config)))


class PublishedFieldTest(HistoryStoreTestCase):
    """The board carries the history, so a panel can be seeded from it.

    Built over stub harnesses the way `test_dismissals` is, because the subject
    is what `collect` publishes rather than what any real store contains.
    """

    def spec(self, rows: list[dict[str, Any]]) -> Any:
        return stub_spec(rows)

    def application(self, rows: list[dict[str, Any]], *, config: RuntimeConfig) -> Any:
        return stub_application(config, rows, self.diagnostics)

    def test_a_collection_publishes_the_observations_it_recorded(self) -> None:
        config = self.config()
        rows = [{"sid": "sid-1", "state": "working", "last_activity": 4_900.0}]
        payload = self.application(rows, config=config).collect(show_all=True)
        self.assertEqual(1, len(payload["history"]))
        self.assertEqual("working", payload["history"][0]["state"])
        self.assertEqual("recce/compass", payload["history"][0]["project"])

    def test_no_operator_text_reaches_the_published_field_either(self) -> None:
        # The store's bytes are checked by AC2; this is the other exit, because a
        # field published to the browser is as much a disclosure as a file.
        config = self.config()
        rows = [
            {
                "sid": "sid-1",
                "state": "working",
                "last_activity": 4_900.0,
                "title": SENTINELS["title"],
                "state_detail": SENTINELS["state_detail"],
                "tasks": [{"subject": SENTINELS["task_subject"], "status": "in_progress"}],
            }
        ]
        payload = self.application(rows, config=config).collect(show_all=True)
        published = json.dumps(payload["history"])
        for sentinel in SENTINELS.values():
            self.assertNotIn(sentinel, published)

    def test_the_field_is_absent_when_the_store_is_off(self) -> None:
        config = self.config(history_enabled=False)
        rows = [{"sid": "sid-1", "state": "working", "last_activity": 4_900.0}]
        payload = self.application(rows, config=config).collect(show_all=True)
        self.assertNotIn("history", payload)

    def test_a_version_reset_is_reported_to_the_header(self) -> None:
        with open(os.path.join(self.state_home, history.STORE_FILENAME), "w") as handle:
            json.dump({"v": history.SCHEMA_VERSION + 1, "entries": []}, handle)
        config = self.config()
        rows = [{"sid": "sid-1", "state": "working", "last_activity": 4_900.0}]
        payload = self.application(rows, config=config).collect(show_all=True)
        self.assertEqual(history.RESET_VERSION, payload["history_reset"])

    def test_a_clean_open_reports_no_reset(self) -> None:
        config = self.config()
        rows = [{"sid": "sid-1", "state": "working", "last_activity": 4_900.0}]
        payload = self.application(rows, config=config).collect(show_all=True)
        self.assertNotIn("history_reset", payload)

    def test_a_collection_with_no_lane_publishes_nothing_and_does_not_raise(self) -> None:
        # One shape for both ways of not recording: the key is present exactly
        # when the store is on and a lane is attached, which is the keying
        # `dismiss` uses. An empty series here would have to be told apart from
        # a board on which nothing has happened yet.
        config = self.config()
        rows = [{"sid": "sid-1", "state": "working", "last_activity": 4_900.0}]
        payload = stub_application(config, rows, self.diagnostics, lane=False).collect(
            show_all=True
        )
        self.assertNotIn("history", payload)
        self.assertFalse(os.path.exists(history.store_path(config)))


class LaneTest(HistoryStoreTestCase):
    """The recording lane, which is governed by `--no-history` alone."""

    def test_the_lane_records_and_returns_the_whole_history(self) -> None:
        from compass_runtime.history import Lane  # noqa: PLC0415

        config = self.config()
        lane = Lane(config, diagnostic_sink=self.diagnostics.append)
        first = lane.record([loaded_row("working", last_activity=1_000.0)], now=1_000.0)
        second = lane.record([loaded_row("idle", last_activity=1_100.0)], now=1_100.0)
        self.assertEqual(["working"], [e["state"] for e in first])
        self.assertEqual(["working", "idle"], [e["state"] for e in second])

    def test_the_lane_writes_nothing_when_the_store_is_off(self) -> None:
        from compass_runtime.history import Lane  # noqa: PLC0415

        config = self.config(history_enabled=False)
        lane = Lane(config, diagnostic_sink=self.diagnostics.append)
        self.assertEqual([], lane.record([loaded_row()], now=1_000.0))
        self.assertFalse(os.path.exists(history.store_path(config)))

    def test_the_reset_reason_is_latched_for_the_life_of_the_run(self) -> None:
        # Re-derived per collection it would announce the reset once and then
        # fall silent while the board it emptied was still on screen, because
        # the first recording rewrites the store.
        from compass_runtime.history import Lane  # noqa: PLC0415

        with open(os.path.join(self.state_home, history.STORE_FILENAME), "w") as handle:
            handle.write("{corrupt")
        config = self.config()
        lane = Lane(config, diagnostic_sink=self.diagnostics.append)
        lane.record([loaded_row()], now=1_000.0)
        entries, reset = history.load(config)
        self.assertIsNone(reset, "the store on disk is readable again")
        self.assertEqual(1, len(entries))
        self.assertEqual(history.RESET_UNREADABLE, lane.notice())


class ForgetIsACommandAndNotARouteTest(HistoryStoreTestCase):
    """AC8: `--forget` deletes the store and exits, and adds no route."""

    def test_forget_deletes_the_store_and_exits_without_serving(self) -> None:
        import sys  # noqa: PLC0415
        from unittest import mock  # noqa: PLC0415

        from compass_runtime import cli, http_api, reading_policy  # noqa: PLC0415

        config = self.config()
        reading_policy.set_consent(config, True, now=1_000.0)
        reading_policy.reserve(config, now=1_000.0)
        history.record(config, [loaded_row()], now=1_000.0)
        path = history.store_path(config)
        self.assertTrue(os.path.exists(path))
        with (
            mock.patch.dict(os.environ, {"COMPASS_HOME": self.state_home}),
            mock.patch.object(sys, "argv", ["server.py", "--forget"]),
            # Nothing on the port: the delete is refused while a dashboard
            # answers, and whether one does is a property of the machine
            # running the suite rather than of the code (M-2).
            no_instance(),
            mock.patch("time.time", return_value=1_001.0),
            # Binding a socket here would be the defect: a one-shot command must
            # exit without ever standing a server up.
            mock.patch.object(http_api, "CompassHTTPServer") as served,
        ):
            code = cli.main()
        self.assertEqual(0, code)
        self.assertFalse(os.path.exists(path))
        served.assert_not_called()
        answer = reading_policy.status(config, now=1_001.0)
        self.assertFalse(answer["consent"])
        self.assertEqual(1, answer["used"])

    def test_forget_reports_when_there_was_nothing_to_delete(self) -> None:
        import sys  # noqa: PLC0415
        from unittest import mock  # noqa: PLC0415

        from compass_runtime import cli  # noqa: PLC0415
        from compass_runtime import io as runtime_io  # noqa: PLC0415

        with (
            mock.patch.dict(os.environ, {"COMPASS_HOME": self.state_home}),
            mock.patch.object(sys, "argv", ["server.py", "--forget"]),
            no_instance(),
            mock.patch.object(runtime_io, "diag") as diag,
        ):
            self.assertEqual(0, cli.main())
        self.assertIn("no history store", " ".join(str(c) for c in diag.call_args_list))

    def test_the_post_surface_did_not_grow(self) -> None:
        # The contract lists "a history file reachable over the port" as a
        # security bug, so the count is asserted rather than trusted: the
        # twenty-three-entry exact-match table plus the two prefix matches ahead of
        # it, and no path naming history among them. DRC-4681 added
        # `/api/correction`, which reads and writes nothing but its reply. The
        # session summary added `/api/summary` and `/api/summary/cancel`; neither
        # reads or writes session history. `/api/goal/find` reads the reader's prompts and
        # stores no history. `/api/live-monitor` holds an in-memory lease and writes nothing.
        # `/api/settings` writes the reader's reading limits and nothing of history.
        # `/api/reading-long-discard` retires an eligible recovery marker after
        # explicit acknowledgment; it neither serves nor forgets session history.
        # `/api/usage/claude` keeps two quota windows in memory and touches no history.
        import ast  # noqa: PLC0415
        from pathlib import Path  # noqa: PLC0415

        from compass_runtime import http_api  # noqa: PLC0415

        source = Path(http_api.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        post = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "do_POST"
        )
        tables = [node for node in ast.walk(post) if isinstance(node, ast.Dict)]
        self.assertEqual(1, len(tables), "do_POST grew a second route table")
        routes = [
            key.value
            for key in tables[0].keys
            if isinstance(key, ast.Constant) and isinstance(key.value, str)
        ]
        # Four are goal checks: one sets them, three hand the Stop hook its note. None reads history.
        self.assertEqual(28, len(routes))
        self.assertIn("/api/reading-long-discard", routes)
        prefixes = [
            node
            for node in ast.walk(post)
            if isinstance(node, ast.Attribute) and node.attr == "startswith"
        ]
        self.assertEqual(2, len(prefixes))
        self.assertEqual(
            {"/api/events/", "/api/interaction/"},
            {
                node.args[0].value
                for node in ast.walk(post)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "startswith"
                and isinstance(node.args[0], ast.Constant)
            },
        )
        for route in routes:
            self.assertNotIn("history", route)
            self.assertNotIn("forget", route)

    def test_no_get_route_serves_the_history_file(self) -> None:
        from pathlib import Path  # noqa: PLC0415

        from compass_runtime import focused_context  # noqa: PLC0415

        # Every file the request handler is made of, and the one that assembles what its focused
        # route answers with.
        assembly = Path(str(focused_context.__file__)).read_text(encoding="utf-8")
        for name, source in {**handler_sources(), "focused_context.py": assembly}.items():
            with self.subTest(file=name):
                self.assertNotIn(history.STORE_FILENAME, source)
                self.assertNotIn("/api/history", source)


class ATamperedStoreCannotReorderTheBoardTest(HistoryStoreTestCase):
    """The store is a file any local process could have replaced, and its four
    strings reach the DOM through `/api/data`.

    The write path is safe by construction: every value comes off a row that has
    already been through `rows.safe_text`. The read-back path is not, which is
    why `dismissals.py` bounds its own two strings on the way in and cites the
    same reason. This is that check, one store over.
    """

    def write_store(self, entry: dict[str, Any]) -> None:
        with open(os.path.join(self.state_home, history.STORE_FILENAME), "w") as handle:
            json.dump({"v": history.SCHEMA_VERSION, "entries": [entry]}, handle)

    def base(self, **changes: Any) -> dict[str, Any]:
        entry = {
            "harness": "claude",
            "sid": "sid-1",
            "project": "p/q",
            "state": "working",
            "last_activity": 1_000.0,
        }
        entry.update(changes)
        return entry

    def test_a_bidi_override_in_a_project_label_is_stripped(self) -> None:
        # U+202E reorders how everything after it renders, so a stored label
        # could make a row read as something it does not say.
        self.write_store(self.base(project="safe\u202egnop.exe"))
        entries, reset = history.load(self.config())
        self.assertIsNone(reset)
        self.assertNotIn("\u202e", entries[0]["project"])

    def test_control_characters_are_stripped_from_every_stored_string(self) -> None:
        self.write_store(
            self.base(harness="cla\x00ude", sid="s\x1bid", project="p\x7fq", state="wor\nking")
        )
        entries, _ = history.load(self.config())
        stored = entries[0]
        for field in ("harness", "sid", "project", "state"):
            with self.subTest(field=field):
                self.assertFalse(
                    any(ord(c) < 0x20 or ord(c) == 0x7F for c in str(stored[field])),
                    f"{field} kept a control character",
                )

    def test_an_overlong_stored_string_is_bounded(self) -> None:
        self.write_store(self.base(project="x" * 5_000))
        entries, _ = history.load(self.config())
        self.assertEqual(history.FIELD_CAP_CHARS, len(entries[0]["project"]))

    def test_the_zero_width_joiners_that_compose_an_emoji_survive(self) -> None:
        # ZWJ and ZWNJ cannot reorder text, and stripping them would break a
        # project label in Persian or several Indic scripts. Same carve-out
        # `records` makes, asserted here so an inlined table cannot drift into
        # the stricter range.
        self.write_store(self.base(project="a\u200cb\u200dc"))
        entries, _ = history.load(self.config())
        self.assertEqual("a\u200cb\u200dc", entries[0]["project"])


class NoOperatorTextSurvivesTheRealCollectionTest(HistoryStoreTestCase):
    """AC2 again, driven through `aggregate.collect` rather than a unit shim.

    The unit form of AC2 calls `history.record` directly, which proves the
    record is narrow but not that the caller hands it narrow rows. Since
    `aggregate` is what calls the lane, the fixture has to travel the real path:
    stub harness -> collect -> dedupe -> redaction -> overlays -> lane -> disk.
    A future caller that passed whole rows in would fail here and pass there.
    """

    def application(self, config: RuntimeConfig) -> Any:
        from compass_runtime import aggregate, harness_registry  # noqa: PLC0415
        from compass_runtime import history as h  # noqa: PLC0415
        from compass_runtime import sessions as rs  # noqa: PLC0415
        from compass_runtime.state import build_runtime_state  # noqa: PLC0415

        def discover(cfg: Any, st: Any) -> bool:
            del cfg, st
            return True

        def collect(
            cfg: Any, st: Any, now: float, window_hours: float, show_all: bool
        ) -> list[dict[str, Any]]:
            del cfg, st, now, window_hours, show_all
            # The full operator-text fixture, on a row a real collector shapes.
            row = rs.base_session("claude", "sid-1", "recce/compass")
            row.update(
                {
                    "state": "working",
                    "last_activity": 4_900.0,
                    "own_activity": 4_900.0,
                    "title": SENTINELS["title"],
                    "last_prompt": SENTINELS["last_prompt"],
                    "state_detail": SENTINELS["state_detail"],
                    "instruction": {"text": SENTINELS["instruction"], "kind": "plan"},
                    "tasks": [
                        {
                            "subject": SENTINELS["task_subject"],
                            "activeForm": SENTINELS["task_active_form"],
                            "status": "in_progress",
                        }
                    ],
                    "subagents": [{"name": SENTINELS["subagent_name"], "sid": "child-1"}],
                }
            )
            return [row]

        state = build_runtime_state(config, started=1_700_000_000.0)
        app = aggregate.Application(
            config,
            state,
            (
                harness_registry.HarnessSpec(
                    key="claude", label="Claude", discover=discover, collect=collect
                ),
            ),
            native_notifier=lambda platform: f"stub@{platform}",
            popup_notifier=lambda *_: None,
            diagnostic_sink=self.diagnostics.append,
            clock=lambda: 5_000.0,
        )
        app.history_lane = h.Lane(config, diagnostic_sink=self.diagnostics.append)
        return app

    def test_no_sentinel_reaches_the_store_through_the_real_collection(self) -> None:
        config = self.config()
        payload = self.application(config).collect(show_all=True)
        # The row really did carry the fixture through to publication.
        self.assertEqual(SENTINELS["title"], payload["sessions"][0]["title"])
        # And the store really was written by that same collection.
        raw = self.store_bytes(config)
        self.assertIn(b'"working"', raw)
        for field, sentinel in SENTINELS.items():
            with self.subTest(field=field):
                self.assertNotIn(sentinel.encode("utf-8"), raw, f"{field} reached the store")


class AQuietBoardDoesNotGrowTheStoreTest(HistoryStoreTestCase):
    """The lane writes on an observed transition and never per collection.

    A store that grew on every poll of a quiet board would be an unbounded
    writer: the coordinator collects at least every `reconcile_interval_sec`
    whether or not anything moved, so per-cycle appends would put roughly 2,880
    records a day per session into a fourteen-day store that nothing had
    happened in. The oracle is the file itself, not a record count: mtime and
    bytes both have to hold still.
    """

    def test_repeated_collections_of_an_unchanged_board_rewrite_nothing(self) -> None:
        config = self.config()
        history.record(config, [loaded_row("working", last_activity=1_000.0)], now=1_000.0)
        path = history.store_path(config)
        before_bytes = self.store_bytes(config)
        before_mtime = os.stat(path).st_mtime_ns

        # Twenty further collections, the state unchanged, activity advancing
        # the way a working session's does.
        for tick in range(20):
            history.record(
                config,
                [loaded_row("working", last_activity=1_100.0 + tick)],
                now=1_100.0 + tick,
            )

        self.assertEqual(before_bytes, self.store_bytes(config), "the store was rewritten")
        self.assertEqual(before_mtime, os.stat(path).st_mtime_ns, "the file was touched")
        entries, _ = history.load(config)
        self.assertEqual(1, len(entries))

    def test_a_quiet_board_with_no_store_yet_creates_no_file(self) -> None:
        # An idle row whose state never changes still records its first
        # observation, but never a second.
        config = self.config()
        history.record(config, [loaded_row("idle", last_activity=1_000.0)], now=1_000.0)
        first = self.store_bytes(config)
        for tick in range(5):
            history.record(config, [loaded_row("idle", last_activity=1_010.0 + tick)], now=1_010.0)
        self.assertEqual(first, self.store_bytes(config))


class AFallbackProjectLabelIsNotAPathTest(HistoryStoreTestCase):
    """M-1: the stored label is bounded where the record is derived, rather than
    trusted to be two segments already.

    Driven through the real Claude collector, because the row is where the path
    came from: with no `cwd` in a transcript's first records — 29 of the 3,888
    real transcripts on this machine, and 1 of the 27 written in a day — the
    collector falls back to `sessions.project_label`, which strips the encoded
    home prefix and returns every remaining segment of a home-relative path
    joined by `-`. The never-list bans "neither a session's working directory
    nor any path a tool touched", so the oracle is the store's own bytes.
    """

    # Six directories: repos/recce/recce-cloud-infra/.claude/worktrees/
    # drc-3976-finish, encoded the way Claude encodes one, under the fake home
    # `make_config` builds. A real measured value, not an invented one.
    ENCODED = (
        "-nonexistent-compass-test-repos-recce-recce-cloud-infra--claude-worktrees-drc-3976-finish"
    )
    PUBLISHED = "repos-recce-recce-cloud-infra--claude-worktrees-drc-3976-finish"
    BOUNDED = "3976-finish"

    def collected(self) -> tuple[RuntimeConfig, dict[str, Any]]:
        import dataclasses  # noqa: PLC0415
        import time  # noqa: PLC0415
        from types import MappingProxyType  # noqa: PLC0415

        from compass_runtime import cli  # noqa: PLC0415
        from compass_runtime.state import build_runtime_state  # noqa: PLC0415

        when = time.time()
        projects = Path(self.state_home) / "projects"
        seed_claude_transcript(projects, self.ENCODED, when=when)
        config = self.config()
        roots = dict(config.store_roots)
        roots["claude.projects"] = (str(projects),)
        config = dataclasses.replace(config, store_roots=MappingProxyType(roots))
        state = build_runtime_state(config, started=when - 10)
        application = cli.build_application(
            config, state, clock=lambda: when, diagnostic_sink=self.diagnostics.append
        )
        return config, application.collect(show_all=True)

    def test_a_reader_gets_a_masked_project_from_a_transcript_without_a_cwd(self) -> None:
        prefix = "sk_" + "test_"
        self.ENCODED = "-nonexistent-compass-test-team-" + prefix + "A" * 20
        config, payload = self.collected()
        expected = "team-" + prefix + patterns.SECRET_MARKER
        row = payload["sessions"][0]
        self.assertTrue(
            all(row[field] == expected for field in ("project", "project_name", "project_key"))
        )
        self.assertTrue(payload["history"][0]["project"] == expected)
        self.assertTrue(json.loads(self.store_bytes(config))["entries"][0]["project"] == expected)

    def test_the_row_and_the_store_agree_on_the_bounded_label(self) -> None:
        # Non-vacuity, and DR-8's fix in one assertion. The uncapped fallback
        # still returns the whole six-segment path, so there is a path to bound;
        # the row the collector publishes carries the bounded label instead, so
        # the board groups this project under the same name the store keeps.
        # Before the bound moved, the row carried the path and the two disagreed.
        config, payload = self.collected()
        self.assertEqual(self.PUBLISHED, runtime_sessions.project_label(config, self.ENCODED))
        self.assertEqual(self.BOUNDED, payload["sessions"][0]["project"])
        self.assertEqual(self.BOUNDED, payload["history"][0]["project"])

    def test_the_store_holds_two_segments_and_never_the_path(self) -> None:
        config, payload = self.collected()
        raw = self.store_bytes(config)
        stored = json.loads(raw)["entries"][0]["project"]
        self.assertEqual(2, len(stored.split("-")), f"stored {stored!r}")
        self.assertEqual("3976-finish", stored)
        for segment in (b"repos", b"recce", b"cloud-infra", b"worktrees", b"claude-"):
            self.assertNotIn(segment, raw, f"{segment!r} reached the store")
        self.assertEqual(1, len(payload["history"]))
        self.assertEqual(stored, payload["history"][0]["project"])

    def test_the_store_bounds_on_the_path_separator_and_never_on_a_dash(self) -> None:
        # DR-8. The store used to split a label with no `/` on `-`, which is the
        # one thing it cannot do correctly: a hyphenated directory name and a
        # dash-encoded path are the same string here, and every name below is a
        # real directory on the machine this was measured on. The bound now lives
        # at `sessions.bounded_project_label`, where the label is built from path
        # segments and the difference is known.
        cases = [
            ("my-cool-project", "my-cool-project"),
            ("recce-cloud-infra", "recce-cloud-infra"),
            ("spacedock-ensign-drc-4044", "spacedock-ensign-drc-4044"),
            ("docs-sync-next-ui-design-parity", "docs-sync-next-ui-design-parity"),
            ("alpha-beta-gamma-delta-epsilon-zeta", "alpha-beta-gamma-delta-epsilon-zeta"),
            # The `/` bound stays: a label from `project_from_cwd` is at most two
            # segments already, and anything wider did not come from there.
            ("recce/my-cool-repo", "recce/my-cool-repo"),
            ("a/b/c", "b/c"),
        ]
        for label, expected in cases:
            with self.subTest(label=label):
                record = history.observation({**loaded_row(), "project": label})
                assert record is not None
                self.assertEqual(expected, record["project"])


class ForgetPreservesStoresWhoseDashboardMayBeElsewhereTest(HistoryStoreTestCase):
    def setUp(self) -> None:
        super().setUp()
        # cli.main's shutdown calls supervise.kill_all, which shuts the runner for the whole
        # process; give each test its own so later modules in this worker stay open.
        from compass_runtime import supervise  # noqa: PLC0415

        patcher = mock.patch.object(supervise, "_SHUTDOWN", threading.Event())
        patcher.start()
        self.addCleanup(patcher.stop)

    LOCAL: ClassVar[dict[str, str]] = {
        "machine": "machine-a",
        "boot": "boot-a",
        "network": "net-a",
        "process": "pid-a",
    }

    def record_dashboard(self, port: int, environment: dict[str, str] | None) -> Path:
        path = Path(self.state_home, f"compass-{port}.json")
        state = {"state_format": 1, "pid": 4242, "started": 1.0, "port": port}
        path.write_text(json.dumps(state), encoding="utf-8")
        Path(str(path) + ".origin").write_text(
            json.dumps({**state, "environment": environment}), encoding="utf-8"
        )
        return path

    def seed_stores(self) -> dict[Path, bytes]:
        # Every cleanup target must survive a refusal, including consent settings.
        for name in (
            "compass-history.json",
            "compass-ends.json",
            "compass-annotations.json",
            "compass-summaries.json",
            "compass-copied-corrections.json",
            "declared-parents/claims.json",
        ):
            path = Path(self.state_home, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('{"keep": true}', encoding="utf-8")
        from compass_runtime import reading_policy  # noqa: PLC0415

        reading_policy.set_consent(self.config(), True, now=1_000.0)
        reading_policy.reserve(self.config(), now=1_000.0)
        history.record(self.config(), [loaded_row()], now=1_000.0)
        return self.snapshot()

    def snapshot(self) -> dict[Path, bytes]:
        return {p: p.read_bytes() for p in Path(self.state_home).rglob("*") if p.is_file()}

    def forget(self) -> tuple[int, str]:
        from compass_runtime import cli  # noqa: PLC0415

        with (
            mock.patch.dict(os.environ, {COMPASS_HOME_ENV: self.state_home}),
            no_instance(),
            contextlib.redirect_stdout(std_io.StringIO()) as output,
            contextlib.redirect_stderr(output),
        ):
            code = cli.main(["--forget"])
        return code, output.getvalue()

    def test_forget_keeps_every_store_when_a_dashboard_may_be_in_another_environment(self) -> None:
        from compass_runtime import lifecycle  # noqa: PLC0415

        for port in (4553, 9554):
            for dimension in ("machine", "network", "process"):
                with self.subTest(port=port, dimension=dimension):
                    path = self.record_dashboard(port, {**self.LOCAL, dimension: "elsewhere"})
                    before = self.seed_stores()
                    with (
                        mock.patch.object(
                            lifecycle, "environment_identity", return_value=self.LOCAL
                        ),
                        mock.patch.object(lifecycle, "_state_process_exists", return_value=False),
                    ):
                        code, said = self.forget()
                    self.assertNotEqual(0, code)
                    self.assertEqual(before, self.snapshot())
                    self.assertIn(str(path), said)
                    self.assertIn(f"--stop --port {port}", said)
                    self.assertIn("where", said)
                    path.unlink()
                    Path(str(path) + ".origin").unlink()

    def test_forget_names_every_preserved_store_when_the_selected_dashboard_is_running_or_busy(
        self,
    ) -> None:
        from compass_runtime import cli, lifecycle  # noqa: PLC0415

        self.record_dashboard(4553, self.LOCAL)
        for status in ("running", "busy"):
            with self.subTest(status=status):
                before = self.seed_stores()
                with (
                    mock.patch.dict(os.environ, {COMPASS_HOME_ENV: self.state_home}),
                    mock.patch.object(lifecycle, "environment_identity", return_value=self.LOCAL),
                    mock.patch.object(lifecycle, "_state_process_exists", return_value=True),
                    mock.patch.object(
                        lifecycle,
                        "instance_status",
                        return_value={
                            "state": status,
                            "port": 4553,
                            "pid": 4242,
                            "started": 1.0,
                            "log": "",
                        },
                    ),
                    contextlib.redirect_stdout(std_io.StringIO()) as output,
                    contextlib.redirect_stderr(output),
                ):
                    code = cli.main(["--forget"])
                self.assertNotEqual(0, code)
                self.assertEqual(before, self.snapshot())
                said = output.getvalue()
                for name in (
                    "compass-history.json",
                    "compass-ends.json",
                    "compass-annotations.json",
                    "compass-summaries.json",
                ):
                    self.assertIn(str(Path(self.state_home, name)), said)
                self.assertIn("running on port 4553", said)
                self.assertIn("--stop", said)

    def test_forget_keeps_stores_when_the_local_writer_is_live_or_its_death_is_unknown(
        self,
    ) -> None:
        from compass_runtime import lifecycle  # noqa: PLC0415

        path = self.record_dashboard(9554, self.LOCAL)
        for exists in (True, None):
            with self.subTest(exists=exists):
                before = self.seed_stores()
                with (
                    mock.patch.object(lifecycle, "environment_identity", return_value=self.LOCAL),
                    mock.patch.object(lifecycle, "_state_process_exists", return_value=exists),
                ):
                    code, said = self.forget()
                self.assertNotEqual(0, code)
                self.assertEqual(before, self.snapshot())
                self.assertIn(str(path), said)

    def test_forget_keeps_stores_when_the_state_or_its_origin_cannot_prove_ownership(self) -> None:
        from compass_runtime import lifecycle  # noqa: PLC0415

        for damage in ("legacy", "corrupt", "missing origin", "unknown environment", "mismatch"):
            with self.subTest(damage=damage):
                path = self.record_dashboard(9554, self.LOCAL)
                origin = Path(str(path) + ".origin")
                if damage == "legacy":
                    path.write_text('{"pid": 4242, "port": 9554, "started": 1}', encoding="utf-8")
                    origin.unlink()
                elif damage == "corrupt":
                    path.write_text("{", encoding="utf-8")
                elif damage == "missing origin":
                    origin.unlink()
                elif damage == "unknown environment":
                    self.record_dashboard(9554, None)
                else:
                    origin.write_text(origin.read_text().replace("4242", "4243"), encoding="utf-8")
                before = self.seed_stores()
                with (
                    mock.patch.object(lifecycle, "environment_identity", return_value=self.LOCAL),
                    mock.patch.object(lifecycle, "_state_process_exists", return_value=False),
                ):
                    code, said = self.forget()
                self.assertNotEqual(0, code)
                self.assertEqual(before, self.snapshot())
                self.assertIn(str(path), said)

    def test_forget_keeps_stores_when_the_folder_cannot_be_inspected(self) -> None:
        before = self.seed_stores()
        listdir = os.listdir

        def deny_state_home(path: str) -> list[str]:
            if path == self.state_home:
                raise PermissionError("state folder is unavailable")
            return listdir(path)

        with mock.patch.object(os, "listdir", side_effect=deny_state_home):
            code, said = self.forget()
        self.assertNotEqual(0, code)
        self.assertEqual(before, self.snapshot())
        self.assertIn(self.state_home, said)
        self.assertIn("Stop every dashboard", said)

    def test_forget_does_not_apply_local_reboot_cleanup_to_another_environment(self) -> None:
        from compass_runtime import lifecycle  # noqa: PLC0415

        path = self.record_dashboard(9554, {**self.LOCAL, "boot": "old-boot", "network": "other"})
        before = self.seed_stores()
        with (
            mock.patch.object(lifecycle, "environment_identity", return_value=self.LOCAL),
            mock.patch.object(lifecycle, "boot_started", return_value=2_000.0),
            mock.patch.object(lifecycle, "_state_process_exists", return_value=False),
        ):
            code, said = self.forget()
        self.assertNotEqual(0, code)
        self.assertEqual(before, self.snapshot())
        self.assertIn(str(path), said)

    def test_forget_keeps_stores_when_the_snapshot_writer_is_live_during_origin_replacement(
        self,
    ) -> None:
        from compass_runtime import lifecycle  # noqa: PLC0415

        path = self.record_dashboard(9554, self.LOCAL)
        before = self.seed_stores()
        read = lifecycle._read_record
        switched = False

        def replace_origin(config: RuntimeConfig, target: str) -> dict[str, Any] | None:
            nonlocal switched
            result = read(config, target)
            if target == str(path) + ".origin" and not switched:
                switched = True
                self.record_dashboard(9554, {**self.LOCAL, "boot": "old", "network": "other"})
            return result

        with (
            mock.patch.object(lifecycle, "_read_record", side_effect=replace_origin),
            mock.patch.object(lifecycle, "environment_identity", return_value=self.LOCAL),
            mock.patch.object(lifecycle, "boot_started", return_value=2_000.0),
            mock.patch.object(lifecycle, "_state_process_exists", return_value=True),
        ):
            code, said = self.forget()
        self.assertNotEqual(0, code)
        self.assertIn(str(path), said)
        # The live snapshot writer independently requires refusal; this does not
        # establish exclusion of a competing publication after a dead writer's read.
        before.pop(Path(str(path) + ".origin"))
        after = self.snapshot()
        after.pop(Path(str(path) + ".origin"))
        self.assertEqual(before, after)

    def test_forget_deletes_history_when_every_recorded_writer_is_proven_dead_here(self) -> None:
        from compass_runtime import lifecycle  # noqa: PLC0415

        for port in (4553, 9554):
            self.record_dashboard(port, self.LOCAL)
        self.seed_stores()
        with (
            mock.patch.object(lifecycle, "environment_identity", return_value=self.LOCAL),
            mock.patch.object(lifecycle, "_state_process_exists", return_value=False),
        ):
            code, _said = self.forget()
        self.assertEqual(0, code)
        self.assertFalse(Path(history.store_path(self.config())).exists())

    def test_a_dashboard_published_after_the_first_check_preserves_every_store(self) -> None:
        from compass_runtime import lifecycle  # noqa: PLC0415

        before = self.seed_stores()
        checked = lifecycle.forget_refusal
        published = False

        def publish_after_check(config: RuntimeConfig) -> str | None:
            nonlocal published
            refusal = checked(config)
            if not published:
                published = True
                lifecycle.write_state(config, 9554, started=2.0)
            return refusal

        with mock.patch.object(lifecycle, "forget_refusal", side_effect=publish_after_check):
            code, said = self.forget()
        self.assertNotEqual(0, code)
        self.assertIn("compass-9554.json", said)
        for path, contents in before.items():
            self.assertEqual(contents, path.read_bytes(), str(path))

    def test_a_dashboard_cannot_publish_until_every_cleanup_operation_has_finished(self) -> None:
        from compass_runtime import (  # noqa: PLC0415
            annotation_discard,
            copied_corrections,
            daemon_log,
            declared_parent_store,
            ends,
            lane_permission,
            lifecycle,
            summary_store,
        )

        self.seed_stores()
        attempts = []

        def during_cleanup(module: Any) -> Any:
            original = module.forget

            def attempt(config: RuntimeConfig, **kwargs: Any) -> Any:
                attempts.append(module.__name__)
                with self.assertRaisesRegex(daemon_log.StateOwnershipError, "cleanup|lifecycle"):
                    lifecycle.write_state(config, 9554, started=2.0)
                self.assertFalse(Path(self.state_home, "compass-9554.json").exists())
                return original(config, **kwargs)

            return attempt

        modules = (
            history,
            ends,
            annotation_discard,
            copied_corrections,
            summary_store,
            declared_parent_store,
            lane_permission,
        )
        with contextlib.ExitStack() as stack:
            for module in modules:
                stack.enter_context(
                    mock.patch.object(module, "forget", side_effect=during_cleanup(module))
                )
            code, said = self.forget()
        self.assertEqual(0, code, said)
        self.assertEqual(len(modules), len(attempts))
        self.assertTrue(lifecycle.write_state(self.config(), 9554, started=2.0))

    def test_an_interaction_start_refused_during_cleanup_cannot_recreate_history(self) -> None:
        from compass_runtime import (  # noqa: PLC0415
            cli,
            harness_registry,
            http_api,
            lifecycle,
            update_check,
        )

        self.seed_stores()
        path = Path(history.store_path(self.config()))
        registration = Path(self.state_home, "interaction-registration.json")
        delete_history = history.forget
        server_type = http_api.CompassHTTPServer
        startup_results = []

        def bind_ephemeral(address: Any, *args: Any, **kwargs: Any) -> Any:
            del address
            return server_type(("127.0.0.1", 0), *args, **kwargs)

        def at_readiness() -> None:
            self.assertTrue(Path(self.state_home, "compass-9554.json").exists())
            self.assertTrue(registration.exists())
            self.assertTrue(path.exists())

        def start_interaction() -> int:
            with (
                mock.patch.object(
                    harness_registry,
                    "default_harnesses",
                    return_value=(stub_spec([loaded_row(last_activity=time.time())]),),
                ),
                mock.patch.object(http_api, "CompassHTTPServer", side_effect=bind_ephemeral),
                mock.patch.object(server_type, "serve_forever", side_effect=at_readiness),
                mock.patch.object(lifecycle, "run_producer"),
                mock.patch.object(update_check, "start"),
                mock.patch.object(update_check, "print_startup_hint"),
            ):
                return cli.main(
                    [
                        "--port",
                        "9554",
                        "--no-events",
                        "--interaction-origin-session",
                        "claude:sid-1",
                        "--interaction-origin-registration-file",
                        str(registration),
                    ]
                )

        def delete_then_start(config: RuntimeConfig) -> bool:
            deleted = delete_history(config)
            self.assertTrue(deleted)
            self.assertFalse(path.exists())
            startup_results.append(start_interaction())
            return deleted

        with mock.patch.object(history, "forget", side_effect=delete_then_start):
            code, said = self.forget()
        self.assertEqual(0, code, said)
        self.assertEqual([1], startup_results)
        self.assertIn("lifecycle lock", said)
        self.assertFalse(registration.exists())
        self.assertFalse(path.exists(), "a refused startup recreated history during cleanup")

        with (
            mock.patch.dict(os.environ, {COMPASS_HOME_ENV: self.state_home}),
            contextlib.redirect_stdout(std_io.StringIO()),
        ):
            self.assertEqual(0, start_interaction())
        self.assertTrue(path.exists(), "a successful interaction startup still records history")

    def test_a_killed_cleanup_cannot_leave_a_lock_that_prevents_dashboard_startup(self) -> None:
        from compass_runtime import daemon_log, lifecycle  # noqa: PLC0415

        lock = Path(self.state_home, "compass-lifecycle.lock")
        script = (
            "import sys; from compass_runtime import cli, history, lifecycle; "
            "lifecycle.instance_status = lambda *a: {'state': 'absent'}; "
            "history.forget = lambda c: (print('deleting', flush=True), sys.stdin.read(), False)[-1]; "
            "sys.exit(cli.main(['--forget']))"
        )
        child = subprocess.Popen(
            [sys.executable, "-c", script],
            cwd=str(Path(history.__file__).parent.parent),
            env={**os.environ, COMPASS_HOME_ENV: self.state_home},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            assert child.stdout is not None
            self.assertEqual("deleting", child.stdout.readline().strip())
            with self.assertRaisesRegex(daemon_log.StateOwnershipError, "cleanup|lifecycle"):
                lifecycle.write_state(self.config(), 9554, started=2.0)
        finally:
            child.kill()
            child.communicate(timeout=10)
        self.assertTrue(lock.exists())
        self.assertTrue(lifecycle.write_state(self.config(), 9554, started=2.0))

    def test_cleanup_keeps_every_store_when_the_folder_lock_cannot_be_taken(self) -> None:
        from compass_runtime import io as runtime_io  # noqa: PLC0415

        before = self.seed_stores()
        for outcome in ("busy", "denied", "unsupported", "uncreatable"):
            with self.subTest(outcome=outcome):
                with mock.patch.object(
                    runtime_io, "held_file_lock", return_value=contextlib.nullcontext(outcome)
                ):
                    code, said = self.forget()
                self.assertNotEqual(0, code)
                self.assertIn("lock", said)
                self.assertEqual(before, self.snapshot())


class ForgetIsRefusedWhileADashboardCouldWriteItBackTest(HistoryStoreTestCase):
    """M-2: the delete has to survive the dashboard it is issued under.

    `--daemon` is the documented persistent shape and `--forget` is the only
    delete route, so the two meet: the lane latches its baseline on first read
    and never re-reads, so every deleted record came back on the next
    transition after the user was told `Compass: deleted ...`. Both halves are
    pinned, the refusal and the lane's own re-check, because the refusal can
    only see the port this invocation names.
    """

    def test_forget_refuses_and_keeps_the_store_while_an_instance_answers(self) -> None:
        from compass_runtime import cli, http_api, lifecycle  # noqa: PLC0415
        from compass_runtime import io as runtime_io  # noqa: PLC0415

        config = self.config()
        history.record(config, [loaded_row()], now=1_000.0)
        path = history.store_path(config)
        running = {"state": "running", "port": 4553, "pid": 4242, "started": 1.0, "log": ""}
        with (
            mock.patch.dict(os.environ, {COMPASS_HOME_ENV: self.state_home}),
            mock.patch.object(sys, "argv", ["server.py", "--forget"]),
            mock.patch.object(lifecycle, "instance_status", return_value=running) as probe,
            mock.patch.object(runtime_io, "diag") as diag,
            mock.patch.object(http_api, "CompassHTTPServer") as served,
        ):
            code = cli.main()
        self.assertEqual(1, code)
        self.assertTrue(os.path.exists(path), "the store was deleted under a live instance")
        said = " ".join(str(call) for call in diag.call_args_list)
        self.assertIn("--stop", said)
        # The same probe `--status` and `--stop` already use, on the port this
        # invocation names, so it needs neither a state file nor the home the
        # dashboard was started with.
        self.assertEqual(4553, probe.call_args.args[1])
        served.assert_not_called()

    def test_forget_refuses_while_an_instance_has_every_connection_in_use(self) -> None:
        # A dashboard at its connection cap is still running and would write the store back.
        from compass_runtime import cli, http_api, lifecycle  # noqa: PLC0415
        from compass_runtime import io as runtime_io  # noqa: PLC0415

        config = self.config()
        history.record(config, [loaded_row()], now=1_000.0)
        busy = {"state": "busy", "port": 4553, "pid": None}
        with (
            mock.patch.dict(os.environ, {COMPASS_HOME_ENV: self.state_home}),
            mock.patch.object(sys, "argv", ["server.py", "--forget"]),
            mock.patch.object(lifecycle, "instance_status", return_value=busy),
            mock.patch.object(runtime_io, "diag"),
            mock.patch.object(http_api, "CompassHTTPServer"),
        ):
            code = cli.main()
        self.assertEqual(1, code)
        self.assertTrue(os.path.exists(history.store_path(config)))

    def test_a_lane_does_not_write_back_a_store_deleted_under_it(self) -> None:
        config = self.config()
        lane = history.Lane(config, diagnostic_sink=self.diagnostics.append)
        lane.record([loaded_row("working", last_activity=1_000.0)], now=1_000.0)
        lane.record([loaded_row("idle", last_activity=1_100.0)], now=1_100.0)
        self.assertEqual(2, len(history.load(config)[0]))
        # The delete an instance on another port, or a hand, can still make.
        self.assertTrue(history.forget(config))
        published = lane.record([loaded_row("working", last_activity=1_200.0)], now=1_200.0)
        entries, _reset = history.load(config)
        self.assertEqual([1_200.0], [e["last_activity"] for e in entries])
        self.assertEqual(1, len(published), "the deleted records came back through the lane")


class ATamperedNumberDoesNotTakeTheBoardDownTest(HistoryStoreTestCase):
    """M-3: `Infinity`, `NaN`, and an integer no float can hold.

    `history.py` names this threat model four times — the file is one any local
    process could have replaced — and these three shapes passed the validation
    it had. Two of them cost the whole board rather than the history panel:
    `Infinity` made `json.dumps` emit a token `JSON.parse` rejects, so the
    entire `/api/data` body failed to parse, and a huge integer raised
    OverflowError out of `load` on every collection, so a live server answered
    HTTP 000 permanently and `--diagnose` crashed on the same line.
    """

    RECORD = '{"harness": "claude", "sid": "a", "project": "p", "state": "idle", '
    TAMPERED: ClassVar[dict[str, str]] = {
        "infinity": RECORD + '"last_activity": Infinity}',
        "nan": RECORD + '"last_activity": NaN}',
        "overflow": RECORD + '"last_activity": ' + "1" + "0" * 400 + "}",
    }

    def write(self, record: str) -> None:
        raw = '{"v": ' + str(history.SCHEMA_VERSION) + ', "entries": [' + record + "]}"
        with open(os.path.join(self.state_home, history.STORE_FILENAME), "w") as handle:
            handle.write(raw)

    def test_each_tampered_number_empties_the_store_and_reports_the_reset(self) -> None:
        for shape, record in self.TAMPERED.items():
            with self.subTest(shape=shape):
                self.write(record)
                entries, reset = history.load(self.config())
                self.assertEqual((), entries)
                self.assertEqual(history.RESET_UNREADABLE, reset)

    def test_the_published_body_carries_no_token_a_browser_would_reject(self) -> None:
        # The token is the oracle rather than a round trip: Python's own
        # `json.loads` accepts `Infinity` and `NaN` as an extension, and what
        # rejected the body was the browser's `JSON.parse`.
        self.write(self.TAMPERED["infinity"])
        config = self.config()
        rows = [{"sid": "sid-1", "state": "working", "last_activity": 4_900.0}]
        _revision, body = stub_application(config, rows, self.diagnostics).collect_json(
            show_all=True
        )
        self.assertNotIn(b"Infinity", body)
        self.assertNotIn(b"NaN", body)
        self.assertEqual(history.RESET_UNREADABLE, json.loads(body)["history_reset"])

    def test_a_row_carrying_a_non_finite_stamp_records_nothing(self) -> None:
        # The write path has no parse hook to lean on, and `stamp <= 0` is false
        # for NaN: the guard that rejects the declared default admitted the one
        # value that has no order, which is what distorts eviction.
        for stamp in (float("nan"), float("inf"), float("-inf"), 10**400):
            with self.subTest(stamp=repr(stamp)):
                self.assertIsNone(history.observation({**loaded_row(), "last_activity": stamp}))

    def test_a_record_carrying_a_non_finite_stamp_is_dropped_on_its_own(self) -> None:
        # `_entry` is the read-back validator and holds the guard independently
        # of the parse hooks, so a store reaching it by some other route cannot
        # seed a stamp with no order either.
        base = {"harness": "claude", "sid": "a", "project": "p", "state": "idle"}
        for stamp in (float("nan"), float("inf"), 10**400):
            with self.subTest(stamp=repr(stamp)):
                self.assertIsNone(history._entry({**base, "last_activity": stamp}))
        self.assertIsNotNone(history._entry({**base, "last_activity": 5.0}))

    def test_a_read_that_raises_discards_the_store_once_and_not_forever(self) -> None:
        # `_opened` was set after the read, so a raising `load` was retried on
        # every collection and the board never served again. Latched before it,
        # the store is discarded once with the reason the header names.
        config = self.config()
        lane = history.Lane(config, diagnostic_sink=self.diagnostics.append)
        with mock.patch.object(history, "load", side_effect=OverflowError("too large")) as read:
            first = lane.record([loaded_row("working", last_activity=1_000.0)], now=1_000.0)
            second = lane.record([loaded_row("idle", last_activity=1_100.0)], now=1_100.0)
        self.assertEqual(1, read.call_count, "the failing read was retried")
        self.assertEqual(history.RESET_UNREADABLE, lane.notice())
        self.assertEqual(["working"], [e["state"] for e in first])
        self.assertEqual(["working", "idle"], [e["state"] for e in second])

    def test_diagnose_still_runs_over_a_tampered_store(self) -> None:
        # `SKILL.md` sends the reader to --diagnose first whenever a harness is
        # missing, so the tool that reports the problem must not die of it.
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.write(self.TAMPERED["overflow"])
        code = run_one_shot_cli(["--diagnose"], isolated_environment(self.state_home, home.name))
        self.assertEqual(0, code)


class AQuietStoreStillExpiresTest(HistoryStoreTestCase):
    """M-4: retention was reachable only from a write.

    `evict` ran from `appended`, which returned before reaching it when no
    transition was produced, and neither `load` nor `_decode` evicted at all. So
    a finished project, an uninstalled harness, or a machine left running with
    nothing active kept its observations past the fourteen-day window — on disk
    and republished in `/api/data`.
    """

    NOW = 9_000_000.0
    AGED = 9_000_000.0 - 100 * 24 * 60 * 60  # a hundred days old

    def write_aged_store(self, config: RuntimeConfig, count: int = 5) -> None:
        entries = [
            {
                "harness": "claude",
                "sid": f"s{index}",
                "project": "p/q",
                "state": "idle",
                "last_activity": self.AGED + index,
            }
            for index in range(count)
        ]
        with open(history.store_path(config), "w") as handle:
            json.dump({"v": history.SCHEMA_VERSION, "entries": entries}, handle)

    def test_a_hundred_day_old_store_expires_with_no_transition_to_carry_it(self) -> None:
        config = self.config()
        self.write_aged_store(config)
        # A genuinely empty board: no rows at all, so nothing anywhere produces
        # a transition and the old path never reached `evict`.
        payload = stub_application(config, [], self.diagnostics, now=self.NOW).collect(
            show_all=True
        )
        self.assertEqual([], payload["history"], "expired observations were republished")
        self.assertEqual([], json.loads(self.store_bytes(config))["entries"])
        entries, reset = history.load(config)
        self.assertIsNone(reset)
        self.assertEqual((), entries)


class DiagnoseReadsAndNeverWritesTest(HistoryStoreTestCase):
    """M-5: `--diagnose` attached a recording lane and wrote the store.

    `SKILL.md` sends the reader to `--diagnose` first whenever a harness is
    missing, and it is the natural way to check that a delete took. One run into
    a clean `COMPASS_HOME` created a 26,086-byte store of 189 records spanning
    13.41 days, 176 of them outside `window_hours` and so records no serving
    collection could ever have made; `--forget && --diagnose` put the deleted
    file back.
    """

    def diagnosable_environment(self) -> dict[str, str]:
        """An isolated home with one discoverable session in it.

        The session is the point: `--diagnose` on a machine with no stores at
        all collects nothing and writes nothing whatever lane is attached, so an
        assertion made there would pass for the defect too. One transcript is
        enough to produce the transition that used to reach the file.
        """
        import time  # noqa: PLC0415

        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        env = isolated_environment(self.state_home, home.name)
        seed_claude_transcript(
            Path(env["CLAUDE_CONFIG_DIR"]) / "projects",
            "-nonexistent-compass-test-repos-recce-compass",
            when=time.time(),
        )
        return env

    def test_diagnose_over_a_discovered_session_leaves_no_store(self) -> None:
        env = self.diagnosable_environment()
        self.assertEqual(0, run_one_shot_cli(["--diagnose"], env))
        self.assertFalse(os.path.exists(os.path.join(self.state_home, history.STORE_FILENAME)))

    def test_forget_then_diagnose_does_not_put_the_store_back(self) -> None:
        config = self.config()
        history.record(config, [loaded_row()], now=1_000.0)
        env = self.diagnosable_environment()
        with no_instance():
            self.assertEqual(0, run_one_shot_cli(["--forget"], env))
        self.assertFalse(os.path.exists(history.store_path(config)))
        self.assertEqual(0, run_one_shot_cli(["--diagnose"], env))
        self.assertFalse(os.path.exists(history.store_path(config)), "--diagnose recreated it")


class TheSizeCapCostsOneSerialisationTest(HistoryStoreTestCase):
    """DR-1: the cap re-serialised the whole store once per dropped record.

    Measured before this change: 4.505 s and 593 `json.dumps` calls over a store
    an external tool had compacted, inside the collection memo lock on a thread
    that can be answering a request. And the premise the loop leaned on, that
    "an oversized store never reaches this loop", was false — `load` caps the
    raw file's bytes while `_payload` re-serialises 8.16% larger.
    """

    def entries(self, count: int) -> list[history.Observation]:
        return [
            history.Observation(
                harness="claude",
                sid=f"s{index:04d}",
                project="recce/compass",
                state="working",
                last_activity=1_000.0 + index,
                annotation_goal="",
                annotation_revision=None,
            )
            for index in range(count)
        ]

    def test_the_size_arithmetic_is_what_the_payload_actually_measures(self) -> None:
        # The replacement sizes the store from each record's own length, so this
        # is what keeps that arithmetic honest against the bytes `save` writes.
        for count in (0, 1, 2, 17):
            with self.subTest(records=count):
                records = self.entries(count)
                lengths = [len(json.dumps(dict(record))) for record in records]
                self.assertEqual(
                    len(history._payload(records)),
                    history._store_bytes(lengths),
                )

    def test_a_store_far_over_the_cap_lands_inside_it_and_drops_no_more(self) -> None:
        records = self.entries(600)
        kept = history.evict(records, now=1_600.0, retention_sec=1_000_000.0, max_bytes=2_000)
        self.assertLessEqual(len(history._payload(kept)), 2_000)
        self.assertEqual(records[-1]["last_activity"], kept[-1]["last_activity"])
        # And not one record more than it had to: putting the next-oldest back
        # exceeds the cap, which is what goes red if the arithmetic
        # over-subtracts and the loop drops too far.
        restored = [records[len(records) - len(kept) - 1], *kept]
        self.assertGreater(len(history._payload(restored)), 2_000)


class TheDefaultProductionPathRecordsTest(HistoryStoreTestCase):
    """DR-2: every history test drove the `--no-events` exit of
    `_apply_overlays`.

    Default flags take the other exit, because a coordinator is attached unless
    `--no-events` is passed. Mutating that exit to `return {}` disabled the
    whole feature for every default user — no store, no payload key — and left
    423 tests green.
    """

    def test_a_collection_with_a_coordinator_attached_still_records(self) -> None:
        from compass_runtime import observation  # noqa: PLC0415

        config = self.config()
        rows = [{"sid": "sid-1", "state": "working", "last_activity": 4_900.0}]
        application = stub_application(config, rows, self.diagnostics)
        # Constructed inert, exactly as `cli` constructs it before serving.
        application.overlays = observation.Observation(application)
        payload = application.collect(show_all=True)
        self.assertEqual(["working"], [e["state"] for e in payload["history"]])
        self.assertEqual(1, len(json.loads(self.store_bytes(config))["entries"]))


class ADismissedSessionsObservationSurvivesTest(HistoryStoreTestCase):
    """DR-3: the recording has to happen before the dismissal subtraction.

    A dismissal hides an alert; an observation that happened still happened.
    With the two lines swapped, a dismissed session's transitions are recorded
    not at all — and dismissing a row is a normal reader action rather than an
    edge case.
    """

    def test_the_row_is_subtracted_and_the_observation_is_still_recorded(self) -> None:
        from compass_runtime import dismissals  # noqa: PLC0415

        config = self.config()
        rows = [{"sid": "sid-1", "state": "working", "last_activity": 4_900.0}]
        application = stub_application(config, rows, self.diagnostics)
        self.assertTrue(
            dismissals.dismiss(
                config,
                application.state,
                "claude",
                "sid-1",
                now=5_000.0,
                diagnostic_sink=self.diagnostics.append,
            )
        )
        payload = application.collect(show_all=True)
        self.assertEqual([], payload["sessions"], "the mark did not hide the row")
        self.assertEqual(["working"], [e["state"] for e in payload["history"]])


class TheDedupeKeyIsPerSessionAndNotPerHarnessTest(HistoryStoreTestCase):
    """DR-4: no history test used more than one session.

    Collapsing the `(harness, sid)` baseline key to `harness` alone kept every
    test green and did two things, the second worse than the first: it
    suppressed a real transition, and it fabricated one that never happened —
    in a store whose entire contract is field provenance.
    """

    def row(self, sid: str, state: str, activity: float) -> dict[str, Any]:
        row = runtime_sessions.base_session("claude", sid, "recce/compass")
        row.update({"state": state, "last_activity": activity, "own_activity": activity})
        return row

    def test_two_sessions_keep_their_own_baselines(self) -> None:
        config = self.config()
        history.record(
            config,
            [self.row("sid-1", "working", 1_000.0), self.row("sid-2", "idle", 1_001.0)],
            now=1_001.0,
        )
        history.record(
            config,
            [self.row("sid-1", "working", 1_100.0), self.row("sid-2", "working", 1_101.0)],
            now=1_101.0,
        )
        entries, _reset = history.load(config)
        observed = [(e["sid"], e["state"], e["last_activity"]) for e in entries]
        self.assertEqual(
            [
                ("sid-1", "working", 1_000.0),
                ("sid-2", "idle", 1_001.0),
                ("sid-2", "working", 1_101.0),
            ],
            observed,
        )


class BothBoundsAreConfigurableTest(HistoryStoreTestCase):
    """The captain's ND-1 ruling: two knobs, so the contract's sentence is true.

    `SECURITY.md` said "Retention is 14 days by default, with a size cap, and
    both are configurable" while `build_runtime_config` accepted neither — the
    sentence was inherited verbatim from the plan doc the promotion came from,
    and nothing in the build could move either figure.
    """

    def parsed(self, argv: list[str]) -> Any:
        from compass_runtime import cli  # noqa: PLC0415

        return cli.build_parser().parse_args(argv)

    def built(self, argv: list[str]) -> RuntimeConfig:
        from compass_runtime import cli  # noqa: PLC0415

        with mock.patch.dict(os.environ, {COMPASS_HOME_ENV: self.state_home}):
            config, _state = cli.build_runtime(self.parsed(argv), started=1_700_000_000.0)
        return config

    def test_the_defaults_are_the_figures_the_contract_names(self) -> None:
        # Literals rather than the module's own constants: a test that reads the
        # subject's constants proves only that the subject agrees with itself,
        # and 14 days is what the promoted contract says in prose.
        config = self.built([])
        self.assertEqual(14 * 24 * 60 * 60, config.history_retention_sec)
        self.assertEqual(1_048_576, config.history_max_bytes)

    def test_both_flags_reach_the_configuration_the_lane_reads(self) -> None:
        config = self.built(["--history-days", "3", "--history-max-bytes", "4096"])
        self.assertEqual(3 * 24 * 60 * 60, config.history_retention_sec)
        self.assertEqual(4_096, config.history_max_bytes)

    def test_a_narrowed_window_is_the_window_the_lane_evicts_by(self) -> None:
        # The bound has to reach the eviction and not merely the dataclass, so
        # this drives a real lane: one observation a day old, a two-day window
        # narrowed to one, and the record has to be gone.
        config = self.built(["--history-days", "1"])
        lane = history.Lane(config, diagnostic_sink=self.diagnostics.append)
        day = 24 * 60 * 60.0
        lane.record([loaded_row("working", last_activity=1_000.0)], now=1_000.0)
        self.assertEqual(1, len(history.load(config)[0]))
        published = lane.record(
            [loaded_row("idle", last_activity=1_000.0 + 2 * day)], now=1_000.0 + 2 * day
        )
        self.assertEqual(["idle"], [e["state"] for e in published])
        self.assertEqual(["idle"], [e["state"] for e in history.load(config)[0]])

    def test_a_narrowed_cap_is_the_cap_the_lane_evicts_by(self) -> None:
        # DEC-22 adds four fields. Measure the actual single-row payload so
        # the test still asks whether the configured bound evicts, not whether
        # an obsolete hand-calculated size survives a schema admission.
        one = history.observation(loaded_row("working", last_activity=1_000.0))
        cap = len(json.dumps({"v": history.SCHEMA_VERSION, "entries": [one]}).encode()) + 8
        config = self.built(["--history-max-bytes", str(cap)])
        lane = history.Lane(config, diagnostic_sink=self.diagnostics.append)
        for tick, state in enumerate(("working", "idle", "working", "idle")):
            lane.record([loaded_row(state, last_activity=1_000.0 + tick)], now=1_000.0 + tick)
        kept, _reset = history.load(config)
        self.assertLessEqual(len(self.store_bytes(config)), cap)
        self.assertEqual(["idle"], [e["state"] for e in kept])
        self.assertEqual([1_003.0], [e["last_activity"] for e in kept])

    def test_neither_bound_accepts_a_nonsense_value(self) -> None:
        # Zero or negative is refused at parse time rather than clamped: a
        # window of zero days is a store that evicts everything it records,
        # which reads as broken rather than as off — and there is already a
        # switch that turns it off. Refused before a daemon can be respawned
        # with a bound the parent would not have accepted.
        for argv in (
            ["--history-days", "0"],
            ["--history-days", "-1"],
            ["--history-days", "nonsense"],
            ["--history-max-bytes", "0"],
            ["--history-max-bytes", "-4096"],
            ["--history-max-bytes", "1.5"],
        ):
            with (
                self.subTest(argv=" ".join(argv)),
                contextlib.redirect_stderr(std_io.StringIO()),
                self.assertRaises(SystemExit),
            ):
                self.parsed(argv)


class ADirectoryAtTheStorePathOpensEmptyTest(HistoryStoreTestCase):
    """DR-6: `load`'s `except OSError` branch was dead to the suite.

    Deleting it kept 93 tests green, and with it gone a directory at the store
    path raises IsADirectoryError out of `Lane._open` into `Application.collect`
    and breaks the board rather than opening it empty.
    """

    def test_load_reports_a_reset_rather_than_raising(self) -> None:
        os.mkdir(os.path.join(self.state_home, history.STORE_FILENAME))
        entries, reset = history.load(self.config())
        self.assertEqual((), entries)
        self.assertEqual(history.RESET_UNREADABLE, reset)

    def test_a_lane_over_a_directory_still_serves_the_collection(self) -> None:
        os.mkdir(os.path.join(self.state_home, history.STORE_FILENAME))
        config = self.config()
        lane = history.Lane(config, diagnostic_sink=self.diagnostics.append)
        published = lane.record([loaded_row("working", last_activity=1_000.0)], now=1_000.0)
        self.assertEqual(["working"], [e["state"] for e in published])
        self.assertEqual(history.RESET_UNREADABLE, lane.notice())
        self.assertTrue(any("history store" in line for line in self.diagnostics))


class ForegroundHistoryOutputTest(unittest.TestCase):
    @unittest.skipIf(support_os_name() == "nt", "Windows filenames cannot contain these controls")
    def test_a_failed_history_write_prints_one_readable_line_without_hidden_commands(self) -> None:
        from compass_runtime import cli  # noqa: PLC0415
        from compass_runtime.state import build_runtime_state  # noqa: PLC0415

        with tempfile.TemporaryDirectory() as home:
            root = Path(home, "\x1b]0;PWN\x07red\u202e\u200b\U000e0061\nFORGED SUCCESS\tend")
            root.mkdir()
            (root / "compass-history.json").mkdir()
            from compass_runtime.config import build_runtime_config  # noqa: PLC0415

            cfg = build_runtime_config(
                environ={"COMPASS_HOME": str(root)},
                platform_name="linux",
                os_name="posix",
                launcher_path=SERVER_PATH,
            )
            st = build_runtime_state(cfg, started=1000.0)
            with contextlib.redirect_stdout(std_io.StringIO()) as output:
                app = cli.build_application(cfg, st, record_history=True)
                self.assertIsNotNone(app.history_lane)
                assert app.history_lane is not None
                app.history_lane.record([loaded_row()], now=1000.0)
            text = output.getvalue()
            self.assertIn("compass-history.json", text)
            self.assertNotIn("PWN", text)
            self.assertNotRegex(text, r"[\x00-\x09\x0b-\x1f\x7f-\x9f\u202e\u200b\U000e0061]")
            self.assertEqual(1, len(text.splitlines()))


class ProjectLabelTimingTest(unittest.TestCase):
    REAL_TIME_TESTS = True  # CPU time to publish a dash-heavy fallback.

    def test_a_reader_can_open_twice_as_many_encoded_segments_in_linear_time(self) -> None:
        config = make_config()
        times = []
        for size in (100_000, 200_000):
            raw = "repo-" * (size // 5) + "sk_" + "test_" + "Q" * 20
            start = time.process_time()
            shown = runtime_sessions.bounded_project_label(config, raw)
            times.append(time.process_time() - start)
            self.assertTrue("REDACTED" in shown)
        if sys.gettrace() is None and "coverage" not in sys.modules:
            self.assertLess(times[1], 3 * times[0] + 0.1)
            self.assertLess(times[1], 2.0)

    def test_a_reader_can_double_encoded_header_joins_in_a_project_label(self) -> None:
        value = "violet" + str(742815)
        unit = "team%2DAuthorization%3A+Bearer+" + value + "\r\n"
        elapsed = []
        for size in (100_000, 200_000):
            raw = unit * (size // len(unit))
            start = time.process_time()
            shown = redaction_rows.redact_project_label(raw)
            elapsed.append(time.process_time() - start)
            self.assertFalse(value in shown)
        if sys.gettrace() is None and "coverage" not in sys.modules:
            self.assertLess(elapsed[1], 3 * elapsed[0] + 0.1)
            self.assertLess(elapsed[1], 4.0)

    def test_a_reader_can_double_a_label_with_markup_and_headers_in_linear_time(self) -> None:
        body = "violet" + str(742815)
        unit = "repo%2DCookie: id=" + body + "\r\nteam-sk<b>_test_" + "Q" * 20 + "\r\n"
        elapsed = []
        for size in (100_000, 200_000):
            raw = unit * (size // len(unit))
            start = time.process_time()
            shown = redaction_rows.redact_project_label(raw)
            elapsed.append(time.process_time() - start)
            self.assertTrue(
                body not in shown
                and "Q" * 6 not in shown
                and shown.count(patterns.SECRET_MARKER) == 2 * raw.count(body)
            )
        if sys.gettrace() is None and "coverage" not in sys.modules:
            self.assertLess(elapsed[1], 3 * elapsed[0] + 0.1)
            self.assertLess(elapsed[1], 4.0)

    def test_a_reader_can_double_wrapped_project_values_in_linear_time(self) -> None:
        value = "violet" + str(742815)
        unit = (
            "team-_Cookie: id=indigo%20" + value + "\r\nteam---token " + value + "\r\n"
            "team-Cookie: id=\r\n " + value + "\r\nteam-X-API-Key: a-Authorization=" + value + " "
        )
        elapsed = []
        for size in (100_000, 200_000):
            raw = unit * (size // len(unit))
            start = time.process_time()
            shown = redaction_rows.redact_project_label(raw)
            elapsed.append(time.process_time() - start)
            self.assertFalse(value in shown)
        if sys.gettrace() is None and "coverage" not in sys.modules:
            self.assertLess(elapsed[1], 3 * elapsed[0] + 0.1)
            self.assertLess(elapsed[1], 5.0)

    def test_a_reader_can_double_a_label_of_uncued_dashes_in_linear_time(self) -> None:
        for unit in (
            "-Authorization=x",
            "-Cookie: id=a%20",
            "-Cookie:id=a%20",
            "- _\n",
            "a1b2c3d4e5f6 ",
            "=\r\n ",
            "=a1b2.c3d4;\n",
            "kie: id=a%20\n",
        ):
            elapsed = []
            for size in (100_000, 200_000):
                raw = "->" + unit * (size // len(unit))
                start = time.process_time()
                redaction_rows.redact_project_label(raw)
                elapsed.append(time.process_time() - start)
            if sys.gettrace() is None and "coverage" not in sys.modules:
                self.assertLess(elapsed[1], 3 * elapsed[0] + 0.1)
                self.assertLess(elapsed[1], 5.0)

    def test_a_reader_can_double_an_unmatched_selector_in_linear_time(self) -> None:
        value = "violet" + str(742815)
        for unit in (
            "Cookie:" + value + " ",
            "Cookie:\r\n id=" + value + ";",
            "Cookie%3A" + value + "%20",
            "cookie=\n",
            "a1b2%20",
        ):
            elapsed = []
            for size in (100_000, 200_000):
                focus = ("Cookie", unit * (size // len(unit)))
                start = time.process_time()
                shown = project_context.masked_focus(focus)
                elapsed.append(time.process_time() - start)
                self.assertFalse(value in shown[1])
            if sys.gettrace() is None and "coverage" not in sys.modules:
                self.assertLess(elapsed[1], 3 * elapsed[0] + 0.1)
                self.assertLess(elapsed[1], 4.0)


class RedactedHistoryTest(HistoryStoreTestCase):
    body = "Q" * 36
    marker = "gh" + "p_" + body

    def test_a_reader_sees_no_tail_after_a_partial_project_mask(self) -> None:
        value = "violet" + str(742815)
        for index, prefix in enumerate(
            (
                "team-Cookie: id=indigo%20",
                "team%2DCookie%3A%20id%3Dindigo%2520",
                "team-Cookie: id=indigo&#32;",
                "team-Cookie: id=" + patterns.SECRET_MARKER + "%20",
                "team-X-API-Key: indigo%3B",
                "team-Cookie: id=indigo-Cookie=",
                "team-Cookie: id=indigo-Authorization=",
                "team-Cookie: id=indigo-Cookie:",
                "team-Cookie: id=indigo-Cookie:a-Cookie:",
                "team-Cookie: id=\r\n ",
                "team-Set-Cookie: id=%0D%0A ",
            )
        ):
            with self.subTest(shape=index):
                shown = redaction_rows.redact_project_label(prefix + value + "\r\nNext sentence.")
                self.assertTrue(value not in shown and "indigo" not in shown)
                self.assertTrue(shown.endswith("Next sentence."))
                self.assertTrue(redaction_rows.redact_project_label(shown) == shown)

    def test_a_reader_sees_no_wrapped_value_after_a_chain_of_project_headers(self) -> None:
        # The first value ends at a dash. Taking the next header with it would
        # leave the line wrapped under that header without a cue.
        first, second, last = (
            "violet" + str(number) + "Indigo" for number in (742815, 639204, 851739)
        )
        for start in ("team-Cookie: id=", "team---token ", "repo/team-X-API-Key: "):
            for dash in ("-", "%2D", "K-", "-Proxy-"):
                for header in ("Authorization=", "Authorization%3A+Bearer+"):
                    with self.subTest(start=start, dash=dash, header=header):
                        shown = redaction_rows.redact_project_label(
                            start + first + dash + header + second + "Cookie: \r\n" + last
                        )
                        self.assertTrue(all(value not in shown for value in (first, second, last)))
                        self.assertTrue(redaction_rows.redact_project_label(shown) == shown)

    def test_a_reader_sees_no_value_folded_under_a_header_behind_an_escape(self) -> None:
        # The first value runs past an escaped delimiter and takes the next
        # header with it. The line folded under that header still needs a mask.
        first, second, last = (
            "violet" + str(742815) + "Kappa",
            "falcon" + str(851739) + "Sigma",
            "walrus" + str(306192) + "Theta",
        )
        for start, escape, header, fold in itertools.product(
            ("team---token ", "team---password ", "team-X-API-Key: "),
            ("%3B", "%20", "%2C", "&#59;", "&#32;", "%3Bindigo742"),
            (
                "-Authorization=",
                "-Authorization: ",
                "-Authorization%3A+Bearer+",
                "-Proxy-Authorization=",
            ),
            ("=\r\n ", "=\r\n"),
        ):
            with self.subTest(start=start, escape=escape, header=header, fold=fold):
                shown = redaction_rows.redact_project_label(
                    start + first + escape + header + second + fold + last + "\r\nNext sentence."
                )
                self.assertFalse(any(value in shown for value in (first, second, last)))
                self.assertTrue(shown.endswith("Next sentence."))
                self.assertTrue(redaction_rows.redact_project_label(shown) == shown)
        # Reading the first two values together must not release the third.
        for start, dash, line, blank in itertools.product(
            ("", "repo/", "team "),
            ("-", "%2D"),
            ("\r\n", "\n"),
            ("%0D%0A", "%0A", "&#10;", "%250A"),
        ):
            with self.subTest(start=start, dash=dash, line=line, blank=blank):
                shown = redaction_rows.redact_project_label(
                    f"{start}Authorization={first}{dash}Bearer {second}{line}{blank} {last}"
                )
                self.assertTrue(shown == patterns.SECRET_MARKER)

    def test_a_reader_sees_no_tail_when_another_project_header_follows(self) -> None:
        value, other = ("violet" + str(number) + "Indigo" for number in (742815, 639204))
        for start in (
            "team-Cookie: id=indigo-Cookie:" + value + " and-Authorization: Bearer ",
            "team-Cookie: id=indigo%20" + value + "-Authorization=",
        ):
            with self.subTest(start=start):
                shown = redaction_rows.redact_project_label(start + other)
                self.assertTrue(value not in shown and other not in shown)
                self.assertTrue(redaction_rows.redact_project_label(shown) == shown)

    def test_a_reader_keeps_the_sentence_after_a_dashed_project_cue(self) -> None:
        value = "violet" + str(742815) + "Indigo"
        for index, start in enumerate(
            (
                "%2DBearer ",
                "%252DBearer ",
                r"\u002dBearer ",
                "&#45;Be\u200barer ",
                "-_Cookie: id=",
                "-_X-API-Key: ",
                "-_Authorization: Bearer ",
                "- Cookie:\r\n id=",
                "-\tX-API-Key:\r\n ",
                '-"Cookie:\r\n id=',
                "-\r\n\r\nAuthorization:\r\n Bearer ",
                "-Authorization,",
                "-Authorization, ",
                "---token ",
                "%2D--token ",
                "---password ",
            )
        ):
            for variant, (prefix, quote, after) in enumerate(
                (
                    ("", "", ""),
                    ("team", '"', "\r\nNext sentence."),
                    ("repo/team", "", ". Next sentence."),
                )
            ):
                with self.subTest(shape=index, variant=variant):
                    shown = redaction_rows.redact_project_label(
                        prefix + start + quote + value + quote + after
                    )
                    self.assertTrue(value not in shown and patterns.SECRET_MARKER in shown)
                    if after:
                        self.assertTrue(shown.endswith("Next sentence."))
                    self.assertTrue(redaction_rows.redact_project_label(shown) == shown)

    def test_a_reader_sees_a_masked_short_name_for_existing_and_inferred_folders(self) -> None:
        config = self.config(home=self.state_home)
        for i, cue in enumerate(("Cookie: id=", "X-API-Key: ", "sk<b>_test_")):
            folder = Path(self.state_home, "repos", "team-" + cue + self.body)
            (folder / ".git").mkdir(parents=True)
            for inferred, cwd in enumerate((folder, folder / ".claude/worktrees/gone")):
                with self.subTest(shape=i, inferred=inferred):
                    label = runtime_sessions.project_from_cwd(config, str(cwd))
                    row = runtime_sessions.base_session("claude", "sid", label)
                    runtime_sessions.apply_project_identity(config, row, str(cwd))
                    published = stub_application(config, [row], []).collect(show_all=True)[
                        "sessions"
                    ][0]
                    self.assertTrue(published["project_key"].startswith("git:"))
                    self.assertTrue(patterns.SECRET_MARKER in published["project_name"])
                    self.assertFalse("Q" * 6 in json.dumps(published))

    def test_a_reader_keeps_two_ordinary_projects_apart_beside_a_dashed_cue(self) -> None:
        config = self.config()
        for start in (
            "team-authorization,",
            "team-authorization, ",
            "team%2Dauthorization, ",
            "team-_authorization: ",
            "team-_api-key: ",
            "team-_cookie: flavour=",
            "team- cookie:\n flavour=",
            "team-cookie: flavour=\n ",
            "team%2DBearer ",
            "team---token ",
            "team---secret ",
            "->",
            "-%3E",
        ):
            for pair in (
                ("roles", "scopes"),
                ("roles and permissions", "roles and policies"),
                ("PowerShell", "JavaScript"),
                ("version 2", "version 3"),
                ("Release2025", "Release2026"),
                ("OAuth2", "SAML2"),
                ("notes.md", "main.py"),
                ("internationalization", "internationalisation"),
                ("docs%20guide", "docs%20notes"),
                ("IPv4", "IPv6"),
                ("résumé", "naïve"),
                ("accessibilité", "intégration"),
                ("東京", "大阪"),
                ("開發、測試", "開發、部署"),
                ("log4j", "k8s"),
                ("e2e", "i18n"),
                ("3d-viewer", "3d-printer"),
                ("OAuth2Client", "COVID19tracker"),
                ("MySQL", "PyTorchLightning"),
                ("PROJ-12345", "PROJ-12346"),
                ("20261130", "20261201"),
                ("2026-11-30", "2026-12-01"),
                ("2024-2025", "2025-2026"),
                ("version-2026.12.23.1", "version-2026.12.23.2"),
                ("1.10.0rc1", "1.10.0rc2"),
                ("translations[en]", "translations[fr]"),
                ("internationalization-guide", "internationalization-notes"),
            ):
                with self.subTest(start=start, pair=pair):
                    labels = [
                        runtime_sessions.project_from_cwd(config, "/docs/" + start + end)
                        for end in pair
                    ]
                    self.assertEqual(["docs/" + start + end for end in pair], labels)
                    for end in pair:
                        shown = redaction_rows.redact_project_label(start + end)
                        self.assertEqual(start + end, shown)
        for pair in (("blue%20guide", "blue%20notes"), ("blue-authorization=on", "blue-cookie=on")):
            labels = [
                runtime_sessions.project_from_cwd(config, "/docs/team-Cookie: id=" + end)
                for end in pair
            ]
            self.assertEqual(2, len(set(labels)))

    def test_a_reader_keeps_two_ordinary_projects_apart_beside_a_folded_or_dashed_header(
        self,
    ) -> None:
        # A message reads these as a header laid out over two lines. A name never is one.
        for label in (
            "docs/ Coo<b>kie</b>:\n flavour={}",
            "team-Authorization: Cookie:\n flavour={}\n next",
            "Cookie:\n flavour={}-Cookie: mint=mild",
            "Authorization:\n flav<b>our</b>={}-Cookie: mint=mild",
            "<b x -Authorization&#58;&#10; {} -->",
        ):
            with self.subTest(label=label):
                pair = ("Release2025", "Release2026")
                shown = [redaction_rows.redact_project_label(label.format(end)) for end in pair]
                self.assertTrue(all(end in one for end, one in zip(pair, shown, strict=True)))
        for name, dash in itertools.product(("Fastly-Key", "X-Honeycomb-Team"), ("", "-")):
            labels = [f"docs/team {dash}{name}: {end}" for end in ("reference", "tutorial")]
            with self.subTest(name=name, dash=dash):
                self.assertEqual(labels, [history._text(label, project=True) for label in labels])
        saved = [f":-Api-Key::&#10;{end}" for end in ("Release2025", "Release2026")]
        self.assertEqual(2, len({history._text(label, project=True) for label in saved}))
        selectors = [("Cookie", f"team -Authorization: {end}>") for end in ("roles", "scopes")]
        self.assertEqual(selectors, [project_context.masked_focus(one) for one in selectors])

    def test_a_reader_opens_each_of_two_ordinary_projects_with_its_own_history(self) -> None:
        cue = "team-authorization, "
        for folder, pair, labels in (
            ("docs/" + cue, ("IPv4", "IPv6"), 2),
            ("docs/" + cue, ("PROJ-12345", "PROJ-12346"), 2),
            ("docs/team---token ", ("開發", "測試"), 2),
            ("->", ("accessibilité", "intégration"), 2),
            ("docs/>", ("accessibilité", "intégration"), 2),
            # A folder on disk was never cut, so its arrow is only an arrow.
            ("docs/->", ("a1b2c3d4e5f6", "f6e5d4c3b2a1"), 2),
            ("->", ("a1b2c3d4e5f6", "f6e5d4c3b2a1"), 2),
            # These labels already shared one mask. The short names did not.
            ("docs/" + cue, ("IPv4 migration", "IPv6 migration"), 1),
        ):
            with (
                self.subTest(folder=folder, pair=pair),
                tempfile.TemporaryDirectory() as home,
                mock.patch.object(transcript_lookup, "resolve_transcript", return_value=None),
            ):
                config = self.config(home=home, state_home=home, state_dir=Path(home))
                rows = []
                for index, word in enumerate(pair):
                    path = Path(home, folder + word)
                    (path / ".git").mkdir(parents=True)
                    label = runtime_sessions.project_from_cwd(config, str(path))
                    row = runtime_sessions.base_session("claude", f"sid{index}", label)
                    row.update(active=True, state="working", last_activity=4900, own_activity=4900)
                    runtime_sessions.apply_project_identity(config, row, str(path))
                    rows.append(row)
                server = make_server(application=stub_application(config, rows, []))
                thread = serve_until_closed(server)
                try:
                    board = terminal_client.get(server.server_port, "/api/data").data["sessions"]
                    self.assertEqual(2, len({row["project_name"] for row in board}))
                    self.assertEqual(labels, len({row["project"] for row in board}))
                    for row in board if labels == 2 else ():
                        page = terminal_client.get(
                            server.server_port,
                            "/api/project-context?" + urlencode({"project": row["project"]}),
                        ).data
                        self.assertEqual(row["project"], page["project"])
                        self.assertEqual(
                            [row["sid"]],
                            [seen["sid"] for seen in page["sources"]["observer"]["unavailable"]],
                        )
                finally:
                    server.shutdown()
                    thread.join()

    def test_a_reader_keeps_two_saved_project_names_apart_after_a_reload(self) -> None:
        config = self.config()
        entry = dict(history.observation(loaded_row()) or {})
        names = [
            start + word
            for start in ("docs/team-authorization, ", "docs/team---token ", "->", ">")
            for word in ("IPv4", "IPv6", "東京", "大阪", "v2026.12.23.1", "v2026.12.23.2", "k8s")
        ]
        entries = [dict(entry, sid=str(i), project=name) for i, name in enumerate(names)]
        saved = json.dumps({"v": 4, "entries": entries}).encode()
        path = Path(history.store_path(config))
        path.write_bytes(saved)
        loaded, reset = history.load(config, now=5000)
        self.assertIsNone(reset)
        self.assertEqual(names, [row["project"] for row in loaded])
        self.assertEqual(saved, path.read_bytes())

    def test_a_reader_sees_words_but_no_value_in_a_short_project_name(self) -> None:
        config = self.config(home=self.state_home)
        value = "violet" + str(742815)
        for index, (folder, expected) in enumerate(
            (
                ("team-Cookie: id=flavour", None),
                ("team-X-API-Key: release notes", None),
                ("team-Cookie: id=indigo%20" + value, "team-Cookie: id=" + patterns.SECRET_MARKER),
                ("team-Authorization, " + value, "team-Authorization, " + patterns.SECRET_MARKER),
                ("team-password=" + value, "team-password=" + patterns.SECRET_MARKER),
            )
        ):
            path = Path(self.state_home, "repos", folder)
            (path / ".git").mkdir(parents=True)
            row = runtime_sessions.base_session("claude", "sid", "repos/x")
            runtime_sessions.apply_project_identity(config, row, str(path))
            with self.subTest(shape=index):
                self.assertTrue(row["project_name"] == (expected or folder))

    def test_a_reader_never_sees_a_value_that_only_resembles_a_project_word(self) -> None:
        for start in ("team-_X-API-Key: ", "team-_Cookie: id=", "->"):
            for value in (
                "AB-" + str(482913774),
                "hunter" + str(7424) + "Falcon",
                "x" + "KqPzRtWbNc",
                "Qua" + "TyuIopAsdFghJklZxc",
                "555" + ".867.5309",
                "k3v9" + "x2m7",
                "2026" + "1399",
            ):
                with self.subTest(start=start, value=value[:2]):
                    self.assertFalse(value in redaction_rows.redact_project_label(start + value))

    def test_a_reader_gets_a_mask_for_an_old_clipped_label_no_folder_shows(self) -> None:
        config = self.config()
        server = make_server(application=stub_application(config, [], []))
        thread = serve_until_closed(server)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        page = terminal_client.get(
            server.server_port, "/api/project-context?" + urlencode({"project": "->_x" + self.body})
        )
        self.assertEqual(200, page.status)
        self.assertFalse("Q" * 6 in json.dumps(page.data))
        self.assertTrue("REDACTED" in page.data["project"])

    def test_a_reader_keeps_the_text_around_a_masked_project_value(self) -> None:
        value = "violet" + str(742815)
        build = "build a1b2c3d4e5f6"
        mark = patterns.SECRET_MARKER
        for start, end in (
            # The second header's name is not part of the first value.
            (
                "team-Cookie: id=" + value + "-Authorization: Bearer " + value,
                "team-Cookie: id=" + mark + "-Authorization: Bearer " + mark,
            ),
            (
                "team-Cookie: id=" + value + "-Authorization=" + value,
                "team-Cookie: id=" + mark + "-Authorization=" + mark,
            ),
            # Only a cookie pair continues on the next line.
            (
                "team-X-API-Key: " + value + "\r\nsize=\r\n a1b2c3d4e5f6",
                "team-X-API-Key: " + mark + "\r\nsize=\r\n a1b2c3d4e5f6",
            ),
            ("->_test_" + value + "\r\n" + build, "->" + mark + "\r\n" + build),
            ("->a1b2c3d4.", "->" + mark + "."),
            # A plain word stays hidden where a header after a slash hides it.
            ("team-X-API-Key: hunterpassword", "team-X-API-Key: " + mark),
            ("team-Cookie: id=hunter", "team-Cookie: id=" + mark),
            ("team---token 4000-1234-5678-9010", "team---token " + mark),
        ):
            with self.subTest(shown=end):
                self.assertTrue(redaction_rows.redact_project_label(start) == end)

    def test_a_reader_can_reopen_a_project_whose_label_was_cut_inside_a_comment(self) -> None:
        # The page reads saved history only for a label its filter leaves alone.
        raw = "team-<!--note-->" + "ATATT" + "3xFfGF0" + "Zq7wR4xT9" * 4
        label = runtime_sessions.bounded_project_label(self.config(), raw)
        self.assertTrue(patterns.SECRET_MARKER in label)
        self.assertTrue(redaction_rows.redact_project_label(label) == label)

    def test_a_reader_sees_no_value_behind_a_clipped_comment(self) -> None:
        body = "Zq7wR4xT9" * 4
        config = self.config()
        for cue, comment, close in itertools.product(
            ("s" + "k_test_", "g" + "hp_", "Cookie: id=", "X-API-Key: ", "password="),
            ("<!--note-->", "<!--note--!>", "%3C!--note--%3E", "&lt;!--note--&gt;"),
            ("", "\r\nNext sentence."),
        ):
            whole = cue + body
            for at in range(1, len(cue) + 3):
                full = "team-" + whole[:at] + comment + whole[at:] + close
                # An older version cut before it filtered, and saved this.
                saved = "-".join(full.split("-")[-2:])
                for label in (
                    history._text(saved, project=True),
                    runtime_sessions.bounded_project_label(config, full),
                ):
                    self.assertFalse(any(body[i : i + 6] in label for i in range(9)))
                    self.assertTrue(redaction_rows.redact_project_label(label) == label)
                self.assertTrue(redaction_rows.redact_project_label(saved).endswith(close))

    def test_a_reader_sees_no_value_left_by_a_cue_an_old_label_cut(self) -> None:
        for cue, comment, close in itertools.product(
            (
                "pass" + "word=",
                "api_key: ",
                "api_" + "key=",
                "X-API-Key: ",
                "X-API-Key:\r\n ",
                "Cookie: id=",
                "Cookie: theme=dark; id=",
                "Cookie:\r\n id=",
                "Authorization: Bearer ",
                "client_secret%3D",
                "tok" + "en=",
                "pass" + "wd=",
                "pass" + "phrase=",
            ),
            ("<!--note-->", "<!--note--!>", "%3C!--note--%3E", "&lt;!--note--&gt;"),
            ("", ". Next sentence.", "\r\nNext sentence."),
        ):
            # A cut inside the last pair name or scheme leaves nothing known.
            stop = max(cue.find(mark) for mark in (":", "=", "%3D")) if "dark" not in cue else 6
            for value, at in itertools.product(
                ("hunter" + "2", "correcthorse" + "battery", "Zq7w" + "R4x"), range(1, stop + 1)
            ):
                full = "team-" + cue[:at] + comment + cue[at:] + value + close
                saved = "-".join(full.split("-")[-2:])
                with self.subTest(cue=cue, at=at, comment=comment, value=value[:2]):
                    shown = history._text(saved, project=True)
                    self.assertFalse(value in shown)
                    self.assertTrue(shown.endswith(close[-14:]))
                    self.assertTrue(redaction_rows.redact_project_label(shown) == shown)

    def test_a_reader_sees_no_short_or_pieced_value_behind_a_clipped_comment(self) -> None:
        mark = patterns.SECRET_MARKER
        for comment, value, lead in itertools.product(
            ("->", "-!>", "-%3E", "-&gt;", "-%253E\u200b", ">"),
            (
                "Zq7w" + "R4x",
                "Zq7w" + ".R4xT",
                "a1b2" + "/c3d4",
                "Zq7w" + "=R4xT",
                "violet" + str(742815),
            ),
            ("", "\r\n", "\r\n\r\n", "%0D%0A", "notes\r\n", "_test_\r\n"),
        ):
            with self.subTest(comment=comment, value=value[:4], lead=lead):
                shown = redaction_rows.redact_project_label(
                    comment + lead + value + "\r\nNext sentence."
                )
                self.assertTrue(shown == comment + lead + mark + "\r\nNext sentence.")

    def test_a_reader_sees_no_value_after_a_cut_pair_name_or_a_quoted_cue(self) -> None:
        for cut, value in itertools.product(
            ("sid=", "ssion=", "session=", 'word": "', "'word'='", 'kie: a=1; id="\r\n'),
            ("hunter" + "2", "correcthorse" + "battery"),
        ):
            with self.subTest(cut=cut, value=value[:2]):
                self.assertFalse(value in redaction_rows.redact_project_label("->" + cut + value))
                self.assertFalse(value in history._text("->" + cut + value, project=True))

    def test_a_reader_never_gets_back_a_value_whose_header_a_new_mask_covers(self) -> None:
        # Each label opens like one an old version cut. A mask over its first value can
        # also cover the name of the next header, and nothing else hides what follows.
        value = "correcthorse" + "battery"
        glued = "Zq7w" + "R4x"
        labels = [
            start + "Cookie: id=" + fold + value
            for start, fold in itertools.product(
                (
                    "->|",
                    "->=-",
                    "->: -",
                    "->rd=-",
                    "->a1b2.c3d4.",
                    "->\r\nx9Y8z7}",
                    "->\n" + glued + "+",
                    "->id=" + glued + "&amp;",
                    "->id=" + glued + "&lt;",
                    # The mask the older rule makes is itself the next cue.
                    "->Cookie:falcon" + str(851739) + "=\r\n ",
                ),
                ("\r\n", " \n", "\r\n ", "\u2028"),
            )
        ]
        labels += [
            "->a1b2.c3d4}api-key: \n" + value,
            "->\r\nviolet" + str(742815) + ".Authorization:\r\n " + value,
        ]
        config = self.config()
        history.record(config, [loaded_row()], now=1_000.0)
        path = Path(history.store_path(config))
        [entry] = json.loads(path.read_bytes())["entries"]
        entries = [{**entry, "sid": str(i), "project": name} for i, name in enumerate(labels)]
        path.write_text(json.dumps({"v": history.SCHEMA_VERSION, "entries": entries}))
        kept, _reset = history.load(config, now=1_000.0)
        self.assertEqual(len(labels), len(kept))
        for label, saved in zip(labels, kept, strict=True):
            with self.subTest(case=saved["sid"]):
                self.assertFalse(value in history._text(label, project=True))
                self.assertFalse(value in saved["project"])
                shown = redaction_rows.redact_project_label(label)
                self.assertTrue(redaction_rows.redact_project_label(shown) == shown)
        self.assertFalse(value.encode() in path.read_bytes())

    def test_a_reader_keeps_the_words_around_a_value_a_later_reading_hides(self) -> None:
        mark = patterns.SECRET_MARKER
        value = "correcthorse" + "battery"
        code = "a1b2" + ".c3d4"
        for label, expected in (
            (
                "-> notes " + code + " docs Cookie: id=\r\n" + value + "\r\nNext sentence.",
                "-> notes " + mark + " docs Cookie: id=\r\n" + mark + "\r\nNext sentence.",
            ),
            (
                "-> " + code + "\x00\x01 docs\x02\x03 Cookie: id=\r\n" + value + " guide",
                "-> " + mark + "\x00\x01 docs\x02\x03 Cookie: id=\r\n" + mark + " guide",
            ),
            # The board shows the lines apart, so a code on a later one stays.
            (
                "->violet" + str(742815) + "\r\nbuild a1b2c3d4e5f6",
                "->" + mark + "\r\nbuild a1b2c3d4e5f6",
            ),
        ):
            shown = redaction_rows.redact_project_label(label)
            self.assertTrue(shown == expected, shown.replace(value, "<value>"))
        # A cue written through markup is rewritten, so its name can go with the value.
        shown = redaction_rows.redact_project_label(
            "-> notes " + code + " docs pass<b>word: " + value + " guide"
        )
        self.assertTrue(value not in shown and code not in shown)
        self.assertTrue(shown.startswith("-> notes " + mark) and shown.endswith(" guide"))

    def test_a_reader_sees_no_tail_of_a_value_after_a_cut_cue(self) -> None:
        for escape in ("%20", "%3B", "&#59;"):
            shown = redaction_rows.redact_project_label("->rd=indigo" + escape + "Zq7w" + "R4")
            self.assertTrue(shown == "->rd=" + patterns.SECRET_MARKER)

    def test_a_reader_still_sees_ordinary_words_behind_a_saved_arrow(self) -> None:
        for label in (
            "->iOS17/IPv6",
            "->v1alpha1.v1beta1",
            "->k8s_e2e_i18n",
            "->OAuth2Client.Web3Js",
            "->node20a1/node18b2",
            "->1234567",
            "->a1b2-notes",
            "->size=large",
            "->note: ideas",
            "->flavour=vanilla; size=large",
            "->notes\r\nguide\r\nbuild a1b2c3d4e5f6",
            "team->rd=hunter",
        ):
            with self.subTest(label=label):
                self.assertEqual(label, redaction_rows.redact_project_label(label))
        # A folder on disk was never cut, so its name is left alone.
        self.assertEqual(
            "->y: notes", redaction_rows.redact_project_label("->y: notes", clipped=False)
        )

    def test_a_reader_keeps_the_sentence_after_a_disguised_project_value(self) -> None:
        body = "Q" * 20
        for index, start in enumerate(
            (
                "sk<b>_test_",
                "sk<!--note-->_test_",
                "s%3Cb%3Ek_test_",
                "sk&#60;b&#62;_test_",
                "s\u200bk<i>_te%73t_",
                "sk<b></b>_test_",
                "Cookie: id=",
                "Set-Cookie: id=",
                "Coo\u200bkie: id=",
                "X-API-Key: ",
                "X%2DAPI-Key%3A%20",
                "Authorization: Bearer ",
                "Auth&#111;rization: Bearer ",
                "Proxy-Authorization: Bearer ",
            )
        ):
            for variant, (prefix, suffix) in enumerate(
                (
                    ("", ""),
                    ("team-", ""),
                    ("folder%2D", "\r\nNext sentence."),
                    ("team&#45;\u200b", ". Next sentence."),
                    ('"team-', '". Next sentence.'),
                    ("team-\r\n", "\r\nNext sentence."),
                )
            ):
                with self.subTest(shape=index, variant=variant):
                    shown = redaction_rows.redact_project_label(prefix + start + body + suffix)
                    self.assertTrue(patterns.SECRET_MARKER in shown and "Q" * 6 not in shown)
                    if suffix:
                        self.assertTrue(shown.endswith("Next sentence."))
                    self.assertTrue(redaction_rows.redact_project_label(shown) == shown)

    def test_a_reader_keeps_both_edges_of_a_label_around_a_wrapped_header(self) -> None:
        value = "violet" + str(742815)
        for i, start in enumerate(
            (
                "team-Cookie:\r\n id=",
                "team%2DX-API-Key:%0D%0A ",
                "team&#45;Authorization:\r\n Bearer ",
                "team%2DCoo<i>kie: id=",
                "team-X-API-Key&#58; ",
                "team%2DAuthorization%3A+Bearer+",
                "team-Cookie: id=",
            )
        ):
            for quote in ('"', "'", ""):
                with self.subTest(shape=i, quote=quote):
                    tail = quote + "\r\nNext sentence."
                    raw = start + quote + value + tail
                    shown = redaction_rows.redact_project_label(raw)
                    self.assertTrue(value not in shown and shown.endswith("Next sentence."))
                    if "Bearer" not in start:
                        self.assertTrue(shown == start + quote + patterns.SECRET_MARKER + tail)

        for i, start in enumerate(
            (
                "team-\r\nCookie:\r\n id=",
                "team-\nX-API-Key:\n ",
                "team-Authorization=",
                "team-Authorization, Custom ",
                "team-Authorization=Custom ",
                'team-Cookie": "id=',
                'team-X-API-Key": "',
                'team-Authorization": "',
                "team-Cookie : id=",
                "team-X-API-Key : ",
                "team-Cookie: \r\n id=",
                "team-X-API-Key: \r\n ",
            )
        ):
            with self.subTest(header=i):
                tail = ('"' if '"' in start else "") + "\r\nNext sentence."
                shown = redaction_rows.redact_project_label(start + value + tail)
                self.assertTrue(value not in shown and shown.endswith("Next sentence."))

    def test_a_reader_keeps_literal_pluses_private_and_ordinary_label_tails_visible(self) -> None:
        value = "violet" + str(742815)
        for start in ("team%2DCookie: id=", "team%2DX-API-Key: "):
            shown = redaction_rows.redact_project_label(start + "test+" + value)
            self.assertTrue(shown == start + patterns.SECRET_MARKER)
        for tail in ("PowerShell", "HelloWorld", "Release2026", "PowerShell%20docs"):
            suffix = "; token+" + tail
            shown = redaction_rows.redact_project_label("team-Cookie: id=" + value + suffix)
            self.assertTrue(value not in shown and shown.endswith(suffix))

    def test_a_reader_cannot_see_a_label_value_inside_a_comment(self) -> None:
        for start in ("gh" + "p_", "Cookie: id="):
            shown = redaction_rows.redact_project_label("<!--team-" + start + self.body + " -->")
            self.assertTrue("Q" * 6 not in shown and patterns.SECRET_MARKER in shown)

    def test_a_reader_needs_only_one_quiet_repair_for_clipped_project_labels(self) -> None:
        config = self.config()
        path = Path(history.store_path(config))
        entry = dict(history.observation(loaded_row()) or {})
        entries = [
            dict(entry, sid=str(pad), project="n" * pad + "-Authorization: Bearer " + self.body)
            for pad in range(history.FIELD_CAP_CHARS - 32, history.FIELD_CAP_CHARS - 22)
        ]
        path.write_bytes(json.dumps({"v": 4, "entries": entries}).encode())
        with mock.patch.object(history, "save", wraps=history.save) as save:
            history.load(config, now=5000)
            self.assertEqual(save.call_count, 1)
            self.assertFalse(("Q" * 6).encode() in path.read_bytes())
            history.load(config, now=5000)
            self.assertEqual(save.call_count, 1)

    def test_a_reader_gets_masked_old_project_labels_even_before_quiet_repair(self) -> None:
        config = self.config()
        path = Path(history.store_path(config))
        path.write_bytes(b"{}")
        entry = dict(history.observation(loaded_row()) or {})
        labels = (
            "team-" + self.marker,
            "team-gh<!--a-->p_" + self.body,
            "->_test_" + self.body,
            "-%3E_test_" + self.body,
            "-&gt;p_" + self.body,
            "-%253E\u200b_test_" + self.body,
            "team%2DCookie: id=" + self.body,
            "team-X-API-Key: " + self.body,
            "team-Authorization: Bearer " + self.body,
        )
        entries = [dict(entry, sid=str(i), project=name) for i, name in enumerate(labels)]
        old = json.dumps({"v": 4, "entries": entries}).encode()
        with mock.patch.object(history, "_decode", return_value=history._decode(old)):
            with mock.patch.object(history, "save", return_value=False) as repair:
                data = stub_application(config, [], []).collect(show_all=False)
                self.assertEqual([], data["sessions"])
                self.assertEqual(len(labels), len(data["history"]))
                self.assertTrue(
                    all(
                        patterns.SECRET_MARKER in row["project"] and "Q" * 6 not in row["project"]
                        for row in data["history"]
                    )
                )
                self.assertEqual(b"{}", repair.call_args.kwargs["expected"])
            history.record(config, [], now=5000)
        self.assertTrue(json.loads(path.read_bytes())["entries"] == data["history"])
        with mock.patch.object(history, "save") as save:
            history.record(config, [], now=5000)
            save.assert_not_called()

    def test_a_reader_gets_the_same_protection_for_a_folder_found_on_disk(self) -> None:
        config = self.config(home=self.state_home)
        folder = "team-" + self.marker
        path = Path(self.state_home, "repos", folder)
        path.mkdir(parents=True)
        encoded = runtime_sessions.encoded_home_prefix(self.state_home) + "-repos-" + folder
        for label in (
            runtime_sessions.project_from_cwd(config, str(path)),
            runtime_sessions.bounded_project_label(config, encoded),
        ):
            self.assertTrue(label == "repos/team-" + "gh" + "p_" + patterns.SECRET_MARKER)

    def test_a_reader_keeps_distinct_project_keys_for_versions_and_literal_pluses(self) -> None:
        config = self.config()
        for parent, endings in (
            ("team-authorization, version ", ("2", "3")),
            ("team-authorization, release ", ("2025", "2026")),
            ("100%/team-authorization, token+", ("PowerShell", "JavaScript")),
            ("docs%20notes/team-authorization, token+", ("PowerShell", "JavaScript")),
            ("team-authorization,+token+", ("PowerShell", "JavaScript")),
            ("team-cookie, 100%/token+", ("PowerShell", "JavaScript")),
            ("team-cookie: docs%20token+", ("HelloWorld", "TypeScript")),
            ("team%2Dcookie: token+", ("PowerShell", "JavaScript")),
        ):
            paths = ["/docs/" + parent + ending for ending in endings]
            labels = [runtime_sessions.project_from_cwd(config, path) for path in paths]
            self.assertTrue(labels == ["/".join(path.split("/")[-2:]) for path in paths])

    def test_a_reader_can_tell_ordinary_hyphenated_projects_apart(self) -> None:
        config = self.config()
        names = (
            "repos-sk-learn-customer-churn-prediction-pipeline",
            "work-sk-banka-web-frontend-checkout-redesign",
            "team-xapp-mobile-client-redesign",
            "repos-xapp-android-release-notes",
            "docs-sk-slovak-translations-for-the-marketing-website",
            "repos-xoxb-rotation-helper-service",
            "clients-xapp-mobile-client",
            "my-sk-learn",
            "my-repo",
            "team-alpha-beta",
        )
        labels = [runtime_sessions.bounded_project_label(config, name) for name in names]
        self.assertTrue(
            all(
                label == "-".join(name.split("-")[-2:])
                for name, label in zip(names, labels, strict=True)
            )
        )
        # The complete GitLab shape is distinctive even in lowercase.
        prefix = "gl" + "pat-"
        masked = runtime_sessions.bounded_project_label(
            config, "team-" + prefix + "rotation-helper-scripts"
        )
        self.assertTrue(masked == prefix + patterns.SECRET_MARKER)
        self.assertEqual(len({*labels, masked}), 11)
        for locale in ("fr", "sk"):
            name = f"docs-{locale}-getting-started-with-the-command-line"
            self.assertTrue(runtime_sessions.bounded_project_label(config, name) == "command-line")
            self.assertTrue(
                runtime_sessions.project_from_cwd(config, "/manual/" + name) == "manual/" + name
            )

    def test_a_reader_keeps_the_label_edges_around_original_and_decoded_values(self) -> None:
        config = self.config()
        prefix = "sk_" + "test_"
        body = "A" * 20
        raw = "team-" + prefix + body
        masked = "team-" + prefix + patterns.SECRET_MARKER
        escaped = "team-" + "".join(f"%{ord(c):02X}" for c in prefix)
        for index, (label, expected) in enumerate(
            (
                (raw + "\u0301", masked + "\u0301"),
                (escaped + body, escaped + patterns.SECRET_MARKER),
                ("<b>login: " + "a" * 16400 + "-" + prefix + body, patterns.SECRET_MARKER),
                (
                    raw + " password=" + "violet" + str(742815),
                    masked + " password=" + patterns.SECRET_MARKER,
                ),
                ("docs-sk-tools", "sk-tools"),
            )
        ):
            with self.subTest(case=index):
                self.assertTrue(runtime_sessions.bounded_project_label(config, label) == expected)

    def test_a_reader_keeps_words_ending_in_a_prefix_before_a_dash(self) -> None:
        config = self.config()
        with mock.patch.object(
            redaction_rows,
            "_project_prefix_evidence",
            wraps=redaction_rows._project_prefix_evidence,
        ) as evidence:
            for name in (
                "repos-risk-assessment-for-the-quarterly-board-report",
                "work-desk-booking-service-for-the-berlin-office",
                "work-task-list-for-the-quarterly-planning-board",
            ):
                self.assertTrue(
                    runtime_sessions.bounded_project_label(config, name)
                    == "-".join(name.split("-")[-2:])
                )
            # A second rejection by the evidence check would hide a lost boundary guard.
            self.assertEqual(evidence.call_count, 0)

    def test_a_reader_keeps_ordinary_dashes_and_no_value_after_an_encoded_separator(self) -> None:
        config = self.config()
        label = runtime_sessions.bounded_project_label
        for ordinary in ("my-repo", "task-list", "release-2026", "team-alpha-beta"):
            self.assertEqual("-".join(ordinary.split("-")[-2:]), label(config, ordinary))
        for prefix, size in (
            ("AK" + "IA", 16),
            ("AS" + "IA", 16),
            ("sk-" + "ant-", 16),
            ("sk-", 32),
            ("sk_" + "test_", 20),
            ("gh" + "p_", 36),
            ("gl" + "pat-", 20),
            ("npm" + "_", 36),
            ("lin_" + "api_", 40),
            ("xox" + "b-", 15),
            ("ph" + "c_", 32),
            ("AI" + "za", 35),
            ("ya" + "29.", 20),
        ):
            value = prefix + "Q" * size
            for index, raw in enumerate(
                (
                    value,
                    "team-" + value[0] + "&#" + str(ord(value[1])) + ";" + value[2:],
                    "repos-team-" + value,
                    "team-" + value + "-docs",
                    "team--" + value,
                    "team-\u200b" + value,
                    "team-" + value[:2] + "\u200b" + value[2:],
                    "team&#45;" + value,
                    "team%2D" + value,
                    "team-%" + format(ord(value[0]), "02x") + value[1:],
                    'team-"' + value + '". Next sentence.',
                    "team-\r\n" + value + ". Next sentence.",
                )
            ):
                with self.subTest(prefix=prefix, variant=index):
                    shown = label(config, raw)
                    self.assertTrue("REDACTED" in shown and "Q" * 6 not in shown)
                    if raw.endswith("Next sentence."):
                        self.assertTrue(shown.endswith("Next sentence."))

    def test_a_reader_sees_the_same_mask_in_notifications_sessions_and_saved_history(self) -> None:
        config = self.config()
        body = "Q" * 20
        self._check_published_label(config, "work-team-sk_" + "test_" + body, body)

    def test_a_reader_gets_masked_headers_and_markup_on_every_project_surface(self) -> None:
        body = "violet" + str(742815)
        for i, (start, value) in enumerate(
            (
                ("team-sk<b>_test_", "Q" * 20),
                ("team-sk<!--note-->_test_", "Q" * 20),
                ("team-sk%3Cb%3E_test_", "Q" * 20),
                ("team-sk&#60;b&#62;_test_", "Q" * 20),
                ("team-Cookie: id=", body),
                ("team-X-API-Key: ", body),
                ("team%2DAuthorization: Bearer ", body),
                ("team-Cookie: id=indigo%20", body),
                ("team-X-API-Key: indigo%3B", body),
                ("team-Cookie: id=\r\n ", body),
                ("team-_Cookie: id=", body),
                ("team- Cookie:\r\n id=", body),
                ("team%252DBearer ", "Q" * 20),
                ("team-Authorization,", "Q" * 20),
                ("team---token ", "Q" * 20),
            )
        ):
            with self.subTest(shape=i), tempfile.TemporaryDirectory() as home:
                self._check_published_label(
                    self.config(state_home=home, state_dir=Path(home)), start + value, value
                )

    def _check_published_label(self, config: RuntimeConfig, raw: str, body: str) -> None:
        label = runtime_sessions.bounded_project_label(config, raw)
        rows = []
        for harness in ("claude", "gemini", "droid"):
            row = runtime_sessions.base_session(harness, harness + "-id", label)
            row.update(active=True, state="working", last_activity=1000, own_activity=1000)
            rows.append(row)
        app = stub_application(config, rows, [])
        server = make_server(application=app)
        thread = serve_until_closed(server)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        port = server.server_port
        reply = terminal_client.get(port, "/api/data")
        self.assertEqual(200, reply.status)
        context = terminal_client.get(port, "/api/project-context?" + urlencode({"project": raw}))
        self.assertEqual(200, context.status)
        self.assertFalse(body in json.dumps(context.data))
        self.assertTrue("REDACTED" in context.data["project"])
        self.assertFalse("mark" in context.data["semantic"]["history"])
        self.assertEqual(len(reply.data["sessions"]), 3)
        for row in reply.data["sessions"]:
            for key in ("project", "project_name", "project_key"):
                self.assertTrue("REDACTED" in row[key] and body not in row[key], key)
        popup = mock.Mock(return_value=None)
        app.popup_notifier = popup
        with (
            mock.patch.object(notifications, "is_quiet_hours", return_value=False),
            mock.patch.object(notifications, "record_outcome"),
        ):
            app._notify_waits([{**rows[0], "state": "needs_input"}], {})
        popup.assert_called_once()
        output = std_io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(0, terminal_client.run_sessions(port=port, environ={}))
        self.assertFalse(body.encode() in self.store_bytes(config))
        for surface in (
            popup.call_args.args[1],
            output.getvalue(),
            json.loads(self.store_bytes(config))["entries"][0]["project"],
        ):
            # The terminal and a popup turn a wrapped label's breaks into spaces.
            shown = " ".join(surface.split())
            self.assertTrue(" ".join(label.split()) in shown and body not in shown)

    def test_reader_gets_masked_labels_even_when_encoded_dashes_are_ambiguous(self) -> None:
        config = self.config()
        dashed = "sk-" + "ant-" + "api03-" + "Q" * 95
        self.assertTrue(self.body not in redaction_rows.redact_secrets(dashed))
        with mock.patch.object(runtime_sessions, "_walk_encoded", return_value=("team", dashed)):
            resolved = runtime_sessions.bounded_project_label(config, "team-" + dashed)
        labels = {
            "cwd": runtime_sessions.project_from_cwd(config, "/team/" + self.marker),
            "resolved": resolved,
            "unresolved": runtime_sessions.bounded_project_label(config, "team-" + dashed),
        }
        for source, label in labels.items():
            with self.subTest(source=source):
                row = runtime_sessions.base_session("claude", "sid", label)
                for key in ("project", "project_name", "project_key"):
                    self.assertTrue(self.body not in row[key] and "REDACTED" in row[key], key)

    def test_reader_is_protected_even_if_a_collector_supplies_a_raw_label(self) -> None:
        row = loaded_row()
        row["project"] = "team/" + self.marker
        data = stub_application(self.config(), [row], []).collect(show_all=True)
        self.assertTrue("REDACTED" in data["sessions"][0]["project"])

    def test_reader_sees_one_masked_project_on_the_board_in_the_terminal_and_on_disk(self) -> None:
        config = self.config()
        label = runtime_sessions.project_from_cwd(config, "/team/" + self.marker)
        row = runtime_sessions.base_session("claude", "sid-1", label)
        row.update(active=True, state="working", last_activity=1000, own_activity=1000)
        other = {**row, "sid": "other", "project": "another", "project_key": "another"}
        server = make_server(application=stub_application(config, [row, other], []))
        thread = serve_until_closed(server)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        port = server.server_port
        identity = "?harness=claude&sid=sid-1"
        for route, query in (
            ("data", ""),
            ("sessions", ""),
            ("session", identity),
            ("project-context", "?" + urlencode({"project": label})),
            ("summary", identity),
        ):
            with self.subTest(route=route):
                reply = terminal_client.get(port, "/api/" + route + query)
                self.assertEqual(200, reply.status)
                if route == "project-context":
                    missing = (
                        reply.data.get("sources", {}).get("observer", {}).get("unavailable", [])
                    )
                    self.assertTrue([item["sid"] for item in missing] == ["sid-1"])
                text = json.dumps(reply.data, ensure_ascii=False)
                self.assertTrue(label in text and "REDACTED" in label and self.body not in text)
        output = std_io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(0, terminal_client.run_sessions(port=port, environ={}))
        self.assertTrue(label in output.getvalue() and self.body not in output.getvalue())
        saved = json.loads(self.store_bytes(config))["entries"]
        self.assertTrue(
            any(e["project"] == label for e in saved) and self.body not in json.dumps(saved)
        )

    def test_reader_reopening_a_quiet_board_gets_all_fields_repaired_on_disk(self) -> None:
        config = self.config()
        for version, fields in (
            (
                4,
                [
                    "harness",
                    "sid",
                    "state",
                    "project",
                    "annotation_goal",
                    "first_prompt",
                    *(f"annotation_line_{i}" for i in range(1, 7)),
                ],
            ),
            (3, ["annotation_output"]),
            (4, ["first_prompt"]),
            (4, ["annotation_goal"]),
        ):
            with self.subTest(version=version, fields=fields):
                entry = dict(history.observation(loaded_row()) or {})
                if version == 3:
                    del entry["annotation_line_1"]
                for field in fields:
                    entry[field] = (
                        "x" * 245 + " " if field == "annotation_goal" else "keep "
                    ) + self.marker
                path = Path(history.store_path(config))
                path.write_bytes(b"{}")
                old = json.dumps({"v": version, "entries": [entry]}).encode()
                with mock.patch.object(history, "_decode", return_value=history._decode(old)):
                    data = stub_application(config, [], []).collect(show_all=False)
                published = data["history"]
                self.assertEqual(1, len(published))
                for field in fields:
                    value = published[0][
                        "annotation_line_1" if field == "annotation_output" else field
                    ]
                    self.assertTrue(value and "Q" * 6 not in value and len(value) <= 256, field)
                self.assertTrue(json.loads(path.read_bytes()).get("entries") == published)
                with mock.patch.object(history, "save") as save:
                    self.assertTrue(history.record(config, [], now=5000) == tuple(published))
                    save.assert_not_called()

    def test_reader_keeps_masked_history_when_repair_fails_and_retries_on_reopen(self) -> None:
        config = self.config()
        path = Path(history.store_path(config))
        path.write_bytes(b"{}")
        entry = dict(history.observation(loaded_row()) or {})
        entry["project"] = self.marker
        old = json.dumps({"v": 4, "entries": [entry]}).encode()
        with mock.patch.object(history, "_decode", return_value=history._decode(old)):
            with mock.patch.object(runtime_io, "atomic_write_owner_only", side_effect=OSError):
                rows = history.record(config, [], now=5000, diagnostic_sink=self.diagnostics.append)
            self.assertEqual(1, len(self.diagnostics))
            self.assertTrue("REDACTED" in rows[0]["project"])
            lane = history.Lane(config)
            with mock.patch.object(time, "time", return_value=5000):
                self.assertIsNone(lane.notice())
        self.assertTrue(json.loads(path.read_bytes()).get("entries") == list(rows))

    def test_reader_opening_old_history_keeps_a_transition_saved_during_repair(self) -> None:
        config = self.config()
        path = Path(history.store_path(config))
        writer = history.Lane(config)
        writer.record([loaded_row()], now=5000)
        legacy = {
            "harness": "claude",
            "sid": "sid-1",
            "project": "p" * 130 + "/" + "q" * 130,
            "state": "working",
            "last_activity": 1000,
        }
        raw = json.dumps({"v": 3, "entries": [legacy]}).encode()
        path.write_bytes(raw)
        decode = history._decode

        def interleave(data: bytes) -> Any:
            result = decode(data)
            writer.record([loaded_row("idle", last_activity=2000)], now=5000)
            self.assertEqual(2, len(json.loads(path.read_bytes())["entries"]))
            return result

        with mock.patch.object(history, "_decode", interleave):
            history.Lane(config).record([], now=5000)
        reopened = history.Lane(config).record([], now=5000)
        self.assertEqual(["working", "idle"], [entry["state"] for entry in reopened])
        path.write_bytes(raw)
        history.Lane(config).record([], now=5000)
        self.assertEqual(256, len(json.loads(path.read_bytes())["entries"][0]["project"]))

    def test_reader_reopening_an_unchanged_bounded_goal_gets_one_entry_and_one_write(self) -> None:
        config = self.config()
        parts = [
            "AK" + "IA" + "Q" * 16,
            "password=",
            "Bearer ",
            "token ",
            " ",
            "x",
            "word",
            "-",
            ":",
            "a" * 50,
            "--password ",
            "https://u:",
            "@host",
        ]
        order = (
            11,
            6,
            12,
            1,
            9,
            2,
            0,
            5,
            7,
            9,
            10,
            12,
            8,
            6,
            10,
            12,
            0,
            9,
            6,
            0,
            5,
            10,
            7,
            12,
            11,
            5,
            6,
            11,
            6,
            7,
            0,
            3,
        )
        goal = redaction_rows.safe_text("".join(parts[i] for i in order), 1000)
        row = dict(
            loaded_row(), project="team/my\trepo", annotation_goal=goal, annotation_line_1=goal
        )
        with mock.patch.object(history, "save", wraps=history.save) as save:
            for _ in range(4):
                entries = history.Lane(config).record([row], now=5000)
                self.assertEqual(1, len(entries))
                for field in ("annotation_goal", "annotation_line_1", "project"):
                    value = entries[0][field]
                    self.assertTrue(value and len(value) <= 256 and "Q" * 8 not in value, field)
            self.assertEqual(1, save.call_count)
            self.assertTrue(entries[0]["project"] == "team/my repo")

    def test_reader_opens_clean_old_history_without_rewriting_missing_fields(self) -> None:
        config = self.config()
        path = Path(history.store_path(config))
        row = {
            "harness": "claude",
            "sid": "s",
            "project": "team/repo",
            "state": "idle",
            "last_activity": 1000,
        }
        for version in (1, 2, 3):
            if version > 1:
                row["annotation_output"] = "notes"
            raw = json.dumps({"v": version, "entries": [row]}).encode()
            path.write_bytes(raw)
            with mock.patch.object(history, "save", wraps=history.save) as save:
                self.assertEqual(1, len(history.Lane(config).record([], now=5000)))
                save.assert_not_called()
                self.assertTrue(path.read_bytes() == raw)
        row["annotation_output"] = "before\u202eafter"
        path.write_text(json.dumps({"v": 3, "entries": [row]}))
        history.Lane(config).record([], now=5000)
        saved = json.loads(path.read_bytes())["entries"][0]
        self.assertTrue(
            saved.get("annotation_line_1") == "before after" and "annotation_output" not in saved
        )

    def test_reader_gets_the_retention_boundary_on_the_first_repair_write(self) -> None:
        config = self.config()
        path = Path(history.store_path(config))
        now = 2_000_000
        first = now - config.history_retention_sec
        for operation in ("notice", "record", "lane"):
            with self.subTest(operation=operation):
                rows = [
                    {
                        "harness": "claude",
                        "sid": "s",
                        "project": "x\ty",
                        "state": "idle",
                        "last_activity": t,
                    }
                    for t in (first - 1, first, now)
                ]
                path.write_text(json.dumps({"v": 3, "entries": rows}))
                with mock.patch.object(history, "save", wraps=history.save) as save:
                    if operation == "notice":
                        with mock.patch.object(time, "time", return_value=now):
                            history.Lane(config).notice()
                    elif operation == "lane":
                        history.Lane(config).record([], now=now)
                    else:
                        history.record(config, [], now=now)
                    self.assertEqual(1, save.call_count)
                self.assertEqual(
                    [first, now],
                    [e["last_activity"] for e in json.loads(path.read_bytes())["entries"]],
                )

    def test_reader_reopening_repaired_history_keeps_the_newest_entry_within_budget(self) -> None:
        config = self.config(history_max_bytes=1000)
        path = Path(history.store_path(config))
        rows = [
            {
                "harness": "claude",
                "sid": "s",
                "project": "x\ty",
                "state": "idle",
                "last_activity": t,
            }
            for t in (1000, 1001, 1002)
        ]
        path.write_text(json.dumps({"v": 3, "entries": rows}))
        with mock.patch.object(time, "time", return_value=5000):
            history.Lane(config).notice()
        self.assertLessEqual(path.stat().st_size, 1000)
        self.assertEqual(
            [1002], [e["last_activity"] for e in history.Lane(config).record([], now=5000)]
        )

    def test_reader_gets_a_diagnostic_when_notice_cannot_repair_the_store(self) -> None:
        config = self.config()
        row = {
            "harness": "claude",
            "sid": "s",
            "project": "x\ty",
            "state": "idle",
            "last_activity": time.time(),
        }
        Path(history.store_path(config)).write_text(json.dumps({"v": 3, "entries": [row]}))
        with mock.patch.object(runtime_io, "atomic_write_owner_only", side_effect=OSError):
            history.Lane(config, diagnostic_sink=self.diagnostics.append).notice()
        self.assertEqual(1, len(self.diagnostics))
