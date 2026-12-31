"""What the board, the terminal and Check progress are given for a Kimi Code session."""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import shutil
import stat
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from compass_runtime import (
    aggregate,
    annotation_file,
    annotation_records,
    reading_jobs,
    reading_policy,
    reading_route,
    reading_wording,
    terminal_sessions,
)
from compass_runtime import annotations as annotation_store
from compass_runtime import reading as runtime_reading
from compass_runtime import supervise as runtime_supervise
from compass_runtime.config import resolve_store_roots

from . import kimi_records as records
from .support import REGISTRY, make_runtime, make_server, serve_until_closed
from .test_kimi import NOW, KimiCase, Row


class KimiApplicationCase(KimiCase):
    """A store read through the whole application, with Kimi Code the only harness."""

    def application(self) -> aggregate.Application:
        (spec,) = (spec for spec in REGISTRY if spec.key == "kimi")
        return aggregate.Application(
            self.config,
            self.state,
            (spec,),
            native_notifier=lambda _p: "",
            popup_notifier=lambda _t, _b: None,
            diagnostic_sink=lambda _m: None,
            clock=lambda: NOW,
        )


class KimiPublishedTest(KimiApplicationCase):
    """What the board and the terminal are sent, through a whole collection."""

    def published(self) -> Row:
        payload: Row = json.loads(self.application().collect_json(show_all=False)[1])
        return payload

    def terminal(self) -> str:
        payload = terminal_sessions.list_payload(self.published())
        return "\n".join(terminal_sessions.render_sessions(payload))

    def test_a_reader_sees_the_kimi_session_and_its_wait_in_the_terminal_list(self) -> None:
        self.started(records.approval(NOW - 100))
        text = self.terminal()
        for shown in ("Kimi Code", "work/app", "Fix the flaky test", "approval request"):
            self.assertIn(shown, text)

    def test_a_reader_sees_a_finished_kimi_turn_named_as_kimis_record(self) -> None:
        self.started(records.ended(NOW - 10))
        (row,) = self.published()["sessions"]
        self.assertEqual((NOW - 10, None), (row["turn_end_at"], row["finished_at"]))
        text = self.terminal()
        self.assertIn("Quiet", text)
        self.assertIn("Turn stop in Kimi Code's session record", text)
        self.assertNotIn("Claude Code's transcript", text)

    def test_a_reader_is_not_told_an_interrupted_kimi_turn_finished(self) -> None:
        self.started(records.ended(NOW - 10, "cancelled"))
        text = self.terminal()
        self.assertNotIn("Turn stop", text)
        self.assertNotIn("Quiet", text)

    def test_a_reader_is_not_told_compass_cannot_see_a_kimi_turn_end(self) -> None:
        for name, after in (
            ("waiting", [records.approval(NOW - 50)]),
            ("working", [records.step_begin(NOW - 5)]),
            ("interrupted", [records.ended(NOW - 10, "cancelled")]),
            ("a helper unread", [records.spawned(NOW - 60, "agent-0")]),
        ):
            with self.subTest(name):
                self.setUp()  # the application keeps its collection for a fixed clock
                self.started(*after)
                text = self.terminal()
                self.assertNotIn("no turn end can be observed", text)
                if name == "interrupted":
                    self.assertIn("Idle, no finished turn seen", text)

    def test_a_reader_of_an_unread_kimi_session_is_told_no_turn_end_can_be_observed(
        self,
    ) -> None:
        self.store.session("session-1", records.metadata(NOW - 130, "9.9"), when=NOW)
        self.assertIn("no turn end can be observed", self.terminal())

    def test_a_reader_who_moved_kimi_code_sees_only_the_sessions_in_the_new_place(self) -> None:
        home = self.root.parent
        moved = records.KimiStore(home / "moved" / "sessions")
        left = records.KimiStore(home / ".kimi-code" / "sessions")
        for store, sid in ((moved, "there"), (left, "here")):
            store.session(sid, records.metadata(NOW), records.prompt(NOW - 1), when=NOW)

        def listed(environ: dict[str, str]) -> list[str]:
            roots = resolve_store_roots(platform_name="linux", environ=environ, home=str(home))
            self.config, self.state = make_runtime(
                store_roots={"kimi.sessions": tuple(roots["kimi.sessions"])}
            )
            return [row["sid"] for row in self.collect()]

        self.assertEqual(["here"], listed({}))
        self.assertEqual(["there"], listed({"KIMI_CODE_HOME": str(home / "moved")}))

    @unittest.skipIf(os.name == "nt", "Windows has no POSIX permission bits")
    def test_a_reader_finds_kimi_codes_folders_with_the_permissions_they_had(self) -> None:
        self.started(records.approval(NOW - 100))
        folders = [self.root, *(path for path in self.root.rglob("*") if path.is_dir())]
        for folder in folders:
            folder.chmod(0o755)
        self.assertEqual(1, len(self.published()["sessions"]))
        self.assertEqual([0o755] * len(folders), [stat.S_IMODE(f.stat().st_mode) for f in folders])


class KimiPressTest(KimiApplicationCase):
    """Check progress has no reader for Kimi Code's work, so a press spends nothing."""

    def setUp(self) -> None:
        super().setUp()
        home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, home, True)
        self.config, self.state = make_runtime(
            store_roots={"kimi.sessions": (str(self.root),)},
            state_home=str(home),
            state_dir=home,
            annotations_enabled=True,
            observer_model_enabled=True,
        )
        reading_policy.set_consent(self.config, True, now=NOW)
        annotation_store.annotate(
            self.config,
            self.state,
            "kimi",
            "session-1",
            goal="fix the test",
            output="",
            now=NOW - 90,
        )

    def press(self) -> tuple[dict[str, Any], str | None, list[str]]:
        """The route's answer, the sentence stored for it, and every prompt a model was sent."""
        prompts: list[str] = []

        class Model:
            def __init__(self, *_args: Any, **_kwargs: Any) -> None:
                pass

            def __call__(self, prompt: str, **_kwargs: Any) -> tuple[str, str]:
                prompts.append(prompt)
                return "{}", "ok"

            def available(self) -> bool:
                return True

        with (
            mock.patch.object(runtime_supervise, "_SHUTDOWN", threading.Event()),
            mock.patch.object(
                annotation_records, "ABSTENTION_CHECK", annotation_records.ABSTENTION_CHECK_PASSED
            ),
            mock.patch.object(runtime_reading, "CodexReadingModel", Model),
            mock.patch.object(runtime_reading, "ClaudeReadingModel", Model),
            mock.patch.object(shutil, "which", lambda name, **_: f"/usr/local/bin/{name}"),
            mock.patch.object(reading_route, "destination", lambda *_a, **_k: ""),
        ):
            httpd = make_server(application=self.application())
            thread = serve_until_closed(httpd)
            try:
                route = reading_route.resolve("kimi", config=self.config)
                body = {
                    "harness": "kimi",
                    "sid": "session-1",
                    "press": True,
                    "observer_model": 1,
                    "provider": "codex",
                    "consent_token": route.get("consent_token"),
                }
                with contextlib.closing(
                    http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=30)
                ) as connection:
                    connection.request(
                        "POST",
                        "/api/reading",
                        body=json.dumps(body).encode(),
                        headers={"Content-Type": "application/json"},
                    )
                    answer = json.loads(connection.getresponse().read())
                for job in threading.enumerate():
                    if job.name.startswith(reading_jobs.THREAD_PREFIX):
                        job.join(timeout=30)
                        self.assertFalse(job.is_alive())
            finally:
                httpd.shutdown()
                thread.join(timeout=5)
        entry = annotation_file.find(annotation_file.load(self.config), "kimi", "session-1")
        assert entry is not None
        self.assertIsNone(entry.get("assessment"))
        return answer, entry.get("withheld"), prompts

    def test_a_reader_cannot_check_progress_on_a_kimi_session_in_any_state(self) -> None:
        reason = reading_wording.WITHHELD_NO_RECORD_READER
        for name, after in (
            ("working", records.step_begin(NOW - 5)),
            ("waiting", records.approval(NOW - 5)),
            ("finished", records.ended(NOW - 30)),
            ("interrupted", records.ended(NOW - 30, "cancelled")),
        ):
            with self.subTest(name):
                self.setUp()  # the application keeps its collection for a fixed clock
                self.started(after)
                (row,) = json.loads(self.application().collect_json(show_all=False)[1])["sessions"]
                published = row["reading_eligibility"]
                answer, stored, prompts = self.press()
                self.assertEqual([], prompts, answer)
                self.assertEqual(
                    (False, reason, False, reason, None),
                    (
                        published["ok"],
                        published["reason"],
                        answer["ok"],
                        answer.get("withheld"),
                        stored,
                    ),
                )
                self.assertEqual("why:press-no-record-reader-poll", published["sentence"])
                self.assertIn("only this session's prompts and titles", answer["sentence"])
                # The page shows it under "Why the progress check is off", in first-layer words.
                self.assertNotIn("harness", answer["sentence"])


if __name__ == "__main__":
    unittest.main()
