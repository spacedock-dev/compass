"""A person reads and edits intent through the page's own store and adoption route.

Transcripts use the captured tool shapes in test_claude_checks and /goal shapes in
test_session_goal. HTTP payloads are produced by the real server, never authored here.
"""

from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from compass_runtime import (
    annotation_discard,
    annotation_file,
    annotation_locks,
    annotation_records,
    annotation_words,
    board_rows,
    focused_context,
    footer_lines,
    reading_slot,
    session_goals,
    terminal_client,
    terminal_dispatch,
    terminal_drift,
    terminal_goal,
    terminal_intent,
)
from compass_runtime import annotations as annotation_store

from .support import HANDLER_MODULES, SERVER_PATH
from .test_claude_checks import SHORT, SID, START
from .test_live_lease_http import LeaseRoute
from .test_session_goal import CONDITION, set_goal


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


class APersonUsesTheirGoal(LeaseRoute):
    def app(self, **row: Any) -> Any:
        application = super().app(**row)
        spec = application.harnesses[0]

        def collect(*args: Any, **kwargs: Any) -> Any:
            rows = spec.collect(*args, **kwargs)
            rows[0]["session_goal"] = session_goals.session_goal(
                self.config, self.state, str(self.path)
            )
            return rows

        application.harnesses = (dataclasses.replace(spec, collect=collect),)
        return application

    def command(self, port: int, *args: str, tty: bool = True) -> tuple[int, str, str]:
        out, err = Terminal() if tty else io.StringIO(), io.StringIO()
        with (
            mock.patch.object(
                terminal_client,
                "ensure_dashboard",
                return_value=terminal_client.Dashboard(port, 1, 1, "1.0.0"),
            ),
            mock.patch.dict("os.environ", {"CLAUDE_CODE_SESSION_ID": SID}),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = terminal_dispatch.run(list(args))
        return code, out.getvalue(), err.getvalue()

    def entry(self) -> Any:
        return annotation_file.find(annotation_file.load(self.config), "claude", SHORT)

    def test_a_person_reading_through_a_pipe_with_an_older_encoding_still_gets_the_goal(
        self,
    ) -> None:
        annotation_store.annotate(
            self.config, self.state, "claude", SHORT, goal="Ship parser — café"
        )
        buffer = io.BytesIO()
        out = io.TextIOWrapper(buffer, encoding="ascii")
        self.addCleanup(out.close)
        err = io.StringIO()
        with (
            self.serving() as port,
            mock.patch.object(
                terminal_client,
                "ensure_dashboard",
                return_value=terminal_client.Dashboard(port, 1, 1, "1.0.0"),
            ),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = terminal_dispatch.run(["--goal", "--session", "claude:" + SID])
        out.flush()
        self.assertEqual((0, ""), (code, err.getvalue()))
        self.assertIn("Goal: Ship parser ? caf?", buffer.getvalue().decode("ascii"))

    def test_a_person_reads_the_fresh_intent_source_revision_outcomes_and_page_without_a_post(
        self,
    ) -> None:
        with self.serving() as port, mock.patch.object(terminal_client, "post") as post:
            status, payload = self.call(port, "GET", f"/api/session?harness=claude&sid={SID}")
            self.assertEqual(200, status)
            code, out, err = self.command(port, "--goal", "--session", "claude:" + SID)
            self.assertEqual((0, ""), (code, err))
            row = payload["session"]
            self.assertIn(terminal_intent.goal_text(row, payload), out)
            self.assertIn(terminal_intent.goal_source_line(row, payload), out)
            self.assertIn("Saved revision: 1", out)
            self.assertIn(row["annotation_line_1"], out)
            self.assertIn(row["annotation_binding_why"], out)
            self.assertIn(terminal_drift.session_url(port, row["project"], "claude", SHORT), out)
            post.assert_not_called()
            self.assertIsNone(self.application.live_leases)
            self.assertEqual({}, reading_slot.published_jobs(self.config))

    def test_a_person_saves_only_the_goal_and_sees_the_normalized_words_without_a_level(
        self,
    ) -> None:
        before = self.entry()["revisions"][-1]
        with (
            self.serving(self.app(resume_id=SID)) as port,
            mock.patch.object(terminal_client, "post", wraps=terminal_client.post) as post,
        ):
            code, out, err = self.command(
                port, "--goal", "  Ship the parser  ", "--session", "claude:" + SID
            )
            self.assertEqual((0, ""), (code, err))
            self.assertIn("Saved goal as revision 2", out)
            self.assertIn("Goal: Ship the parser", out)
            self.assertNotIn("Goal:   Ship", out)
            self.assertNotIn("level", out.lower())
            body = post.call_args.args[2]
            self.assertEqual(
                {
                    "harness": "claude",
                    "sid": SHORT,
                    "goal": "  Ship the parser  ",
                    "expected_resume_id": SID,
                    "expected_revision": 1,
                },
                body,
            )
            self.assertIsNone(self.application.live_leases)
        after = self.entry()["revisions"]
        self.assertEqual(2, len(after))
        self.assertEqual(before["lines"], after[-1]["lines"])
        self.assertEqual(before, after[0])

    def test_a_person_saving_identical_words_is_told_they_are_already_saved(self) -> None:
        goal = self.entry()["revisions"][-1]["goal"]
        with self.serving() as port:
            code, out, err = self.command(port, "--goal", goal, "--session", "claude:" + SID)
        self.assertEqual((0, ""), (code, err))
        self.assertIn("already saved", out)
        self.assertEqual(1, len(self.entry()["revisions"]))

    def test_a_person_clears_the_goal_keeps_history_and_outcomes_and_is_offered_a_draft(
        self,
    ) -> None:
        before = self.entry()["revisions"][-1]
        with (
            self.serving() as port,
            mock.patch.object(terminal_client, "post", wraps=terminal_client.post) as post,
        ):
            code, out, err = self.command(port, "--goal", "--clear", "--session", "claude:" + SID)
            self.assertEqual((0, ""), (code, err))
            self.assertIn("draft is now offered", out)
            self.assertIn("not saved", out)
            self.assertEqual("", post.call_args.args[2]["goal"])
            self.assertNotIn("clear", post.call_args.args[2])
        revisions = self.entry()["revisions"]
        self.assertEqual(2, len(revisions))
        self.assertEqual(before, revisions[0])
        self.assertEqual(before["lines"], revisions[1]["lines"])
        self.assertEqual("", revisions[1]["goal"])

    def test_a_person_adopts_the_harness_goal_with_its_source_time_and_revision(self) -> None:
        at = START.timestamp() + 100
        self.session.rows.extend(set_goal(at))
        self.session.save(self.path)
        with (
            self.serving() as port,
            mock.patch.object(terminal_client, "post", wraps=terminal_client.post) as post,
        ):
            code, out, err = self.command(port, "--goal", "--adopt", "--session", "claude:" + SID)
            self.assertEqual((0, ""), (code, err))
            self.assertIn("Saved goal as revision 2", out)
            self.assertEqual(
                {
                    "harness": "claude",
                    "sid": SHORT,
                    "expected_resume_id": SID,
                    "adopt": "session-goal",
                    "expected_prompt": CONDITION,
                    "expected_prompt_at": at,
                    "expected_revision": 1,
                },
                post.call_args.args[2],
            )
        revision = self.entry()["revisions"][-1]
        self.assertEqual(CONDITION, revision["goal"])
        self.assertEqual("session-goal", revision["goal_source"])
        self.assertEqual(at, revision["goal_source_at"])

    def test_a_person_whose_goal_was_discarded_on_the_board_meanwhile_keeps_the_discard(
        self,
    ) -> None:
        Path(annotation_locks.store_path(self.config)).unlink()
        self.session.rows.extend(set_goal(START.timestamp() + 100))
        self.session.save(self.path)
        original = terminal_client.post
        discarded = None

        def changed(port: int, path: str, body: Any, **kwargs: Any) -> Any:
            nonlocal discarded
            self.assertEqual(0, body["expected_revision"])
            annotation_store.annotate(
                self.config, self.state, "claude", SHORT, goal="Another tab's goal"
            )
            annotation_discard.clear(self.config, self.state, "claude", SHORT)
            discarded = self.entry()
            return original(port, path, body, **kwargs)

        with (
            self.serving() as port,
            mock.patch.object(terminal_client, "post", side_effect=changed),
        ):
            code, out, err = self.command(port, "--goal", "--adopt", "--session", "claude:" + SID)
        self.assertEqual(discarded, self.entry())
        self.assertTrue(annotation_records.is_discarded(self.entry()))
        self.assertEqual((1, ""), (code, out))
        self.assertIn("goal was discarded on the board meanwhile", err)
        self.assertNotIn("Saved goal", out + err)

    def test_a_person_cannot_overwrite_a_changed_goal_prompt_or_time_by_adopting(self) -> None:
        at = START.timestamp() + 100
        self.session.rows.extend(set_goal(at))
        self.session.save(self.path)
        for change in ("words", "time", "revision"):
            with self.subTest(change=change), self.serving() as port:
                original = terminal_client.post

                def changed(
                    port: int,
                    path: str,
                    body: Any,
                    change: str = change,
                    original: Any = original,
                    **kwargs: Any,
                ) -> Any:
                    if change == "revision":
                        annotation_store.annotate(
                            self.config, self.state, "claude", SHORT, goal="Someone else's save"
                        )
                    else:
                        self.session.rows.extend(
                            set_goal(at + 1, CONDITION if change == "time" else "A changed goal")
                        )
                        self.session.save(self.path)
                    return original(port, path, body, **kwargs)

                with mock.patch.object(terminal_client, "post", side_effect=changed):
                    code, out, err = self.command(
                        port, "--goal", "--adopt", "--session", "claude:" + SID
                    )
                self.assertEqual(1, code)
                self.assertEqual("", out)
                self.assertIn("not saved", err)
                self.session.rows.extend(set_goal(at))
                self.session.save(self.path)

    def test_a_person_must_name_a_session_and_use_a_terminal_before_any_write_or_start(
        self,
    ) -> None:
        for mode in (("--goal", "New goal"), ("--goal", "--clear"), ("--goal", "--adopt")):
            for extra, tty in (((), True), (("--session", "claude:" + SID), False)):
                with (
                    self.subTest(mode=mode, extra=extra),
                    mock.patch.dict("os.environ", {"CLAUDE_CODE_SESSION_ID": SID}, clear=True),
                    mock.patch.object(terminal_client, "post") as post,
                    mock.patch.object(terminal_client, "ensure_dashboard") as ensure,
                ):
                    out, err = Terminal() if tty else io.StringIO(), io.StringIO()
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                        code = terminal_dispatch.run([*mode, *extra])
                    self.assertEqual(1, code)
                    self.assertIn("explicit --session and terminal stdout", err.getvalue())
                    post.assert_not_called()
                    ensure.assert_not_called()

    def test_a_person_sees_a_failed_save_instead_of_success_when_the_store_refuses_it(self) -> None:
        with (
            self.serving() as port,
            mock.patch.object(
                annotation_store, "annotate", return_value=annotation_words.OUTCOME_UNWRITABLE
            ),
        ):
            code, out, err = self.command(port, "--goal", "New goal", "--session", "claude:" + SID)
        self.assertEqual((1, ""), (code, out))
        self.assertIn("not saved", err)

    def test_a_reader_can_recover_a_damaged_goal_without_another_build(self) -> None:
        why = "This session's saved goal record is damaged. Back up the file, then remove this session's entry from compass-annotations.json."
        self._check_unreadable_goal(why, missing_number=True)

    def test_a_reader_can_find_the_build_that_saved_an_unreadable_goal_and_keep_their_edit(
        self,
    ) -> None:
        why = "Compass found a saved goal record for this session but can't read it. Open the session in the version of Compass that saved it."
        self._check_unreadable_goal(why, missing_number=False)

    def _check_unreadable_goal(self, why: str, *, missing_number: bool) -> None:
        refusal = why + " Your changes weren't saved. Keep a copy of what you typed."
        with self.serving() as port:
            annotation_store.annotate(
                self.config, self.state, "claude", SHORT, goal="Private", lines=["Outcome"]
            )
            path = Path(annotation_locks.store_path(self.config))
            raw = json.loads(path.read_bytes())
            revision = raw["entries"][0]["revisions"][0]
            if missing_number:
                del revision["n"]
            else:
                revision["lines"][0]["source"] = "future"
            path.write_text(json.dumps(raw))
            before = path.read_bytes()
            args = ("--session", "claude:" + SID)
            code, out, err = self.command(port, "--goal", *args)
            self.assertEqual((0, ""), (code, err))
            self.assertEqual([why], out.splitlines()[:-1])
            self.assertEqual(
                (1, "", refusal + "\n"), self.command(port, "--goal", "--adopt", *args)
            )
            reply = terminal_client.post(
                port,
                "/api/annotate",
                {"harness": "claude", "sid": SHORT, "goal": "Edit", "expected_resume_id": SID},
            ).data
            self.assertEqual("unreadable", reply["outcome"])
            self.assertIs(False, reply["persisted"])
            self.assertEqual({"code": "unreadable_revision", "message": refusal}, reply["reason"])
            self.assertEqual((1, "", refusal + "\n"), self.command(port, "--goal", "Edit", *args))
            self.assertEqual(before, path.read_bytes())

    def test_a_reader_hears_the_goal_reason_before_a_generic_prefix_note(self) -> None:
        rows: list[Any] = [{"harness": "pi", "sid": "short"}, {"harness": "claude", "sid": SHORT}]
        board_rows._attach_annotations(
            rows,
            (),
            held=frozenset({("pi", "short"), ("claude", SHORT)}),
            unproven=frozenset({SHORT}),
        )
        pi, claude = rows
        self.assertEqual(annotation_records.BINDING_BY_PREFIX, pi["annotation_binding_why"])
        self.assertEqual(annotation_records.UNREADABLE_REVISION, pi["annotation_goal_why"])
        self.assertEqual(
            [pi["annotation_goal_why"], "http://127.0.0.1:8080/#n=session::pi:short"],
            terminal_goal.render({"session": pi, "annotate": True}, port=8080),
        )
        self.assertEqual("", claude["annotation_goal_why"])
        self.assertEqual(
            [
                "Goal: Saved goal unavailable",
                annotation_words.CLAUDE_ID_UNPROVEN,
                "http://127.0.0.1:8080/#n=session::claude:" + SHORT,
            ],
            terminal_goal.render({"session": claude, "annotate": True}, port=8080),
        )

    def test_a_reader_sees_a_withheld_goal_without_a_draft_or_absence_claims(self) -> None:
        sid = "a" * 64
        app = self.app(
            harness="codex", sid=sid, first_prompt="Ship it", first_prompt_at=START.timestamp()
        )
        with self.serving(app) as port:
            code, out, err = self.command(port, "--goal", "--session", "codex:" + sid)
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(
            ["Goal: Saved goal unavailable", annotation_words.CODEX_ID_UNPROVEN],
            out.splitlines()[:-1],
        )

    def test_a_reader_trying_to_adopt_over_a_withheld_goal_gets_the_ownership_step(self) -> None:
        sid = "a" * 64
        with (
            self.serving(self.app(harness="codex", sid=sid)) as port,
            mock.patch.object(terminal_client, "post") as post,
        ):
            code, out, err = self.command(port, "--goal", "--adopt", "--session", "codex:" + sid)
        self.assertEqual((1, ""), (code, out))
        self.assertIn(annotation_words.CODEX_ID_UNPROVEN, err)
        post.assert_not_called()

    def test_a_reader_can_group_a_short_id_without_a_resume_id_using_the_shown_revision(
        self,
    ) -> None:
        annotation_store.annotate(self.config, self.state, "claude", SHORT, goal="Ship it")
        with self.serving(self.app(resume_id=None)) as port:
            code, out, err = self.command(
                port, "--set-group", "Work", "--session", "claude:" + SHORT
            )
        self.assertEqual((0, "Group saved.", ""), (code, out.strip(), err))
        self.assertEqual("Work", self.entry()["group"])

    def test_a_reader_edits_a_mixed_case_full_id_without_resume_proof(self) -> None:
        self.session.rows.extend(set_goal(START.timestamp() + 100))
        self.session.save(self.path)
        for native in (SID.upper(), SHORT + "-ABCD-4000-8000-000000000001"):
            self.state.snapshot.clear()
            prefix = native[:8]
            self.path = self.path.rename(self.path.with_suffix(".tmp")).rename(
                self.path.with_name(native + ".jsonl")
            )
            self.assertTrue(annotation_file.save(self.config, ()))
            self.assertEqual(
                "stored",
                annotation_store.annotate(
                    self.config, self.state, "claude", prefix, goal="Earlier"
                ),
            )
            with self.serving(self.app(sid=prefix, resume_id=None)) as port:
                for option, edit, selector in (
                    ("--goal", "Current", native),
                    ("--set-group", "Work", native.swapcase()),
                    ("--goal", "--clear", native.swapcase()),
                    ("--goal", "--adopt", native),
                ):
                    with (
                        self.subTest(native=native, edit=edit),
                        mock.patch.object(
                            terminal_client, "post", wraps=terminal_client.post
                        ) as post,
                    ):
                        code, _, err = self.command(
                            port, option, edit, "--session", "claude:" + selector
                        )
                        self.assertEqual((0, ""), (code, err))
                        proof = post.call_args.args[2]["expected_resume_id"]
                        if option == "--set-group":
                            self.assertEqual(selector.lower(), proof.lower())
                        else:
                            self.assertEqual(selector, proof)
                entry = annotation_file.find(annotation_file.load(self.config), "claude", prefix)
                assert entry
                self.assertEqual(native, entry["claude_id"])
                self.assertEqual(CONDITION, entry["revisions"][-1]["goal"])

    def test_a_reader_cannot_use_a_full_id_to_choose_between_two_prefix_owners(self) -> None:
        self.path.with_name(SID[:-1] + "2.jsonl").write_bytes(self.path.read_bytes())
        path = Path(annotation_locks.store_path(self.config))
        before = path.read_bytes()
        with self.serving(self.app(resume_id=None)) as port:
            code, _, _ = self.command(port, "--goal", "Late", "--session", "claude:" + SID.upper())
            self.assertEqual(1, code)
        self.assertEqual(before, path.read_bytes())

    def test_a_reader_cannot_change_the_goal_with_a_stale_full_id_and_no_resume_id(self) -> None:
        self.session.rows.extend(set_goal(START.timestamp() + 100))
        self.session.save(self.path)
        stale = SID[:-1] + "2"
        path = Path(annotation_locks.store_path(self.config))
        before = path.read_bytes()
        with self.serving(self.app(resume_id=None)) as port:
            for edit in ("Late", "--clear", "--adopt"):
                with self.subTest(edit=edit):
                    code, out, err = self.command(
                        port, "--goal", edit, "--session", "claude:" + stale
                    )
                    self.assertEqual((1, ""), (code, out))
                    self.assertIn(annotation_words.CLAUDE_ID_UNPROVEN, err)
                    self.assertEqual(before, path.read_bytes())
            for sid in (SHORT, SID.upper()):
                code, out, err = self.command(
                    port, "--goal", "Current", "--session", "claude:" + sid
                )
                self.assertEqual((0, ""), (code, err))
                self.assertIn("Goal: Current", out)

    def test_a_reader_cannot_group_a_stale_full_id_when_the_row_lacks_a_resume_id(self) -> None:
        stale = SID[:-1] + "2"
        path = Path(annotation_locks.store_path(self.config))
        before = path.read_bytes()
        with (
            self.serving(self.app(resume_id=None)) as port,
            mock.patch.object(terminal_client, "post", wraps=terminal_client.post) as post,
        ):
            code, out, err = self.command(
                port, "--set-group", "Work", "--session", "claude:" + stale
            )
            self.assertEqual(stale, post.call_args.args[2].get("expected_resume_id"))
        self.assertEqual((1, ""), (code, out))
        self.assertIn("Select the session again", err)
        self.assertEqual(before, path.read_bytes())

    def test_a_reader_sets_and_clears_a_group_for_the_selected_transcript(self) -> None:
        with (
            self.serving() as port,
            mock.patch.object(terminal_client, "post", wraps=terminal_client.post) as post,
        ):
            for label, notice in (("Work", "Group saved."), ("", "Group cleared.")):
                with self.subTest(label=label):
                    code, out, err = self.command(
                        port, "--set-group", label, "--session", "claude:" + SHORT
                    )
                    self.assertEqual((0, notice, ""), (code, out.strip(), err))
                    self.assertEqual(SID, post.call_args.args[2]["expected_resume_id"])

    def test_a_reader_knows_to_reselect_the_session_after_a_refused_group_change(self) -> None:
        stale = SID[:-1] + "2"
        path = Path(annotation_locks.store_path(self.config))
        before = path.read_bytes()
        with self.serving(self.app(resume_id=stale)) as port:
            code, out, err = self.command(
                port, "--set-group", "Work", "--session", "claude:" + stale
            )
        self.assertEqual((1, ""), (code, out))
        self.assertEqual(before, path.read_bytes())
        self.assertIn("Group not saved.", err)
        self.assertIn("Select the session again", err)
        self.assertNotIn("goal", err)

    def test_a_reader_grouping_a_visible_codex_session_learns_why_it_cannot_be_saved(self) -> None:
        sid = "a" * 64
        with self.serving(self.app(harness="codex", sid=sid)) as port:
            code, out, err = self.command(port, "--set-group", "Work", "--session", "codex:" + sid)
        self.assertEqual((1, ""), (code, out))
        self.assertEqual(f"Group not saved. {annotation_words.CODEX_ID_UNPROVEN}", err.strip())

    def test_a_reader_keeps_the_usual_retry_step_without_an_ownership_message(self) -> None:
        with self.serving() as port:
            for answer in (
                None,
                {"reason": {"code": "unmatchable_session"}},
                {"reason": {"code": "other", "message": "Unrelated"}},
            ):
                with (
                    self.subTest(answer=answer),
                    mock.patch.object(
                        terminal_client, "post", return_value=mock.Mock(status=200, data=answer)
                    ),
                ):
                    code, out, err = self.command(
                        port, "--goal", "Edit", "--session", "claude:" + SID
                    )
                    self.assertEqual((1, ""), (code, out))
                    self.assertEqual(
                        "Goal not saved: the source or revision changed, or the store could not save it. "
                        "Read again before retrying.",
                        err.strip(),
                    )

    def test_a_reader_saving_a_goal_for_a_capped_codex_id_knows_where_to_keep_it(self) -> None:
        sid = "a" * 64
        with self.serving(self.app(harness="codex", sid=sid)) as port:
            code, out, err = self.command(port, "--goal", "My goal", "--session", "codex:" + sid)
        self.assertEqual((1, ""), (code, out))
        self.assertIn("Keep a copy of your goal outside Compass.", err)

    def test_a_person_is_told_when_saving_a_goal_is_unavailable(self) -> None:
        application = self.app()
        application.config = dataclasses.replace(application.config, annotations_enabled=False)
        with self.serving(application) as port:
            code, out, err = self.command(port, "--goal", "--session", "claude:" + SID)
            self.assertEqual((0, ""), (code, err))
            self.assertIn("Saving a goal is unavailable on this dashboard.", out.splitlines())
            code, out, err = self.command(
                port, "--goal", "A new goal", "--session", "claude:" + SID
            )
            self.assertEqual((1, ""), (code, out))
            self.assertIn(
                "Goal not saved: saving a goal is unavailable or its store is unreadable.", err
            )

    def test_a_person_cannot_send_overlong_words_to_the_store(self) -> None:
        with self.serving() as port, mock.patch.object(terminal_client, "post") as post:
            code, out, err = self.command(port, "--goal", "x" * 1001, "--session", "claude:" + SID)
        self.assertEqual((1, ""), (code, out))
        self.assertIn("1,000", err)
        post.assert_not_called()

    def test_a_person_adopts_a_drafted_prompt_even_outside_the_default_window(self) -> None:
        annotation_store.annotate(self.config, self.state, "claude", SHORT, goal="")
        application = self.app()
        collect = application.collect_json

        def aged(*, show_all: bool) -> Any:
            revision, raw = collect(show_all=show_all)
            payload = json.loads(raw)
            if not show_all:
                payload["sessions"] = []
            return revision, json.dumps(payload).encode()

        with (
            self.serving(application) as port,
            mock.patch.object(application, "collect_json", side_effect=aged),
        ):
            code, out, err = self.command(port, "--goal", "--adopt", "--session", "claude:" + SID)
        self.assertEqual((0, ""), (code, err))
        self.assertIn("From your first prompt", out)
        self.assertEqual("first-prompt", self.entry()["revisions"][-1]["goal_source"])

    def test_a_person_with_no_candidate_cannot_adopt_or_post(self) -> None:
        with self.serving() as port, mock.patch.object(terminal_client, "post") as post:
            code, out, err = self.command(port, "--goal", "--adopt", "--session", "claude:" + SID)
        self.assertEqual((1, ""), (code, out))
        self.assertIn("No goal candidate", err)
        post.assert_not_called()

    def test_a_persons_save_receipt_names_their_revision_when_another_save_follows_it(self) -> None:
        annotate = annotation_store.annotate

        def another_save(*args: Any, **kwargs: Any) -> str:
            outcome = annotate(*args, **kwargs)
            annotate(self.config, self.state, "claude", SHORT, goal="Another tab's goal")
            return outcome

        with (
            self.serving() as port,
            mock.patch.object(annotation_store, "annotate", side_effect=another_save),
        ):
            status, answer = self.call(
                port,
                "POST",
                "/api/annotate",
                {"harness": "claude", "sid": SHORT, "goal": "My goal", "expected_revision": 1},
            )
        self.assertEqual(200, status)
        self.assertEqual(3, answer["revision"])
        self.assertEqual(2, answer["saved_revision"])

    def test_a_person_sees_a_newer_save_after_their_clear_without_being_told_it_is_empty(
        self,
    ) -> None:
        annotate = annotation_store.annotate

        def another_save(*args: Any, **kwargs: Any) -> str:
            outcome = annotate(*args, **kwargs)
            annotate(self.config, self.state, "claude", SHORT, goal="Another tab's goal")
            return outcome

        with (
            self.serving() as port,
            mock.patch.object(annotation_store, "annotate", side_effect=another_save),
        ):
            code, out, err = self.command(port, "--goal", "--clear", "--session", "claude:" + SID)
        self.assertEqual((0, ""), (code, err))
        self.assertIn("Saved goal as revision 2", out)
        self.assertIn("Another save followed this one", out)
        self.assertIn("Goal: Another tab's goal", out)
        self.assertNotIn("The saved goal is empty", out)
        self.assertNotIn("draft is now offered", out)

    def test_a_persons_terminal_save_clears_a_previous_stored_departure_from_the_footer(
        self,
    ) -> None:
        application = self.app()
        collected = json.loads(application.collect_json(show_all=False)[1])
        row = collected["sessions"][0]
        row["stored_progress"] = "medium"
        source = focused_context.FooterMonitorSource(application)
        with self.serving(application) as port:
            lines = footer_lines.Lines(self.config.state_home, monitor=source)
            application.footer_lines = lines
            self.addCleanup(lines.remove_all)
            path = Path(lines.directory) / footer_lines.line_name(
                "claude", row.get("resume_id") or row["sid"]
            )
            lines.update(collected, self.now)
            self.assertEqual("medium", json.loads(path.read_text())["stored_progress"])
            code, out, err = self.command(
                port, "--goal", "A changed goal", "--session", "claude:" + SID
            )
            self.assertEqual((0, ""), (code, err))
            self.assertNotIn("level", out.lower())
            self.assertIsNone(json.loads(path.read_text())["stored_progress"])


class APersonChoosesOneGoalOperation(unittest.TestCase):
    def test_a_person_reading_a_goal_never_starts_a_dashboard(self) -> None:
        with (
            mock.patch.object(terminal_client, "find_dashboard", return_value=None),
            mock.patch.object(terminal_client, "start_daemon") as start,
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(
                1,
                terminal_client.run_goal(
                    terminal_client.GoalRequest(session="claude:abc"), environ={}
                ),
            )
        start.assert_not_called()

    def test_a_person_cannot_hide_unrelated_flags_beside_a_goal_in_the_full_parser(self) -> None:
        from compass_runtime import cli  # noqa: PLC0415

        for argv in (
            ["--goal", "--port", "4553", "--stop"],
            ["--goal", "--goal"],
            ["--goal", "--clear", "--adopt"],
            ["--goal", "Text", "--clear"],
            ["--clear"],
            ["--adopt"],
        ):
            with (
                self.subTest(argv=argv),
                mock.patch.object(terminal_client, "run_goal") as run,
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as raised,
            ):
                cli.main(argv)
            self.assertEqual(2, raised.exception.code)
            run.assert_not_called()

    def test_a_person_reads_the_same_goal_source_and_outcomes_as_a_fresh_intent_card(self) -> None:
        fixture = SERVER_PATH.parents[3] / "frontend/test/fixtures/terminal-goal.json"
        with mock.patch.object(terminal_intent, "clock_text", return_value="03:04"):
            for case in json.loads(fixture.read_text()):
                with self.subTest(case=case["name"]):
                    payload = case["payload"]
                    row = payload["session"]
                    expected = case["expected"]
                    self.assertEqual(expected["goal"], terminal_intent.goal_text(row, payload))
                    self.assertEqual(
                        expected["source"], terminal_intent.goal_source_line(row, payload)
                    )
                    output = "\n".join(terminal_goal.render(payload, port=4553))
                    for text in [expected["goal"], expected["source"], *expected["outcomes"]]:
                        self.assertIn(text, output)

    def test_a_person_with_only_whitespace_outcomes_is_told_none_are_saved(self) -> None:
        fixture = SERVER_PATH.parents[3] / "frontend/test/fixtures/terminal-goal.json"
        payload = json.loads(fixture.read_text())[0]["payload"]
        for n in range(1, 7):
            payload["session"][f"annotation_line_{n}"] = " \t\n "
        output = "\n".join(terminal_goal.render(payload, port=4553))
        self.assertIn("No expected outcome lines saved.", output)
        self.assertNotIn("Outcome ", output)
        payload["session"]["annotation_line_3"] = "Tests pass"
        output = "\n".join(terminal_goal.render(payload, port=4553))
        self.assertIn("Outcome 3: Tests pass", output)
        self.assertNotIn("No expected outcome lines saved.", output)

    def test_a_person_reads_a_harness_goal_draft_and_its_adoption_in_the_parity_cases(self) -> None:
        fixture = SERVER_PATH.parents[3] / "frontend/test/fixtures/terminal-goal.json"
        cases = {case["name"]: case for case in json.loads(fixture.read_text())}
        for name in ("harness-goal-draft", "adopted-harness-goal"):
            with self.subTest(case=name):
                case = cases[name]
                row = case["payload"]["session"]
                self.assertIsNotNone(row["session_goal"])
                self.assertNotEqual(row["first_prompt"], row["session_goal"]["text"])
                self.assertEqual(row["session_goal"]["text"], case["expected"]["goal"])
                if name == "adopted-harness-goal":
                    self.assertEqual("session-goal", row["annotation_goal_source"])
                    self.assertEqual(row["session_goal"]["at"], row["annotation_goal_source_at"])
                else:
                    self.assertFalse(row["annotation_goal"])

    def test_a_person_can_choose_each_goal_form_but_cannot_combine_them(self) -> None:
        for argv in (
            ["--goal"],
            ["--goal", "Ship"],
            ["--goal=Ship"],
            ["--goal", "--clear"],
            ["--session=claude:abc", "--goal", "--adopt"],
        ):
            with self.subTest(argv=argv):
                self.assertIsNotNone(terminal_client.parse_goal_args(argv))
                self.assertTrue(terminal_dispatch.handles(argv))
        for argv in (
            ["--goal", "--goal"],
            ["--goal", "Ship", "more"],
            ["--goal", "--adopt", "--clear"],
            ["--goal", "Ship", "--clear"],
            ["--goal", "--off"],
            ["--goal", "--session", "claude:a", "--session", "claude:b"],
        ):
            with self.subTest(argv=argv):
                self.assertIsNone(terminal_client.parse_goal_args(argv))

    def test_a_persons_goal_command_dispatches_without_loading_the_dashboard(self) -> None:
        code = f"""
import sys
from unittest import mock
sys.path.insert(0, {str(SERVER_PATH.parent)!r})
from compass_runtime import entry, terminal_client
with mock.patch.object(terminal_client, 'ensure_dashboard', return_value=terminal_client.Refusal('No board')):
    assert entry.main(['--goal', '--session', 'claude:abc']) == 1
assert 'compass_runtime.cli' not in sys.modules
assert 'compass_runtime.focused_context' not in sys.modules
assert not set({HANDLER_MODULES!r}) & set(sys.modules)
assert 'compass_runtime.aggregate' not in sys.modules
assert 'compass_runtime.board_rows' not in sys.modules
assert 'compass_runtime.collection_lanes' not in sys.modules
assert 'compass_runtime.harness_registry' not in sys.modules
"""
        result = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, check=False
        )
        self.assertEqual(0, result.returncode, result.stderr)
