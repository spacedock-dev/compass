from __future__ import annotations

import json
import os
import stat
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from threading import Barrier
from typing import TYPE_CHECKING, Any
from unittest import mock

from compass_runtime import (
    aggregate,
    auto_steer_store,
    claude_data,
    events,
    harness_prompts,
    harness_registry,
    helper_states,
    notifications,
    prompt_words,
    records,
    spacedock,
)
from compass_runtime import io as runtime_io
from compass_runtime import sessions as runtime_sessions
from compass_runtime.collectors import claude as claude_collector

from . import support
from .support import (
    RuntimeTestCase,
    cfg,
    collect,
    collect_claude,
    config_patch,
    make_runtime,
    runtime,
    state_of,
    store_patch,
)

if TYPE_CHECKING:
    from collections.abc import Callable


class ClaudeDataBoundTest(unittest.TestCase):
    """Every bounded read stops where the configuration says it does.

    Each fixture puts a usable record immediately before the bound and another
    immediately after it, so a test cannot pass by reading either everything or
    nothing.
    """

    def test_the_cwd_per_line_cap_truncates_a_long_record(self) -> None:
        # A single record longer than the per-line cap is read only up to it, so
        # a cwd hiding past the cap must not be found. Mutation-checked:
        # removing the cap passed the whole suite.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "long.jsonl"
            padded = {"type": "user", "pad": "x" * 400, "cwd": "/w/beyond"}
            path.write_text(json.dumps(padded) + "\n")
            config, state = make_runtime(claude_cwd_line_bytes=64)

            self.assertEqual("", claude_data.session_cwd(config, state, str(path)))

            wide, wide_state = make_runtime(claude_cwd_line_bytes=100_000)
            self.assertEqual("/w/beyond", claude_data.session_cwd(wide, wide_state, str(path)))

    def test_the_cwd_line_count_cap_stops_at_the_bound(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "many.jsonl"
            filler = json.dumps({"type": "assistant"})
            inside = json.dumps({"type": "user", "cwd": "/w/inside"})
            beyond = json.dumps({"type": "user", "cwd": "/w/beyond"})
            path.write_text(f"{filler}\n{inside}\n{filler}\n{beyond}\n")
            # Two lines reaches the record before the bound, never the one after.
            config, state = make_runtime(claude_cwd_scan_lines=2)

            self.assertEqual("/w/inside", claude_data.session_cwd(config, state, str(path)))

    def test_the_agent_scan_line_cap_stops_at_the_bound(self) -> None:
        # Mutation-checked: dropping the line cap passed the whole suite.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "agent.jsonl"
            filler = json.dumps({"type": "assistant"})
            beyond = json.dumps({"type": "agent-name", "agentName": "reviewer"})
            path.write_text(f"{filler}\n{filler}\n{beyond}\n")
            capped, capped_state = make_runtime(claude_agent_scan_lines=2)
            wide, wide_state = make_runtime(claude_agent_scan_lines=10)

            self.assertEqual(
                (False, "", ""), claude_data.agent_identity(capped, capped_state, str(path))
            )
            self.assertEqual(
                (False, "reviewer", ""), claude_data.agent_identity(wide, wide_state, str(path))
            )

    def test_a_hook_transcript_outside_the_projects_tree_is_refused(self) -> None:
        # The hook payload names its own transcript path, so containment is what
        # stops it naming an arbitrary file. Mutation-checked: dropping the
        # check passed the whole suite.
        with tempfile.TemporaryDirectory() as tmp:
            projects = Path(tmp) / "projects" / "-w-proj"
            projects.mkdir(parents=True)
            prefix = "abcdef12"
            record = json.dumps({"type": "user", "message": {"role": "user", "content": "hello"}})
            inside = projects / f"{prefix}-0000-0000-0000-000000000000.jsonl"
            inside.write_text(record + "\n")
            outside = Path(tmp) / f"{prefix}-0000-0000-0000-000000000000.jsonl"
            outside.write_text(record + "\n")

            with store_patch(PROJECTS_DIR=str(Path(tmp) / "projects")):
                config, state = runtime()

                self.assertTrue(claude_data.hook_user_event(config, state, str(inside), prefix)[0])
                self.assertEqual(
                    (False, None),
                    claude_data.hook_user_event(config, state, str(outside), prefix),
                )


class ClaudeCollectorTest(RuntimeTestCase):
    @unittest.skipIf(os.name == "nt", "POSIX directory permissions")
    def test_refresh_leaves_archived_worker_directory_permissions_intact(self) -> None:
        now = 1_700_000_000.0
        old = now - 30 * 3600
        session_id = "00000001-0000-0000-0000-000000000000"
        with tempfile.TemporaryDirectory() as tmp:
            projects = Path(tmp) / "projects"
            session_dir = projects / "sample" / session_id
            workers = session_dir / "subagents"
            workers.mkdir(parents=True)
            transcript = session_dir.with_suffix(".jsonl")
            transcript.write_text('{"type":"ai-title","aiTitle":"Archived"}\n')
            worker = workers / "agent-worker.jsonl"
            worker.write_text(
                json.dumps(
                    {
                        "type": "user",
                        "isSidechain": True,
                        "timestamp": datetime.fromtimestamp(old, UTC).isoformat(),
                        "message": {"role": "user", "content": "Review this file"},
                    }
                )
                + "\n"
            )
            for path in (transcript, worker):
                os.utime(path, (old, old))
            directories = (session_dir, workers)
            for directory in directories:
                directory.chmod(0o750)
            owners = [directory.stat().st_uid for directory in directories]
            projects.chmod(0o750)

            with store_patch(PROJECTS_DIR=str(projects)):
                self.assertEqual([], collect_claude(now, 24, False))

            self.assertEqual([0o750, 0o750], [stat.S_IMODE(d.stat().st_mode) for d in directories])
            self.assertEqual(owners, [directory.stat().st_uid for directory in directories])
            self.assertEqual(0o700, stat.S_IMODE(projects.stat().st_mode))

    def test_refresh_skips_absent_worker_tree_and_sees_its_first_worker_next_time(self) -> None:
        now = 1_700_000_000.0
        old = now - 30 * 3600
        session_id = "00000001-0000-0000-0000-000000000000"
        with tempfile.TemporaryDirectory() as tmp:
            projects = Path(tmp) / "projects"
            session_dir = projects / "sample" / session_id
            session_dir.mkdir(parents=True)
            transcript = session_dir.with_suffix(".jsonl")
            prompt = {"role": "user", "content": "Review this file"}
            transcript.write_text(
                json.dumps(
                    {
                        "type": "user",
                        "sessionId": session_id,
                        "timestamp": datetime.fromtimestamp(old, UTC).isoformat(),
                        "message": prompt,
                    }
                )
                + "\n"
            )
            os.utime(transcript, (old, old))

            with store_patch(PROJECTS_DIR=str(projects)):
                with (
                    mock.patch.object(
                        runtime_io, "glob_under", wraps=runtime_io.glob_under
                    ) as glob,
                    mock.patch.object(os, "scandir", wraps=os.scandir) as scandir,
                ):
                    self.assertEqual([], collect_claude(now, 24, False))
                for operation in (glob, scandir):
                    self.assertEqual(
                        [],
                        [
                            call
                            for call in operation.call_args_list
                            if isinstance(call.args[0], (str, os.PathLike))
                            and Path(call.args[0]).is_relative_to(session_dir)
                        ],
                    )

                workers = session_dir / "subagents"
                workers.mkdir()
                worker = workers / "agent-worker.jsonl"
                worker.write_text(
                    json.dumps(
                        {
                            "type": "user",
                            "sessionId": session_id,
                            "isSidechain": True,
                            "timestamp": datetime.fromtimestamp(now, UTC).isoformat(),
                            "message": prompt,
                        }
                    )
                    + "\n"
                )
                os.utime(worker, (now, now))
                rows = collect_claude(now + 5, 24, False)

        self.assertEqual([session_id], [row["resume_id"] for row in rows])
        self.assertEqual(now, rows[0]["last_activity"])
        self.assertEqual([True], [worker["active"] for worker in rows[0]["subagents"]])

    def test_a_large_archive_does_not_evict_the_boards_transcript_prefixes(self) -> None:
        now = time.time()
        old = now - 30 * 3600
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "projects" / "sample"
            project.mkdir(parents=True)
            for index in range(12):
                session_id = f"{index:08x}-0000-0000-0000-000000000000"
                transcript = project / f"{session_id}.jsonl"
                mtime = now if index == 11 else old
                transcript.write_text(
                    json.dumps(
                        {
                            "type": "user",
                            "sessionId": session_id,
                            "timestamp": datetime.fromtimestamp(mtime, UTC).isoformat(),
                            "message": {
                                "role": "user",
                                "content": "Review this input. " + "x" * 16_384,
                            },
                        }
                    )
                    + "\n"
                )
                os.utime(transcript, (mtime, mtime))

            with (
                store_patch(PROJECTS_DIR=str(project.parent)),
                config_patch(max_cache_entries=4),
                mock.patch.object(
                    runtime_io, "read_prefix_bytes", wraps=runtime_io.read_prefix_bytes
                ) as read_prefix,
            ):
                cold = collect_claude(now, 24, False)
                cold_reads = {Path(call.args[0]).stem[:8] for call in read_prefix.call_args_list}
                read_prefix.reset_mock()
                warm = collect_claude(now + 5, 24, False)
                warm_reads = {Path(call.args[0]).stem[:8] for call in read_prefix.call_args_list}
                historical = collect_claude(now + 5, 24, True)

        self.assertEqual(["0000000b"], [row["sid"] for row in cold])
        self.assertEqual(["0000000b"], [row["sid"] for row in warm])
        self.assertEqual(set(), cold_reads & warm_reads)
        self.assertEqual({"0000000b"}, cold_reads)
        self.assertEqual(
            {f"{index:08x}" for index in range(12)}, {row["sid"] for row in historical}
        )

    def test_a_fresh_task_keeps_the_older_conversation_behind_a_metadata_copy(self) -> None:
        now = time.time()
        old = now - 30 * 3600
        metadata_id = "27d10654-1111-481e-8194-6ce868b91bb5"
        session_id = "27d10654-2222-481e-8194-6ce868b91bb5"
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "projects" / "sample"
            project.mkdir(parents=True)
            metadata = project / f"{metadata_id}.jsonl"
            metadata.write_text(json.dumps({"type": "ai-title", "aiTitle": "Elsewhere"}) + "\n")
            transcript = project / f"{session_id}.jsonl"
            transcript.write_text(
                json.dumps(
                    {
                        "type": "user",
                        "sessionId": session_id,
                        "timestamp": datetime.fromtimestamp(old, UTC).isoformat(),
                        "message": {"role": "user", "content": "Review the changes"},
                    }
                )
                + "\n"
            )
            os.utime(transcript, (old, old))
            os.utime(metadata, (old + 5, old + 5))
            tasks = Path(tmp) / "tasks" / f"session-{session_id[:8]}"
            tasks.mkdir(parents=True)
            task = tasks / "1.json"
            task.write_text(json.dumps({"id": "1", "subject": "Review", "status": "pending"}))
            os.utime(task, (now, now))
            with store_patch(PROJECTS_DIR=str(project.parent), TASKS_DIR=str(tasks.parent)):
                rows = collect_claude(now, 24, False)

        self.assertEqual([session_id], [row["resume_id"] for row in rows])
        self.assertAlmostEqual(now, rows[0]["last_activity"], delta=0.001)

    def test_the_parent_row_publishes_its_scanned_output_token_totals(self) -> None:
        now = time.time()
        session_id = "12345678-0000-0000-0000-000000000000"
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "projects" / "sample"
            project.mkdir(parents=True)
            transcript = project / f"{session_id}.jsonl"
            transcript.write_text(
                "\n".join(
                    json.dumps(record)
                    for record in (
                        {
                            "type": "user",
                            "sessionId": session_id,
                            "timestamp": datetime.fromtimestamp(now - 3, UTC).isoformat(),
                            "message": {"role": "user", "content": "count this turn"},
                        },
                        {
                            "type": "assistant",
                            "sessionId": session_id,
                            "timestamp": datetime.fromtimestamp(now - 2, UTC).isoformat(),
                            "message": {
                                "role": "assistant",
                                "content": [],
                                "usage": {"output_tokens": 15},
                            },
                        },
                    )
                )
                + "\n"
            )
            with (
                store_patch(PROJECTS_DIR=str(Path(tmp) / "projects")),
                store_patch(TASKS_DIR=str(Path(tmp) / "no-tasks")),
            ):
                session = collect_claude(now, 24, False)[0]

        self.assertEqual(15, session["session_output_tokens"])
        self.assertEqual(15, session["turn_output_tokens"])

    def test_the_row_publishes_the_whole_session_id_the_cli_resume_verb_needs(self) -> None:
        # `sid` is Claude's eight-character transcript prefix, which is its key
        # upstream and stays that way. It is not a session id: `claude --resume
        # 27d10654` answers "Provided value \"27d10654\" is not a UUID and does not
        # match any session title" (2.1.261), so a control built from `sid` would
        # hand the reader a command that cannot work. `resume_id` carries the whole
        # id the verb takes, and nothing else changes.
        now = time.time()
        session_id = "27d10654-1cb5-481e-8194-6ce868b91bb5"
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "projects" / "sample"
            project.mkdir(parents=True)
            (project / f"{session_id}.jsonl").write_text(
                json.dumps(
                    {
                        "type": "user",
                        "sessionId": session_id,
                        "timestamp": datetime.fromtimestamp(now - 3, UTC).isoformat(),
                        "message": {"role": "user", "content": "hello"},
                    }
                )
                + "\n"
            )
            with (
                store_patch(PROJECTS_DIR=str(Path(tmp) / "projects")),
                store_patch(TASKS_DIR=str(Path(tmp) / "no-tasks")),
            ):
                session = collect_claude(now, 24, False)[0]

        self.assertEqual("27d10654", session["sid"])
        self.assertEqual(session_id, session["resume_id"])

    def test_a_row_with_only_a_task_file_behind_it_publishes_no_resume_id(self) -> None:
        # A prefix reaches the registry from the task store as well as from a
        # transcript, and the task file's directory name is that prefix and nothing
        # more. There is no id to publish, so the row publishes None rather than the
        # prefix: a resume command built from a prefix does not work.
        now = time.time()
        with tempfile.TemporaryDirectory() as tmp:
            tasks = Path(tmp) / "tasks" / "session-27d10654"
            tasks.mkdir(parents=True)
            (tasks / "1.json").write_text(
                json.dumps({"id": "1", "subject": "Do it", "status": "pending"})
            )
            os.utime(tasks / "1.json", (now - 5, now - 5))
            with (
                store_patch(PROJECTS_DIR=str(Path(tmp) / "no-projects")),
                store_patch(TASKS_DIR=str(Path(tmp) / "tasks")),
            ):
                rows = collect_claude(now, 24, False)

        self.assertEqual(1, len(rows))
        self.assertEqual("27d10654", rows[0]["sid"])
        self.assertIsNone(rows[0]["resume_id"])

    def test_load_tasks_supports_current_and_legacy_directories(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            current = root / "12345678-abcd-ef00-1234-567890abcdef"
            legacy = root / "session-abcdef12"
            current.mkdir()
            legacy.mkdir()
            (current / "1.json").write_text(
                json.dumps({"id": "1", "subject": "Current", "status": "pending"})
            )
            (legacy / "2.json").write_text(
                json.dumps({"id": "2", "subject": "Legacy", "status": "completed"})
            )

            with store_patch(TASKS_DIR=str(root)):
                tasks = claude_collector.load_tasks(runtime()[0], native_ids=True)

        self.assertEqual({current.name, "abcdef12"}, set(tasks))
        self.assertEqual("Current", tasks[current.name][0]["subject"])
        self.assertEqual("Legacy", tasks["abcdef12"][0]["subject"])

    def test_hook_user_event_accepts_matching_project_transcript(self) -> None:
        session_id = "12345678-0000-0000-0000-000000000000"
        with tempfile.TemporaryDirectory() as tmp:
            projects = Path(tmp) / "projects"
            project = projects / "sample"
            project.mkdir(parents=True)
            transcript = project / f"{session_id}.jsonl"
            transcript.write_text(
                json.dumps(
                    {
                        "type": "user",
                        "uuid": "user-before-hook",
                        "message": {"content": "run the command"},
                    }
                )
                + "\n"
            )
            with store_patch(PROJECTS_DIR=str(projects)):
                config, state = runtime()
                found, user_event = claude_data.hook_user_event(
                    config, state, str(transcript), session_id[:8]
                )

        self.assertTrue(found)
        self.assertEqual("user-before-hook", user_event)

    def test_new_user_event_clears_hook_without_comparing_clocks(self) -> None:
        _config, state = runtime()
        with state_of().hook_lock:
            state_of().hook_notifications["12345678"] = {
                "ts": 10_000.0,
                "message": "permission",
                "user_event": "before",
            }

        self.assertIsNotNone(notifications.current_hook(state, "12345678", "before", 0.0))
        self.assertIsNone(notifications.current_hook(state, "12345678", "after", 0.0))
        self.assertNotIn("12345678", state_of().hook_notifications)

    def test_untimestamped_user_record_clears_hook_notification(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            transcript = Path(tmp) / "12345678-session.jsonl"
            transcript.write_text(
                json.dumps(
                    {
                        "type": "user",
                        "uuid": "before",
                        "message": {"content": "approve"},
                    }
                )
                + "\n"
            )
            config, state = runtime()
            before = claude_data.analyze_transcript(config, state, str(transcript))[
                "last_user_event"
            ]
            with state_of().hook_lock:
                state_of().hook_notifications["12345678"] = {
                    "ts": 10_000.0,
                    "message": "permission",
                    "user_event": before,
                }
            with transcript.open("a") as output:
                output.write(
                    json.dumps(
                        {
                            "type": "user",
                            "message": {"content": "continue without a timestamp"},
                        }
                    )
                    + "\n"
                )
            config, state = runtime()
            after = claude_data.analyze_transcript(config, state, str(transcript))[
                "last_user_event"
            ]

        self.assertNotEqual(before, after)
        self.assertIsNone(notifications.current_hook(state, "12345678", after, 0.0))

    def test_assistant_only_tail_does_not_change_hook_user_event(self) -> None:
        records = [
            {
                "type": "user",
                "uuid": "user-before-hook",
                "message": {"content": "approve"},
            },
            {
                "type": "assistant",
                "message": {"content": "x" * (cfg().tail_bytes + 100)},
            },
        ]
        with tempfile.TemporaryDirectory() as tmp:
            transcript = Path(tmp) / "12345678-session.jsonl"
            transcript.write_text("\n".join(json.dumps(record) for record in records) + "\n")
            config, state = runtime()
            user_event = claude_data.analyze_transcript(config, state, str(transcript))[
                "last_user_event"
            ]

        self.assertEqual("user-before-hook", user_event)

    def test_answer_result_after_tail_boundary_does_not_leave_question_open(self) -> None:
        question = {
            "type": "assistant",
            "timestamp": "2026-01-01T00:00:00+00:00",
            "message": {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "question-1",
                        "name": "AskUserQuestion",
                        "input": {},
                    }
                ],
            },
        }
        answer = {
            "type": "user",
            "timestamp": "2026-01-01T00:10:00+00:00",
            "message": {
                "role": "user",
                "content": [{"type": "tool_result", "tool_use_id": "question-1"}],
            },
        }
        # The only possible split in append-only JSONL puts the older
        # tool_use outside the tail and its later answer inside it. The answer
        # cannot age out before the question that precedes it.
        filler = {"type": "assistant", "message": {"content": "x" * cfg().tail_bytes}}
        with tempfile.TemporaryDirectory() as tmp:
            transcript = Path(tmp) / "session.jsonl"
            transcript.write_text(
                "\n".join(json.dumps(record) for record in (question, filler, answer)) + "\n"
            )
            config, state = runtime()
            info = claude_data.analyze_transcript(config, state, str(transcript))

        self.assertIsNone(info["pending_input_tool"])

    def test_transcript_mtime_alone_does_not_clear_newer_hook(self) -> None:
        now = time.time()
        event_time = datetime.fromtimestamp(now - 10, UTC).isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            projects = Path(tmp) / "projects"
            tasks = Path(tmp) / "tasks"
            project = projects / "sample"
            project.mkdir(parents=True)
            tasks.mkdir()
            transcript = project / "12345678-session.jsonl"
            transcript.write_text(
                json.dumps(
                    {
                        "type": "assistant",
                        "timestamp": event_time,
                        "message": {"content": []},
                    }
                )
                + "\n"
            )
            with state_of().hook_lock:
                state_of().hook_notifications["12345678"] = {
                    "ts": now - 1,
                    "message": "permission",
                }

            with (
                store_patch(PROJECTS_DIR=str(projects)),
                store_patch(TASKS_DIR=str(tasks)),
                mock.patch.object(notifications, "notify_mac"),
            ):
                sessions = collect_claude(now, 24, False)

        # Fresh activity now takes display precedence (the hook only
        # surfaces once the session goes quiet) — but the property this test
        # protects still holds: mtime alone must NOT clear the stored hook.
        self.assertEqual("working", sessions[0]["state"])
        self.assertIn("12345678", state_of().hook_notifications)

    def test_claude_agent_identity_reads_only_a_bounded_prefix(self) -> None:
        record = json.dumps(
            {"type": "user", "agentName": "reviewer", "teamName": "session-12345678"}
        )
        config, state = runtime()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "transcript.jsonl"
            path.write_bytes((record + "\n" + ("x" * 100_000)).encode())
            with mock.patch.object(
                runtime_io, "read_prefix_bytes", wraps=runtime_io.read_prefix_bytes
            ) as prefix:
                identity = claude_data.agent_identity(config, state, str(path))
        self.assertEqual((True, "reviewer", "12345678"), identity)
        prefix.assert_called_once_with(
            str(path), max_bytes=config.claude_agent_scan_bytes, harness=True
        )

    def test_claude_agent_identity_drops_a_partial_final_prefix_record(self) -> None:
        apparent_record = b'{"agentName":"reviewer","teamName":"session-badbad00"}'
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "agent.jsonl"
            path.write_bytes(apparent_record + b"-continued-without-newline")
            with (
                config_patch(claude_agent_scan_bytes=len(apparent_record)),
                config_patch(claude_agent_cache_negative_min_bytes=len(apparent_record) * 10),
            ):
                config, state = runtime()
                identity = claude_data.agent_identity(config, state, str(path))

        self.assertEqual((False, "", ""), identity)

    def test_transient_agent_identity_read_failure_is_not_negative_cached(self) -> None:
        record = json.dumps(
            {
                "type": "user",
                "agentName": "reviewer",
                "teamName": "session-12345678",
            }
        )
        source_bytes = (record + "\n").encode()
        runtime_pair = runtime()
        path = "/fake/transient-agent.jsonl"
        with (
            mock.patch(
                "compass_runtime.io.read_prefix_bytes",
                side_effect=[PermissionError("temporarily locked"), source_bytes],
            ),
            mock.patch.object(
                os.path,
                "getsize",
                return_value=runtime_pair[0].claude_agent_cache_negative_min_bytes,
            ),
            mock.patch.object(support, "runtime", return_value=runtime_pair),
        ):
            config, state = runtime_pair
            self.assertEqual((False, "", ""), claude_data.agent_identity(config, state, path))
            self.assertNotIn(path, state_of().agent_class_cache)
            self.assertEqual(
                (True, "reviewer", "12345678"),
                claude_data.agent_identity(config, state, path),
            )

    def test_transient_agent_setting_read_failure_is_not_negative_cached(self) -> None:
        record = json.dumps({"agentSetting": spacedock.SPACEDOCK_ENSIGN})
        source_bytes = (record + "\n").encode()
        runtime_pair = runtime()
        path = "/fake/transient-setting.jsonl"
        with (
            mock.patch(
                "compass_runtime.io.read_prefix_bytes",
                side_effect=[PermissionError("temporarily locked"), source_bytes],
            ),
            mock.patch.object(
                os.path,
                "getsize",
                return_value=runtime_pair[0].claude_agent_cache_negative_min_bytes,
            ),
            mock.patch.object(support, "runtime", return_value=runtime_pair),
        ):
            config, state = runtime_pair
            self.assertEqual("", claude_data.agent_setting(config, state, path))
            self.assertNotIn(path, state.spacedock_role_cache)
            self.assertEqual(
                spacedock.SPACEDOCK_ENSIGN,
                claude_data.agent_setting(config, state, path),
            )

    def test_claude_cwd_uses_independent_line_and_count_caps(self) -> None:
        first = json.dumps({"ignored": "x" * 100})
        target = json.dumps({"cwd": "/wanted/project"})
        first_line = (first + "\n").encode()
        payload = first_line + (target + "\n").encode()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "session.jsonl"
            path.write_bytes(payload)
            short_scan = Path(tmp) / "short-scan.jsonl"
            short_scan.write_bytes(payload)
            self.assertEqual(payload, path.read_bytes())
            self.assertEqual(payload, short_scan.read_bytes())
            with (
                config_patch(claude_cwd_scan_lines=2),
                config_patch(claude_cwd_line_bytes=len(first_line)),
            ):
                config, state = runtime()
                self.assertEqual(
                    "/wanted/project", claude_data.session_cwd(config, state, str(path))
                )
            with (
                config_patch(claude_cwd_scan_lines=1),
                config_patch(claude_cwd_line_bytes=len(first_line)),
            ):
                config, state = runtime()
                self.assertEqual("", claude_data.session_cwd(config, state, str(short_scan)))

    def test_configured_agent_transcript_remains_a_top_level_session(self) -> None:
        now = time.time()
        timestamp = datetime.fromtimestamp(now - 5, UTC).isoformat()
        session_id = "c0ffee25-0000-0000-0000-000000000000"
        with tempfile.TemporaryDirectory() as tmp:
            projects = Path(tmp) / "projects"
            project = projects / "sample"
            project.mkdir(parents=True)
            tasks = Path(tmp) / "tasks"
            tasks.mkdir()
            transcript = project / f"{session_id}.jsonl"
            transcript.write_text(
                "\n".join(
                    json.dumps(record)
                    for record in (
                        {
                            "type": "agent-name",
                            "agentName": spacedock.SPACEDOCK_ENSIGN,
                            "agentSetting": spacedock.SPACEDOCK_ENSIGN,
                        },
                        {
                            "type": "user",
                            "sessionId": session_id,
                            "timestamp": timestamp,
                            "message": {"role": "user", "content": "run the workflow"},
                        },
                    )
                )
                + "\n"
            )
            with (
                store_patch(PROJECTS_DIR=str(projects)),
                store_patch(TASKS_DIR=str(tasks)),
            ):
                sessions = collect_claude(now, 24, False)
                config, state = runtime()
                classified_as_subagent = claude_data.prefix_is_agent(config, state, session_id[:8])

        self.assertEqual([session_id[:8]], [session["session"] for session in sessions])
        self.assertFalse(classified_as_subagent)
        self.assertEqual(
            {"role": "ensign", "workflows": []},
            sessions[0]["spacedock"],
        )

    def test_young_agent_identity_can_gain_a_parent_relation(self) -> None:
        config, state = runtime()
        with tempfile.TemporaryDirectory() as tmp:
            transcript = Path(tmp) / "young-agent.jsonl"
            transcript.write_text(
                json.dumps({"type": "agent-name", "agentName": "reviewer"}) + "\n"
            )

            self.assertEqual(
                (False, "reviewer", ""),
                claude_data.agent_identity(config, state, str(transcript)),
            )

            with transcript.open("a") as stream:
                stream.write(
                    json.dumps(
                        {
                            "type": "user",
                            "teamName": "session-12345678",
                        }
                    )
                    + "\n"
                )

            self.assertEqual(
                (True, "reviewer", "12345678"),
                claude_data.agent_identity(config, state, str(transcript)),
            )

    def test_young_agent_identity_can_gain_a_name_after_parent_relation(self) -> None:
        config, state = runtime()
        with tempfile.TemporaryDirectory() as tmp:
            transcript = Path(tmp) / "young-agent.jsonl"
            transcript.write_text(
                json.dumps(
                    {
                        "type": "user",
                        "teamName": "session-12345678",
                    }
                )
                + "\n"
            )

            self.assertEqual(
                (True, "", "12345678"),
                claude_data.agent_identity(config, state, str(transcript)),
            )
            self.assertNotIn(str(transcript), state_of().agent_class_cache)

            with transcript.open("a") as stream:
                stream.write(
                    json.dumps(
                        {
                            "type": "agent-name",
                            "agentName": "reviewer",
                        }
                    )
                    + "\n"
                )

            self.assertEqual(
                (True, "reviewer", "12345678"),
                claude_data.agent_identity(config, state, str(transcript)),
            )

    def test_parent_relation_without_agent_name_is_still_a_subagent(self) -> None:
        config, state = runtime()
        with tempfile.TemporaryDirectory() as tmp:
            transcript = Path(tmp) / "unnamed-agent.jsonl"
            transcript.write_text(
                json.dumps(
                    {
                        "type": "user",
                        "teamName": "session-12345678",
                    }
                )
                + "\n"
            )

            self.assertEqual(
                (True, "", "12345678"),
                claude_data.agent_identity(config, state, str(transcript)),
            )

    def test_claude_agent_negative_cache_waits_for_conclusive_prefix(self) -> None:
        config, state = runtime()
        with tempfile.TemporaryDirectory() as tmp:
            transcript = Path(tmp) / "young.jsonl"
            transcript.write_text("{}\n")
            self.assertEqual(
                (False, "", ""),
                claude_data.agent_identity(config, state, str(transcript)),
            )
            self.assertNotIn(str(transcript), state_of().agent_class_cache)

            transcript.write_text("{}\n" * 50)
            self.assertEqual(
                (False, "", ""),
                claude_data.agent_identity(config, state, str(transcript)),
            )

        self.assertIn(str(transcript), state_of().agent_class_cache)

    def test_claude_title_prefers_newest_ai_title_outside_tail(self) -> None:
        records = [
            {
                "type": "user",
                "timestamp": "2026-01-01T00:00:00Z",
                "message": {"content": "stale first prompt"},
            },
            {"type": "ai-title", "aiTitle": "Older generated title"},
            {"type": "ai-title", "aiTitle": "Current generated title"},
            {
                "type": "assistant",
                "timestamp": "2026-01-01T00:00:01Z",
                "message": {"content": "x" * (cfg().tail_bytes + 100)},
            },
        ]
        with tempfile.TemporaryDirectory() as tmp:
            transcript = Path(tmp) / "session.jsonl"
            transcript.write_text("\n".join(json.dumps(record) for record in records) + "\n")
            config, state = runtime()
            info = claude_data.analyze_transcript(config, state, str(transcript))

        self.assertEqual("Current generated title", info["title"])

    def test_claude_title_falls_back_to_first_user_prompt(self) -> None:
        records = [
            {"type": "system", "timestamp": "2026-01-01T00:00:00Z"},
            {
                "type": "user",
                "timestamp": "2026-01-01T00:00:01Z",
                "message": {"content": "First useful prompt\nwith details"},
            },
            {
                "type": "user",
                "timestamp": "2026-01-01T00:00:02Z",
                "message": {"content": "Later prompt"},
            },
        ]
        with tempfile.TemporaryDirectory() as tmp:
            transcript = Path(tmp) / "session.jsonl"
            transcript.write_text("\n".join(json.dumps(record) for record in records) + "\n")
            config, state = runtime()
            info = claude_data.analyze_transcript(config, state, str(transcript))

        self.assertEqual("First useful prompt", info["title"])

    def test_legacy_claude_agent_files_are_not_top_level_sessions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            projects = Path(tmp) / "projects"
            tasks = Path(tmp) / "tasks"
            project = projects / "sample"
            project.mkdir(parents=True)
            tasks.mkdir()
            (project / "agent-abcd.jsonl").write_text("{}\n")
            (project / "12345678-session.jsonl").write_text("{}\n")

            with (
                store_patch(PROJECTS_DIR=str(projects)),
                store_patch(TASKS_DIR=str(tasks)),
            ):
                sessions = collect_claude(time.time(), 24, True)

        self.assertEqual(["12345678"], [session["session"] for session in sessions])

    def test_a_transcript_of_harness_metadata_alone_is_not_a_session(self) -> None:
        # DRC-4645. Measured 2026-09-23: 438 of 765 transcripts in one project
        # directory were a single `ai-title` record, and 30 of 34 rows under
        # that project were those files. `pr-link` is the other measured shape.
        now = time.time()
        iso = datetime.fromtimestamp(now - 5, UTC).isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "projects" / "-Users-test-repo"
            project.mkdir(parents=True)
            (project / "aaaa0001-0000-0000-0000-000000000000.jsonl").write_text(
                json.dumps({"type": "ai-title", "aiTitle": "Work in another repo"}) + "\n"
            )
            (project / "aaaa0002-0000-0000-0000-000000000000.jsonl").write_text(
                json.dumps({"type": "pr-link", "url": "https://example.invalid/pr/1"})
                + "\n"
                + json.dumps({"type": "ai-title", "aiTitle": "Also elsewhere"})
                + "\n"
            )
            (project / "bbbb0001-0000-0000-0000-000000000000.jsonl").write_text(
                json.dumps({"type": "ai-title", "aiTitle": "The real session"})
                + "\n"
                + json.dumps({"type": "user", "timestamp": iso, "message": {"content": "build it"}})
                + "\n"
            )
            with store_patch(PROJECTS_DIR=str(Path(tmp) / "projects")):
                sessions = collect_claude(now, 24, True)

        self.assertEqual(["bbbb0001"], [session["session"] for session in sessions])
        self.assertEqual("The real session", sessions[0]["title"])

    def test_a_metadata_transcript_larger_than_the_scan_is_still_counted(self) -> None:
        # The check reads a bounded prefix. A file longer than that prefix is
        # never hidden on a guess about what the unread part holds.
        # Records are sized to divide the scan exactly, so the prefix ends on a
        # record boundary and parses clean: a torn last line would keep the file
        # counted on its own and leave the bound untested.
        now = time.time()
        scan = cfg().claude_agent_scan_bytes
        stem = json.dumps({"type": "ai-title", "aiTitle": ""})
        record = stem.replace('""', '"' + "x" * (64 - len(stem) - 1) + '"') + "\n"
        self.assertEqual(0, scan % len(record))
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "projects" / "-Users-test-repo"
            project.mkdir(parents=True)
            big = project / "cccc0001-0000-0000-0000-000000000000.jsonl"
            big.write_text(record * (scan // len(record) + 4))
            with store_patch(PROJECTS_DIR=str(Path(tmp) / "projects")):
                sessions = collect_claude(now, 24, True)

        self.assertEqual(["cccc0001"], [session["session"] for session in sessions])

    def test_a_session_opened_but_not_yet_prompted_keeps_its_row(self) -> None:
        # Claude Code writes these before the first user record, for up to 85
        # minutes in the 2026-09-23 sweep. Hiding them would drop a live row.
        now = time.time()
        records = [
            {"type": "attachment", "attachment": {"type": "hook_success"}},
            {"type": "last-prompt"},
            {"type": "mode"},
            {"type": "permission-mode"},
            {"type": "file-history-snapshot"},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "projects" / "-Users-test-repo"
            project.mkdir(parents=True)
            (project / "dddd0001-0000-0000-0000-000000000000.jsonl").write_text(
                "".join(json.dumps(record) + "\n" for record in records)
            )
            with store_patch(PROJECTS_DIR=str(Path(tmp) / "projects")):
                sessions = collect_claude(now, 24, True)

        self.assertEqual(["dddd0001"], [session["session"] for session in sessions])

    def test_a_record_with_a_non_string_type_keeps_the_file_and_the_harness_up(self) -> None:
        now = time.time()
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "projects" / "-Users-test-repo"
            project.mkdir(parents=True)
            (project / "eeee0001-0000-0000-0000-000000000000.jsonl").write_text(
                json.dumps({"type": ["ai-title"]}) + "\n"
            )
            with store_patch(PROJECTS_DIR=str(Path(tmp) / "projects")):
                sessions = collect_claude(now, 24, True)

        self.assertEqual(["eeee0001"], [session["session"] for session in sessions])

    def test_a_torn_metadata_file_is_decided_again_once_it_is_complete(self) -> None:
        # A mid-write read is shown rather than hidden and is not cached, so
        # the completed file is classified on the next pass.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ffff0001-0000-0000-0000-000000000000.jsonl"
            path.write_text('{"type": "ai-ti')
            config, state = runtime()
            self.assertTrue(claude_data.has_conversation(config, state, str(path)))
            self.assertNotIn(str(path), state.conversation_cache)
            path.write_text(json.dumps({"type": "ai-title", "aiTitle": "x"}) + "\n")
            self.assertFalse(claude_data.has_conversation(config, state, str(path)))
            with path.open("a") as handle:
                handle.write(json.dumps({"type": "user", "message": {"content": "go"}}) + "\n")
            self.assertTrue(claude_data.has_conversation(config, state, str(path)))

    def test_modern_subagent_transcripts_fold_into_parent_session(self) -> None:
        # Harness >= 2.x writes subagent transcripts as ordinary top-level
        # <uuid>.jsonl files whose records carry agentName and
        # teamName "session-<parent prefix>". They must NOT surface as
        # standalone sessions; they attach to the parent as named running
        # subagents, keep it working, and contribute to its output rate.
        now = time.time()
        iso = datetime.fromtimestamp(now - 5, UTC).isoformat()
        stale_iso = datetime.fromtimestamp(now - 600, UTC).isoformat()
        parent_id = "aaaa1111-0000-0000-0000-000000000000"
        child_id = "bbbb2222-0000-0000-0000-000000000000"
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "projects" / "-Users-test-repo"
            proj.mkdir(parents=True)
            parent_fp = proj / f"{parent_id}.jsonl"
            parent_fp.write_text(
                json.dumps(
                    {
                        "type": "user",
                        "sessionId": parent_id,
                        "timestamp": stale_iso,
                        "message": {"role": "user", "content": "build the feature"},
                    }
                )
                + "\n"
            )
            child_fp = proj / f"{child_id}.jsonl"
            child_fp.write_text(
                json.dumps(
                    {
                        "type": "user",
                        "sessionId": child_id,
                        "agentName": "spark-reviewer",
                        "teamName": f"session-{parent_id[:8]}",
                        "timestamp": iso,
                        "message": {"role": "user", "content": "review the sparkline"},
                    }
                )
                + "\n"
                + json.dumps(
                    {
                        "type": "assistant",
                        "sessionId": child_id,
                        "agentName": "spark-reviewer",
                        "teamName": f"session-{parent_id[:8]}",
                        "timestamp": iso,
                        "message": {
                            "role": "assistant",
                            "content": [],
                            "usage": {"output_tokens": 500},
                        },
                    }
                )
                + "\n"
            )
            # Parent quiet for 10 minutes; child fresh.
            old = now - 600
            os.utime(parent_fp, (old, old))
            with (
                store_patch(PROJECTS_DIR=str(Path(tmp) / "projects")),
                store_patch(TASKS_DIR=str(Path(tmp) / "no-tasks")),
            ):
                sessions = collect_claude(now, 24, False)

        self.assertEqual(1, len(sessions))
        parent = sessions[0]
        self.assertEqual(parent_id[:8], parent["session"])
        self.assertEqual("working", parent["state"])
        self.assertEqual(
            [
                {
                    "name": "spark-reviewer",
                    "model": None,
                    "started_at": records.parse_ts(iso),
                    "active": True,
                    "parent": None,
                    "state": "working",
                    "state_at": records.parse_ts(iso),
                }
            ],
            parent["subagents"],
        )
        self.assertEqual(records.parse_ts(stale_iso), parent["started_at"])
        self.assertGreater(parent["rate_per_min"], 0)

    def test_a_quiet_child_transcript_stops_counting_as_a_running_subagent(self) -> None:
        # A child that has gone quiet is finished work, not running work: it must
        # drop off the parent's subagent pills and stop holding it in Working.
        # The parent still stays in the window, because a child write is real
        # activity even when it is too old to read as running.
        # Mutation-checked: dropping the child freshness filter passed the suite.
        now = time.time()
        stale_iso = datetime.fromtimestamp(now - 600, UTC).isoformat()
        parent_id = "aaaa1111-0000-0000-0000-000000000000"
        child_id = "bbbb2222-0000-0000-0000-000000000000"
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "projects" / "-Users-test-repo"
            proj.mkdir(parents=True)
            parent_fp = proj / f"{parent_id}.jsonl"
            parent_fp.write_text(
                json.dumps(
                    {
                        "type": "user",
                        "sessionId": parent_id,
                        "timestamp": stale_iso,
                        "message": {"role": "user", "content": "build the feature"},
                    }
                )
                + "\n"
            )
            child_fp = proj / f"{child_id}.jsonl"
            child_fp.write_text(
                json.dumps(
                    {
                        "type": "user",
                        "sessionId": child_id,
                        "agentName": "spark-reviewer",
                        "teamName": f"session-{parent_id[:8]}",
                        "timestamp": stale_iso,
                        "message": {"role": "user", "content": "review the sparkline"},
                    }
                )
                + "\n"
            )
            old = now - 600
            os.utime(parent_fp, (old, old))
            os.utime(child_fp, (old, old))
            with (
                store_patch(PROJECTS_DIR=str(Path(tmp) / "projects")),
                store_patch(TASKS_DIR=str(Path(tmp) / "no-tasks")),
            ):
                sessions = collect_claude(now, 24, False)

        self.assertEqual(1, len(sessions), "the child must still not be a standalone session")
        parent = sessions[0]
        self.assertEqual(parent_id[:8], parent["session"])
        # DRC-4344 changed what "stops counting" means, and only that. The child
        # stays on the published row, because vanishing is how a live teammate
        # blocked on its own subagents disappeared for minutes at a time; what it
        # no longer does is read as running. The state assertions below are the
        # ones this case was written for and are untouched.
        self.assertEqual(
            [
                {
                    "name": "spark-reviewer",
                    "model": None,
                    "started_at": records.parse_ts(stale_iso),
                    "active": False,
                    "parent": None,
                    "state": "quiet",
                    "state_at": records.parse_ts(stale_iso),
                }
            ],
            parent["subagents"],
        )
        self.assertEqual("idle", parent["state"])
        self.assertTrue(parent["active"], "a child write keeps the session in the window")

    def test_load_tasks_coerces_malformed_field_types(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "12345678-abcd-ef00-1234-567890abcdef"
            root.mkdir(parents=True)
            (root / "1.json").write_text(
                json.dumps({"id": "1", "subject": {"nested": True}, "activeForm": 42, "status": 7})
            )
            (root / "2.json").write_text(json.dumps(["not", "a", "task"]))

            with store_patch(TASKS_DIR=str(tmp)):
                tasks = claude_collector.load_tasks(runtime()[0])

        rows = tasks[root.name[:8]]
        self.assertEqual(1, len(rows))  # the non-dict record is skipped
        task = rows[0]
        self.assertEqual("(untitled)", task["subject"])
        self.assertEqual("", task["activeForm"])
        self.assertEqual("pending", task["status"])
        # The concatenation that previously raised TypeError must work.
        self.assertEqual("(untitled)…", (task["activeForm"] or task["subject"]) + "…")

    def test_claude_subagents_tolerate_malformed_meta(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sess = Path(tmp) / "abc.jsonl"
            sess.write_text("{}\n")
            sub = Path(tmp) / "abc" / "subagents"
            sub.mkdir(parents=True)
            (sub / "agent-1.jsonl").write_text("{}\n")
            (sub / "agent-1.meta.json").write_text('{"name":42,"description":7}')
            (sub / "agent-2.jsonl").write_text("{}\n")
            (sub / "agent-2.meta.json").write_text("42")  # non-dict meta

            agents = claude_collector.load_subagents(runtime()[0], str(sess), time.time())

        # Both agents survive with the fallback label instead of TypeError.
        self.assertEqual(["subagent", "subagent"], [a["label"] for a in agents])
        self.assertEqual([None, None], [a["started_at"] for a in agents])

    def test_a_subagent_start_comes_from_its_first_record(self) -> None:
        stamp = "2026-01-01T00:00:00Z"
        with tempfile.TemporaryDirectory() as tmp:
            sess = Path(tmp) / "abc.jsonl"
            sess.write_text("{}\n")
            sub = Path(tmp) / "abc" / "subagents"
            sub.mkdir(parents=True)
            child = sub / "agent-1.jsonl"
            child.write_text(json.dumps({"type": "user", "timestamp": stamp, "message": {}}) + "\n")

            agents = claude_collector.load_subagents(runtime()[0], str(sess), time.time())

        self.assertEqual(records.parse_ts(stamp), agents[0]["started_at"])

    def test_a_quiet_subagent_transcript_is_not_a_running_subagent(self) -> None:
        # "Running" is inferred from mtime, and a subagent pill is the reason a
        # parent session reads Working. Without the freshness filter a session
        # would list every subagent it ever ran and never leave Working.
        # Mutation-checked: dropping the filter passed the whole suite.
        now = 1_700_000_000.0
        config = runtime()[0]
        with tempfile.TemporaryDirectory() as tmp:
            sess = Path(tmp) / "abc.jsonl"
            sess.write_text("{}\n")
            sub = Path(tmp) / "abc" / "subagents"
            sub.mkdir(parents=True)
            for name, age in (("agent-live", 5.0), ("agent-quiet", 600.0)):
                path = sub / f"{name}.jsonl"
                path.write_text("{}\n")
                (sub / f"{name}.meta.json").write_text(json.dumps({"name": name}))
                os.utime(path, (now - age, now - age))

            agents = claude_collector.load_subagents(config, str(sess), now)

        self.assertGreater(600.0, config.working_threshold_sec, "the quiet agent must be stale")
        self.assertEqual(["agent-live"], [a["label"] for a in agents])

    def test_workflow_subagents_count_as_running_subagents(self) -> None:
        # Workflow fan-outs write one directory deeper than a plain Task
        # subagent: subagents/workflows/<run-id>/agent-*.jsonl. Both layouts
        # are the same thing to the dashboard — work the session is doing.
        with tempfile.TemporaryDirectory() as tmp:
            sess = Path(tmp) / "abc.jsonl"
            sess.write_text("{}\n")
            plain = Path(tmp) / "abc" / "subagents"
            plain.mkdir(parents=True)
            (plain / "agent-1.jsonl").write_text("{}\n")
            (plain / "agent-1.meta.json").write_text('{"name":"plain-task"}')
            run = plain / "workflows" / "wf_506d8d41-ba5"
            run.mkdir(parents=True)
            (run / "agent-2.jsonl").write_text("{}\n")
            (run / "agent-2.meta.json").write_text('{"name":"review:bugs"}')
            # The run's bookkeeping file sits beside its agents and is not one.
            (run / "journal.jsonl").write_text("{}\n")

            agents = claude_collector.load_subagents(runtime()[0], str(sess), time.time())

        self.assertEqual({"plain-task", "review:bugs"}, {a["label"] for a in agents})

    def test_workflow_agents_keep_a_quiet_parent_working(self) -> None:
        # The live 5cb7c95e case: the main loop is parked awaiting a background
        # workflow, so its transcript goes quiet while ten workflow agents burn
        # tokens. The session read Idle with its task list hidden.
        now = time.time()
        session_id = "5cb7c95e-0000-0000-0000-000000000000"
        stale = now - 400  # well past working_threshold_sec
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "projects" / "sample"
            project.mkdir(parents=True)
            transcript = project / f"{session_id}.jsonl"
            transcript.write_text(
                json.dumps(
                    {
                        "type": "user",
                        "timestamp": datetime.fromtimestamp(stale, UTC).isoformat(),
                        "message": {"role": "user", "content": "fan the detectors out"},
                    }
                )
                + "\n"
            )
            os.utime(transcript, (stale, stale))
            run = project / session_id / "subagents" / "workflows" / "wf_506d8d41-ba5"
            run.mkdir(parents=True)
            agent = run / "agent-a88a43dd9.jsonl"
            agent.write_text(
                json.dumps(
                    {
                        "type": "assistant",
                        "timestamp": datetime.fromtimestamp(now - 5, UTC).isoformat(),
                        "message": {
                            "role": "assistant",
                            "content": [],
                            "usage": {"output_tokens": 3000},
                        },
                    }
                )
                + "\n"
            )
            (run / "agent-a88a43dd9.meta.json").write_text('{"name":"detect:backend"}')
            with (
                store_patch(PROJECTS_DIR=str(Path(tmp) / "projects")),
                store_patch(TASKS_DIR=str(Path(tmp) / "no-tasks")),
            ):
                session = collect_claude(now, 24, False)[0]

        self.assertEqual("working", session["state"])
        self.assertEqual(
            [
                {
                    "name": "detect:backend",
                    "model": None,
                    "started_at": records.parse_ts(
                        datetime.fromtimestamp(now - 5, UTC).isoformat()
                    ),
                    "active": True,
                    "parent": None,
                    "state": "working",
                    # No message in this log says when its work began.
                    "state_at": None,
                }
            ],
            session["subagents"],
        )
        # The agent's output is the session's output — a parent that reads
        # Working at 0 tok/min is the same blind spot in the rate panel.
        self.assertGreater(session["rate_per_min"], 0)

    def test_a_finished_loop_is_still_published_after_the_session_goes_quiet(self) -> None:
        # The whole point of the top-level field. `turn` is None for anything
        # that is not working, so a loop signal carried there would vanish the
        # moment the failures stopped — which is when the human walks back to
        # the machine and asks what happened.
        now = time.time()
        session_id = "10000000-0000-0000-0000-000000000000"
        quiet = now - 600  # past the working threshold, inside the 24h window
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "projects" / "sample"
            project.mkdir(parents=True)
            transcript = project / f"{session_id}.jsonl"
            lines = [
                {
                    "type": "user",
                    "timestamp": datetime.fromtimestamp(quiet - 60, UTC).isoformat(),
                    "message": {"role": "user", "content": "run the suite"},
                }
            ]
            for i in range(4):
                lines.append(
                    {
                        "type": "assistant",
                        "timestamp": datetime.fromtimestamp(quiet - 50 + i * 10, UTC).isoformat(),
                        "message": {
                            "role": "assistant",
                            "content": [{"type": "tool_use", "id": f"t{i}", "name": "Bash"}],
                        },
                    }
                )
                lines.append(
                    {
                        "type": "user",
                        "timestamp": datetime.fromtimestamp(quiet - 45 + i * 10, UTC).isoformat(),
                        "message": {
                            "role": "user",
                            "content": [
                                {"type": "tool_result", "tool_use_id": f"t{i}", "is_error": True}
                            ],
                        },
                    }
                )
            transcript.write_text("\n".join(json.dumps(line) for line in lines) + "\n")
            os.utime(transcript, (quiet, quiet))
            with (
                store_patch(PROJECTS_DIR=str(Path(tmp) / "projects")),
                store_patch(TASKS_DIR=str(Path(tmp) / "no-tasks")),
            ):
                session = collect_claude(now, 24, False)[0]

        self.assertNotEqual("working", session["state"])
        self.assertIsNone(session["turn"])
        # Four failures and no successful call, so the turn is barren as well
        # as a run of four. Both readings are published; neither replaces the
        # other (DRC-4021).
        self.assertEqual(
            {"errors": 4, "failures": 4, "barren": True, "tool": "Bash"}, session["loop"]
        )

    def test_workflow_agent_activity_holds_a_session_in_the_window(self) -> None:
        # last_activity drives both the freshness window and the "idle 23h"
        # age. A stale parent whose workflow agents wrote a minute ago has to
        # count as a minute old, or a long run ages out of the dashboard.
        now = time.time()
        session_id = "d0d0d0d0-0000-0000-0000-000000000000"
        ancient = now - 30 * 3600  # older than the 24h window
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "projects" / "sample"
            project.mkdir(parents=True)
            transcript = project / f"{session_id}.jsonl"
            transcript.write_text("{}\n")
            os.utime(transcript, (ancient, ancient))
            run = project / session_id / "subagents" / "workflows" / "wf_1"
            run.mkdir(parents=True)
            agent = run / "agent-1.jsonl"
            agent.write_text("{}\n")
            recent = now - 300  # quiet enough not to read Working
            os.utime(agent, (recent, recent))
            with (
                store_patch(PROJECTS_DIR=str(Path(tmp) / "projects")),
                store_patch(TASKS_DIR=str(Path(tmp) / "no-tasks")),
            ):
                sessions = collect_claude(now, 24, False)

        self.assertEqual(1, len(sessions))
        self.assertAlmostEqual(recent, sessions[0]["last_activity"], delta=2)

    def test_claude_session_cwd_reads_the_head_and_retries_when_absent(self) -> None:
        # The cwd drives every Claude project label.
        with tempfile.TemporaryDirectory() as tmp:
            late = Path(tmp) / "late.jsonl"
            filler = "\n".join(json.dumps({"type": "x", "n": i}) for i in range(60))
            late.write_text(filler + "\n" + json.dumps({"type": "user", "cwd": "/w/late"}) + "\n")
            # Past the 50-line scan bound: not found, and not cached as a miss.
            config, state = runtime()
            self.assertEqual("", claude_data.session_cwd(config, state, str(late)))
            self.assertNotIn(str(late), state_of().cwd_cache)

            early = Path(tmp) / "early.jsonl"
            early.write_text("{}\n")
            config, state = runtime()
            self.assertEqual("", claude_data.session_cwd(config, state, str(early)))
            # A miss must not be cached, or a transcript whose head is written
            # before its first cwd record keeps the fallback label forever.
            early.write_text(json.dumps({"type": "user", "cwd": "/w/early"}) + "\n")
            config, state = runtime()
            self.assertEqual("/w/early", claude_data.session_cwd(config, state, str(early)))

            missing = Path(tmp) / "gone.jsonl"
            config, state = runtime()
            self.assertEqual("", claude_data.session_cwd(config, state, str(missing)))

    def test_claude_project_falls_back_when_transcript_has_no_cwd(self) -> None:
        # A transcript head can be written before any record carries cwd. The
        # encoded directory name is lossy: Claude replaces every separator with
        # "-", so it cannot be split back apart. It is capped at the last two
        # segments rather than published whole, which is the one thing that can
        # be said about it here without guessing, and it is what makes this row
        # and the history store hold the same label. It does not make this row
        # group with the same directory's cwd-derived rows: grouping is on the
        # exact string, so `spacedock/subspace` and `spacedock-subspace` are
        # still two groups. What the cap buys is that neither of them is a path.
        now = time.time()
        home = "/Users/cl"
        encoded = f"{runtime_sessions.encoded_home_prefix(home)}-git-spacedock-subspace"
        with tempfile.TemporaryDirectory() as tmp:
            project_dir = Path(tmp) / "projects" / encoded
            project_dir.mkdir(parents=True)
            (project_dir / "bbbb2222-0000-0000-0000-000000000000.jsonl").write_text("{}\n")
            with (
                store_patch(PROJECTS_DIR=str(Path(tmp) / "projects")),
                store_patch(TASKS_DIR=str(Path(tmp) / "no-tasks")),
                config_patch(home=home),
            ):
                sessions = collect_claude(now, 24, False)

        self.assertEqual("spacedock-subspace", sessions[0]["project"])


class StartStampCacheTest(RuntimeTestCase):
    """The memo behind every roster element's start stamp.

    The roster reaches past the freshness gate, so a quiet agent's head is read
    on every collection unless something remembers it. What it remembers has to
    be invalidated on the file, not on the path alone: a transcript's start
    stamp is immutable only once the file HAS one.
    """

    @staticmethod
    def transcript(tmp: str, *, body: str) -> str:
        fp = Path(tmp) / "agent-x.jsonl"
        fp.write_text(body)
        return str(fp)

    def test_a_stampless_head_is_read_once_and_not_once_per_pass(self) -> None:
        # A transcript whose head carries no timestamp is exactly the case the
        # memo was added for, and it was the one case the memo missed: only a
        # FOUND stamp was cached, so every pass paid the bounded head read AND
        # the one-line fallback again, forever. Keying on the file's own
        # (mtime, size) is what makes remembering a null answer safe.
        # Falsified by: caching only a found stamp, which doubles both counts.
        with tempfile.TemporaryDirectory() as tmp:
            path = self.transcript(tmp, body=json.dumps({"type": "mode"}) + "\n")
            config, state = runtime()
            heads, firsts = {"n": 0}, {"n": 0}
            real_head, real_first = runtime_io.read_prefix_bytes, runtime_io.read_first_json

            def head(target: str, *, max_bytes: int, harness: bool = False) -> bytes:
                heads["n"] += 1
                return real_head(target, max_bytes=max_bytes, harness=harness)

            def first(conf: Any, target: str) -> dict[str, Any]:
                firsts["n"] += 1
                return real_first(conf, target)

            with (
                mock.patch.object(runtime_io, "read_prefix_bytes", head),
                mock.patch.object(runtime_io, "read_first_json", first),
            ):
                for _ in range(3):
                    self.assertIsNone(claude_data.transcript_started_at(config, path, state=state))

        self.assertEqual(1, heads["n"], "the bounded head read must happen once")
        self.assertEqual(1, firsts["n"], "so must the one-line fallback")

    def test_a_transcript_that_gains_a_stamp_stops_reading_as_unstarted(self) -> None:
        # The reason the memo cannot be keyed on the path alone. A teammate
        # parked on a permission prompt has a head with no timestamp in it; the
        # moment it takes its first turn the file grows one, and a remembered
        # null would freeze the pill at "no start measured" for the rest of the
        # session.
        # Falsified by: dropping the (mtime, size) key, which returns the
        # remembered null after the file has moved.
        now = time.time()
        stamp = datetime.fromtimestamp(now - 5, UTC).isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            path = self.transcript(tmp, body=json.dumps({"type": "mode"}) + "\n")
            config, state = runtime()
            self.assertIsNone(claude_data.transcript_started_at(config, path, state=state))
            Path(path).write_text(
                json.dumps({"type": "mode"})
                + "\n"
                + json.dumps({"type": "user", "timestamp": stamp})
                + "\n"
            )
            os.utime(path, (now, now))

            self.assertEqual(
                records.parse_ts(stamp),
                claude_data.transcript_started_at(config, path, state=state),
            )

    def test_a_rewritten_transcript_does_not_serve_the_old_start(self) -> None:
        # The same invalidation from the other side: a found stamp was cached on
        # the path forever, so a rotated or replaced transcript at a reused path
        # kept reporting the previous file's start.
        # Falsified by: keying the memo on the path alone.
        now = time.time()
        first_stamp = datetime.fromtimestamp(now - 3600, UTC).isoformat()
        second_stamp = datetime.fromtimestamp(now - 10, UTC).isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            path = self.transcript(
                tmp, body=json.dumps({"type": "user", "timestamp": first_stamp}) + "\n"
            )
            config, state = runtime()
            self.assertEqual(
                records.parse_ts(first_stamp),
                claude_data.transcript_started_at(config, path, state=state),
            )
            Path(path).write_text(
                json.dumps({"type": "user", "timestamp": second_stamp, "pad": "x" * 40}) + "\n"
            )
            os.utime(path, (now, now))

            self.assertEqual(
                records.parse_ts(second_stamp),
                claude_data.transcript_started_at(config, path, state=state),
            )


class ClaudeModelTest(RuntimeTestCase):
    """The model a Claude session and its subagents report.

    Three states, never two: a measured model, and no model reported, are
    different facts and stay distinguishable all the way to the page. Nothing
    here may infer a model from anything other than an assistant record that
    names one.
    """

    PARENT = "aaaa1111-0000-0000-0000-000000000000"
    CHILD = "bbbb2222-0000-0000-0000-000000000000"

    @staticmethod
    def _write(path: Path, records_out: list[dict[str, Any]]) -> None:
        path.write_text("\n".join(json.dumps(r) for r in records_out) + "\n")

    def _assistant(self, **fields: Any) -> dict[str, Any]:
        message: dict[str, Any] = {"role": "assistant", "content": []}
        for key in ("model", "usage"):
            if key in fields:
                message[key] = fields.pop(key)
        return {"type": "assistant", "message": message, **fields}

    def _analyze(self, records_out: list[dict[str, Any]]) -> dict[str, Any]:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.jsonl"
            self._write(path, records_out)
            config, state = runtime()
            return claude_data.analyze_transcript(config, state, str(path))

    def test_the_synthetic_sentinel_is_never_published_as_a_model(self) -> None:
        # One top-level transcript in five has "<synthetic>" as its newest
        # assistant model: Claude's marker for a record it wrote locally, without
        # the request reaching the API. Published, it renders exactly like a real
        # model name. Rejected by VALUE, because the isApiErrorMessage flag that
        # sits beside it is falsy on some synthetic records — a flag gate leaks
        # the sentinel. When it is all a transcript has, the answer is None.
        info = self._analyze(
            [
                self._assistant(model="<synthetic>", isApiErrorMessage=True),
                self._assistant(model="<synthetic>", isApiErrorMessage=False),
                self._assistant(model="<synthetic>"),
            ]
        )

        self.assertIsNone(info["model"])
        self.assertIsNone(info["model_sidechain"])

    def test_a_synthetic_tail_does_not_withdraw_a_measured_model(self) -> None:
        # A cancellation or an error banner lands after the last real turn. It
        # says nothing about which model the session is on, so it must not
        # overwrite the reading the turns before it earned.
        info = self._analyze(
            [
                self._assistant(model="claude-opus-5"),
                self._assistant(model="<synthetic>", isApiErrorMessage=False),
            ]
        )

        self.assertEqual("claude-opus-5", info["model"])

    def test_the_newest_assistant_model_wins_a_mid_session_switch(self) -> None:
        # Newest-wins, not first-wins: a session that switched plan mid-run is
        # on the model of its most recent turn. Transcripts do not carry stray
        # background models, so the newest value is the session's own.
        info = self._analyze(
            [
                self._assistant(model="claude-fable-5"),
                self._assistant(model="claude-opus-5"),
            ]
        )

        self.assertEqual("claude-opus-5", info["model"])

    def test_a_sidechain_record_lands_in_the_sidechain_half(self) -> None:
        # isSidechain INVERTS between a session and its children: a subagent's
        # own transcript flags every assistant record as a sidechain, so its
        # model lands in `model_sidechain` and the session half stays empty.
        # `child_model` reads the two in that order, which is why a child is
        # measured at all.
        info = self._analyze([self._assistant(model="claude-fable-5", isSidechain=True)])

        self.assertIsNone(info["model"])
        self.assertEqual("claude-fable-5", info["model_sidechain"])
        self.assertEqual("claude-fable-5", claude_collector.child_model(info))

    def test_child_model_never_falls_back_to_the_parent(self) -> None:
        # An unread child publishes None. Borrowing the parent's model would make
        # "the same model as its parent" indistinguishable from "not measured",
        # which is the one distinction this ticket exists to keep.
        self.assertIsNone(claude_collector.child_model(None))
        self.assertIsNone(claude_collector.child_model({}))
        self.assertIsNone(claude_collector.child_model({"model": None, "model_sidechain": None}))
        self.assertEqual("claude-opus-5", claude_collector.child_model({"model": "claude-opus-5"}))

    def test_a_model_string_is_bounded_and_stripped_of_control_characters(self) -> None:
        # Untrusted vendor text on its way to the DOM. Bounded at the only door
        # it comes through, so no caller can forget.
        cap = runtime_sessions.MODEL_CAP_CHARS
        info = self._analyze([self._assistant(model="m\u0007odel" + "x" * (cap * 3))])

        model = info["model"]
        assert model is not None
        self.assertEqual(cap, len(model))
        self.assertTrue(model.startswith("m odel"), model)

    def test_a_non_string_model_field_reports_no_model(self) -> None:
        # Untyped JSON: a number, an object or an empty string is not a reading.
        for value in (42, {"name": "opus"}, ["opus"], "", "   ", None):
            with self.subTest(value=value):
                self.assertIsNone(claude_data.model_reported(value))

    def test_a_session_and_its_subagent_publish_their_own_models(self) -> None:
        # End to end, on the modern layout: the parent's model comes from its own
        # non-sidechain records, the child's from its own sidechain ones, and the
        # child's rides beside its label rather than replacing it.
        now = time.time()
        iso = datetime.fromtimestamp(now - 5, UTC).isoformat()
        stale_iso = datetime.fromtimestamp(now - 600, UTC).isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "projects" / "-Users-test-repo"
            proj.mkdir(parents=True)
            parent_fp = proj / f"{self.PARENT}.jsonl"
            self._write(
                parent_fp,
                [
                    {
                        "type": "user",
                        "sessionId": self.PARENT,
                        "timestamp": stale_iso,
                        "message": {"role": "user", "content": "build the feature"},
                    },
                    self._assistant(
                        model="claude-opus-5",
                        sessionId=self.PARENT,
                        timestamp=stale_iso,
                    ),
                ],
            )
            child_fp = proj / f"{self.CHILD}.jsonl"
            self._write(
                child_fp,
                [
                    {
                        "type": "user",
                        "sessionId": self.CHILD,
                        "agentName": "spark-reviewer",
                        "teamName": f"session-{self.PARENT[:8]}",
                        "timestamp": iso,
                        "message": {"role": "user", "content": "review the sparkline"},
                    },
                    self._assistant(
                        model="claude-fable-5",
                        isSidechain=True,
                        sessionId=self.CHILD,
                        agentName="spark-reviewer",
                        teamName=f"session-{self.PARENT[:8]}",
                        timestamp=iso,
                        usage={"output_tokens": 500},
                    ),
                ],
            )
            old = now - 600
            os.utime(parent_fp, (old, old))
            with (
                store_patch(PROJECTS_DIR=str(Path(tmp) / "projects")),
                store_patch(TASKS_DIR=str(Path(tmp) / "no-tasks")),
            ):
                sessions = collect_claude(now, 24, False)

        self.assertEqual(1, len(sessions))
        parent = sessions[0]
        self.assertEqual("claude-opus-5", parent["model"])
        self.assertEqual(
            [
                {
                    "name": "spark-reviewer",
                    "model": "claude-fable-5",
                    "started_at": records.parse_ts(iso),
                    "active": True,
                    "parent": None,
                    "state": "working",
                    "state_at": records.parse_ts(iso),
                }
            ],
            parent["subagents"],
        )

    def test_a_legacy_workflow_agent_publishes_the_model_from_its_own_file(self) -> None:
        # The other layout: agent-*.jsonl beneath the session directory, named by
        # a sibling .meta.json. Same rule, and a session whose own transcript
        # names no model still reports None rather than borrowing the child's.
        now = time.time()
        iso = datetime.fromtimestamp(now - 5, UTC).isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "projects" / "-Users-test-repo"
            run = proj / self.PARENT / "subagents"
            run.mkdir(parents=True)
            self._write(
                proj / f"{self.PARENT}.jsonl",
                [
                    {
                        "type": "user",
                        "sessionId": self.PARENT,
                        "timestamp": iso,
                        "message": {"role": "user", "content": "detect the backend"},
                    }
                ],
            )
            agent_fp = run / "agent-a88a43dd9.jsonl"
            self._write(
                agent_fp,
                [
                    self._assistant(
                        model="claude-fable-5",
                        isSidechain=True,
                        timestamp=iso,
                        usage={"output_tokens": 500},
                    )
                ],
            )
            (run / "agent-a88a43dd9.meta.json").write_text('{"name":"detect:backend"}')
            with (
                store_patch(PROJECTS_DIR=str(Path(tmp) / "projects")),
                store_patch(TASKS_DIR=str(Path(tmp) / "no-tasks")),
            ):
                session = collect_claude(now, 24, False)[0]

        self.assertIsNone(session["model"], "the parent named no model of its own")
        self.assertEqual(
            [
                {
                    "name": "detect:backend",
                    "model": "claude-fable-5",
                    "started_at": records.parse_ts(iso),
                    "active": True,
                    "parent": None,
                    "state": "working",
                    # No message in this log says when its work began.
                    "state_at": None,
                }
            ],
            session["subagents"],
        )

    def test_an_unmeasured_subagent_publishes_a_null_model_beside_its_name(self) -> None:
        # `model` is always present on a subagent element, null meaning not read.
        # A missing key would leave the page unable to tell the two apart.
        now = time.time()
        iso = datetime.fromtimestamp(now - 5, UTC).isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "projects" / "-Users-test-repo"
            run = proj / self.PARENT / "subagents"
            run.mkdir(parents=True)
            self._write(
                proj / f"{self.PARENT}.jsonl",
                [
                    {
                        "type": "user",
                        "sessionId": self.PARENT,
                        "timestamp": iso,
                        "message": {"role": "user", "content": "detect the backend"},
                    }
                ],
            )
            self._write(
                run / "agent-a88a43dd9.jsonl",
                [self._assistant(model="<synthetic>", isSidechain=True, timestamp=iso)],
            )
            (run / "agent-a88a43dd9.meta.json").write_text('{"name":"detect:backend"}')
            with (
                store_patch(PROJECTS_DIR=str(Path(tmp) / "projects")),
                store_patch(TASKS_DIR=str(Path(tmp) / "no-tasks")),
            ):
                session = collect_claude(now, 24, False)[0]

        self.assertEqual(
            [
                {
                    "name": "detect:backend",
                    "model": None,
                    "started_at": records.parse_ts(iso),
                    "active": True,
                    "parent": None,
                    "state": "working",
                    # No message in this log says when its work began.
                    "state_at": None,
                }
            ],
            session["subagents"],
        )

    def test_load_subagents_without_analyses_publishes_no_model(self) -> None:
        # The callers outside a collection hand no `models` map over. They must
        # get an explicit null rather than a missing key or a guess.
        now = time.time()
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / self.PARENT / "subagents"
            run.mkdir(parents=True)
            transcript = Path(tmp) / f"{self.PARENT}.jsonl"
            transcript.write_text("{}\n")
            (run / "agent-1.jsonl").write_text("{}\n")
            config, _state = runtime()

            agents = claude_collector.load_subagents(config, str(transcript), now)

        self.assertEqual([None], [a["model"] for a in agents])


class ClaudeReviewFixTest(unittest.TestCase):
    def test_a_non_dict_message_does_not_kill_the_claude_collector(self) -> None:
        # {"type":"user","message":"a string"} is valid JSON, and the string is
        # truthy — so `record.get("message") or {}` returned it and the next
        # .get() raised, taking the whole collector down for that refresh.
        # Exercised end to end: the helpers alone missed analyze_transcript,
        # which is the path every active session goes through.
        now = 1_700_000_000.0
        malformed = [
            {"type": "user", "message": "not-an-object"},
            {"type": "assistant", "message": 42},
            {"type": "user", "message": ["a", "list"]},
            {"type": "message", "message": "droid-shaped"},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "projects" / "-w-proj"
            project.mkdir(parents=True)
            transcript = project / "abcdef12-0000-0000-0000-000000000000.jsonl"
            transcript.write_text("\n".join(json.dumps(r) for r in malformed) + "\n")
            os.utime(transcript, (now, now))

            config, state = runtime()
            self.assertIsNone(claude_data.session_title(config, state, str(transcript)))
            self.assertEqual({}, records.message_dict({"message": "str"}))
            self.assertEqual({}, records.message_dict("not-a-record"))
            self.assertEqual({"a": 1}, records.message_dict({"message": {"a": 1}}))

            with (
                store_patch(PROJECTS_DIR=str(Path(tmp) / "projects")),
                store_patch(TASKS_DIR=str(Path(tmp) / "tasks")),
            ):
                sessions = collect_claude(now, 24, False)  # must not raise
                everything = collect(24, True)

        self.assertEqual(1, len(sessions))
        claude = next(h for h in everything["harnesses"] if h["key"] == "claude")
        self.assertIsNone(claude["error"], "collector errored on a malformed record")


class ClaudeGlobTest(unittest.TestCase):
    HOSTILE = "A [Contractor]"

    def test_claude_sessions_survive_a_metacharacter_in_the_projects_root(self) -> None:
        now = 1_700_000_000.0
        session_id = "abcdef12-3456-7890-abcd-ef1234567890"
        with tempfile.TemporaryDirectory() as tmp:
            projects = Path(tmp) / self.HOSTILE / "projects"
            project = projects / "-w-proj"
            project.mkdir(parents=True)
            transcript = project / f"{session_id}.jsonl"
            transcript.write_text(
                json.dumps(
                    {
                        "type": "user",
                        "uuid": "u1",
                        "timestamp": "2023-11-14T22:13:20+00:00",
                        "message": {"content": "hostile path prompt"},
                    }
                )
                + "\n"
            )
            os.utime(transcript, (now, now))
            with (
                store_patch(PROJECTS_DIR=str(projects)),
                store_patch(TASKS_DIR=str(Path(tmp) / "tasks")),
            ):
                sessions = collect_claude(now, 24, False)

        self.assertEqual(1, len(sessions))
        self.assertEqual("hostile path prompt", sessions[0]["title"])


class TranscriptOwnerMapTest(RuntimeTestCase):
    """Every transcript on disk has an owner; only ids without a file are bounded.

    The cap once applied to the whole map and kept old ids forever, so past it a new
    session never got an entry and the Paseo panel refused it as ambiguous.
    """

    def setUp(self) -> None:
        super().setUp()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.projects = self.root / "projects"
        self.project = self.projects / "-w-proj"
        self.project.mkdir(parents=True)

    def transcript(self, short: str, rest: str = "0000-4000-8000-000000000000") -> Path:
        path = self.project / f"{short}-{rest}.jsonl"
        path.write_text("")
        return path

    def owners(self, cap: int) -> dict[str, str | None]:
        with (
            store_patch(PROJECTS_DIR=str(self.projects)),
            store_patch(TASKS_DIR=str(self.root / "tasks")),
            config_patch(max_cache_entries=cap),
        ):
            collect_claude(time.time(), 24, False)
        owners = state_of().claude_transcript_owners
        assert owners is not None
        return owners

    def test_a_new_transcript_gets_an_owner_past_the_cap(self) -> None:
        paths = {f"{index:08x}": self.transcript(f"{index:08x}") for index in range(6)}
        self.owners(4)
        paths["0000000f"] = self.transcript("0000000f")
        owners = self.owners(4)
        for short, path in paths.items():
            self.assertEqual(str(path), owners.get(short), short)

    def test_two_current_files_with_one_short_id_stay_ambiguous(self) -> None:
        self.transcript("aaaaaaaa", "1111-4000-8000-000000000000")
        self.transcript("aaaaaaaa", "2222-4000-8000-000000000000")
        self.assertIsNone(self.owners(4)["aaaaaaaa"])
        # One of the two going away does not make the survivor the owner.
        next(self.project.glob("aaaaaaaa-1111-*")).unlink()
        self.assertIsNone(self.owners(4)["aaaaaaaa"])

    def test_a_vanished_files_short_id_stays_ambiguous_when_reused(self) -> None:
        first = self.transcript("bbbbbbbb", "1111-4000-8000-000000000000")
        self.assertEqual(str(first), self.owners(4)["bbbbbbbb"])
        first.unlink()
        self.assertEqual(str(first), self.owners(4)["bbbbbbbb"])
        self.transcript("bbbbbbbb", "2222-4000-8000-000000000000")
        self.assertIsNone(self.owners(4)["bbbbbbbb"])

    def test_entries_without_a_current_file_are_bounded_newest_first(self) -> None:
        old = [self.transcript(f"a000000{index}") for index in range(3)]
        self.owners(2)
        for path in old:
            path.unlink()
        recent = [self.transcript(f"b000000{index}") for index in range(3)]
        self.owners(2)
        for path in recent:
            path.unlink()
        self.transcript("c0000000")
        owners = self.owners(2)
        self.assertIn("c0000000", owners)
        carried = owners.keys() - {"c0000000"}
        self.assertEqual(2, len(carried))
        # The files that vanished most recently are the ones kept.
        self.assertLessEqual(carried, {f"b000000{index}" for index in range(3)})


class SubagentGlobCostTest(RuntimeTestCase):
    """One subagent scan per session, not two.

    The parent transcript and the subagent transcripts are all real files, so
    these fail if handing the listing over changes which subagents are found.
    """

    def _fixture(self, root: str, *names: str) -> str:
        """A parent transcript plus ``names`` under its ``subagents/`` layout."""
        parent = Path(root) / "abcd1234-session.jsonl"
        parent.write_text("{}\n", encoding="utf-8")
        sub = Path(root) / "abcd1234-session" / "subagents"
        sub.mkdir(parents=True, exist_ok=True)
        for name in names:
            (sub / name).write_text("{}\n", encoding="utf-8")
        return str(parent)

    def test_load_subagents_accepts_a_precomputed_listing(self) -> None:
        config = runtime()[0]
        now = time.time()
        with tempfile.TemporaryDirectory() as root:
            parent = self._fixture(root, "agent-worker.jsonl")

            found = claude_collector.agent_transcripts(parent)
            self.assertTrue(found, "fixture must produce at least one subagent transcript")

            with mock.patch.object(
                claude_collector,
                "agent_transcripts",
                side_effect=AssertionError("globbed again"),
            ):
                agents = claude_collector.load_subagents(config, parent, now, found=found)

            self.assertEqual(["subagent"], [a["label"] for a in agents])

    def test_precomputed_and_self_scanned_results_are_identical(self) -> None:
        config = runtime()[0]
        now = time.time()
        with tempfile.TemporaryDirectory() as root:
            parent = self._fixture(root, "agent-a.jsonl", "agent-b.jsonl")

            self.assertEqual(
                claude_collector.load_subagents(config, parent, now),
                claude_collector.load_subagents(
                    config, parent, now, found=claude_collector.agent_transcripts(parent)
                ),
            )

    def test_absent_session_directory_is_not_globbed(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            parent = Path(root) / "abcd1234-session.jsonl"
            parent.write_text("{}\n", encoding="utf-8")
            # No sibling "abcd1234-session/" directory: the common case for a
            # historical session that never ran a subagent.
            with mock.patch.object(
                runtime_io,
                "glob_under",
                side_effect=AssertionError("globbed a directory that does not exist"),
            ):
                self.assertEqual([], claude_collector.agent_transcripts(str(parent)))

    def test_present_session_directory_is_still_globbed(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            parent = self._fixture(root, "agent-a.jsonl")
            found = claude_collector.agent_transcripts(parent)
            self.assertEqual(["agent-a.jsonl"], [os.path.basename(p) for p, _ in found])


class SubagentListingCacheTest(RuntimeTestCase):
    """A session directory whose subagent tree has not moved is listed once.

    Keyed on directory mtimes rather than on a freshness window, because a
    workflow that runs for hours parks its parent transcript and keeps writing
    only to subagent files. Dropping old prefixes would lose those sessions.
    """

    def _fixture(self, root: str, *names: str) -> str:
        """A parent transcript plus ``names`` under its ``subagents/`` layout."""
        parent = os.path.join(root, "abcd1234-session.jsonl")
        Path(parent).write_text("{}\n", encoding="utf-8")
        sub = os.path.join(root, "abcd1234-session", "subagents")
        os.makedirs(sub, exist_ok=True)
        for name in names:
            Path(os.path.join(sub, name)).write_text("{}\n", encoding="utf-8")
        return parent

    def test_second_call_with_unchanged_mtime_does_not_glob(self) -> None:
        config, state = runtime()
        with tempfile.TemporaryDirectory() as root:
            parent = self._fixture(root, "agent-a.jsonl")
            first = claude_collector.agent_transcripts(parent, config=config, state=state)
            self.assertTrue(first)
            with mock.patch.object(
                os,
                "scandir",
                side_effect=AssertionError("rescanned an unchanged directory"),
            ):
                second = claude_collector.agent_transcripts(parent, config=config, state=state)
            self.assertEqual(first, second)

    def test_a_new_subagent_file_invalidates_the_entry(self) -> None:
        config, state = runtime()
        with tempfile.TemporaryDirectory() as root:
            parent = self._fixture(root, "agent-a.jsonl")
            first = claude_collector.agent_transcripts(parent, config=config, state=state)
            sub = os.path.join(root, "abcd1234-session", "subagents")
            # Force a distinct directory mtime: a coarse filesystem timestamp
            # would otherwise make this test pass or fail on timing alone.
            Path(os.path.join(sub, "agent-b.jsonl")).write_text("{}\n", encoding="utf-8")
            os.utime(sub, (time.time() + 5, time.time() + 5))
            second = claude_collector.agent_transcripts(parent, config=config, state=state)
            self.assertEqual(len(first), 1)
            self.assertEqual(len(second), 2)

    def test_a_reused_listing_carries_the_current_file_mtime(self) -> None:
        """A cache hit restates the mtimes; only the glob is skipped.

        Appending to a subagent transcript moves no directory mtime, so an
        entry that served cached mtimes would freeze a running subagent at the
        moment it was first seen and read Idle from then on.
        """
        config, state = runtime()
        with tempfile.TemporaryDirectory() as root:
            parent = self._fixture(root, "agent-a.jsonl")
            claude_collector.agent_transcripts(parent, config=config, state=state)
            agent = os.path.join(root, "abcd1234-session", "subagents", "agent-a.jsonl")
            moved = time.time() + 30
            os.utime(agent, (moved, moved))
            with mock.patch.object(
                os,
                "scandir",
                side_effect=AssertionError("rescanned an unchanged directory"),
            ):
                again = claude_collector.agent_transcripts(parent, config=config, state=state)
            self.assertEqual([(agent, moved)], again)

    def test_without_state_the_behaviour_is_uncached(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            parent = self._fixture(root, "agent-a.jsonl")
            self.assertEqual(
                claude_collector.agent_transcripts(parent),
                claude_collector.agent_transcripts(parent),
            )

    def test_a_failed_worker_scan_is_retried_on_the_next_collection(self) -> None:
        now = 1_700_000_000.0
        old = now - 30 * 3600
        for layout in ("", "workflows/run"):
            with self.subTest(layout=layout), tempfile.TemporaryDirectory() as root:
                project = Path(root) / "projects" / "sample"
                project.mkdir(parents=True)
                parent = Path(self._fixture(str(project)))
                os.utime(parent, (old, old))
                folder = project / parent.stem / "subagents" / layout
                folder.mkdir(parents=True, exist_ok=True)
                worker = folder / "agent-a.jsonl"
                worker.write_text('{"type":"assistant","message":{}}\n', encoding="utf-8")
                os.utime(worker, (old, old))
                real_scandir = os.scandir

                def failed_scan(
                    path: Any = ".", *, target: str = str(folder), scan: Any = real_scandir
                ) -> Any:
                    if path == target:
                        raise PermissionError(path)
                    return scan(path)

                with store_patch(PROJECTS_DIR=str(project.parent)):
                    with mock.patch.object(os, "scandir", side_effect=failed_scan):
                        self.assertEqual([], collect_claude(now, 24, False))
                    with worker.open("a", encoding="utf-8") as stream:
                        stream.write('{"type":"assistant","message":{}}\n')
                    os.utime(worker, (now, now))
                    rows = collect_claude(now, 24, False)

                self.assertEqual(["abcd1234"], [row["sid"] for row in rows])
                self.assertEqual(now, rows[0]["last_activity"])

    def test_removing_the_projects_store_releases_worker_listings(self) -> None:
        now = time.time()
        with tempfile.TemporaryDirectory() as root:
            project = Path(root) / "projects" / "sample"
            project.mkdir(parents=True)
            self._fixture(str(project), "agent-a.jsonl")
            with store_patch(PROJECTS_DIR=str(project.parent)):
                config, state = runtime()
                app = aggregate.Application(
                    config,
                    state,
                    (
                        harness_registry.HarnessSpec(
                            "claude", "Claude", claude_collector.discover, claude_collector.collect
                        ),
                    ),
                    native_notifier=lambda _: "",
                    popup_notifier=lambda *_: None,
                    diagnostic_sink=lambda _: None,
                    clock=lambda: now,
                )
                app.collect(show_all=False, notify=False)
                self.assertTrue(state.claude_subagent_index)
                project.parent.rename(Path(root) / "removed-projects")
                app.collect(show_all=False, notify=False)
                self.assertFalse(state.claude_subagent_index)

    def test_overlapping_collections_can_prune_the_same_deleted_transcript(self) -> None:
        now = time.time()
        with tempfile.TemporaryDirectory() as root:
            project = Path(root) / "projects" / "sample"
            project.mkdir(parents=True)
            parent = Path(self._fixture(str(project), "agent-a.jsonl"))
            with store_patch(PROJECTS_DIR=str(project.parent)):
                config, state = runtime()
                self.assertTrue(claude_collector.collect(config, state, now, 24, False))
                parent.unlink()
                overlap = Barrier(2)

                class SynchronizedKeys(dict[str, Any]):
                    def keys(self) -> Any:
                        snapshot = dict(self).keys()
                        if not state.cache_lock.locked():
                            overlap.wait(timeout=5)
                        return snapshot

                state.claude_subagent_index = SynchronizedKeys(state.claude_subagent_index)
                with ThreadPoolExecutor(max_workers=2) as executor:
                    results = [
                        executor.submit(claude_collector.collect, config, state, now, 24, view)
                        for view in (False, True)
                    ]
                    self.assertEqual([[], []], [result.result() for result in results])
                self.assertFalse(state.claude_subagent_index)

    def test_a_parked_parent_keeps_its_subagent_activity(self) -> None:
        """The regression this cache design exists to avoid.

        The parent transcript is hours old; only the subagent file is fresh. The
        session must still report its subagent activity.
        """
        config, state = runtime()
        with tempfile.TemporaryDirectory() as root:
            parent = self._fixture(root, "agent-a.jsonl")
            stale = time.time() - 6 * 3600
            os.utime(parent, (stale, stale))
            found = claude_collector.agent_transcripts(parent, config=config, state=state)
            self.assertEqual(len(found), 1)
            self.assertGreater(found[0][1], stale)


class SubagentWorkflowCacheTest(RuntimeTestCase):
    """The nested layout invalidates too, from the moment a run exists.

    A workflow run directory is created a beat before its first agent
    transcript, and a file appearing inside it moves no other directory's
    mtime. An entry cached in that window has to expire anyway, or every agent
    of that run stays invisible for the life of the process and its parked
    parent ages out of the window entirely.
    """

    def _fixture(self, root: str) -> tuple[str, str]:
        """A parent transcript and one empty workflow run directory."""
        parent = os.path.join(root, "abcd1234-session.jsonl")
        Path(parent).write_text("{}\n", encoding="utf-8")
        run = os.path.join(root, "abcd1234-session", "subagents", "workflows", "wf_1")
        os.makedirs(run)
        # Every real run directory holds a journal, which no glob pattern
        # matches: the directory is non-empty and the listing is still empty.
        Path(os.path.join(run, "journal.jsonl")).write_text("{}\n", encoding="utf-8")
        return parent, run

    def _names(self, found: list[tuple[str, float]]) -> list[str]:
        return sorted(os.path.basename(path) for path, _ in found)

    def _park(self, directory: str) -> None:
        """Age a directory's mtime before it is first listed.

        The signal under test is a real file creation moving a real directory
        mtime, so nothing here forges the change itself. Parking the starting
        value a minute back is only what keeps a filesystem with coarse
        timestamps from reporting the before and after as the same instant.
        """
        parked = time.time() - 60
        os.utime(directory, (parked, parked))

    def test_the_first_agent_in_a_known_empty_run_directory_is_seen(self) -> None:
        config, state = runtime()
        with tempfile.TemporaryDirectory() as root:
            parent, run = self._fixture(root)
            self._park(run)
            self.assertEqual(
                [], claude_collector.agent_transcripts(parent, config=config, state=state)
            )

            Path(os.path.join(run, "agent-alpha.jsonl")).write_text("{}\n", encoding="utf-8")

            self.assertEqual(
                ["agent-alpha.jsonl"],
                self._names(claude_collector.agent_transcripts(parent, config=config, state=state)),
            )

    def test_a_replacement_agent_in_a_known_run_directory_is_seen(self) -> None:
        config, state = runtime()
        with tempfile.TemporaryDirectory() as root:
            parent, run = self._fixture(root)
            first = os.path.join(run, "agent-alpha.jsonl")
            Path(first).write_text("{}\n", encoding="utf-8")
            self._park(run)
            self.assertEqual(
                ["agent-alpha.jsonl"],
                self._names(claude_collector.agent_transcripts(parent, config=config, state=state)),
            )

            os.remove(first)
            Path(os.path.join(run, "agent-beta.jsonl")).write_text("{}\n", encoding="utf-8")

            self.assertEqual(
                ["agent-beta.jsonl"],
                self._names(claude_collector.agent_transcripts(parent, config=config, state=state)),
            )

    @unittest.skipIf(os.name == "nt", "symlinks need Windows privileges")
    def test_a_linked_workflow_run_is_seen_when_its_target_appears(self) -> None:
        config, state = runtime()
        with tempfile.TemporaryDirectory() as root:
            parent, run = self._fixture(root)
            target = Path(root) / "relocated-run"
            Path(run).with_name("wf_2").symlink_to(target, target_is_directory=True)
            self.assertEqual(
                [], claude_collector.agent_transcripts(parent, config=config, state=state)
            )

            target.mkdir()
            (target / "agent-alpha.jsonl").write_text("{}\n", encoding="utf-8")

            self.assertEqual(
                ["agent-alpha.jsonl"],
                self._names(claude_collector.agent_transcripts(parent, config=config, state=state)),
            )

    def test_a_run_directory_created_after_the_first_listing_is_seen(self) -> None:
        config, state = runtime()
        with tempfile.TemporaryDirectory() as root:
            parent = os.path.join(root, "abcd1234-session.jsonl")
            Path(parent).write_text("{}\n", encoding="utf-8")
            os.makedirs(os.path.join(root, "abcd1234-session", "subagents"))
            self.assertEqual(
                [], claude_collector.agent_transcripts(parent, config=config, state=state)
            )

            run = os.path.join(root, "abcd1234-session", "subagents", "workflows", "wf_2")
            os.makedirs(run)
            Path(os.path.join(run, "agent-alpha.jsonl")).write_text("{}\n", encoding="utf-8")

            self.assertEqual(
                ["agent-alpha.jsonl"],
                self._names(claude_collector.agent_transcripts(parent, config=config, state=state)),
            )

    def test_an_empty_workflow_listing_is_reused_without_statting_regular_files(self) -> None:
        config, state = runtime()
        with tempfile.TemporaryDirectory() as root:
            parent, run = self._fixture(root)
            note = Path(run).parent / "journal.jsonl"
            note.write_text("{}\n", encoding="utf-8")
            self.assertEqual(
                [], claude_collector.agent_transcripts(parent, config=config, state=state)
            )

            with (
                mock.patch.object(os, "stat", wraps=os.stat) as stats,
                mock.patch.object(os, "scandir", wraps=os.scandir) as scans,
            ):
                self.assertEqual(
                    [], claude_collector.agent_transcripts(parent, config=config, state=state)
                )
            self.assertNotIn(str(note), [call.args[0] for call in stats.call_args_list])
            scans.assert_not_called()

    def test_refused_worker_root_is_never_enumerated(self) -> None:
        config, state = runtime()
        with tempfile.TemporaryDirectory() as root:
            parent, _ = self._fixture(root)
            with (
                mock.patch.object(runtime_io, "admit_harness_root", return_value=False),
                mock.patch.object(os, "scandir", wraps=os.scandir) as scans,
            ):
                self.assertEqual(
                    [], claude_collector.agent_transcripts(parent, config=config, state=state)
                )
            scans.assert_not_called()
            self.assertNotIn(parent, state.claude_subagent_index)

    def test_a_transcript_written_during_the_listing_is_not_cached_away(self) -> None:
        """A later directory stamp would cache a listing that missed the new transcript.

        A stamp taken after the glob records the directory move the new
        transcript caused as already accounted for, so the listing that missed
        it looks current and is served for the life of the process.
        """
        config, state = runtime()
        with tempfile.TemporaryDirectory() as root:
            parent = os.path.join(root, "abcd1234-session.jsonl")
            Path(parent).write_text("{}\n", encoding="utf-8")
            sub = os.path.join(root, "abcd1234-session", "subagents")
            os.makedirs(sub)
            Path(os.path.join(sub, "agent-a.jsonl")).write_text("{}\n", encoding="utf-8")
            self._park(sub)
            late = os.path.join(sub, "agent-b.jsonl")
            list_workers = claude_collector.worker_paths

            def racing(directory: str) -> list[str]:
                listed = list_workers(directory)
                if not os.path.exists(late):
                    Path(late).write_text("{}\n", encoding="utf-8")
                return listed

            with mock.patch.object(claude_collector, "worker_paths", side_effect=racing):
                claude_collector.agent_transcripts(parent, config=config, state=state)

            self.assertEqual(
                ["agent-a.jsonl", "agent-b.jsonl"],
                self._names(claude_collector.agent_transcripts(parent, config=config, state=state)),
            )


class SubagentScanCountTest(RuntimeTestCase):
    """The collector itself scans a session's subagents once per collection.

    Both of the call site's guarantees are load-bearing and neither is visible
    from ``agent_transcripts`` alone: handing the listing to
    ``load_subagents`` is what makes it one scan instead of two, and passing
    the runtime is what lets the second collection skip the glob.
    """

    def test_one_collection_costs_one_scan_and_the_next_costs_none(self) -> None:
        now = time.time()
        with tempfile.TemporaryDirectory() as tmp:
            projects = Path(tmp) / "projects"
            project = projects / "-w-proj"
            project.mkdir(parents=True)
            transcript = project / "abcd1234-3456-7890-abcd-ef1234567890.jsonl"
            transcript.write_text("{}\n", encoding="utf-8")
            sess_dir = project / "abcd1234-3456-7890-abcd-ef1234567890"
            (sess_dir / "subagents").mkdir(parents=True)
            (sess_dir / "subagents" / "agent-a.jsonl").write_text("{}\n", encoding="utf-8")
            real_scandir = os.scandir
            scans: list[str] = []

            def counting(path: Any = ".") -> Any:
                if path == str(sess_dir / "subagents"):
                    scans.append(path)
                return real_scandir(path)

            with (
                store_patch(PROJECTS_DIR=str(projects)),
                store_patch(TASKS_DIR=str(Path(tmp) / "tasks")),
                mock.patch.object(os, "scandir", side_effect=counting),
            ):
                first = collect_claude(now, 24, False)
                after_one = len(scans)
                second = collect_claude(now, 24, False)

        self.assertEqual(1, len(first), "fixture must produce exactly one session")
        self.assertEqual(1, len(second))
        self.assertEqual(
            1,
            after_one,
            f"one collection should list the subagent tree once, listed: {scans}",
        )
        self.assertEqual(after_one, len(scans), "an unchanged tree was listed again")

    def test_a_warm_refresh_reuses_worker_listings_past_the_metadata_cache_limit(self) -> None:
        now = 1_700_000_000.0
        old = now - 30 * 3600
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "projects" / "sample"
            project.mkdir(parents=True)
            workers = []
            for index in range(12):
                sid = f"{index:08x}-0000-0000-0000-000000000000"
                transcript = project / f"{sid}.jsonl"
                transcript.write_text(
                    json.dumps(
                        {
                            "type": "user",
                            "sessionId": sid,
                            "timestamp": datetime.fromtimestamp(old, UTC).isoformat(),
                            "message": {"role": "user", "content": "Review this file"},
                        }
                    )
                    + "\n",
                    encoding="utf-8",
                )
                os.utime(transcript, (old, old))
                folder = project / sid / "subagents"
                if index % 2 == 0:
                    folder /= "workflows/run"
                folder.mkdir(parents=True)
                worker = folder / "agent-review.jsonl"
                worker.write_text(
                    json.dumps(
                        {
                            "type": "user",
                            "sessionId": sid,
                            "isSidechain": True,
                            "timestamp": datetime.fromtimestamp(old, UTC).isoformat(),
                            "message": {"role": "user", "content": "Review the tests"},
                        }
                    )
                    + "\n",
                    encoding="utf-8",
                )
                stamp = now if index == 11 else old
                os.utime(worker, (stamp, stamp))
                workers.append(worker)

            with (
                store_patch(PROJECTS_DIR=str(project.parent)),
                config_patch(max_cache_entries=4),
                mock.patch.object(os, "scandir", wraps=os.scandir) as scandir,
            ):
                cold = collect_claude(now, 24, False)
                cold_worker_dirs = {
                    call.args[0]
                    for call in scandir.call_args_list
                    if isinstance(call.args[0], str) and "subagents" in Path(call.args[0]).parts
                }
                scandir.reset_mock()
                os.utime(workers[0], (now + 5, now + 5))
                warm = collect_claude(now + 5, 24, False)
                warm_worker_dirs = {
                    call.args[0]
                    for call in scandir.call_args_list
                    if isinstance(call.args[0], str) and "subagents" in Path(call.args[0]).parts
                }

        self.assertEqual(["0000000b"], [row["sid"] for row in cold])
        self.assertEqual(
            {"00000000": now + 5, "0000000b": now},
            {row["sid"]: row["last_activity"] for row in warm},
        )
        self.assertTrue(cold_worker_dirs)
        self.assertEqual(set(), cold_worker_dirs & warm_worker_dirs)


class OwnActivityTest(RuntimeTestCase):
    """`own_activity` is the session's own transcript and nothing below it.

    `last_activity` folds in every subagent and task write on purpose, so a
    parent parked on a long workflow does not age out of the window. That makes
    it useless for the one question the overlay reducer asks: has the human
    answered, or is a background agent simply writing while the prompt is still
    open (DRC-4097). The two fields must come apart here, or the reducer's guard
    is reading the subtree under another name.
    """

    def _store(self, root: Path, *, parent_at: float, agent_at: float) -> Path:
        projects = root / "projects"
        project = projects / "-w-proj"
        project.mkdir(parents=True)
        parent = project / "12345678-1111-2222-3333-444444444444.jsonl"
        parent.write_text(
            json.dumps(
                {
                    "type": "assistant",
                    "timestamp": datetime.fromtimestamp(parent_at, UTC).isoformat(),
                    "message": {"content": []},
                }
            )
            + "\n"
        )
        os.utime(parent, (parent_at, parent_at))
        agent = project / "99999999-1111-2222-3333-444444444444.jsonl"
        agent.write_text(
            json.dumps(
                {
                    "type": "user",
                    "agentName": "reviewer",
                    "teamName": "session-12345678",
                    "timestamp": datetime.fromtimestamp(agent_at, UTC).isoformat(),
                    "message": {"content": "x"},
                }
            )
            + "\n"
        )
        os.utime(agent, (agent_at, agent_at))
        return projects

    def test_a_fresh_subagent_moves_last_activity_and_leaves_own_activity_alone(self) -> None:
        now = time.time()
        with tempfile.TemporaryDirectory() as tmp:
            projects = self._store(Path(tmp), parent_at=now - 600, agent_at=now - 5)
            with (
                store_patch(PROJECTS_DIR=str(projects)),
                store_patch(TASKS_DIR=str(Path(tmp) / "tasks")),
                mock.patch.object(notifications, "notify_mac"),
            ):
                sessions = collect_claude(now, 24, False)

        parent = next(s for s in sessions if s["sid"].startswith("12345678"))
        self.assertAlmostEqual(now - 5, parent["last_activity"], delta=1.0)
        self.assertAlmostEqual(now - 600, parent["own_activity"], delta=1.0)
        self.assertLess(parent["own_activity"], parent["last_activity"])

    def test_own_activity_follows_the_parent_transcript_when_it_is_the_fresher(self) -> None:
        now = time.time()
        with tempfile.TemporaryDirectory() as tmp:
            projects = self._store(Path(tmp), parent_at=now - 5, agent_at=now - 600)
            with (
                store_patch(PROJECTS_DIR=str(projects)),
                store_patch(TASKS_DIR=str(Path(tmp) / "tasks")),
                mock.patch.object(notifications, "notify_mac"),
            ):
                sessions = collect_claude(now, 24, False)

        parent = next(s for s in sessions if s["sid"].startswith("12345678"))
        self.assertAlmostEqual(now - 5, parent["own_activity"], delta=1.0)

    def _store_with_trailing_bookkeeping(
        self, root: Path, *, assistant_at: float, bookkeeping_at: float
    ) -> Path:
        """A parent transcript whose newest record is not the agent speaking."""
        projects = root / "projects"
        project = projects / "-w-proj"
        project.mkdir(parents=True)
        parent = project / "12345678-1111-2222-3333-444444444444.jsonl"
        parent.write_text(
            json.dumps(
                {
                    "type": "assistant",
                    "timestamp": datetime.fromtimestamp(assistant_at, UTC).isoformat(),
                    "message": {"content": []},
                }
            )
            + "\n"
            + json.dumps(
                {
                    "type": "queue-operation",
                    "timestamp": datetime.fromtimestamp(bookkeeping_at, UTC).isoformat(),
                }
            )
            + "\n"
        )
        os.utime(parent, (bookkeeping_at, bookkeeping_at))
        return projects

    def test_a_bookkeeping_write_does_not_move_own_activity(self) -> None:
        """Only the agent speaking moves `own_activity`, not any write at all.

        A background task completing appends `queue-operation` and `attachment`
        records to the *parent* transcript while a question is still open on
        screen. Those are not the human answering, but they move the file's
        mtime, and the reducer's wait guard reads `own_activity` as "the agent
        resumed, so the wait is over". Keyed on mtime, one background task
        completing retired a live gate for the whole rest of its life — the
        session read `working` while it sat blocked, and `Needs you` said 0.
        """
        now = time.time()
        with tempfile.TemporaryDirectory() as tmp:
            projects = self._store_with_trailing_bookkeeping(
                Path(tmp), assistant_at=now - 600, bookkeeping_at=now - 5
            )
            with (
                store_patch(PROJECTS_DIR=str(projects)),
                store_patch(TASKS_DIR=str(Path(tmp) / "tasks")),
                mock.patch.object(notifications, "notify_mac"),
            ):
                sessions = collect_claude(now, 24, False)

        parent = next(s for s in sessions if s["sid"].startswith("12345678"))
        self.assertAlmostEqual(now - 600, parent["own_activity"], delta=1.0)


class IdleSessionTailTest(RuntimeTestCase):
    """A parked Claude Code session keeps appending records with no timestamp.

    Claude Code 2.1.34x writes `mode`, `permission-mode`, `atis-latch`,
    `ai-title` and `last-prompt` to an open session nobody is using. Those writes
    moved the file's mtime, which read as 90 seconds of "working" against a turn
    clock still running from a prompt weeks old, and moved "Last active" to now.
    """

    DAY = 86400

    @staticmethod
    def _stamp(at: float) -> str:
        return datetime.fromtimestamp(at, UTC).isoformat()

    def _collect(self, lines: list[str], *, mtime: float, now: float, **kw: Any) -> dict[str, Any]:
        """Collect the one session the lines make up, written with this mtime."""
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "projects" / "-w-proj"
            project.mkdir(parents=True)
            path = project / "12345678-1111-2222-3333-444444444444.jsonl"
            body = "".join(line + "\n" for line in lines)
            if kw.get("partial"):
                body += kw["partial"]
            path.write_text(body)
            os.utime(path, (mtime, mtime))
            with (
                store_patch(PROJECTS_DIR=str(project.parent)),
                store_patch(TASKS_DIR=str(Path(tmp) / "tasks")),
                mock.patch.object(notifications, "notify_mac"),
            ):
                sessions = collect_claude(now, 24, False)
        return next(s for s in sessions if s["sid"].startswith("12345678"))

    def _finished_turn(self, now: float) -> tuple[list[str], float]:
        start = now - 30 * self.DAY
        records_ = [
            {"type": "user", "timestamp": self._stamp(start), "message": {"content": "go"}},
            {
                "type": "assistant",
                "timestamp": self._stamp(start + 60),
                "message": {
                    "content": [{"type": "text", "text": "done"}],
                    "stop_reason": "end_turn",
                },
            },
            {
                "type": "system",
                "subtype": "turn_duration",
                "isSidechain": False,
                "isMeta": False,
                "timestamp": self._stamp(start + 61),
                "durationMs": 61000,
                "messageCount": 2,
            },
        ]
        return [json.dumps(r) for r in records_], start + 61

    @staticmethod
    def _bookkeeping(*kinds: str) -> list[str]:
        return [json.dumps({"type": kind, "sessionId": "s"}) for kind in kinds]

    IDLE = ("mode", "permission-mode", "atis-latch", "ai-title", "last-prompt")

    def test_idle_bookkeeping_writes_leave_a_parked_session_idle_with_its_real_last_activity(
        self,
    ) -> None:
        now = time.time()
        lines, finished = self._finished_turn(now)
        row = self._collect(lines + self._bookkeeping(*self.IDLE), mtime=now - 5, now=now)
        self.assertEqual("idle", row["state"])
        self.assertIsNone(row["turn"])
        self.assertAlmostEqual(finished, row["last_activity"], delta=0.5)
        # Own activity is the agent's last message, one second before the turn
        # end; a delta of 1.0 here sat on float rounding and failed in CI.
        self.assertAlmostEqual(finished - 1, row["own_activity"], delta=0.5)

    def test_a_live_turn_is_still_working_when_bookkeeping_follows_it(self) -> None:
        now = time.time()
        lines = [
            json.dumps(
                {"type": "user", "timestamp": self._stamp(now - 40), "message": {"content": "go"}}
            ),
            json.dumps(
                {
                    "type": "assistant",
                    "timestamp": self._stamp(now - 10),
                    "message": {"content": []},
                }
            ),
        ]
        row = self._collect(
            lines + self._bookkeeping("mode", "ai-title"),
            mtime=now - 2,
            now=now,
        )
        self.assertEqual("working", row["state"])
        self.assertIsNotNone(row["turn"])

    def test_a_live_turn_reports_its_last_record_as_last_active_when_bookkeeping_follows_it(
        self,
    ) -> None:
        now = time.time()
        lines = [
            json.dumps(
                {"type": "user", "timestamp": self._stamp(now - 40), "message": {"content": "go"}}
            ),
            json.dumps(
                {
                    "type": "assistant",
                    "timestamp": self._stamp(now - 10),
                    "message": {"content": []},
                }
            ),
        ]
        row = self._collect(
            lines + self._bookkeeping("mode", "ai-title"),
            mtime=now - 2,
            now=now,
        )
        self.assertAlmostEqual(now - 10, row["last_activity"], delta=1.0)

    def test_a_session_nobody_prompted_keeps_its_file_time_as_last_active(self) -> None:
        now = time.time()
        row = self._collect(self._bookkeeping("mode", "permission-mode"), mtime=now - 5, now=now)
        self.assertGreater(row["last_activity"], 0)
        self.assertAlmostEqual(now - 5, row["last_activity"], delta=1.0)

    def test_an_agent_that_gives_up_after_failing_still_shows_the_failures_in_a_row(
        self,
    ) -> None:
        now = time.time()
        at = now - 600
        records_: list[dict[str, Any]] = [
            {"type": "user", "timestamp": self._stamp(at), "message": {"content": "fix the build"}}
        ]
        for i in range(4):
            at += 5
            records_.append(
                {
                    "type": "assistant",
                    "timestamp": self._stamp(at),
                    "message": {
                        "content": [
                            {"type": "tool_use", "id": f"tu{i}", "name": "Bash", "input": {}}
                        ]
                    },
                }
            )
            at += 1
            records_.append(
                {
                    "type": "user",
                    "timestamp": self._stamp(at),
                    "message": {
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": f"tu{i}",
                                "is_error": True,
                                "content": "boom",
                            }
                        ]
                    },
                }
            )
        at += 5
        records_.append(
            {
                "type": "assistant",
                "timestamp": self._stamp(at),
                "message": {
                    "content": [{"type": "text", "text": "I could not fix it."}],
                    "stop_reason": "end_turn",
                },
            }
        )
        records_.append(
            {
                "type": "system",
                "subtype": "turn_duration",
                "isSidechain": False,
                "isMeta": False,
                "timestamp": self._stamp(at + 1),
                "durationMs": 1000,
                "messageCount": 9,
            }
        )
        row = self._collect([json.dumps(r) for r in records_], mtime=at + 1, now=now)
        self.assertEqual(4, row["loop"]["errors"])
        self.assertEqual("Bash", row["loop"]["tool"])

    def test_request_records_after_a_finished_turn_still_count_as_activity(self) -> None:
        for kind in ("api-request-blob", "api-request-route", "a-type-nobody-has-seen"):
            with self.subTest(kind=kind):
                now = time.time()
                lines, _ = self._finished_turn(now)
                row = self._collect(
                    lines + self._bookkeeping("mode", kind),
                    mtime=now - 5,
                    now=now,
                )
                self.assertEqual("working", row["state"])
                self.assertAlmostEqual(now - 5, row["last_activity"], delta=1.0)

    def test_an_unterminated_last_line_still_counts_as_activity(self) -> None:
        now = time.time()
        lines, _ = self._finished_turn(now)
        row = self._collect(
            lines + self._bookkeeping("mode"),
            mtime=now - 5,
            now=now,
            partial='{"type": "ai-ti',
        )
        self.assertEqual("working", row["state"])
        self.assertAlmostEqual(now - 5, row["last_activity"], delta=1.0)

    def test_a_prompt_after_a_finished_turn_starts_a_new_turn(self) -> None:
        now = time.time()
        lines, _ = self._finished_turn(now)
        lines.append(
            json.dumps(
                {
                    "type": "user",
                    "timestamp": self._stamp(now - 20),
                    "message": {"content": "again"},
                }
            )
        )
        row = self._collect(lines, mtime=now - 3, now=now)
        self.assertEqual("working", row["state"])
        self.assertIsNotNone(row["turn"])


class LastConversationTest(unittest.TestCase):
    """`last_conversation_ts` reads conversation records alone (DRC-4770).

    The stop guard reads it, so every record type Claude Code appends while a
    session sits parked has to be invisible to it, while a tool result (a
    `user` record) is not.
    """

    def _info(self, rows: list[dict[str, Any]]) -> dict[str, Any]:
        with tempfile.TemporaryDirectory() as tmp:
            transcript = Path(tmp) / "session.jsonl"
            transcript.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
            config, state = runtime()
            return claude_data.analyze_transcript(config, state, str(transcript))

    def test_bookkeeping_records_after_the_turn_do_not_move_it(self) -> None:
        info = self._info(
            [
                {"type": "user", "timestamp": "2026-01-01T00:00:00Z", "message": {"content": "go"}},
                {
                    "type": "assistant",
                    "timestamp": "2026-01-01T00:00:05Z",
                    "message": {"content": []},
                },
                {"type": "system", "subtype": "away_summary", "timestamp": "2026-01-01T00:03:00Z"},
                {"type": "attachment", "timestamp": "2026-01-01T00:03:01Z"},
                {"type": "queue-operation", "timestamp": "2026-01-01T00:03:02Z"},
                {"type": "last-prompt", "lastPrompt": "go", "timestamp": "2026-01-01T00:03:03Z"},
            ]
        )
        self.assertEqual(records.parse_ts("2026-01-01T00:00:05Z"), info["last_conversation_ts"])
        self.assertEqual(records.parse_ts("2026-01-01T00:03:03Z"), info["last_event_ts"])

    def test_a_tool_result_is_conversation(self) -> None:
        info = self._info(
            [
                {
                    "type": "assistant",
                    "timestamp": "2026-01-01T00:00:05Z",
                    "message": {"content": []},
                },
                {
                    "type": "user",
                    "timestamp": "2026-01-01T00:00:09Z",
                    "message": {"content": [{"type": "tool_result", "tool_use_id": "t"}]},
                },
            ]
        )
        self.assertEqual(records.parse_ts("2026-01-01T00:00:09Z"), info["last_conversation_ts"])

    def test_a_tail_with_no_conversation_reports_zero(self) -> None:
        info = self._info([{"type": "system", "timestamp": "2026-01-01T00:03:00Z"}])
        self.assertEqual(0, info["last_conversation_ts"])


class InputSummaryTest(unittest.TestCase):
    """What an open gate is asking, reduced to one bounded line. DRC-4015."""

    @staticmethod
    def _block(name: str, payload: Any) -> dict[str, Any]:
        return {"type": "tool_use", "id": "q-1", "name": name, "input": payload}

    def test_a_question_is_summarised_as_the_question(self) -> None:
        summary = claude_data.input_summary(
            self._block(
                "AskUserQuestion",
                {"questions": [{"header": "Auth", "question": "Which auth method?"}]},
            ),
            limit=160,
        )
        self.assertEqual("Which auth method?", summary)

    def test_several_questions_name_the_first_and_count_the_rest(self) -> None:
        summary = claude_data.input_summary(
            self._block(
                "AskUserQuestion",
                {"questions": [{"question": "Which one?"}, {"question": "And then?"}]},
            ),
            limit=160,
        )
        self.assertEqual("Which one? (+1 more)", summary)

    def test_a_plan_is_reduced_to_its_first_line(self) -> None:
        # Option B of three: a plan runs to thousands of words, and its first
        # line is its title in practice. A row is not where a document goes.
        plan = "# Rewrite the collector\n\nStep one, do the thing.\n" + ("x" * 5_000)
        summary = claude_data.input_summary(self._block("ExitPlanMode", {"plan": plan}), limit=160)
        self.assertEqual("Rewrite the collector", summary)

    def test_a_plan_that_opens_with_furniture_skips_to_the_line_that_names_it(self) -> None:
        # A plan can open with a blank line, a fence or a bullet, and none of
        # those name it. "```, waiting 2m" is a worse row than the tool's name.
        for opening in ("\n\n# Real title\nbody", "```\nReal title\nbody", "- Real title\nbody"):
            with self.subTest(opening=opening.split("\n")[0] or "(blank)"):
                summary = claude_data.input_summary(
                    self._block("ExitPlanMode", {"plan": opening}), limit=160
                )
                self.assertEqual("Real title", summary)

    def test_every_summary_is_capped(self) -> None:
        long_question = "y" * 400
        for block in (
            self._block("AskUserQuestion", {"questions": [{"question": long_question}]}),
            self._block("ExitPlanMode", {"plan": long_question}),
        ):
            self.assertEqual(40, len(claude_data.input_summary(block, limit=40)))

    def test_control_characters_do_not_reach_a_row(self) -> None:
        # A transcript is a file Compass does not write, and this text lands in
        # the DOM.
        summary = claude_data.input_summary(
            self._block("AskUserQuestion", {"questions": [{"question": "we\x00ird\nthing"}]}),
            limit=160,
        )
        self.assertNotIn("\x00", summary)
        self.assertNotIn("\n", summary)

    def test_a_shape_that_is_not_there_summarises_to_nothing(self) -> None:
        # The record reaches disk on no schedule and its shape is Claude Code's
        # rather than something this repo pins, so absent has to be ordinary.
        payloads: list[dict[str, Any]] = [
            {},
            {"questions": []},
            {"questions": "not a list"},
            {"plan": None},
        ]
        for payload in payloads:
            for name in ("AskUserQuestion", "ExitPlanMode"):
                self.assertEqual(
                    "", claude_data.input_summary(self._block(name, payload), limit=160)
                )

    def test_a_pending_question_carries_its_text_through_the_transcript_read(self) -> None:
        record = {
            "type": "assistant",
            "timestamp": "2026-01-01T00:00:00+00:00",
            "message": {
                "role": "assistant",
                "content": [
                    self._block(
                        "AskUserQuestion", {"questions": [{"question": "Force push to main?"}]}
                    )
                ],
            },
        }
        with tempfile.TemporaryDirectory() as tmp:
            transcript = Path(tmp) / "session.jsonl"
            transcript.write_text(json.dumps(record) + "\n")
            config, state = runtime()
            info = claude_data.analyze_transcript(config, state, str(transcript))
        self.assertEqual("Force push to main?", info["pending_input_tool"]["asks"])


class QuestionOnTheRowTest(RuntimeTestCase):
    """The seam between the parse and the row, which nothing else covers."""

    def _row(self, tmp: str, payload: Any) -> dict[str, Any]:
        projects = Path(tmp) / "projects"
        project = projects / "-w-proj"
        project.mkdir(parents=True)
        transcript = project / "abcdef12-0000-0000-0000-000000000000.jsonl"
        transcript.write_text(
            json.dumps(
                {
                    "type": "assistant",
                    "timestamp": datetime.fromtimestamp(time.time() - 120, UTC).isoformat(),
                    "message": {
                        "role": "assistant",
                        "content": [
                            {
                                "type": "tool_use",
                                "id": "q-1",
                                "name": "AskUserQuestion",
                                "input": payload,
                            }
                        ],
                    },
                }
            )
            + "\n"
        )
        with (
            store_patch(PROJECTS_DIR=str(projects)),
            store_patch(TASKS_DIR=str(projects / "tasks")),
        ):
            sessions = collect()["sessions"]
        return next(s for s in sessions if s["sid"].startswith("abcdef12"))

    def test_the_question_reaches_the_row(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            row = self._row(tmp, {"questions": [{"question": "Force push to main?"}]})
        self.assertEqual("needs_input", row["state"])
        self.assertTrue(
            row["state_detail"].startswith("Force push to main?, waiting"),
            row["state_detail"],
        )

    def test_a_record_carrying_no_question_keeps_the_old_wording(self) -> None:
        # The record reaches disk on no schedule and its shape is Claude Code's,
        # so absent has to read as ordinary rather than as an empty row.
        with tempfile.TemporaryDirectory() as tmp:
            row = self._row(tmp, {})
        self.assertEqual("needs_input", row["state"])
        self.assertTrue(
            row["state_detail"].startswith("open question (AskUserQuestion), waiting"),
            row["state_detail"],
        )


class ClaudeInstructionTest(unittest.TestCase):
    """The line beneath a Claude session title: what it is doing NOW.

    Line 1 is the `ai-title`, which is generated once from the opening prompt and
    never refreshed — 424 of the 425 transcripts carrying two or more of those
    records carry one distinct value — so on a long session it names finished
    work. These fixtures pin the second line that says otherwise.
    """

    @staticmethod
    def _at(offset: float) -> str:
        return (
            datetime.fromtimestamp(1_780_000_000 + offset, UTC).strftime("%Y-%m-%dT%H:%M:%S")
            + ".000Z"
        )

    @classmethod
    def _prompt(cls, offset: float, text: str, **extra: Any) -> dict[str, Any]:
        return {
            "type": "user",
            "timestamp": cls._at(offset),
            "message": {"role": "user", "content": text},
            **extra,
        }

    def read(self, *entries: dict[str, Any]) -> dict[str, Any] | None:
        config, state = make_runtime()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "abcdef12-0000-0000-0000-000000000000.jsonl"
            path.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
            return claude_data.session_instruction(config, state, str(path))

    def test_the_newest_real_prompt_is_the_line_and_the_opener_is_not(self) -> None:
        # Anchor A from DRC-4266, the strictest of the four readings: the NEWEST
        # real prompt. On the 204-session cohort the title is off-subject against
        # it on 112 of 152 decidable sessions (73.7%), which is exactly the gap
        # this line closes.
        line = self.read(
            self._prompt(0, "Improve the write wall repository discoverability"),
            self._prompt(60, "Now reconcile the harness registry with the docs"),
        )

        assert line is not None
        self.assertEqual("asked", line["label"])
        self.assertEqual("Now reconcile the harness registry with the docs", line["text"])
        self.assertEqual(records.parse_ts(self._at(60)), line["at"])

    def test_a_bare_continuation_falls_back_to_a_labelled_older_prompt(self) -> None:
        # 60 of the 204 cohort (29.4%) have a newest real prompt of six words or
        # fewer. "proceed" published as the current instruction is true and
        # useless; the older line is labelled so it cannot pass for the newest.
        line = self.read(
            self._prompt(0, "Reconcile the harness registry with the docs"),
            self._prompt(60, "proceed"),
        )

        assert line is not None
        self.assertEqual("earlier", line["label"])
        self.assertEqual("Reconcile the harness registry with the docs", line["text"])
        self.assertEqual(records.parse_ts(self._at(0)), line["at"])

    def test_an_injected_shape_is_not_an_instruction(self) -> None:
        # Tag rejection alone is not enough: after it, 306 of 2,868 files (10.7%)
        # still have a newest "prompt" that is not an instruction, and the
        # dominant contaminants — the compaction preamble and the interrupt
        # notice — carry no XML wrapper at all.
        for text in (
            "<task-notification>agent finished</task-notification>",
            "This session is being continued from a previous conversation",
            "[Request interrupted by user]",
            "Another Claude session sent a message: hello",
            "Analyze this conversation and determine the next step",
            "Warmup",
        ):
            with self.subTest(text=text):
                line = self.read(
                    self._prompt(0, "Reconcile the harness registry with the docs"),
                    self._prompt(60, text),
                )

                assert line is not None
                self.assertEqual("Reconcile the harness registry with the docs", line["text"])
                self.assertEqual("asked", line["label"])

    def test_nothing_is_published_when_no_real_prompt_exists(self) -> None:
        self.assertIsNone(
            self.read(
                self._prompt(0, "<task-notification>done</task-notification>"),
                self._prompt(60, "[Request interrupted by user]"),
            )
        )
        self.assertIsNone(self.read())

    def test_a_compaction_boundary_stops_an_older_prompt_being_quoted(self) -> None:
        # Behind the boundary is context the session no longer holds.
        line = self.read(
            self._prompt(0, "Reconcile the harness registry with the docs"),
            self._prompt(30, "compaction summary", isCompactSummary=True),
            self._prompt(60, "proceed"),
        )

        self.assertIsNone(line)

    def test_a_prompt_newer_than_the_boundary_still_reads(self) -> None:
        # The boundary only blocks what is BEHIND it. A compacted session that
        # has since been given real work must still show that work.
        line = self.read(
            self._prompt(0, "Old work from before the compaction"),
            self._prompt(30, "compaction summary", isCompactSummary=True),
            self._prompt(60, "Reconcile the harness registry with the docs"),
        )

        assert line is not None
        self.assertEqual("Reconcile the harness registry with the docs", line["text"])

    def test_a_slash_command_renders_as_the_command_it_was(self) -> None:
        # `prompt_title` already owns this rendering, and routing through it is
        # why line 2 grows no tag-stripping code of its own.
        line = self.read(
            self._prompt(
                0,
                "<command-message>burndown is running</command-message>"
                "<command-name>/burndown</command-name>"
                "<command-args>DRC-4266 and the board</command-args>",
            )
        )

        assert line is not None
        self.assertEqual("asked", line["label"])
        self.assertEqual("/burndown DRC-4266 and the board", line["text"])

    def test_a_bare_slash_command_is_an_instruction_and_not_a_continuation(self) -> None:
        # The word count is the wrong instrument for the one prompt shape that is
        # already explicit: `/release` renders to two words and means a whole
        # workflow. Counting it as a continuation buries what the operator
        # deliberately invoked and shows an older line in its place.
        line = self.read(
            self._prompt(0, "Reconcile the harness registry with the docs"),
            self._prompt(
                60,
                "<command-message>release</command-message>\n<command-name>/release</command-name>",
            ),
        )

        assert line is not None
        self.assertEqual("asked", line["label"])
        self.assertEqual("/release", line["text"])

    def test_a_short_opener_over_a_real_body_is_not_a_continuation(self) -> None:
        # The word count belongs on the BODY, not on `prompt_title`'s line 1.
        # Counting line 1 called 97 of 2,066 local newest prompts bare when the
        # operator had written an instruction, and quoted an older prompt in
        # place of the one they had just sent.
        line = self.read(
            self._prompt(0, "Reconcile the harness registry with the docs"),
            self._prompt(
                60,
                "a backend python test is failing:\n\n"
                "tests/test_quota.py::test_receipt_floor times out on the socket read.\n"
                "Reproduce it, find the cause, and fix it without touching config.py.",
            ),
        )

        assert line is not None
        self.assertEqual("asked", line["label"])
        self.assertTrue(line["text"].startswith("a backend python test is failing:"))

    def test_a_prompt_that_is_mostly_a_pasted_url_is_not_a_continuation(self) -> None:
        # The other half of the same defect, and a one-LINE case, so it is the
        # 140-character clip doing the damage rather than a line break.
        # `shorten_paths` deliberately leaves a URL whole — the repo and issue
        # number in it are the informative part — so a long one eats the whole
        # title budget. The word-count approach would have misclassified the
        # rendered line as a continuation (5 words), but the vocabulary approach
        # correctly identifies it as NOT a continuation (tokens like "open",
        # "reconcile", "every" are not in the continuation vocabulary).
        #
        # What matters is that the FULL prompt still results in "asked" because
        # it contains real work ("reconcile every harness row..."), which the
        # states_work check correctly identifies.
        url = (
            "https://app.notion.com/p/infuseai/The-overview-of-all-your-agents"
            "-work-in-your-head-3b279451d357816e9f2bc7d1a4e0"
        )
        prompt = (
            f"Open {url} and reconcile every harness row in the registry against "
            "what the collectors actually publish, then write up the drift you find."
        )
        probe_config, _probe_state = make_runtime()
        rendered = prompt_words.prompt_title(
            probe_config, prompt, harness_prompts.INSTRUCTION_CAP_CHARS
        )
        assert rendered is not None
        # The rendered text contains tokens like "open", "reconcile", "every" that
        # are not in the continuation vocabulary, so it's NOT classified as a bare
        # continuation. This is more accurate than the old word-count approach.
        self.assertFalse(harness_prompts.bare_continuation(rendered), rendered)

        line = self.read(
            self._prompt(0, "Reconcile the harness registry with the docs"),
            self._prompt(60, prompt),
        )

        assert line is not None
        self.assertEqual("asked", line["label"])
        self.assertTrue(line["text"].startswith("Open "), line["text"])

    def test_a_bare_harness_control_is_refused_and_leaves_the_line_beneath_it(self) -> None:
        # 202 of 1,906 published lines on the local Claude corpus were a bare
        # `/clear`, `/login`, `/plugin` or `/mcp` sitting in the labelled slot,
        # indistinguishable from an instruction. Refusing one leaves the real
        # instruction beneath it standing rather than erasing it — the same
        # behaviour `observer.py` ships for the goal slot (DRC-4265).
        for control in ("/clear", "/login", "/mcp", "/plugin", "/reload-plugins"):
            with self.subTest(control=control):
                line = self.read(
                    self._prompt(0, "Reconcile the harness registry with the docs"),
                    self._prompt(60, f"<command-name>{control}</command-name>"),
                )

                assert line is not None
                self.assertEqual("earlier", line["label"])
                self.assertEqual("Reconcile the harness registry with the docs", line["text"])

    def test_a_bare_skill_invocation_is_the_operators_intent_and_survives(self) -> None:
        # The carve-out #222 measured and this must not undo. The structural rule
        # "a bare command carries no arguments, so it carries no goal" was checked
        # against the same corpus and is wrong: a skill invoked with no arguments
        # is exactly what the operator asked for. Only the measured control names
        # are refused. `/compass:compass` was the third example until 2026-11-05:
        # Compass's own command asks Compass, so the line reads past it
        # (`test_compass_skill_action`).
        for skill in ("/create-pr", "/security-review"):
            with self.subTest(skill=skill):
                line = self.read(
                    self._prompt(0, "Reconcile the harness registry with the docs"),
                    # The recorded shape: a prompt command opens with `<command-message>`.
                    self._prompt(
                        60,
                        f"<command-message>{skill[1:]}</command-message>\n"
                        f"<command-name>{skill}</command-name>",
                    ),
                )

                assert line is not None
                self.assertEqual("asked", line["label"])
                self.assertEqual(skill, line["text"])

    def test_a_local_command_carrying_arguments_is_still_a_control(self) -> None:
        # Reversed by the owner's ruling on DRC-4764, 2026-10-01. This once
        # asserted that `/model opus for the rest` publishes, because the bare-token
        # shape never matches a rendered `/name args`. But a record opening with
        # `<command-name>` is a local command the harness ran itself, with
        # arguments or none: `/compact keep notes` was published as work that way.
        # No `/model` record in the local store carried arguments (0 of 40).
        line = self.read(
            self._prompt(0, "Reconcile the harness registry with the docs"),
            self._prompt(
                60,
                "<command-name>/model</command-name><command-args>opus for the rest</command-args>",
            ),
        )

        assert line is not None
        self.assertEqual("earlier", line["label"])
        self.assertEqual("Reconcile the harness registry with the docs", line["text"])

    def test_the_prompt_is_found_behind_a_bounded_tail(self) -> None:
        # The newest real prompt sits a median 40 KB from EOF but p95 650 KB, so
        # a tail read is not a substitute for the backward walk.
        config, state = make_runtime()
        entries = [self._prompt(0, "Reconcile the harness registry with the docs")]
        entries += [
            {"type": "assistant", "timestamp": self._at(1), "message": {"content": "z" * 900}}
            for _ in range(700)
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "abcdef12-0000-0000-0000-000000000000.jsonl"
            path.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
            blob = path.read_bytes()
            self.assertNotIn(b"Reconcile the harness", blob[-config.tail_bytes :])
            line = claude_data.session_instruction(config, state, str(path))

        assert line is not None
        self.assertEqual("Reconcile the harness registry with the docs", line["text"])

    def test_a_malformed_transcript_reads_as_nothing_rather_than_raising(self) -> None:
        hostile: list[Any] = [5, "str", [1, 2], {"k": "v"}, None, True]
        for value in hostile:
            with self.subTest(value=repr(value)):
                self.read({"type": "user", "message": value, "timestamp": value})

    def test_a_missing_file_reads_as_nothing(self) -> None:
        config, state = make_runtime()

        self.assertIsNone(
            claude_data.session_instruction(config, state, "/nonexistent/transcript.jsonl")
        )


class ClaudeTitleBoundTest(unittest.TestCase):
    def test_the_generated_title_is_bounded_and_scrubbed_like_every_vendor_string(self) -> None:
        # It reached the payload with no cap and no scrub, the only untrusted
        # vendor string in the runtime that did. Measured harmless on the local
        # corpus, which is why this is hardening rather than a fix — but a row
        # that renders a bidi override says something it does not say.
        config, state = make_runtime()
        hostile = "Improve\u202e the\x07 write wall " + "z" * 300
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "abcdef12-0000-0000-0000-000000000000.jsonl"
            path.write_text(
                json.dumps({"type": "ai-title", "aiTitle": hostile}) + "\n", encoding="utf-8"
            )
            title = claude_data.session_title(config, state, str(path))

        assert title is not None
        self.assertLessEqual(len(title), harness_prompts.PROMPT_TITLE_CAP_CHARS)
        self.assertNotIn("\u202e", title)
        self.assertNotIn("\x07", title)


class ClaudeTitleFallbackTest(unittest.TestCase):
    """The prompt fallback names a session by what the reader typed, never by harness text.

    Measured on Claude Code 2.1.337: a session whose task arrived as a cross-session message (an
    `isMeta` record) had a background task's completion notice as its first non-meta user record,
    and its title read `a8873d1f977576f7d`, the notice's task ID.
    """

    @staticmethod
    def notification(task_id: str) -> dict[str, Any]:
        # The shape of a finished background task's notice: a plain user record, no `isMeta`.
        body = (
            f"<task-notification>\n<task-id>{task_id}</task-id>\n"
            "<tool-use-id>toolu_0</tool-use-id>\n<output-file>/tmp/out</output-file>\n"
            "<status>completed</status>\n</task-notification>"
        )
        return {
            "type": "user",
            "origin": {"kind": "task-notification", "producer": "session-task", "runId": "r"},
            "message": {"role": "user", "content": body},
        }

    @staticmethod
    def typed(text: str) -> dict[str, Any]:
        return {"type": "user", "message": {"role": "user", "content": text}}

    def title(self, rows: list[dict[str, Any]]) -> str | None:
        config, state = make_runtime()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "abcdef12-0000-0000-0000-000000000000.jsonl"
            path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            return claude_data.session_title(config, state, str(path))

    def test_a_task_notification_does_not_name_the_session(self) -> None:
        peer = {
            "type": "user",
            "isMeta": True,
            "origin": {"kind": "peer"},
            "message": {
                "content": "Another Claude session sent a message:\n<cross-session-message>"
            },
        }
        self.assertIsNone(
            self.title([peer, self.notification("a8873d1f977576f7d")]),
        )

    def test_the_reader_s_next_prompt_names_the_session(self) -> None:
        rows = [self.notification("a8873d1f977576f7d"), self.typed("Fix the flaky upload test")]
        self.assertEqual("Fix the flaky upload test", self.title(rows))

    def test_other_harness_text_does_not_name_the_session_either(self) -> None:
        # The same rule the first-prompt and instruction readers apply (`harness_prompts.injected_prompt`).
        rows = [self.typed("Stop hook feedback:\nkeep going"), self.typed("Ship the release notes")]
        self.assertEqual("Ship the release notes", self.title(rows))

    def test_a_teammate_s_instruction_still_names_the_worker(self) -> None:
        # Not the reader's intent, but it is what the worker was dispatched to do, and
        # `prompt_words.prompt_title` strips the envelope to name a worker by it.
        opener = '<teammate-message teammate_id="lead">Review the auth module</teammate-message>'
        self.assertEqual("Review the auth module", self.title([self.typed(opener)]))


class TeamRosterTest(RuntimeTestCase):
    """A member registered in the teams registry that never wrote a transcript.

    The observation behind DRC-4263: three subagents parked on a startup
    permission prompt for 22 minutes, alive in their panes, with no transcript
    between them. Their lead read Working while the operator's message was
    fresh, then Idle, and the project panel then said nothing was going on at
    all. The registry entry is the only thing on disk that knows they exist.
    """

    PARENT = "aaaa1111-0000-0000-0000-000000000000"

    def build(
        self,
        tmp: str,
        members: list[dict[str, Any]],
        *,
        now: float,
        parent_age: float = 600,
    ) -> tuple[Path, Path]:
        proj = Path(tmp) / "projects" / "-Users-test-repo"
        proj.mkdir(parents=True)
        parent_fp = proj / f"{self.PARENT}.jsonl"
        parent_fp.write_text(
            json.dumps(
                {
                    "type": "user",
                    "sessionId": self.PARENT,
                    "timestamp": datetime.fromtimestamp(now - parent_age, UTC).isoformat(),
                    "message": {"role": "user", "content": "build the feature"},
                }
            )
            + "\n"
        )
        os.utime(parent_fp, (now - parent_age, now - parent_age))
        teams = Path(tmp) / "teams" / f"session-{self.PARENT[:8]}"
        teams.mkdir(parents=True)
        (teams / "config.json").write_text(
            json.dumps(
                {
                    "name": f"session-{self.PARENT[:8]}",
                    "leadSessionId": self.PARENT,
                    "members": [
                        {
                            "agentId": f"team-lead@session-{self.PARENT[:8]}",
                            "name": "team-lead",
                            "backendType": "in-process",
                        },
                        *members,
                    ],
                }
            )
        )
        return proj, Path(tmp) / "teams"

    def member(self, name: str, joined_ms: float) -> dict[str, Any]:
        # `int`, and it is load-bearing rather than tidiness (DRC-4332). Callers
        # write `(now - 300) * 1000`, and `claude.py` reads that back with
        # `joined / 1000`. That round trip is lossy at epoch magnitudes -- one
        # ULP of a float near 1.7e9 is about 0.24 microseconds -- so for 1.17%
        # of wall-clock values it yields 299.9999997 rather than 300, and
        # `fmt_duration` floors a five-minute wait to "4m".
        #
        # Truncating here is one-directional: `int` rounds the join DOWN, so the
        # measured wait is never SHORTER than the interval the fixture asked
        # for, and the floor cannot slip a minute at any offset. Widening the
        # fixture off the boundary would have fixed the one assertion; this
        # fixes the shape, which is latent at every exact-minute offset in this
        # file. It is also what a real registry writes: whole milliseconds, not
        # a float.
        #
        # Three unrelated PRs paid for this before anyone reproduced it: the
        # Windows platform test and the Ubuntu coverage job of #256 on
        # 2026-09-02, and the Ubuntu platform test of #267 on 2026-09-05.
        return {
            "agentId": f"{name}@session-{self.PARENT[:8]}",
            "name": name,
            "agentType": "general-purpose",
            "joinedAt": int(joined_ms),
            "backendType": "tmux",
        }

    def collect_one(self, tmp: str, teams: Path, now: float) -> dict[str, Any]:
        with (
            store_patch(PROJECTS_DIR=str(Path(tmp) / "projects")),
            store_patch(TASKS_DIR=str(Path(tmp) / "no-tasks")),
            store_patch(TEAMS_DIR=str(teams)),
        ):
            sessions = collect_claude(now, 24, False)
        self.assertEqual(1, len(sessions))
        return sessions[0]

    def test_a_registered_member_that_never_started_reports_needs_input(self) -> None:
        # The whole defect in one case: two members on the roster, no transcript
        # for either, a lead quiet for ten minutes. Removing the roster read
        # leaves this session idle and unnamed, which is what the dashboard
        # showed.
        now = time.time()
        joined = (now - 1320) * 1000  # 22 minutes ago, in epoch milliseconds
        members = [self.member("evidence-skeptic", joined), self.member("design-skeptic", joined)]
        # Read back from the fixture rather than from `joined`, which is the
        # value BEFORE `member` truncates it to whole milliseconds. Comparing a
        # published number against an intermediate the fixture did not write is
        # how a rounding change reads as a collector defect (DRC-4332).
        written = members[0]["joinedAt"]
        with tempfile.TemporaryDirectory() as tmp:
            _, teams = self.build(tmp, members, now=now)
            session = self.collect_one(tmp, teams, now)

        self.assertEqual("needs_input", session["state"])
        self.assertIn("2 subagents have not started", session["state_detail"])
        self.assertEqual(
            ["design-skeptic", "evidence-skeptic"],
            sorted(agent["name"] for agent in session["subagents"]),
        )
        self.assertEqual(written / 1000, session["blocked_since"])

    def test_one_unstarted_member_is_named_on_the_row(self) -> None:
        # "2 subagents" is not actionable; the name is. A single pending member
        # says which one, and its wait is measured from the join.
        now = time.time()
        with tempfile.TemporaryDirectory() as tmp:
            _, teams = self.build(
                tmp, [self.member("steering-analyst", (now - 300) * 1000)], now=now
            )
            session = self.collect_one(tmp, teams, now)

        self.assertEqual("needs_input", session["state"])
        self.assertEqual("steering-analyst has not started, waiting 5m", session["state_detail"])

    def test_the_wait_label_reads_the_same_at_every_wall_clock_value(self) -> None:
        # The falsifier for DRC-4332, and the reason the fixture truncates.
        #
        # The test above takes ONE reading of `time.time()`, so it exercises one
        # wall-clock fraction out of the whole space and passes on about 98.8%
        # of them. It cannot see the defect it was failing on; only a sweep can.
        # So this drives the production expression -- the fixture's `joinedAt`,
        # the magnitude-scaled conversion in `claude.py`, `age`, and
        # `fmt_duration` -- across a deterministic range of clock values and
        # asserts the label never moves.
        #
        # The sweep is fixed rather than random so a failure is reproducible.
        # Against a float `joinedAt` this range fails at indices 75, 226, 377,
        # 528 and 531, which is what makes it a falsifier rather than a
        # restatement: revert the `int` in `member` and this goes red.
        #
        # Deliberately NOT an end-to-end collect. Six hundred temporary stores
        # would cost more than the whole module does today, and every step
        # between the registry read and the label is shared with the test above,
        # which does run the collector.
        config = cfg()
        for index in range(600):
            now = 1788600000.0 + index * 0.000173
            joined = self.member("steering-analyst", (now - 300) * 1000)["joinedAt"]
            when = joined / 1000 if joined > 1e11 else float(joined)
            label = runtime_sessions.fmt_duration(runtime_sessions.age(config, now, when))
            self.assertEqual("5m", label, f"clock {now!r} (index {index}) read {label}")

    def test_a_member_that_has_written_a_transcript_is_not_pending(self) -> None:
        # The join in its normal form: the child's agentName plus its teamName
        # reassemble the roster's agentId. A member that started is running work
        # and must keep the session Working rather than turn the row red.
        now = time.time()
        iso = datetime.fromtimestamp(now - 5, UTC).isoformat()
        child_id = "bbbb2222-0000-0000-0000-000000000000"
        with tempfile.TemporaryDirectory() as tmp:
            proj, teams = self.build(
                tmp, [self.member("evidence-skeptic", (now - 600) * 1000)], now=now
            )
            (proj / f"{child_id}.jsonl").write_text(
                json.dumps(
                    {
                        "type": "user",
                        "sessionId": child_id,
                        "agentName": "evidence-skeptic",
                        "teamName": f"session-{self.PARENT[:8]}",
                        "timestamp": iso,
                        "message": {"role": "user", "content": "read the evidence"},
                    }
                )
                + "\n"
            )
            session = self.collect_one(tmp, teams, now)

        self.assertEqual("working", session["state"])
        self.assertEqual(["evidence-skeptic"], [a["name"] for a in session["subagents"]])

    def test_a_legacy_hex_member_joins_through_its_own_transcript(self) -> None:
        # Historical members carry a hex agentId and no name at all, and their
        # transcript is agent-<id>.jsonl under the session's subagents/. A join
        # keyed on agentName alone would report every one of them as unstarted.
        now = time.time()
        agent_id = "a1e621a43b4af4fbc"
        with tempfile.TemporaryDirectory() as tmp:
            proj, teams = self.build(
                tmp,
                # Whole milliseconds, for the reason `member` gives above.
                [{"agentId": agent_id, "joinedAt": int((now - 600) * 1000)}],
                now=now,
            )
            subagents = proj / self.PARENT / "subagents"
            subagents.mkdir(parents=True)
            fp = subagents / f"agent-{agent_id}.jsonl"
            fp.write_text(json.dumps({"type": "user", "timestamp": "2026-01-01T00:00:00Z"}) + "\n")
            os.utime(fp, (now - 600, now - 600))
            session = self.collect_one(tmp, teams, now)

        self.assertEqual("idle", session["state"])
        # The member is published as a STARTED agent gone quiet, never as an
        # unstarted one. Asserted on the shape rather than on an empty list
        # because captain-ruling[2026-09-03] gave the lead's own agents the same
        # 24-hour retention its children already had, so a quiet one is now
        # retained and inactive. The join is what this case owns, and a broken
        # join is still loud: it would publish a PENDING element carrying the
        # hex agentId as its name and the join stamp as its start.
        published = session["subagents"]
        self.assertEqual(1, len(published))
        self.assertIs(False, published[0]["active"])
        self.assertNotEqual(agent_id, published[0]["name"])
        self.assertNotEqual((now - 600) * 1000, published[0]["started_at"])

    def test_a_member_that_has_only_just_joined_is_not_reported_yet(self) -> None:
        # Every healthy fan-out passes through this window on its way to a first
        # transcript byte. Without the floor a normal dispatch flashes a red band
        # for a few seconds each time.
        now = time.time()
        with tempfile.TemporaryDirectory() as tmp:
            _, teams = self.build(
                tmp, [self.member("evidence-skeptic", (now - 10) * 1000)], now=now
            )
            session = self.collect_one(tmp, teams, now)

        self.assertEqual("idle", session["state"])
        self.assertEqual([], session["subagents"])

    def test_an_old_roster_does_not_resurrect_a_stale_session(self) -> None:
        # The registry stamps a join and never ages it, so nothing in the file
        # says this team stopped mattering. The display window has to, or a lead
        # that died mid-dispatch holds a red row for as long as it is on the
        # board. Mutation-checked: dropping the upper bound passed the suite.
        now = time.time()
        with tempfile.TemporaryDirectory() as tmp:
            _, teams = self.build(
                tmp,
                [self.member("evidence-skeptic", (now - 40 * 3600) * 1000)],
                now=now,
                parent_age=40 * 3600,
            )
            with (
                store_patch(PROJECTS_DIR=str(Path(tmp) / "projects")),
                store_patch(TASKS_DIR=str(Path(tmp) / "no-tasks")),
                store_patch(TEAMS_DIR=str(teams)),
            ):
                sessions = collect_claude(now, 24, True)

        self.assertEqual(1, len(sessions))
        self.assertEqual("idle", sessions[0]["state"])
        self.assertEqual([], sessions[0]["subagents"])

    def test_the_lead_is_never_a_subagent_of_itself(self) -> None:
        # The lead has no joinedAt and no transcript beyond the session's own,
        # so a roster read that did not exclude it would report every team
        # session as blocked on itself.
        now = time.time()
        with tempfile.TemporaryDirectory() as tmp:
            _, teams = self.build(tmp, [], now=now)
            session = self.collect_one(tmp, teams, now)

        self.assertEqual("idle", session["state"])
        self.assertEqual([], session["subagents"])

    def test_a_broken_registry_is_skipped_rather_than_fatal(self) -> None:
        # Untrusted JSON from a store nothing validates: a truncated file, a
        # members list that is not a list, and a member that is not a dict all
        # arrive from the same directory as the good one. The older layout keeps
        # inboxes with no config.json at all.
        now = time.time()
        with tempfile.TemporaryDirectory() as tmp:
            _, teams = self.build(
                tmp, [self.member("evidence-skeptic", (now - 600) * 1000)], now=now
            )
            (teams / "session-deadbeef").mkdir()
            (teams / "session-deadbeef" / "config.json").write_text("{not json")
            (teams / "session-cafe0000").mkdir()
            (teams / "session-cafe0000" / "config.json").write_text(
                json.dumps({"members": "team-lead"})
            )
            (teams / "session-feed0000").mkdir()
            (teams / "session-feed0000" / "config.json").write_text(
                json.dumps({"members": [42, {"name": "no-id"}]})
            )
            (teams / "5929bca9-740a-498a-ac5f-087ca9f22121" / "inboxes").mkdir(parents=True)
            session = self.collect_one(tmp, teams, now)

        self.assertEqual("needs_input", session["state"])
        self.assertEqual(["evidence-skeptic"], [a["name"] for a in session["subagents"]])

    def test_a_long_member_name_cannot_grow_the_state_line(self) -> None:
        # `state_detail` is the one place a registry label reaches the payload
        # outside `published_agent`, which redacts and then bounds at 70. This
        # round removed the upstream `label[:70]` on the strength of that bound
        # and left this interpolation with none, so an untrusted name of any
        # length went out on `/api/data`, every SSE snapshot and the
        # notification body. Two runs differing only in name length must give
        # the same line length, because both names bound to the same 70.
        # Falsified by: interpolating the raw label, which puts the 200-
        # character arm 130 characters past the 70-character one.
        now = time.time()
        joined = (now - 300) * 1000
        lengths = []
        for size in (70, 200):
            with tempfile.TemporaryDirectory() as tmp:
                _, teams = self.build(tmp, [self.member("n" * size, joined)], now=now)
                lengths.append(len(self.collect_one(tmp, teams, now)["state_detail"]))

        self.assertEqual(lengths[0], lengths[1])
        self.assertEqual(70 + len(" has not started, waiting 5m"), lengths[0])


class DispatchedTeammateTest(RuntimeTestCase):
    """A teammate dispatched into its own pane, as the board must report it.

    The fixtures here are the measured Claude Code 2.1.259 shapes rather than
    invented ones: a top-level transcript opens with untimestamped control
    records, and a teammate's own subagents live under its own session
    directory. Both were read off live stores before these cases were written.
    """

    PARENT = "aaaa1111-0000-0000-0000-000000000000"

    @staticmethod
    def stamp(when: float) -> str:
        return datetime.fromtimestamp(when, UTC).isoformat()

    def project(self, tmp: str, *, now: float, parent_age: float = 600) -> Path:
        proj = Path(tmp) / "projects" / "-Users-test-repo"
        proj.mkdir(parents=True)
        parent_fp = proj / f"{self.PARENT}.jsonl"
        parent_fp.write_text(
            json.dumps(
                {
                    "type": "user",
                    "sessionId": self.PARENT,
                    "timestamp": datetime.fromtimestamp(now - parent_age, UTC).isoformat(),
                    "message": {"role": "user", "content": "build the feature"},
                }
            )
            + "\n"
        )
        os.utime(parent_fp, (now - parent_age, now - parent_age))
        return proj

    def teammate(
        self,
        proj: Path,
        *,
        sid: str,
        name: str,
        stamp: str,
        age: float,
        now: float,
        preamble: bool = False,
        parent_prefix: str | None = None,
    ) -> Path:
        """One classified top-level teammate transcript.

        With ``preamble``, the file opens with the three untimestamped control
        records the harness writes before any turn — the shape that made
        ``started_at`` null for every teammate — so the first usable stamp is at
        record index 3.
        """
        lines: list[str] = []
        if preamble:
            lines += [
                json.dumps({"type": "agent-setting", "agentSetting": "spacedock:ensign"}),
                json.dumps({"type": "mode", "mode": "default"}),
                json.dumps({"type": "permission-mode", "permissionMode": "acceptEdits"}),
            ]
        pref = parent_prefix if parent_prefix is not None else self.PARENT[:8]
        lines.append(
            json.dumps(
                {
                    "type": "user",
                    "sessionId": sid,
                    "agentName": name,
                    "teamName": f"session-{pref}",
                    "timestamp": stamp,
                    "message": {"role": "user", "content": "do the work"},
                }
            )
        )
        fp = proj / f"{sid}.jsonl"
        fp.write_text("\n".join(lines) + "\n")
        os.utime(fp, (now - age, now - age))
        return fp

    def registry(self, tmp: str, members: list[dict[str, Any]]) -> Path:
        teams = Path(tmp) / "teams" / f"session-{self.PARENT[:8]}"
        teams.mkdir(parents=True)
        (teams / "config.json").write_text(
            json.dumps(
                {
                    "name": f"session-{self.PARENT[:8]}",
                    "leadSessionId": self.PARENT,
                    "members": [
                        {
                            "agentId": f"team-lead@session-{self.PARENT[:8]}",
                            "name": "team-lead",
                            "backendType": "in-process",
                        },
                        *members,
                    ],
                }
            )
        )
        return Path(tmp) / "teams"

    def member(
        self, name: str, joined_ms: float, *, is_active: bool | None = None
    ) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "agentId": f"{name}@session-{self.PARENT[:8]}",
            "name": name,
            "agentType": "general-purpose",
            # Whole milliseconds, for the reason `TeamRosterTest.member` gives.
            "joinedAt": int(joined_ms),
            "backendType": "tmux",
        }
        if is_active is not None:
            entry["isActive"] = is_active
        return entry

    def own_agent(self, proj: Path, *, label: str, age: float, now: float) -> Path:
        """One agent the LEAD dispatched itself, under the lead's own directory.

        The same `agent-*.jsonl` plus `.meta.json` pair a teammate's own workers
        use, one level up: this is the population `load_subagents` reads.
        """
        agents = proj / self.PARENT / "subagents"
        agents.mkdir(parents=True, exist_ok=True)
        fp = agents / f"agent-{label}.jsonl"
        fp.write_text(
            json.dumps({"type": "user", "timestamp": self.stamp(now - age), "message": {}}) + "\n"
        )
        (agents / f"agent-{label}.meta.json").write_text(json.dumps({"name": f"{label}-lens"}))
        os.utime(fp, (now - age, now - age))
        return fp

    def collect_one(self, tmp: str, teams: Path | None, now: float) -> dict[str, Any]:
        patches = [
            store_patch(PROJECTS_DIR=str(Path(tmp) / "projects")),
            store_patch(TASKS_DIR=str(Path(tmp) / "no-tasks")),
            store_patch(TEAMS_DIR=str(teams or Path(tmp) / "no-teams")),
        ]
        with patches[0], patches[1], patches[2]:
            sessions = collect_claude(now, 24, False)
        self.assertEqual(1, len(sessions), "a teammate is folded, never a standalone row")
        return sessions[0]

    def test_a_teammate_start_comes_from_the_first_timestamped_record(self) -> None:
        # AC-1. The harness opens a top-level transcript with three
        # untimestamped control records, so reading record 0 alone returned None
        # for every dispatched teammate and the pill rendered no elapsed at all.
        # The expected value is the fixture's own fourth record, not a runtime
        # constant, so the assertion cannot pass by agreeing with the code.
        # Falsified by: restoring the one-line read in transcript_started_at.
        now = time.time()
        stamp = datetime.fromtimestamp(now - 120, UTC).isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            proj = self.project(tmp, now=now)
            self.teammate(
                proj,
                sid="bbbb2222-0000-0000-0000-000000000000",
                name="ensign-one",
                stamp=stamp,
                age=5,
                now=now,
                preamble=True,
            )
            session = self.collect_one(tmp, None, now)

        published = session["subagents"]
        self.assertEqual(["ensign-one"], [a["name"] for a in published])
        self.assertEqual(records.parse_ts(stamp), published[0]["started_at"])

    def test_a_quiet_teammate_stays_published_and_reads_as_not_running(self) -> None:
        # AC-2. The published roster and the state derivation are two different
        # lists. A teammate blocked on its own subagents writes nothing for
        # minutes and must stay on the row; the lead must still read as running
        # exactly one subagent, because DRC-4118 and DRC-4263's AC-3 both forbid
        # a parked child from inflating the parent's state detail.
        # Falsified by: appending the stale child to the fresh-gated list, which
        # flips state_detail to "running 2 subagents".
        now = time.time()
        fresh_stamp = datetime.fromtimestamp(now - 30, UTC).isoformat()
        stale_stamp = datetime.fromtimestamp(now - 3600, UTC).isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            proj = self.project(tmp, now=now)
            self.teammate(
                proj,
                sid="bbbb2222-0000-0000-0000-000000000000",
                name="ensign-live",
                stamp=fresh_stamp,
                age=5,
                now=now,
            )
            self.teammate(
                proj,
                sid="cccc3333-0000-0000-0000-000000000000",
                name="ensign-quiet",
                stamp=stale_stamp,
                age=3600,
                now=now,
            )
            teams = self.registry(
                tmp,
                [
                    self.member("ensign-live", (now - 300) * 1000),
                    self.member("ensign-quiet", (now - 4000) * 1000),
                ],
            )
            session = self.collect_one(tmp, teams, now)

        published = {a["name"]: a for a in session["subagents"]}
        self.assertEqual({"ensign-live", "ensign-quiet"}, set(published))
        self.assertIs(True, published["ensign-live"]["active"])
        self.assertIs(False, published["ensign-quiet"]["active"])
        # Both members have written a transcript, so neither is pending and the
        # roster contributes no extra element.
        self.assertEqual(2, len(session["subagents"]))
        self.assertEqual("working", session["state"])
        self.assertEqual("running 1 subagent", session["state_detail"])

    def test_a_teammates_own_subagents_are_published_under_it(self) -> None:
        # AC-3. The lenses a reviewer spawns live under the reviewer's own
        # session directory, which no call site ever handed to the directory
        # walk. Flattened onto the roster with the teammate named as parent —
        # nesting would let a grandchild orphan into a peer row, which is the
        # rule DRC-4118 settled for Cursor.
        # Falsified by: walking only the lead's transcript, which yields zero
        # grandchildren.
        now = time.time()
        stamp = datetime.fromtimestamp(now - 60, UTC).isoformat()
        lens_stamp = datetime.fromtimestamp(now - 45, UTC).isoformat()
        child_sid = "bbbb2222-0000-0000-0000-000000000000"
        with tempfile.TemporaryDirectory() as tmp:
            proj = self.project(tmp, now=now, parent_age=30 * 3600)
            self.teammate(proj, sid=child_sid, name="ensign-review", stamp=stamp, age=120, now=now)
            lenses = proj / child_sid / "subagents"
            lenses.mkdir(parents=True)
            for label in ("evidence", "design"):
                fp = lenses / f"agent-{label}.jsonl"
                fp.write_text(
                    json.dumps({"type": "user", "timestamp": lens_stamp, "message": {}}) + "\n"
                )
                (lenses / f"agent-{label}.meta.json").write_text(
                    json.dumps({"name": f"{label}-lens"})
                )
                os.utime(fp, (now - 10, now - 10))
            session = self.collect_one(tmp, None, now)

        published = {a["name"]: a for a in session["subagents"]}
        self.assertEqual(self.PARENT, session["resume_id"])
        self.assertAlmostEqual(now - 10, session["last_activity"], delta=0.001)
        self.assertEqual({"ensign-review", "design-lens", "evidence-lens"}, set(published))
        self.assertIsNone(published["ensign-review"]["parent"])
        self.assertEqual("ensign-review", published["design-lens"]["parent"])
        self.assertEqual("ensign-review", published["evidence-lens"]["parent"])
        self.assertEqual(records.parse_ts(lens_stamp), published["design-lens"]["started_at"])
        # A grandchild is published, never counted into the parent's state: the
        # lead is running one teammate, whatever that teammate is running.
        self.assertEqual("running 1 subagent", session["state_detail"])

    def test_nested_teammate_with_child_parent_prefix_is_published_under_lead(self) -> None:
        # DRC-4347 AC-1, AC-2, AC-3. A teammate whose transcript specifies a
        # teamName pointing to an intermediate child rather than the lead
        # session is resolved to the lead session and published under it,
        # with parent set to the intermediate teammate, and its own subagents
        # flattened beneath it.
        now = time.time()
        stamp = datetime.fromtimestamp(now - 60, UTC).isoformat()
        nested_stamp = datetime.fromtimestamp(now - 50, UTC).isoformat()
        worker_stamp = datetime.fromtimestamp(now - 40, UTC).isoformat()
        child_sid = "bbbb2222-0000-0000-0000-000000000000"
        nested_sid = "cccc3333-0000-0000-0000-000000000000"
        with tempfile.TemporaryDirectory() as tmp:
            proj = self.project(tmp, now=now)
            # Direct teammate of lead (parent = aaaa1111)
            self.teammate(proj, sid=child_sid, name="ensign-review", stamp=stamp, age=5, now=now)
            # Nested teammate dispatched by ensign-review (parent = bbbb2222)
            self.teammate(
                proj,
                sid=nested_sid,
                name="ensign-nested",
                stamp=nested_stamp,
                age=4,
                now=now,
                parent_prefix=child_sid[:8],
            )
            # Nested teammate's own workers
            workers = proj / nested_sid / "subagents"
            workers.mkdir(parents=True)
            wfp = workers / "agent-worker.jsonl"
            wfp.write_text(
                json.dumps({"type": "user", "timestamp": worker_stamp, "message": {}}) + "\n"
            )
            (workers / "agent-worker.meta.json").write_text(json.dumps({"name": "worker-lens"}))
            os.utime(wfp, (now - 10, now - 10))

            session = self.collect_one(tmp, None, now)

        published = {a["name"]: a for a in session["subagents"]}
        self.assertEqual({"ensign-review", "ensign-nested", "worker-lens"}, set(published))
        self.assertIsNone(published["ensign-review"]["parent"])
        self.assertEqual("ensign-review", published["ensign-nested"]["parent"])
        self.assertEqual("ensign-nested", published["worker-lens"]["parent"])
        self.assertEqual(records.parse_ts(nested_stamp), published["ensign-nested"]["started_at"])
        self.assertIs(True, published["ensign-nested"]["active"])

    def test_teammates_sharing_harness_lead_team_name_are_published_under_lead(self) -> None:
        # DRC-4347 AC-4. Claude Code coordinates agent teams under the team
        # coordinator's identifier `teamName: session-<lead-prefix>`. Multiple
        # teammates sharing this teamName all bucket under the lead session.
        now = time.time()
        stamp = datetime.fromtimestamp(now - 60, UTC).isoformat()
        t1_sid = "bbbb2222-0000-0000-0000-000000000000"
        t2_sid = "cccc3333-0000-0000-0000-000000000000"
        with tempfile.TemporaryDirectory() as tmp:
            proj = self.project(tmp, now=now)
            self.teammate(proj, sid=t1_sid, name="ensign-review", stamp=stamp, age=5, now=now)
            self.teammate(proj, sid=t2_sid, name="ensign-build", stamp=stamp, age=4, now=now)
            session = self.collect_one(tmp, None, now)

        published = {a["name"]: a for a in session["subagents"]}
        self.assertEqual({"ensign-review", "ensign-build"}, set(published))
        self.assertIsNone(published["ensign-review"]["parent"])
        self.assertIsNone(published["ensign-build"]["parent"])

    def test_a_quiet_agent_the_lead_dispatched_itself_stays_published(self) -> None:
        # captain-ruling[2026-09-03]. The window gate reached children and
        # grandchildren and left the lead's OWN agents fresh-gated at 90 s, so a
        # lens the lead dispatched directly still vanished the moment it went
        # quiet — the commonest population on this board. All three now share
        # one retention rule: published inside `window_hours`, `active` from
        # `working_threshold_sec`.
        # The fresh-gated list that drives state is untouched, which is the half
        # AC-4 froze: one running lens, so `state_detail` reads one subagent
        # however many quiet ones are retained beside it.
        # Falsified by: restoring the freshness gate on the roster's own-agent
        # arm (the quiet lens disappears), or feeding the retained list into the
        # state derivation ("running 2 subagents", which also fires DRC-4263's
        # pre-existing guard).
        now = time.time()
        with tempfile.TemporaryDirectory() as tmp:
            proj = self.project(tmp, now=now)
            self.own_agent(proj, label="live", age=10, now=now)
            self.own_agent(proj, label="quiet", age=3600, now=now)
            self.own_agent(proj, label="ancient", age=25 * 3600, now=now)
            session = self.collect_one(tmp, None, now)

        published = {a["name"]: a for a in session["subagents"]}
        self.assertEqual({"live-lens", "quiet-lens"}, set(published))
        self.assertIs(True, published["live-lens"]["active"])
        self.assertIs(False, published["quiet-lens"]["active"])
        # An agent the lead ran itself belongs to no teammate.
        self.assertIsNone(published["live-lens"]["parent"])
        self.assertIsNone(published["quiet-lens"]["parent"])
        self.assertEqual("working", session["state"])
        self.assertEqual("running 1 subagent", session["state_detail"])

    def test_the_registry_inactive_flag_demotes_but_never_promotes(self) -> None:
        # Gap 4. Claude Code 2.1.259 retains a finished member and marks it
        # isActive false rather than pruning it. That flag may take a fresh
        # child out of "running"; it may never put a stale one back in, because
        # DRC-4229 keeps transcript freshness authoritative and whether a
        # hard-killed pane clears the flag is unmeasured.
        # Falsified by: reading isActive as the liveness signal in either
        # direction, which flips one of the two assertions below.
        now = time.time()
        fresh_stamp = datetime.fromtimestamp(now - 30, UTC).isoformat()
        stale_stamp = datetime.fromtimestamp(now - 3600, UTC).isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            proj = self.project(tmp, now=now)
            self.teammate(
                proj,
                sid="bbbb2222-0000-0000-0000-000000000000",
                name="ensign-retained",
                stamp=fresh_stamp,
                age=5,
                now=now,
            )
            self.teammate(
                proj,
                sid="cccc3333-0000-0000-0000-000000000000",
                name="ensign-claimed-live",
                stamp=stale_stamp,
                age=3600,
                now=now,
            )
            teams = self.registry(
                tmp,
                [
                    self.member("ensign-retained", (now - 300) * 1000, is_active=False),
                    self.member("ensign-claimed-live", (now - 4000) * 1000, is_active=True),
                ],
            )
            session = self.collect_one(tmp, teams, now)

        published = {a["name"]: a for a in session["subagents"]}
        self.assertIs(
            False, published["ensign-retained"]["active"], "the flag demotes a fresh child"
        )
        self.assertIs(
            False, published["ensign-claimed-live"]["active"], "the flag cannot promote a stale one"
        )

    def steady_state_head_reads(self, tmp: str, *, lenses: int, now: float) -> int:
        """Head reads on the SECOND collection, with `lenses` grandchildren."""
        proj = self.project(tmp, now=now)
        child_sid = "bbbb2222-0000-0000-0000-000000000000"
        self.teammate(
            proj,
            sid=child_sid,
            name="ensign-done",
            stamp=self.stamp(now - 3600),
            age=3600,
            now=now,
        )
        directory = proj / child_sid / "subagents"
        directory.mkdir(parents=True)
        for index in range(lenses):
            fp = directory / f"agent-{index}.jsonl"
            fp.write_text(json.dumps({"type": "user", "timestamp": self.stamp(now - 3600)}) + "\n")
            os.utime(fp, (now - 3600, now - 3600))

        counted = {"reads": 0}
        real = runtime_io.read_prefix_bytes

        def counting(path: str, *, max_bytes: int, harness: bool = False) -> bytes:
            counted["reads"] += 1
            return real(path, max_bytes=max_bytes, harness=harness)

        with (
            store_patch(PROJECTS_DIR=str(Path(tmp) / "projects")),
            store_patch(TASKS_DIR=str(Path(tmp) / "no-tasks")),
            store_patch(TEAMS_DIR=str(Path(tmp) / "no-teams")),
        ):
            config, state = runtime()
            with mock.patch.object(runtime_io, "read_prefix_bytes", counting):
                claude_collector.collect(config, state, now, 24.0, False)
                counted["reads"] = 0
                rows = claude_collector.collect(config, state, now, 24.0, False)
        self.assertEqual(lenses + 1, len(rows[0]["subagents"]))
        return counted["reads"]

    def test_the_roster_does_not_cost_a_head_read_per_pass(self) -> None:
        # The published roster reaches past the freshness gate, so before the
        # memo it re-read a bounded head per child and per grandchild on every
        # collection: measured at 178 reads a pass on a store of 8 finished
        # teammates of 20 workers each, for a roster that was entirely inactive.
        # Asserted as "does not scale with the roster" rather than as a fixed
        # count, because a few reads recur for an unrelated reason -- a tiny
        # transcript's inconclusive classification is deliberately not cached --
        # and pinning the constant would pin that instead of this.
        # Falsified by: dropping the `state=` argument at either roster call
        # site, which makes the wider roster cost proportionally more.
        now = time.time()
        with tempfile.TemporaryDirectory() as small:
            few = self.steady_state_head_reads(small, lenses=2, now=now)
        with tempfile.TemporaryDirectory() as large:
            many = self.steady_state_head_reads(large, lenses=12, now=now)

        self.assertEqual(few, many, "steady-state head reads must not grow with the roster's size")

    def test_every_published_element_declares_every_key(self) -> None:
        # DRC-4223's rule for this element: always present, null meaning not
        # measured. A pending member has demonstrably not started, so its
        # liveness is measured False rather than unknown.
        now = time.time()
        with tempfile.TemporaryDirectory() as tmp:
            self.project(tmp, now=now)
            teams = self.registry(tmp, [self.member("ensign-pending", (now - 300) * 1000)])
            session = self.collect_one(tmp, teams, now)

        for agent in session["subagents"]:
            self.assertEqual(
                {"name", "model", "started_at", "active", "parent", "state", "state_at"}, set(agent)
            )
        self.assertEqual(["ensign-pending"], [a["name"] for a in session["subagents"]])
        self.assertIs(False, session["subagents"][0]["active"])
        self.assertIsNone(session["subagents"][0]["parent"])

    def test_each_kind_of_helper_publishes_the_state_its_log_records(self) -> None:
        now = time.time()

        def log(path: Path, age: float, record: dict[str, Any]) -> None:
            with path.open("a", encoding="utf-8") as out:
                out.write(json.dumps({"timestamp": self.stamp(now - age), **record}) + "\n")
            os.utime(path, (now - age, now - age))

        call: dict[str, Any] = {
            "type": "assistant",
            "message": {"id": "m", "content": [{"type": "tool_use", "id": "a", "name": "Bash"}]},
        }
        done: dict[str, Any] = {
            "type": "assistant",
            "message": {
                "id": "n",
                "stop_reason": "end_turn",
                "content": [{"type": "text", "text": "Done."}],
            },
        }
        mate, other = (f"{n * 8}-0000-0000-0000-000000000000" for n in ("b", "c"))
        with tempfile.TemporaryDirectory() as tmp:
            proj = self.project(tmp, now=now)
            log(self.own_agent(proj, label="commanding", age=170, now=now), 170, call)
            log(self.own_agent(proj, label="finished", age=170, now=now), 170, done)
            log(self.own_agent(proj, label="silent", age=170, now=now), 170, {"type": "user"})
            for sid, name in ((mate, "ended"), (other, "departed")):
                self.teammate(
                    proj, sid=sid, name=name, stamp=self.stamp(now - 170), age=170, now=now
                )
            log(proj / f"{mate}.jsonl", 170, done)
            log(proj / f"{other}.jsonl", 170, call)
            lenses = proj / mate / "subagents"
            lenses.mkdir(parents=True)
            log(lenses / "agent-lens.jsonl", 170, done)
            teams = self.registry(
                tmp,
                [
                    self.member("departed", (now - 400) * 1000, is_active=False),
                    self.member("pending", (now - 300) * 1000),
                ],
            )
            session = self.collect_one(tmp, teams, now)

        # `active` alone says one thing of all of them.
        self.assertEqual({False}, {agent["active"] for agent in session["subagents"]})
        states = {agent["name"]: agent["state"] for agent in session["subagents"]}
        self.assertEqual(
            {
                "commanding-lens": "tool",
                "finished-lens": "finished",
                "silent-lens": "quiet",
                "ended": "turn_ended",
                "departed": "quiet",
                "subagent": "finished",
                "pending": "not_started",
            },
            states,
        )
        for agent in session["subagents"]:
            waited = 300 if agent["name"] == "pending" else 170
            self.assertAlmostEqual(now - waited, agent["state_at"], delta=0.01)

    def test_one_reading_ceiling_covers_every_helper_on_the_board(self) -> None:
        now = time.time()
        done = {
            "type": "assistant",
            "timestamp": self.stamp(now - 100),
            "message": {
                "id": "n",
                "stop_reason": "end_turn",
                "content": [{"type": "text", "text": "x" * 5000}],
            },
        }
        with tempfile.TemporaryDirectory() as tmp:
            proj = self.project(tmp, now=now)
            for label in ("one", "two", "three"):
                with self.own_agent(proj, label=label, age=100, now=now).open("a") as out:
                    out.write(json.dumps(done) + "\n")
            # A teammate and its own helper draw on the same ceiling.
            mate = "b" * 8 + "-0000-0000-0000-000000000000"
            self.teammate(
                proj, sid=mate, name="mate", stamp=self.stamp(now - 100), age=100, now=now
            )
            lenses = proj / mate / "subagents"
            lenses.mkdir(parents=True)
            (lenses / "agent-lens.jsonl").write_text(json.dumps(done) + "\n")
            with mock.patch.object(helper_states, "COLLECTION_READ_BYTES", 7_000):
                cut = self.collect_one(tmp, None, now)
            # The next collection goes on to the ones left behind.
            whole = self.collect_one(tmp, None, now)
        self.assertNotIn(None, [agent["state"] for agent in whole["subagents"]])
        self.assertEqual(5, len(cut["subagents"]))
        read = [agent["state"] for agent in cut["subagents"] if agent["state"]]
        # The rest are listed with no state, and no time that would claim one.
        self.assertEqual(["finished"], read)
        self.assertEqual(4, [a["state_at"] for a in cut["subagents"]].count(None))

    def named_agent(self, proj: Path, who: str, *, age: float, now: float, **meta: Any) -> Path:
        """A named background helper as Claude Code 2.1.358 writes it: only the meta file says who.

        ``age`` is how long ago it started and last wrote.
        """
        agents = proj / self.PARENT / "subagents"
        agents.mkdir(parents=True, exist_ok=True)
        log = agents / f"agent-a{who}-0123456789abcdef.jsonl"
        record = {
            "type": "user",
            "isSidechain": True,
            "timestamp": self.stamp(now - age),
            "message": {"role": "user", "content": "do the work"},
        }
        log.write_text(json.dumps(record) + "\n")
        os.utime(log, (now - age, now - age))
        identity = {
            "agentType": "general-purpose",
            "taskKind": "in_process_teammate",
            "name": who,
            "teamName": f"session-{self.PARENT[:8]}",
            **meta,
        }
        log.with_name(log.stem + ".meta.json").write_text(json.dumps(identity))
        return log

    def beside_a_member(
        self,
        build: Callable[[Path, float], object],
        *,
        joined: float = 300,
        is_active: bool | None = None,
    ) -> tuple[dict[str, Any], list[tuple[str, bool]]]:
        """The session whose team lists `map-reader`, and each helper it publishes."""
        now = time.time()
        with tempfile.TemporaryDirectory() as tmp:
            proj = self.project(tmp, now=now)
            build(proj, now)
            listed = self.member("map-reader", (now - joined) * 1000, is_active=is_active)
            session = self.collect_one(tmp, self.registry(tmp, [listed]), now)
        return session, sorted((a["name"], a["active"]) for a in session["subagents"])

    def assert_waits(self, session: dict[str, Any], *, waits: bool) -> None:
        self.assertEqual(waits, session["state"] == "needs_input")
        self.assertEqual(waits, "not started" in str(session["state_detail"]))

    def test_a_named_background_helper_is_listed_once_and_has_started(self) -> None:
        for age, active in ((300, False), (5, True)):
            with self.subTest(age=age):
                session, rows = self.beside_a_member(
                    lambda proj, now, age=age: self.named_agent(  # type: ignore[misc]
                        proj, "map-reader", age=age, now=now
                    ),
                    joined=age,
                )
                self.assertEqual([("map-reader", active)], rows)
                self.assert_waits(session, waits=False)

    def test_a_named_helper_with_no_log_still_waits(self) -> None:
        def only_meta(proj: Path, now: float) -> None:
            self.named_agent(proj, "map-reader", age=300, now=now).unlink()

        for label, build in (("no files", lambda _proj, _now: None), ("only a meta", only_meta)):
            with self.subTest(label):
                session, rows = self.beside_a_member(build)
                self.assertEqual([("map-reader", False)], rows)
                self.assert_waits(session, waits=True)

    def test_a_named_helper_matches_only_its_own_name_and_team(self) -> None:
        for label, meta, waits in (
            ("its own", {}, False),
            ("another team", {"teamName": "session-ffff9999"}, True),
            ("another name", {"name": "someone-else"}, True),
        ):
            with self.subTest(label):

                def one(proj: Path, now: float, meta: dict[str, Any] = meta) -> None:
                    self.named_agent(proj, "map-reader", age=300, now=now, **meta)

                session, rows = self.beside_a_member(one)
                self.assertEqual(2 if waits else 1, len(rows))
                self.assert_waits(session, waits=waits)

    def test_the_same_name_in_another_session_starts_nobody_here(self) -> None:
        def elsewhere(proj: Path, now: float) -> None:
            log = self.named_agent(proj, "map-reader", age=300, now=now)
            other = proj / "dddd4444-0000-0000-0000-000000000000" / "subagents"
            other.mkdir(parents=True)
            for file in (log, log.with_name(log.stem + ".meta.json")):
                file.rename(other / file.name)

        session, rows = self.beside_a_member(elsewhere)
        self.assertEqual([("map-reader", False)], rows)
        self.assert_waits(session, waits=True)

    def test_an_older_helpers_log_does_not_start_a_newer_one_of_the_same_name(self) -> None:
        # The name and team are the same. Only the log's start against `joinedAt` tells them apart.
        for started, waits in ((600, True), (311, True), (309, False), (300, False), (200, False)):
            with self.subTest(started=started):

                def one(proj: Path, now: float, started: float = started) -> None:
                    self.named_agent(proj, "map-reader", age=started, now=now)

                session, rows = self.beside_a_member(one)
                self.assertEqual(2 if waits else 1, len(rows))
                self.assert_waits(session, waits=waits)

    def test_a_named_helper_whose_log_has_no_time_starts_nobody(self) -> None:
        def undated(proj: Path, now: float) -> None:
            self.named_agent(proj, "map-reader", age=300, now=now).write_text("{}\n")

        self.assert_waits(self.beside_a_member(undated)[0], waits=True)

    def test_an_odd_meta_file_starts_nobody_and_breaks_nothing(self) -> None:
        team = f"session-{self.PARENT[:8]}"
        for text in (
            None,
            "",
            "{",
            "[]",
            "7",
            "null",
            "[" * 200_000,
            json.dumps({"name": ["map-reader"], "teamName": team}),
            json.dumps({"name": 7, "teamName": team}),
            json.dumps({"name": "map-reader", "teamName": {"id": team}}),
            json.dumps({"name": "map-reader"}),
        ):
            with self.subTest(str(text)[:40]):

                def odd(proj: Path, now: float, text: str | None = text) -> None:
                    log = self.named_agent(proj, "map-reader", age=300, now=now)
                    meta = log.with_name(log.stem + ".meta.json")
                    meta.unlink()
                    if text is not None:
                        meta.write_text(text)

                session, rows = self.beside_a_member(odd)
                self.assertEqual(2, len(rows))
                self.assert_waits(session, waits=True)

    def test_a_name_or_team_that_is_not_text_is_no_member(self) -> None:
        # Each member id is what the odd value would read as once written into text.
        for agent_id, meta in (
            ("7@session-a", {"name": 7, "teamName": "session-a"}),
            ("map-reader@None", {"name": "map-reader", "teamName": None}),
        ):
            members = [{"agent_id": agent_id, "joined": 100.0, "active": None}]
            self.assertIsNone(claude_collector.own_member(meta, 100.0, members))

    def test_a_named_helper_its_team_marks_inactive_is_not_running(self) -> None:
        for flag, active in ((False, False), (True, True), (None, True)):
            with self.subTest(flag=flag):
                session, rows = self.beside_a_member(
                    lambda proj, now: self.named_agent(proj, "map-reader", age=5, now=now),
                    joined=5,
                    is_active=flag,
                )
                self.assertEqual([("map-reader", active)], rows)
                self.assertEqual(active, session["state_detail"] == "running 1 subagent")
        # A helper of another team is not the member the flag is about.
        _, rows = self.beside_a_member(
            lambda proj, now: self.named_agent(
                proj, "map-reader", age=5, now=now, teamName="session-ffff9999"
            ),
            is_active=False,
        )
        self.assertIn(("map-reader", True), rows)

    def test_a_named_helper_has_one_row_with_the_state_its_log_records(self) -> None:
        call = {"id": "m", "content": [{"type": "tool_use", "id": "a", "name": "Bash"}]}
        done = {"id": "m", "stop_reason": "end_turn", "content": [{"type": "text", "text": "Done"}]}
        for label, message, flag, state in (
            ("in a command", call, None, "tool"),
            ("finished", done, None, "finished"),
            ("nothing since its brief", None, None, "quiet"),
            ("in a command, its team says it stopped", call, False, "quiet"),
        ):
            with self.subTest(label):

                def one(proj: Path, now: float, message: dict[str, Any] | None = message) -> None:
                    log = self.named_agent(proj, "map-reader", age=300, now=now)
                    if message:
                        reply = {"type": "assistant", "timestamp": self.stamp(now - 170)}
                        with log.open("a") as out:
                            out.write(json.dumps({**reply, "message": message}) + "\n")
                        os.utime(log, (now - 170, now - 170))

                session, _ = self.beside_a_member(one, is_active=flag)
                self.assertEqual(
                    [("map-reader", state)],
                    [(agent["name"], agent["state"]) for agent in session["subagents"]],
                )
                self.assert_waits(session, waits=False)

    def test_a_named_helper_costs_one_read_of_its_meta_file(self) -> None:
        opened: list[str] = []
        real = runtime_io.open_harness_text

        def counting(path: Any, *args: Any, **kwargs: Any) -> Any:
            opened.append(str(path))
            return real(path, *args, **kwargs)

        with mock.patch.object(runtime_io, "open_harness_text", counting):
            self.beside_a_member(
                lambda proj, now: self.named_agent(proj, "map-reader", age=300, now=now)
            )
        self.assertEqual(1, len([path for path in opened if path.endswith(".meta.json")]))

    def test_a_teammate_blocked_on_live_workers_reads_as_running_and_keeps_lead_working(
        self,
    ) -> None:
        # DRC-4346. A teammate quiet for 300 seconds whose grandchild worker
        # is actively writing reads as running, attributes the worker, and keeps
        # the lead session working with its last activity absorbed.
        now = time.time()
        teammate_stamp = datetime.fromtimestamp(now - 300, UTC).isoformat()
        lens_stamp = datetime.fromtimestamp(now - 5, UTC).isoformat()
        child_sid = "bbbb2222-0000-0000-0000-000000000000"
        with tempfile.TemporaryDirectory() as tmp:
            proj = self.project(tmp, now=now)
            self.teammate(
                proj, sid=child_sid, name="ensign-review", stamp=teammate_stamp, age=300, now=now
            )
            lenses = proj / child_sid / "subagents"
            lenses.mkdir(parents=True)
            lens_fp = lenses / "agent-lens.jsonl"
            lens_fp.write_text(
                json.dumps({"type": "user", "timestamp": lens_stamp, "message": {}}) + "\n"
            )
            (lenses / "agent-lens.meta.json").write_text(json.dumps({"name": "lens-worker"}))
            os.utime(lens_fp, (now - 5, now - 5))
            session = self.collect_one(tmp, None, now)

        published = {a["name"]: a for a in session["subagents"]}
        self.assertEqual({"ensign-review", "lens-worker"}, set(published))
        self.assertIs(True, published["ensign-review"]["active"])
        self.assertIs(True, published["lens-worker"]["active"])
        self.assertEqual("ensign-review", published["lens-worker"]["parent"])
        self.assertEqual("working", session["state"])
        self.assertEqual("running 1 subagent", session["state_detail"])
        self.assertEqual(now - 5, session["last_activity"])

    def test_a_live_worker_keeps_its_archived_teammate_under_the_archived_lead(self) -> None:
        now = 1_700_000_000.0
        child_sid = "bbbb2222-0000-0000-0000-000000000000"
        with tempfile.TemporaryDirectory() as tmp:
            project = self.project(tmp, now=now, parent_age=30 * 3600)
            self.teammate(
                project,
                sid=child_sid,
                name="ensign-review",
                stamp=self.stamp(now - 25 * 3600),
                age=25 * 3600,
                now=now,
            )
            workers = project / child_sid / "subagents"
            workers.mkdir(parents=True)
            worker = workers / "agent-lens.jsonl"
            worker.write_text(
                json.dumps(
                    {
                        "type": "user",
                        "isSidechain": True,
                        "timestamp": self.stamp(now - 5),
                        "message": {"role": "user", "content": "Review this file"},
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            (workers / "agent-lens.meta.json").write_text(
                json.dumps({"name": "lens-worker"}), encoding="utf-8"
            )
            os.utime(worker, (now - 5, now - 5))
            with store_patch(PROJECTS_DIR=str(project.parent)):
                for show_all in (False, True):
                    with self.subTest(show_all=show_all):
                        rows = collect_claude(now, 24, show_all)
                        self.assertEqual([self.PARENT], [row["resume_id"] for row in rows])
                        self.assertEqual(now - 5, rows[0]["last_activity"])
                        self.assertEqual("working", rows[0]["state"])
                        self.assertEqual(
                            {"ensign-review": (None, True), "lens-worker": ("ensign-review", True)},
                            {
                                agent["name"]: (agent["parent"], agent["active"])
                                for agent in rows[0]["subagents"]
                            },
                        )

    def test_future_files_do_not_hide_recent_task_or_worker_activity(self) -> None:
        now = 1_700_000_000.0
        recent = now - 3600
        future = now + 3600
        for source in ("task", "worker"):
            with self.subTest(source=source), tempfile.TemporaryDirectory() as tmp:
                project = self.project(tmp, now=now, parent_age=30 * 3600)
                tasks = Path(tmp) / "tasks" / f"session-{self.PARENT[:8]}"
                if source == "task":
                    tasks.mkdir(parents=True)
                    for task_id, mtime in (("1", recent), ("2", future)):
                        task = tasks / f"{task_id}.json"
                        task.write_text(
                            json.dumps({"id": task_id, "subject": "Review", "status": "pending"}),
                            encoding="utf-8",
                        )
                        os.utime(task, (mtime, mtime))
                else:
                    self.own_agent(project, label="recent", age=3600, now=now)
                    self.own_agent(project, label="future", age=-3600, now=now)
                with store_patch(PROJECTS_DIR=str(project.parent), TASKS_DIR=str(tasks.parent)):
                    rows = collect_claude(now, 24, False)

                self.assertEqual([self.PARENT], [row["resume_id"] for row in rows])
                self.assertEqual(recent, rows[0]["last_activity"])

    def test_teammate_tasks_belong_to_the_lead_even_without_a_live_worker(self) -> None:
        now = 1_700_000_000.0
        child = "bbbb2222-0000-0000-0000-000000000000"
        with tempfile.TemporaryDirectory() as tmp:
            project = self.project(tmp, now=now, parent_age=30 * 3600)
            teammate = self.teammate(
                project,
                sid=child,
                name="reviewer",
                stamp=self.stamp(now - 25 * 3600),
                age=25 * 3600,
                now=now,
            )
            tasks = Path(tmp) / "tasks"
            folder = tasks / f"session-{child[:8]}"
            folder.mkdir(parents=True)
            task = folder / "1.json"
            task.write_text('{"id":"1","subject":"Review the tests","status":"pending"}')
            os.utime(task, (now - 10, now - 10))
            with store_patch(PROJECTS_DIR=str(project.parent), TASKS_DIR=str(tasks)):
                for live in (False, True):
                    if live:
                        self.worker_for(teammate, now)
                    for show_all in (False, True):
                        with self.subTest(live=live, show_all=show_all):
                            rows = collect_claude(now, 24, show_all)
                            self.assertEqual([self.PARENT], [row["resume_id"] for row in rows])
                            self.assertEqual(
                                ["Review the tests"], [t["subject"] for t in rows[0]["tasks"]]
                            )
                            self.assertEqual(now - (5 if live else 10), rows[0]["last_activity"])
                            self.assertEqual(
                                ["reviewer", "subagent"] if live else [],
                                [agent["name"] for agent in rows[0]["subagents"]],
                            )

    def worker_for(self, transcript: Path, now: float) -> None:
        folder = transcript.with_suffix("") / "subagents"
        folder.mkdir(parents=True)
        worker = folder / "agent-review.jsonl"
        worker.write_text(
            json.dumps(
                {
                    "type": "user",
                    "isSidechain": True,
                    "timestamp": self.stamp(now - 5),
                    "message": {"role": "user", "content": "Review the tests"},
                }
            )
            + "\n",
            encoding="utf-8",
        )
        os.utime(worker, (now - 5, now - 5))

    def test_an_unreadable_workflow_run_does_not_hide_a_healthy_sibling(self) -> None:
        now = 1_700_000_000.0
        with tempfile.TemporaryDirectory() as tmp:
            project = self.project(tmp, now=now, parent_age=30 * 3600)
            good = self.own_agent(project, label="good", age=3, now=now)
            parked = self.own_agent(project, label="parked", age=30 * 3600, now=now)
            good_run = good.parent / "workflows" / "good"
            parked_run = parked.parent / "workflows" / "parked"
            for worker, run in ((good, good_run), (parked, parked_run)):
                run.mkdir(parents=True)
                worker.rename(run / worker.name)
                meta = worker.with_suffix(".meta.json")
                meta.rename(run / meta.name)
            real_stat = os.stat
            unavailable = False

            def directory_stat(path: str, *args: Any, **kwargs: Any) -> os.stat_result:
                if unavailable and path == str(parked_run):
                    raise PermissionError(str(parked_run))
                return real_stat(path, *args, **kwargs)

            with (
                store_patch(PROJECTS_DIR=str(project.parent)),
                mock.patch.object(os, "stat", side_effect=directory_stat),
            ):
                for attempt, unavailable in enumerate((True, False, True, False)):
                    if attempt == 1:
                        os.utime(parked_run / parked.name, (now - 4, now - 4))
                    expected = [("good-lens", True)]
                    if not unavailable:
                        expected.append(("parked-lens", True))
                    for show_all in (False, True):
                        with self.subTest(unavailable=unavailable, show_all=show_all):
                            rows = collect_claude(now, 24, show_all)
                            self.assertEqual([self.PARENT], [row["resume_id"] for row in rows])
                            self.assertEqual("working", rows[0]["state"])
                            self.assertCountEqual(
                                expected,
                                [(a["name"], a["active"]) for a in rows[0]["subagents"]],
                            )

    def test_a_newer_teammate_copy_does_not_hide_workers_on_other_copies(self) -> None:
        now = 1_700_000_000.0
        child = "bbbb2222-0000-0000-0000-000000000000"
        for resolved in (True, False):
            with self.subTest(resolved=resolved), tempfile.TemporaryDirectory() as tmp:
                project = self.project(tmp, now=now, parent_age=30 * 3600)
                if not resolved:
                    (project / f"{self.PARENT}.jsonl").unlink()
                archive = project.with_name("archive")
                archive.mkdir()
                original = self.teammate(
                    project, sid=child, name="reviewer", stamp=self.stamp(now - 60), age=60, now=now
                )
                mirror = self.teammate(
                    archive, sid=child, name="reviewer", stamp=self.stamp(now - 10), age=10, now=now
                )
                self.worker_for(original, now)
                worker = original.with_suffix("") / "subagents" / "agent-review.jsonl"
                with store_patch(PROJECTS_DIR=str(project.parent)):
                    for age in (20, 4):
                        os.utime(worker, (now - age, now - age))
                        for show_all in (False, True):
                            with self.subTest(age=age, show_all=show_all):
                                rows = collect_claude(now, 24, show_all)
                                self.assertEqual(
                                    [self.PARENT if resolved else None],
                                    [row["resume_id"] for row in rows],
                                )
                                self.assertEqual(
                                    [("reviewer", None, True), ("subagent", "reviewer", True)],
                                    [
                                        (a["name"], a["parent"], a["active"])
                                        for a in rows[0]["subagents"]
                                    ],
                                )
                    mirror_workers = mirror.with_suffix("") / "subagents"
                    mirror_workers.mkdir(parents=True)
                    duplicate = mirror_workers / worker.name
                    duplicate.write_bytes(worker.read_bytes())
                    os.utime(duplicate, (now + 3600, now + 3600))
                    extra = mirror_workers / "agent-extra.jsonl"
                    extra.write_bytes(worker.read_bytes())
                    extra.with_suffix(".meta.json").write_text('{"name":"second-worker"}')
                    os.utime(extra, (now - 2, now - 2))
                    for show_all in (False, True):
                        (row,) = collect_claude(now, 24, show_all)
                        self.assertCountEqual(
                            [
                                ("reviewer", None, True),
                                ("subagent", "reviewer", True),
                                ("second-worker", "reviewer", True),
                            ],
                            [(a["name"], a["parent"], a["active"]) for a in row["subagents"]],
                        )

    def test_title_only_transcript_leaves_a_single_task_lead_in_charge(self) -> None:
        now = 1_700_000_000.0
        child = "bbbb2222-0000-0000-0000-000000000000"
        for task_dir in (self.PARENT, f"session-{self.PARENT[:8]}"):
            with self.subTest(task_dir=task_dir), tempfile.TemporaryDirectory() as tmp:
                project = self.project(tmp, now=now, parent_age=30 * 3600)
                lead = project / f"{self.PARENT}.jsonl"
                lead.write_text('{"type":"ai-title","aiTitle":"Run the tests"}\n', encoding="utf-8")
                os.utime(lead, (now - 30 * 3600, now - 30 * 3600))
                teammate = self.teammate(
                    project, sid=child, name="reviewer", stamp=self.stamp(now - 10), age=10, now=now
                )
                folder = Path(tmp) / "tasks" / task_dir
                folder.mkdir(parents=True)
                task = folder / "1.json"
                task.write_text('{"id":"1","subject":"Run the tests","status":"pending"}')
                os.utime(task, (now - 60, now - 60))
                with store_patch(PROJECTS_DIR=str(project.parent), TASKS_DIR=str(folder.parent)):
                    for live in (False, True):
                        if live:
                            self.worker_for(teammate, now)
                        for show_all in (False, True):
                            with self.subTest(live=live, show_all=show_all):
                                rows = collect_claude(now, 24, show_all)
                                self.assertEqual([self.PARENT[:8]], [row["sid"] for row in rows])
                                row = rows[0]
                                self.assertIsNone(row["resume_id"])
                                self.assertEqual(
                                    ["Run the tests"], [t["subject"] for t in row["tasks"]]
                                )
                                self.assertEqual(now - (5 if live else 10), row["last_activity"])
                                self.assertEqual(
                                    ["reviewer", "subagent"] if live else ["reviewer"],
                                    [a["name"] for a in row["subagents"]],
                                )
                    self.own_agent(project, label="lead", age=8, now=now)
                    for show_all in (False, True):
                        (row,) = collect_claude(now, 24, show_all)
                        self.assertIsNone(row["resume_id"])
                        self.assertCountEqual(
                            [("lead-lens", None), ("reviewer", None), ("subagent", "reviewer")],
                            [(a["name"], a["parent"]) for a in row["subagents"]],
                        )

    def test_a_task_lead_does_not_claim_the_team_when_conversations_compete(self) -> None:
        now = 1_700_000_000.0
        child = "bbbb2222-0000-0000-0000-000000000000"
        other = f"{self.PARENT[:8]}-1111-0000-0000-000000000000"
        with tempfile.TemporaryDirectory() as tmp:
            project = self.project(tmp, now=now, parent_age=30 * 3600)
            lead = project / f"{self.PARENT}.jsonl"
            (project / f"{other}.jsonl").write_text(lead.read_text().replace(self.PARENT, other))
            orphan_dir = project.with_name("orphan")
            orphan_dir.mkdir()
            teammate = self.teammate(
                orphan_dir, sid=child, name="reviewer", stamp=self.stamp(now - 10), age=10, now=now
            )
            self.worker_for(teammate, now)
            folder = Path(tmp) / "tasks" / self.PARENT
            folder.mkdir(parents=True)
            task = folder / "1.json"
            task.write_text('{"id":"1","subject":"Run the tests","status":"pending"}')
            os.utime(task, (now - 60, now - 60))
            with store_patch(PROJECTS_DIR=str(project.parent), TASKS_DIR=str(folder.parent)):
                for show_all in (False, True):
                    rows = collect_claude(now, 24, show_all)
                    (task_row,) = (row for row in rows if row["tasks"])
                    self.assertEqual([], task_row["subagents"])
                    (orphan,) = (row for row in rows if row["subagents"])
                    self.assertIsNone(orphan["resume_id"])
                    self.assertEqual(child[:8], orphan["sid"])
                    self.assertEqual(
                        [("reviewer", None), ("subagent", "reviewer")],
                        [(a["name"], a["parent"]) for a in orphan["subagents"]],
                    )

    def test_a_partial_teammate_copy_does_not_publish_a_standalone_row(self) -> None:
        now = 1_700_000_000.0
        child = "bbbb2222-0000-0000-0000-000000000000"
        with tempfile.TemporaryDirectory() as tmp:
            project = self.project(tmp, now=now, parent_age=30 * 3600)
            teammate = self.teammate(
                project,
                sid=child,
                name="reviewer",
                stamp=self.stamp(now - 30 * 3600),
                age=30 * 3600,
                now=now,
                preamble=True,
            )
            copy = project.with_name("copy") / teammate.name
            copy.parent.mkdir()
            copy.write_bytes(b"".join(teammate.read_bytes().splitlines(keepends=True)[:-1]))
            os.utime(copy, (now - 2, now - 2))
            self.worker_for(teammate, now)
            with store_patch(PROJECTS_DIR=str(project.parent)):
                for show_all in (False, True):
                    with self.subTest(show_all=show_all):
                        rows = collect_claude(now, 24, show_all)
                        self.assertEqual([self.PARENT], [row["resume_id"] for row in rows])
                        self.assertEqual(
                            [("reviewer", None), ("subagent", "reviewer")],
                            [(a["name"], a["parent"]) for a in rows[0]["subagents"]],
                        )

    def test_a_new_turn_on_a_partial_teammate_copy_updates_the_lead(self) -> None:
        now = 1_700_000_000.0
        old = now - 30 * 3600
        new_turn = now - 1
        child = "bbbb2222-0000-0000-0000-000000000000"
        with tempfile.TemporaryDirectory() as tmp:
            project = self.project(tmp, now=now, parent_age=30 * 3600)
            teammate = self.teammate(
                project, sid=child, name="reviewer", stamp=self.stamp(old), age=30 * 3600, now=now
            )
            self.worker_for(teammate, old)
            copy = project.with_name("copy") / teammate.name
            copy.parent.mkdir()
            turn = json.loads(teammate.read_text())
            del turn["agentName"], turn["teamName"]
            copy.write_text(json.dumps(turn) + "\n")
            turn["timestamp"] = self.stamp(new_turn)
            turn["message"]["content"] = "Check the latest change."
            with copy.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(turn) + "\n")
            os.utime(copy, (new_turn, new_turn))

            with store_patch(PROJECTS_DIR=str(project.parent)):
                for show_all in (False, True):
                    with self.subTest(show_all=show_all):
                        rows = collect_claude(now, 24, show_all)
                        self.assertEqual([self.PARENT], [row["resume_id"] for row in rows])
                        (lead,) = rows
                        self.assertEqual(new_turn, lead["last_activity"])
                        self.assertEqual(
                            [("reviewer", None)],
                            [(agent["name"], agent["parent"]) for agent in lead["subagents"]],
                        )

    def test_a_colliding_lead_keeps_its_worker_after_the_worker_stops(self) -> None:
        now = 1_700_000_000.0
        old = now - 30 * 3600
        child = "bbbb2222-0000-0000-0000-000000000000"
        unrelated_id = f"{self.PARENT[:8]}-1111-0000-0000-000000000000"
        with tempfile.TemporaryDirectory() as tmp:
            project = self.project(tmp, now=now, parent_age=30 * 3600)
            lead = project / f"{self.PARENT}.jsonl"
            turn = json.loads(lead.read_text())
            turn["cwd"] = "/work/left"
            lead.write_text(json.dumps(turn) + "\n")
            os.utime(lead, (old, old))
            unrelated = project.with_name("unrelated") / f"{unrelated_id}.jsonl"
            unrelated.parent.mkdir()
            turn.update(sessionId=unrelated_id, cwd="/work/right", timestamp=self.stamp(now - 1))
            unrelated.write_text(json.dumps(turn) + "\n")
            os.utime(unrelated, (now - 1, now - 1))
            teammate = self.teammate(
                project, sid=child, name="reviewer", stamp=self.stamp(old), age=30 * 3600, now=now
            )
            self.worker_for(teammate, now)

            with store_patch(PROJECTS_DIR=str(project.parent)):
                for elapsed, active in ((0, True), (91, False), (3600, False)):
                    with self.subTest(elapsed=elapsed):
                        rows = {
                            row["project"]: row for row in collect_claude(now + elapsed, 24, False)
                        }
                        self.assertCountEqual(["work/left", "work/right"], rows)
                        self.assertEqual(self.PARENT, rows["work/left"]["resume_id"])
                        self.assertEqual(unrelated_id, rows["work/right"]["resume_id"])
                        self.assertEqual([], rows["work/right"]["subagents"])
                        self.assertCountEqual(
                            [("reviewer", None, active), ("subagent", "reviewer", active)],
                            [
                                (agent["name"], agent["parent"], agent["active"])
                                for agent in rows["work/left"]["subagents"]
                            ],
                        )

    def test_a_fresher_unrelated_lead_does_not_erase_live_work_on_a_colliding_prefix(self) -> None:
        now = 1_700_000_000.0
        child = "bbbb2222-0000-0000-0000-000000000000"
        unrelated_id = f"{self.PARENT[:8]}-1111-0000-0000-000000000000"
        with tempfile.TemporaryDirectory() as tmp:
            project = self.project(tmp, now=now, parent_age=30 * 3600)
            unrelated = project.with_name("unrelated") / f"{unrelated_id}.jsonl"
            unrelated.parent.mkdir()
            lead = project / f"{self.PARENT}.jsonl"
            unrelated.write_text(lead.read_text().replace(self.PARENT, unrelated_id))
            os.utime(unrelated, (now - 1, now - 1))
            teammate = self.teammate(
                project,
                sid=child,
                name="reviewer",
                stamp=self.stamp(now - 30 * 3600),
                age=30 * 3600,
                now=now,
            )
            self.worker_for(teammate, now)
            folder = Path(tmp) / "tasks" / self.PARENT
            folder.mkdir(parents=True)
            task = folder / "1.json"
            task.write_text('{"id":"1","subject":"Run the tests","status":"pending"}')
            os.utime(task, (now - 10, now - 10))
            with store_patch(PROJECTS_DIR=str(project.parent), TASKS_DIR=str(folder.parent)):
                for show_all in (False, True):
                    with self.subTest(show_all=show_all):
                        rows = collect_claude(now, 24, show_all)
                        self.assertEqual(2, len({row["sid"] for row in rows}))
                        (other,) = (row for row in rows if row["resume_id"] == unrelated_id)
                        (team,) = (row for row in rows if row is not other)
                        self.assertEqual(self.PARENT[:8], other["sid"])
                        self.assertEqual(self.PARENT, team["sid"])
                        self.assertEqual(self.PARENT, team["resume_id"])
                        self.assertEqual([], other["subagents"])
                        self.assertEqual([], other["tasks"])
                        self.assertEqual(["Run the tests"], [t["subject"] for t in team["tasks"]])
                        self.assertEqual(
                            [("reviewer", None, True), ("subagent", "reviewer", True)],
                            [(a["name"], a["parent"], a["active"]) for a in team["subagents"]],
                        )
                self.teammate(
                    unrelated.parent,
                    sid=child,
                    name="reviewer",
                    stamp=self.stamp(now - 2),
                    age=2,
                    now=now,
                )
                for show_all in (False, True):
                    rows = collect_claude(now, 24, show_all)
                    (runner,) = (row for row in rows if row["subagents"])
                    self.assertEqual(child[:8], runner["sid"])
                    self.assertIsNone(runner["resume_id"])
                    self.assertEqual(
                        [("reviewer", None, True), ("subagent", "reviewer", True)],
                        [(a["name"], a["parent"], a["active"]) for a in runner["subagents"]],
                    )
                    (task_owner,) = (row for row in rows if row["tasks"])
                    self.assertEqual(self.PARENT, task_owner["resume_id"])

    def test_full_history_keeps_the_same_lead_copy_for_an_active_team(self) -> None:
        now = 1_700_000_000.0
        child = "bbbb2222-0000-0000-0000-000000000000"
        with tempfile.TemporaryDirectory() as tmp:
            project = self.project(tmp, now=now, parent_age=30 * 3600)
            lead = project / f"{self.PARENT}.jsonl"
            record = json.loads(lead.read_text())
            record["cwd"] = "/work/active"
            lead.write_text(json.dumps(record) + "\n")
            archive = project.with_name("archive") / lead.name
            archive.parent.mkdir()
            archive.write_text(lead.read_text().replace("/work/active", "/work/archive"))
            age = 30 * 3600
            os.utime(lead, (now - age, now - age))
            os.utime(archive, (now - age + 90, now - age + 90))
            teammate = self.teammate(
                project, sid=child, name="reviewer", stamp=self.stamp(now - age), age=age, now=now
            )
            self.worker_for(teammate, now)
            with store_patch(PROJECTS_DIR=str(project.parent)):
                views = [collect_claude(now, 24, show_all) for show_all in (False, True, False)]
            for rows in views:
                self.assertEqual([self.PARENT], [row["resume_id"] for row in rows])
                self.assertEqual(
                    [("reviewer", None), ("subagent", "reviewer")],
                    [(a["name"], a["parent"]) for a in rows[0]["subagents"]],
                )
            self.assertEqual(["work/archive"] * 3, [rows[0]["project"] for rows in views])

    def test_two_copies_of_a_teammate_publish_one_member(self) -> None:
        now = 1_700_000_000.0
        child = "bbbb2222-0000-0000-0000-000000000000"
        for duplicate_age in (30 * 3600, 60):
            with self.subTest(duplicate_age=duplicate_age), tempfile.TemporaryDirectory() as tmp:
                project = self.project(tmp, now=now, parent_age=30 * 3600)
                archive = project.with_name("archive")
                archive.mkdir()
                for folder, age in ((archive, duplicate_age), (project, 5)):
                    self.teammate(
                        folder,
                        sid=child,
                        name="reviewer",
                        stamp=self.stamp(now - age),
                        age=age,
                        now=now,
                    )
                with store_patch(PROJECTS_DIR=str(project.parent)):
                    for show_all in (False, True):
                        rows = collect_claude(now, 24, show_all)
                        self.assertEqual([self.PARENT], [row["resume_id"] for row in rows])
                        self.assertEqual(
                            [("reviewer", True)],
                            [(agent["name"], agent["active"]) for agent in rows[0]["subagents"]],
                        )

    def test_a_prefix_collision_does_not_make_an_archived_teammate_reachable(self) -> None:
        now = 1_700_000_000.0
        old = now - 30 * 3600
        child = "bbbb2222-0000-0000-0000-000000000000"
        stranger = "bbbb2222-1111-0000-0000-000000000000"
        for source in ("conversation", "task", "metadata"):
            with self.subTest(source=source), tempfile.TemporaryDirectory() as tmp:
                project = self.project(tmp, now=now, parent_age=30 * 3600)
                parent = project / f"{self.PARENT}.jsonl"
                teammate = self.teammate(
                    project,
                    sid=child,
                    name="reviewer",
                    stamp=self.stamp(old),
                    age=30 * 3600,
                    now=now,
                )
                fresh = project / f"{stranger}.jsonl"
                fresh.write_text(
                    parent.read_text().replace(self.PARENT, stranger)
                    if source == "conversation"
                    else '{"type":"ai-title"}\n',
                    encoding="utf-8",
                )
                stamp = old if source == "task" else now - 5
                os.utime(fresh, (stamp, stamp))
                tasks = Path(tmp) / "tasks"
                if source == "task":
                    folder = tasks / stranger
                    folder.mkdir(parents=True)
                    task = folder / "1.json"
                    task.write_text('{"id":"1","status":"pending","subject":"Unrelated"}')
                    os.utime(task, (now - 5, now - 5))

                with store_patch(PROJECTS_DIR=str(project.parent), TASKS_DIR=str(tasks)):
                    with mock.patch.object(
                        runtime_io, "read_prefix_bytes", wraps=runtime_io.read_prefix_bytes
                    ) as reads:
                        default = collect_claude(now, 24, False)
                    historical = collect_claude(now, 24, True)
                    self.assertNotIn(str(parent), [call.args[0] for call in reads.call_args_list])
                    self.assertNotIn(self.PARENT, [row["resume_id"] for row in default])
                    lead = next(row for row in historical if row["resume_id"] == self.PARENT)
                    self.assertEqual([], lead["subagents"])
                    self.assertEqual([], lead["tasks"])

                    self.worker_for(teammate, now)
                    rows = collect_claude(now, 24, False)
                    lead = next(row for row in rows if row["resume_id"] == self.PARENT)
                    self.assertEqual(
                        ["reviewer", "subagent"], [agent["name"] for agent in lead["subagents"]]
                    )

    def test_live_team_work_survives_a_deleted_lead_or_a_parent_cycle(self) -> None:
        now = 1_700_000_000.0
        old = now - 30 * 3600
        child = "bbbb2222-0000-0000-0000-000000000000"
        other = "cccc3333-0000-0000-0000-000000000000"
        for cycle in (False, True):
            with self.subTest(cycle=cycle), tempfile.TemporaryDirectory() as tmp:
                project = self.project(tmp, now=now, parent_age=30 * 3600)
                parent = project / f"{self.PARENT}.jsonl"
                teammate = self.teammate(
                    project,
                    sid=child,
                    name="reviewer",
                    stamp=self.stamp(old),
                    age=30 * 3600,
                    now=now,
                    parent_prefix=other[:8] if cycle else self.PARENT[:8],
                )
                self.worker_for(teammate, now)
                with store_patch(PROJECTS_DIR=str(project.parent)):
                    if cycle:
                        self.teammate(
                            project,
                            sid=other,
                            name="writer",
                            stamp=self.stamp(old),
                            age=30 * 3600,
                            now=now,
                            parent_prefix=child[:8],
                        )
                    else:
                        self.assertEqual(
                            [self.PARENT],
                            [row["resume_id"] for row in collect_claude(now, 24, False)],
                        )
                    parent.unlink()
                    for show_all in (False, True):
                        rows = collect_claude(now, 24, show_all)
                        self.assertEqual([None], [row["resume_id"] for row in rows])
                        self.assertEqual(child[:8], rows[0]["sid"])
                        self.assertEqual(now - 5, rows[0]["last_activity"])
                        self.assertEqual("working", rows[0]["state"])
                        self.assertEqual(
                            1,
                            sum(
                                agent["parent"] == "reviewer" and agent["active"]
                                for agent in rows[0]["subagents"]
                            ),
                        )

    def test_quiet_worker_mtimes_are_read_once_in_history_and_on_a_reached_lead(self) -> None:
        now = 1_700_000_000.0
        child = "bbbb2222-0000-0000-0000-000000000000"
        with tempfile.TemporaryDirectory() as tmp:
            project = self.project(tmp, now=now, parent_age=30 * 3600)
            worker = self.own_agent(project, label="quiet", age=30 * 3600, now=now)
            with store_patch(PROJECTS_DIR=str(project.parent)):
                collect_claude(now, 24, True)
                for show_all in (True, False):
                    if not show_all:
                        self.teammate(
                            project,
                            sid=child,
                            name="reviewer",
                            stamp=self.stamp(now - 5),
                            age=5,
                            now=now,
                        )
                    with mock.patch.object(os.path, "getmtime", wraps=os.path.getmtime) as reads:
                        rows = collect_claude(now, 24, show_all)
                    self.assertEqual([self.PARENT], [row["resume_id"] for row in rows])
                    self.assertEqual(
                        1, sum(call.args[0] == str(worker) for call in reads.call_args_list)
                    )

    def test_a_future_copy_or_quiet_newer_copy_does_not_hide_parent_work(self) -> None:
        now = 1_700_000_000.0
        for source in ("recent transcript", "live worker", "recent transcript and legacy task"):
            with self.subTest(source=source), tempfile.TemporaryDirectory() as tmp:
                age = 30 * 3600 if source == "live worker" else 10
                project = self.project(tmp, now=now, parent_age=age)
                parent = project / f"{self.PARENT}.jsonl"
                copy_id = f"{self.PARENT[:8]}-1111-0000-0000-000000000000"
                copy = project / f"{copy_id}.jsonl"
                copy.write_text(parent.read_text().replace(self.PARENT, copy_id), encoding="utf-8")
                stamp = now - age + 10 if source == "live worker" else now + 3600
                os.utime(copy, (stamp, stamp))
                if source == "live worker":
                    self.worker_for(parent, now)
                tasks = Path(tmp) / "tasks"
                if source == "recent transcript and legacy task":
                    folder = tasks / f"session-{self.PARENT[:8]}"
                    folder.mkdir(parents=True)
                    task = folder / "1.json"
                    task.write_text('{"id":"1","subject":"Review the tests","status":"pending"}')
                    os.utime(task, (now - 5, now - 5))
                with store_patch(PROJECTS_DIR=str(project.parent), TASKS_DIR=str(tasks)):
                    for show_all in (False, True):
                        rows = collect_claude(now, 24, show_all)
                        self.assertEqual([self.PARENT], [row["resume_id"] for row in rows])
                        self.assertEqual(
                            now - (10 if source == "recent transcript" else 5),
                            rows[0]["last_activity"],
                        )
                        self.assertEqual(
                            ["Review the tests"]
                            if source == "recent transcript and legacy task"
                            else [],
                            [task["subject"] for task in rows[0]["tasks"]],
                        )

    def test_a_teammate_prefers_its_project_when_lead_prefixes_collide(self) -> None:
        now = 1_700_000_000.0
        child = "bbbb2222-0000-0000-0000-000000000000"
        for age in (5, 30 * 3600):
            with self.subTest(age=age), tempfile.TemporaryDirectory() as tmp:
                project = self.project(tmp, now=now, parent_age=30 * 3600)
                other = project.with_name("other")
                other.mkdir()
                copy_id = f"{self.PARENT[:8]}-1111-0000-0000-000000000000"
                copy = other / f"{copy_id}.jsonl"
                parent = project / f"{self.PARENT}.jsonl"
                copy.write_text(parent.read_text().replace(self.PARENT, copy_id), encoding="utf-8")
                stamp = now - 30 * 3600 + 10
                os.utime(copy, (stamp, stamp))
                teammate = self.teammate(
                    project,
                    sid=child,
                    name="reviewer",
                    stamp=self.stamp(now - age),
                    age=age,
                    now=now,
                )
                self.worker_for(teammate, now)
                with store_patch(PROJECTS_DIR=str(project.parent)):
                    for show_all in (False, True):
                        rows = collect_claude(now, 24, show_all)
                        self.assertEqual([self.PARENT], [row["resume_id"] for row in rows])
                        self.assertEqual(
                            ["reviewer", "subagent"],
                            [agent["name"] for agent in rows[0]["subagents"]],
                        )

    def test_a_teammate_with_only_stale_workers_reads_as_not_running(self) -> None:
        # DRC-4346. When both teammate and its workers are quiet, the teammate
        # still reads as not running, and does not make the lead read as working.
        now = time.time()
        stale_stamp = datetime.fromtimestamp(now - 300, UTC).isoformat()
        child_sid = "bbbb2222-0000-0000-0000-000000000000"
        with tempfile.TemporaryDirectory() as tmp:
            proj = self.project(tmp, now=now)
            self.teammate(
                proj, sid=child_sid, name="ensign-review", stamp=stale_stamp, age=300, now=now
            )
            lenses = proj / child_sid / "subagents"
            lenses.mkdir(parents=True)
            lens_fp = lenses / "agent-lens.jsonl"
            lens_fp.write_text(
                json.dumps({"type": "user", "timestamp": stale_stamp, "message": {}}) + "\n"
            )
            (lenses / "agent-lens.meta.json").write_text(json.dumps({"name": "lens-worker"}))
            os.utime(lens_fp, (now - 300, now - 300))
            session = self.collect_one(tmp, None, now)

        published = {a["name"]: a for a in session["subagents"]}
        self.assertEqual({"ensign-review", "lens-worker"}, set(published))
        self.assertIs(False, published["ensign-review"]["active"])
        self.assertIs(False, published["lens-worker"]["active"])
        self.assertEqual("idle", session["state"])
        # The lead's fixture transcript records no turn stop, so it does not claim to await you.
        self.assertEqual("last turn not recorded as finished", session["state_detail"])

    def test_published_subagent_roster_is_capped_at_configured_bound(self) -> None:
        # DRC-4348. When a lead runs many workers (294 seen in practice), the
        # published roster is capped at SUBAGENTS_ROSTER_CAP (60) with live
        # workers preserved first, and the excess reported in subagents_omitted.
        now = time.time()
        with tempfile.TemporaryDirectory() as tmp:
            proj = self.project(tmp, now=now)
            # Create 5 live agents (age=10s) and 65 finished agents (age=300s to 1000s)
            for i in range(5):
                self.own_agent(proj, label=f"live-{i}", age=10, now=now)
            for i in range(65):
                # Older agents have larger ages, so smaller started_at
                self.own_agent(proj, label=f"finished-{i}", age=200 + i * 10, now=now)
            session = self.collect_one(tmp, None, now)

        self.assertEqual(runtime_sessions.SUBAGENTS_ROSTER_CAP, len(session["subagents"]))
        self.assertEqual(10, session["subagents_omitted"])
        published_names = {a["name"] for a in session["subagents"]}
        # All 5 live agents must be retained
        for i in range(5):
            self.assertIn(f"live-{i}-lens", published_names)
        # The newest finished agents must be retained over the oldest
        self.assertIn("finished-0-lens", published_names)
        self.assertNotIn("finished-64-lens", published_names)


# The recorded shape of Claude Code's own turn stop: a top-level `system` record with subtype
# `stop_hook_summary`, written when its Stop hooks run, the event a hook stop is stamped from
# (docs/design-reading-a-session.md, "Amended 2026-10-01: a reader's correction and a transcript
# stop", item 2; the scorer's `_transcript_stop` reads the same keys). Fixtures only: every record
# here is written by the test.
TURN_SID = "abcdef12-0000-4000-8000-000000000000"


def _turn_records(stop: float, *after: dict[str, Any], **summary: Any) -> list[dict[str, Any]]:
    def stamp(at: float) -> str:
        return datetime.fromtimestamp(at, UTC).isoformat()

    rows: list[dict[str, Any]] = [
        {
            "type": "user",
            "sessionId": TURN_SID,
            "timestamp": stamp(stop - 40),
            "message": {"role": "user", "content": "add retry to the webhook"},
        },
        {
            "type": "assistant",
            "sessionId": TURN_SID,
            "timestamp": stamp(stop - 0.2),
            "message": {"role": "assistant", "content": [{"type": "text", "text": "Done."}]},
        },
        {
            "type": "system",
            "subtype": "stop_hook_summary",
            "isSidechain": False,
            "preventedContinuation": False,
            "sessionId": TURN_SID,
            "timestamp": stamp(stop),
            **summary,
        },
    ]
    rows.extend(
        {"sessionId": TURN_SID, **row, "timestamp": stamp(row["timestamp"])} for row in after
    )
    return rows


class ClaudeTranscriptTurnStopTest(RuntimeTestCase):
    """A Claude Code turn stop read from the transcript on a board no hook reaches (ui3)."""

    STOP = 0.0

    def setUp(self) -> None:
        super().setUp()
        self.STOP = float(int(time.time()) - 600)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = Path(self.tmp.name) / "projects" / "sample"
        self.project.mkdir(parents=True)

    def row_at(self, now: float, rows: list[dict[str, Any]]) -> dict[str, Any]:
        transcript = self.project / f"{TURN_SID}.jsonl"
        transcript.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
        newest = max(records.parse_ts(row["timestamp"]) or 0.0 for row in rows)
        os.utime(transcript, (newest, newest))
        with (
            store_patch(PROJECTS_DIR=str(Path(self.tmp.name) / "projects")),
            store_patch(TASKS_DIR=str(Path(self.tmp.name) / "no-tasks")),
        ):
            return collect_claude(now, 24, False)[0]

    def test_a_stop_compass_answered_with_a_note_does_not_end_the_turn(self) -> None:
        stop = self.STOP
        with mock.patch.object(auto_steer_store, "kept_going", return_value=True) as asked:
            row = self.row_at(stop + 2, _turn_records(stop))
        self.assertEqual(("working", None), (row["state"], row["turn_end_at"]))
        self.assertEqual(TURN_SID, asked.call_args.args[1])
        self.assertEqual(stop, asked.call_args.kwargs["stop"])
        self.assertAlmostEqual(stop - 0.2, asked.call_args.kwargs["after"], places=3)

    def press(self, row: dict[str, Any], now: float) -> Any:
        from compass_runtime import reading_ledger  # noqa: PLC0415 - the press reads the row

        return reading_ledger.press_eligibility(row, [], now=now, settle_sec=8.0)

    def test_a_reader_whose_claude_code_session_finished_its_turn_on_a_board_no_hook_reaches_sees_it_idle_and_can_analyze_its_last_turn_once_it_settles(
        self,
    ) -> None:
        from compass_runtime import reading_ledger, reading_wording  # noqa: PLC0415 - the press reads the row

        stop = self.STOP
        early = self.row_at(stop + 2, _turn_records(stop))
        self.assertEqual("idle", early["state"])
        self.assertEqual(stop, early["turn_end_at"])
        self.assertIsNone(early["finished_at"])
        settling = self.press(self.row_at(stop + 3, _turn_records(stop)), stop + 3)
        self.assertEqual(reading_wording.WITHHELD_STOP_SETTLING, settling["reason"])
        self.assertEqual(stop + 8.0, settling["until"])
        for later in (stop + 9, stop + 300):
            with self.subTest(at=later - stop):
                row = self.row_at(later, _turn_records(stop))
                self.assertTrue(self.press(row, later)["ok"])
                self.assertEqual(
                    (reading_wording.SCOPE_LAST_TURN, ""),
                    reading_ledger.eligibility(
                        row,
                        latest_revision_at=0.0,
                        now=later,
                        settle_sec=8.0,
                        admit_turn_stop=True,
                    ),
                )

    def test_a_reader_whose_session_is_waiting_on_a_permission_is_not_told_its_turn_finished(
        self,
    ) -> None:
        from compass_runtime import reading_ledger, reading_wording  # noqa: PLC0415 - the press reads the row

        stop = self.STOP
        rows = _turn_records(stop)[:2]
        rows[1] = {
            **rows[1],
            "message": {
                "role": "assistant",
                "content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}],
            },
        }
        row = self.row_at(stop + 120, rows)
        self.assertIsNone(row["turn_end_at"])
        # Owner, 2026-10-20: pressable, read up to its last entry as a running session is, and
        # never as a turn that finished.
        self.assertIs(True, self.press(row, stop + 120)["ok"])
        self.assertEqual(
            (reading_wording.SCOPE_MID_FLIGHT, ""),
            reading_ledger.eligibility(
                row,
                latest_revision_at=0.0,
                now=stop + 120,
                settle_sec=8.0,
                admit_turn_stop=True,
            ),
        )

    def test_a_summary_written_for_pre_tool_use_hooks_is_not_a_turn_stop(self) -> None:
        """Verifier S2 (ui3): Claude Code 2.1.287's own reader knows a `stop_hook_summary` with
        `hookLabel: "PreToolUse"`, written mid-turn after a tool call and before the tool runs.
        Read as a stop, a long Bash showed Idle and opened a last-turn reading. Only the Stop
        hooks' summary is a stop: the 2.1.287 Stop path writes no `hookLabel`, so an absent
        label and `"Stop"` are admitted and every other label is refused."""
        from compass_runtime import reading_ledger, reading_wording  # noqa: PLC0415 - the press reads the row

        stop = self.STOP
        rows = _turn_records(stop, hookLabel="PreToolUse")
        rows[1] = {
            **rows[1],
            "message": {
                "role": "assistant",
                "content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}],
            },
        }
        for later in (stop + 9, stop + 60):
            with self.subTest(at=later - stop):
                row = self.row_at(later, rows)
                self.assertIsNone(row["turn_end_at"])
                self.assertNotEqual(
                    reading_wording.SCOPE_LAST_TURN,
                    reading_ledger.eligibility(
                        row,
                        latest_revision_at=0.0,
                        now=later,
                        settle_sec=8.0,
                        admit_turn_stop=True,
                    )[0],
                )
        self.assertEqual("working", self.row_at(stop + 9, rows)["state"])
        labelled = self.row_at(stop + 9, _turn_records(stop, hookLabel="Stop"))
        self.assertEqual(stop, labelled["turn_end_at"])

    def test_an_interrupted_turn_is_not_a_turn_stop(self) -> None:
        stop = self.STOP
        rows = [
            *_turn_records(stop)[:2],
            {
                "type": "user",
                "sessionId": TURN_SID,
                "timestamp": datetime.fromtimestamp(stop, UTC).isoformat(),
                "message": {
                    "role": "user",
                    "content": [{"type": "text", "text": "[Request interrupted by user]"}],
                },
            },
        ]
        self.assertIsNone(self.row_at(stop + 120, rows)["turn_end_at"])

    def test_an_idle_session_whose_turn_is_not_recorded_as_finished_does_not_say_it_awaits_you(
        self,
    ) -> None:
        # Verifier F3: the header said "awaiting your message" while Drift said the last turn
        # isn't recorded as finished, on the owner's own session. One surface must not claim the
        # session waits on the reader while the other says its turn may still be running.
        stop = self.STOP
        interrupted = [
            *_turn_records(stop)[:2],
            {
                "type": "user",
                "sessionId": TURN_SID,
                "timestamp": datetime.fromtimestamp(stop, UTC).isoformat(),
                "message": {
                    "role": "user",
                    "content": [{"type": "text", "text": "[Request interrupted by user]"}],
                },
            },
        ]
        row = self.row_at(stop + 120, interrupted)
        self.assertEqual("idle", row["state"])
        self.assertIsNone(row["turn_end_at"])
        self.assertEqual("last turn not recorded as finished", row["state_detail"])
        finished = self.row_at(stop + 120, _turn_records(stop))
        self.assertEqual("awaiting your message", finished["state_detail"])

    def kept_going(self, stop: float, **summary: Any) -> list[dict[str, Any]]:
        """A Stop hook that blocked the stop, as Claude Code 2.1.287 writes it.

        Its reason lands as an `isMeta` user record before the summary, the summary says
        `preventedContinuation: false`, and the turn goes on: the model is still generating, so
        no assistant record follows yet (verifier S1, read from the installed bundle).
        """
        rows = _turn_records(stop, **summary)
        meta = {
            "type": "user",
            "isMeta": True,
            "sessionId": TURN_SID,
            "timestamp": datetime.fromtimestamp(stop - 0.05, UTC).isoformat(),
            "message": {"role": "user", "content": "Stop hook feedback: tests still fail"},
        }
        return [*rows[:2], meta, rows[2]]

    def test_a_stop_hook_that_kept_the_turn_going_does_not_open_analyze(self) -> None:
        from compass_runtime import reading_ledger, reading_wording  # noqa: PLC0415 - the press reads the row

        stop = self.STOP
        cases: dict[str, dict[str, Any]] = {
            "a blocking hook": {"hookErrors": ["tests still fail"]},
            "a goal not met": {"hookErrors": []},
        }
        for name, summary in cases.items():
            for later in (stop + 9, stop + 40):
                with self.subTest(case=name, at=later - stop):
                    row = self.row_at(later, self.kept_going(stop, **summary))
                    self.assertIsNone(row["turn_end_at"])
                    scope, _ = reading_ledger.eligibility(
                        row, latest_revision_at=0.0, now=later, settle_sec=8.0,
                        admit_turn_stop=True,
                    )  # fmt: skip
                    self.assertNotEqual(reading_wording.SCOPE_LAST_TURN, scope)

    def test_a_stop_hook_that_stopped_the_turn_is_a_turn_stop(self) -> None:
        # `preventedContinuation: true` is a hook ending the turn ("Stop hook prevented
        # continuation"), which is a stop, not a turn kept going.
        stop = self.STOP
        row = self.row_at(stop + 120, _turn_records(stop, preventedContinuation=True))
        self.assertEqual(stop, row["turn_end_at"])

    def test_a_new_prompt_after_the_stop_closes_the_last_turn_reading(self) -> None:
        stop = self.STOP
        prompt = {"type": "user", "timestamp": stop + 30, "message": {"content": "and logging"}}
        row = self.row_at(stop + 120, _turn_records(stop, prompt))
        self.assertIsNone(row["turn_end_at"])

    def test_a_subagents_stop_summary_is_not_the_sessions(self) -> None:
        stop = self.STOP
        row = self.row_at(stop + 120, _turn_records(stop, isSidechain=True))
        self.assertIsNone(row["turn_end_at"])

    def test_a_summary_for_another_session_id_is_not_this_sessions_stop(self) -> None:
        stop = self.STOP
        other = "abcdef12-0000-4000-8000-ffffffffffff"
        row = self.row_at(stop + 120, _turn_records(stop, sessionId=other))
        self.assertIsNone(row["turn_end_at"])

    def test_an_away_summary_after_the_stop_leaves_it_standing(self) -> None:
        stop = self.STOP
        away = {"type": "system", "subtype": "away_summary", "timestamp": stop + 200}
        row = self.row_at(stop + 230, _turn_records(stop, away))
        self.assertEqual(stop, row["turn_end_at"])
        # The away_summary wrote the file 30 s ago, which used to turn the row Working.
        self.assertEqual("idle", row["state"])

    def test_a_prompt_inside_the_activity_grace_still_withdraws_it(self) -> None:
        stop = self.STOP
        prompt = {"type": "user", "timestamp": stop + 3, "message": {"content": "and logging"}}
        self.assertIsNone(self.row_at(stop + 120, _turn_records(stop, prompt))["turn_end_at"])

    def test_a_session_a_hook_says_is_waiting_on_you_keeps_its_question(self) -> None:
        # A permission prompt raised after the stop summary: the turn is held, not finished.
        stop = self.STOP
        state_of().hook_notifications[TURN_SID[:8]] = {
            "ts": stop + 50,
            "message": "Claude needs your permission to use Bash",
        }
        row = self.row_at(stop + 120, _turn_records(stop))
        self.assertEqual("needs_input", row["state"])
        self.assertIsNone(row["turn_end_at"])

    def test_work_written_after_the_stop_withdraws_it(self) -> None:
        # A task file the session updated a minute after the summary: the turn
        # did not end there, so the summary does not stand for it.
        stop = self.STOP
        tasks = Path(self.tmp.name) / "no-tasks" / TURN_SID
        tasks.mkdir(parents=True)
        task = tasks / "1.json"
        task.write_text(json.dumps({"id": "1", "subject": "Do it", "status": "pending"}))
        os.utime(task, (stop + 60, stop + 60))
        self.assertIsNone(self.row_at(stop + 120, _turn_records(stop))["turn_end_at"])
        os.utime(task, (stop + 5, stop + 5))
        self.assertEqual(stop, self.row_at(stop + 120, _turn_records(stop))["turn_end_at"])

    def test_a_record_with_no_stamp_or_the_wrong_shape_is_not_a_turn_stop(self) -> None:
        stop = self.STOP
        for change in ({"subtype": "away_summary"}, {"type": "assistant"}, {"sessionId": 7}):
            with self.subTest(change=change):
                row = self.row_at(stop + 120, _turn_records(stop, **change))
                self.assertIsNone(row["turn_end_at"])


class ClaudeActivityCase(RuntimeTestCase):
    """One session in a store of its own, as the collector and then the reducer publish it."""

    # Shapes from headless-wait-2.1.322-macos.jsonl; the clock never waits on a tool.
    START = 1_800_000_000.0

    def setUp(self) -> None:
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory(prefix="compass-headless-activity-")
        self.addCleanup(self.tmp.cleanup)
        self.project = Path(self.tmp.name) / "projects" / "sample"
        self.project.mkdir(parents=True)
        self.enterContext(store_patch(PROJECTS_DIR=str(self.project.parent)))
        self.enterContext(store_patch(TASKS_DIR=str(Path(self.tmp.name) / "no-tasks")))
        self.enterContext(
            config_patch(
                state_dir=Path(self.tmp.name), state_home=self.tmp.name, overlay_idle_dwell_sec=0
            )
        )

    def call(
        self,
        at: float = 0,
        *,
        name: str = "Bash",
        call_id: str = "call",
        message_id: str | None = None,
        **inputs: Any,
    ) -> dict[str, Any]:
        return {
            "type": "assistant",
            "sessionId": TURN_SID,
            "timestamp": self.START + at,
            "message": {
                "id": message_id or f"msg-{call_id}",
                "role": "assistant",
                "content": [
                    {"type": "tool_use", "id": call_id, "name": name, "input": inputs},
                ],
            },
        }

    def result(self, at: float = 1, *, call_id: str = "call", **metadata: Any) -> dict[str, Any]:
        return {
            "type": "user",
            "sessionId": TURN_SID,
            "timestamp": self.START + at,
            "message": {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": call_id, "content": "returned"},
                ],
            },
            "toolUseResult": metadata,
        }

    def background(self) -> list[dict[str, Any]]:
        return [
            self.call(name="Agent", run_in_background=True),
            self.result(agentId="child"),
            *_turn_records(self.START + 3)[1:],
        ]

    def row(
        self,
        rows: list[dict[str, Any]],
        *,
        age: float = 120,
        child_age: float | None = None,
        entrypoint: str | None = "sdk-cli",
    ) -> dict[str, Any]:
        rows = [
            {
                "type": "user",
                "sessionId": TURN_SID,
                "timestamp": self.START - 1,
                "message": {"role": "user", "content": "Check the task."},
                **({"entrypoint": entrypoint} if entrypoint is not None else {}),
            },
            *rows,
        ]
        transcript = self.project / f"{TURN_SID}.jsonl"
        transcript.write_text(
            "".join(
                json.dumps(
                    {
                        **row,
                        "timestamp": datetime.fromtimestamp(row["timestamp"], UTC).isoformat()
                        if isinstance(row["timestamp"], (int, float))
                        else row["timestamp"],
                    }
                )
                + "\n"
                for row in rows
            )
        )
        newest = max(
            float(row["timestamp"])
            if isinstance(row["timestamp"], (int, float))
            else records.parse_ts(row["timestamp"]) or 0
            for row in rows
        )
        os.utime(transcript, (newest, newest))
        if child_age is not None:
            child = self.project / TURN_SID / "subagents" / "agent-child.jsonl"
            child.parent.mkdir(parents=True, exist_ok=True)
            child.write_text(json.dumps(self.call(name="Bash")) + "\n")
            at = self.START + age - child_age
            os.utime(child, (at, at))
        return collect_claude(self.START + age, 24, False)[0]

    def overlay_row(
        self,
        row: dict[str, Any],
        *,
        age: float = 120,
        end: bool = False,
        prompt: bool = False,
        remembered: bool = False,
        stop_at: float = 3,
    ) -> dict[str, Any]:
        config, state = runtime()
        ledger = [
            events.overlay_for(
                events.Event(
                    harness="claude",
                    sid=TURN_SID[:8],
                    session_id=TURN_SID,
                    event="input_requested" if prompt else "turn_stopped",
                    timestamp=self.START + (100 if prompt else stop_at),
                    arrival_seq=1,
                ),
                config=config,
            )
        ]
        source = mock.Mock()
        source.overlays_for.return_value = [] if end or remembered else ledger
        source.finished_at.return_value = self.START + stop_at
        source.ended_at.return_value = self.START + 110 if end else 0.0
        source.git_for.return_value = None
        source.focusable.return_value = False
        app = aggregate.Application(
            config,
            state,
            (),
            overlays=source,
            clock=lambda: self.START + age,
            native_notifier=lambda _config: "",
            popup_notifier=lambda _title, _body: None,
            diagnostic_sink=lambda _line: None,
        )
        app._apply_overlays([row], now=self.START + age)
        return row


class ClaudeHeadlessActivityTest(ClaudeActivityCase):
    def test_unanswered_tools_outlive_freshness_until_the_call_cap(self) -> None:
        for name in ("Bash", "Read"):
            with self.subTest(tool=name):
                row = self.row([self.call(name=name)])
                self.assertEqual(
                    ("working", f"running {name}"), (row["state"], row["state_detail"])
                )
                self.assertIsNone(row["blocked_since"])
                old = self.row([self.call(name=name)], age=1000)
                self.assertEqual(
                    ("idle", "last turn not recorded as finished"),
                    (old["state"], old["state_detail"]),
                )

    def test_the_default_cap_expires_from_the_call_timestamp(self) -> None:
        for rows in ([self.call()], self.background()):
            with self.subTest(background=len(rows) > 1):
                self.assertEqual("working", self.row(rows, age=900)["state"])
                self.assertEqual("idle", self.row(rows, age=900.01)["state"])

    def test_only_measured_headless_background_work_extends_activity_and_suppresses_stop(
        self,
    ) -> None:
        for entrypoint, headless, expected in (
            ("sdk-cli", True, "working"),
            ("cli", False, "idle"),
            (None, None, "idle"),
        ):
            for stopped in (False, True):
                with self.subTest(entrypoint=entrypoint, stopped=stopped):
                    rows = self.background() if stopped else self.background()[:2]
                    row = self.row(rows, entrypoint=entrypoint)
                    self.assertIs(row["headless"], headless)
                    self.assertEqual(1, row["delegated_unpaired"])
                    self.assertEqual(expected, row["state"])
                    self.assertEqual(
                        self.START + 900 if headless else None, row["work_in_flight_until"]
                    )
                    for remembered in (False, True):
                        row = self.row(rows, entrypoint=entrypoint)
                        self.assertEqual(
                            expected, self.overlay_row(row, remembered=remembered)["state"]
                        )

    def test_foreground_extension_applies_to_every_entrypoint(self) -> None:
        for entrypoint in ("sdk-cli", "cli", None):
            with self.subTest(entrypoint=entrypoint):
                row = self.row([self.call()], entrypoint=entrypoint)
                self.assertEqual(("working", "running Bash"), (row["state"], row["state_detail"]))
                self.assertIsNone(row["work_in_flight_until"])
                self.assertEqual("idle", self.overlay_row(row)["state"])

    def test_an_input_tool_is_not_expired_by_the_working_cap(self) -> None:
        row = self.row([self.call(name="AskUserQuestion")], age=1000)
        self.assertEqual("needs_input", row["state"])
        self.assertEqual(self.START, row["blocked_since"])

    def test_a_later_assistant_message_abandons_earlier_pending_calls(self) -> None:
        rows = [
            self.call(),
            self.call(5, name="Read", call_id="read"),
            self.result(6, call_id="read"),
        ]
        newest = self.row(rows[:2])
        self.assertEqual("running Read", newest["state_detail"])
        row = self.row(rows)
        self.assertEqual("idle", row["state"])
        self.assertEqual("idle", self.row([*rows, self.result(7)])["state"])

    def test_parallel_tools_in_one_message_keep_the_unanswered_call_working(self) -> None:
        rows = [
            self.call(message_id="parallel"),
            self.call(5, name="Read", call_id="read", message_id="parallel"),
            self.result(6, call_id="read"),
        ]
        self.assertEqual("running Bash", self.row(rows)["state_detail"])
        self.assertEqual("idle", self.row([*rows, self.result(7)])["state"])

    def test_user_messages_stop_records_and_compaction_abandon_a_call(self) -> None:
        boundaries: list[dict[str, Any]] = [
            {"type": "user", "message": {"content": "nevermind"}},
            {"type": "user", "message": {"content": "[Request interrupted by user]"}},
            {"type": "system", "subtype": "compact_boundary"},
            {"type": "user", "isCompactSummary": True, "message": {"content": "summary"}},
            _turn_records(self.START + 3)[-1],
        ]
        for boundary in boundaries:
            with self.subTest(boundary=boundary):
                row = self.row(
                    [self.call(), {"sessionId": TURN_SID, "timestamp": self.START + 3, **boundary}]
                )
                self.assertEqual("idle", row["state"])

    def test_injected_user_records_do_not_retire_foreground_calls(self) -> None:
        for injected in (
            {"content": "<task-notification><status>completed</status></task-notification>"},
            {"content": "<system-reminder>Keep working.</system-reminder>"},
            {"content": "Stop hook feedback: tests still fail", "isMeta": True},
        ):
            with self.subTest(injected=injected):
                record = {
                    "type": "user",
                    "sessionId": TURN_SID,
                    "timestamp": self.START + 3,
                    "isMeta": injected.get("isMeta", False),
                    "message": {"role": "user", "content": injected["content"]},
                }
                row = self.row([self.call(), record])
                self.assertEqual(("working", "running Bash"), (row["state"], row["state_detail"]))
                human = {
                    **record,
                    "timestamp": self.START + 4,
                    "isMeta": False,
                    "message": {"role": "user", "content": "Change direction."},
                }
                self.assertEqual("idle", self.row([self.call(), record, human])["state"])

    def test_stop_continuation_feedback_does_not_retire_foreground_calls(self) -> None:
        feedback = {
            "type": "user",
            "sessionId": TURN_SID,
            "timestamp": self.START + 2,
            "isMeta": True,
            "message": {"role": "user", "content": "Stop hook feedback: tests still fail"},
        }
        rows = [self.call(), feedback, _turn_records(self.START + 3)[-1]]
        row = self.row(rows)
        self.assertIsNone(row["turn_end_at"])
        self.assertEqual(("working", "running Bash"), (row["state"], row["state_detail"]))
        self.assertEqual("idle", self.row([*rows, *_turn_records(self.START + 5)[1:]])["state"])

    def test_abandoned_call_followed_by_a_completed_turn_settles_idle(self) -> None:
        rows = [
            self.call(),
            {
                "type": "user",
                "sessionId": TURN_SID,
                "timestamp": self.START + 4,
                "message": {"content": "nevermind"},
            },
            *_turn_records(self.START + 7)[1:],
        ]
        row = self.row(rows, age=8)
        self.assertEqual(("idle", "awaiting your message"), (row["state"], row["state_detail"]))

    def test_interrupted_tool_settles_immediately_at_transcript_and_hook_stops(self) -> None:
        stopped = self.row([self.call(), _turn_records(self.START + 3)[-1]], age=4)
        self.assertEqual(
            ("idle", "awaiting your message"), (stopped["state"], stopped["state_detail"])
        )
        for age in (4, 120):
            with self.subTest(age=age):
                row = self.overlay_row(self.row([self.call()], age=age), age=age)
                self.assertEqual("idle", row["state"])
                self.assertEqual(self.START + 3, row["finished_at"])
        # The remembered stop must also stand after its live overlay is gone.
        row = self.row([self.call()])
        self.assertIsNone(row["work_in_flight_until"])
        row = self.overlay_row(row, remembered=True)
        self.assertEqual(self.START + 3, row["finished_at"])
        self.assertEqual("idle", row["state"])

    def test_stop_after_a_partial_parallel_result_or_foreign_record_needs_valid_context(
        self,
    ) -> None:
        for result in (self.result(1), {**self.result(1), "isSidechain": True}):
            with self.subTest(result=result):
                rows = [
                    self.call(message_id="parallel"),
                    self.call(0.1, name="Read", call_id="read", message_id="parallel"),
                    result,
                    _turn_records(self.START + 3)[-1],
                ]
                row = self.row(rows)
                self.assertIsNone(row["turn_end_at"])
                self.assertEqual("working", row["state"])
                self.assertEqual(
                    "idle", self.row([*rows, *_turn_records(self.START + 5)[1:]])["state"]
                )

    def test_sidechain_and_foreign_calls_and_results_are_not_parent_evidence(self) -> None:
        for other in ({"isSidechain": True}, {"sessionId": "other-session"}):
            with self.subTest(other=other):
                self.assertEqual("idle", self.row([{**self.call(), **other}])["state"])
                row = self.row([self.call(), {**self.result(), **other}])
                self.assertEqual(("working", "running Bash"), (row["state"], row["state_detail"]))

    def test_missing_message_or_session_identity_earns_no_foreground_extension(self) -> None:
        for container, key in (("message", "id"), (None, "sessionId")):
            with self.subTest(key=key):
                call = self.call()
                del (call[container] if container else call)[key]
                self.assertEqual("idle", self.row([call])["state"])

    def test_implicit_background_shell_work_does_not_hold_a_completed_turn_open(self) -> None:
        for command in ("python3 -m http.server", "sleep 1 & wait"):
            with self.subTest(command=command):
                rows = [
                    self.call(command=command),
                    self.result(),
                    *_turn_records(self.START + 3)[1:],
                ]
                row = self.row(rows, age=4)
                self.assertEqual("idle", row["state"])
                self.assertIsNone(row["work_in_flight_until"])
                self.assertEqual("idle", self.overlay_row(row, age=4)["state"])

    def test_automatically_backgrounded_bash_does_not_hold_a_completed_turn_open(self) -> None:
        result = self.result(backgroundTaskId="task-call")
        result["message"]["content"][0]["content"] = (
            "Command running in background with ID: task-call"
        )
        row = self.row([self.call(command="sleep 120"), result, *_turn_records(self.START + 3)[1:]])
        self.assertEqual(1, row["delegated_unpaired"])
        self.assertIsNone(row["work_in_flight_until"])
        self.assertEqual("idle", self.overlay_row(row)["state"])

    def background_bash(self, at: float = 0, call_id: str = "call") -> list[dict[str, Any]]:
        # Selected shapes measured in background-bash-completion-macos.jsonl.
        return [
            self.call(
                at, call_id=call_id, command="codex exec task < /dev/null", run_in_background=True
            ),
            self.result(at + 1, call_id=call_id, backgroundTaskId=f"task-{call_id}"),
            *_turn_records(self.START + at + 3)[1:],
        ]

    def bash_completion(
        self, *, form: str = "user", join: str = "tool-use-id", status: str = "completed"
    ) -> dict[str, Any]:
        text = (
            "<task-notification><task-id>task-call</task-id>"
            + ("<tool-use-id>call</tool-use-id>" if join == "tool-use-id" else "")
            + f"<output-file>synthetic.output</output-file><status>{status}</status>"
            "<summary>Background command ended</summary></task-notification>"
        )
        return {
            "type": form,
            "sessionId": TURN_SID,
            "timestamp": self.START + 5,
            **(
                {"message": {"role": "user", "content": text}}
                if form == "user"
                else {
                    "attachment": {
                        "type": "queued_command",
                        "commandMode": "task-notification",
                        "prompt": text,
                    }
                }
            ),
        }

    def test_batched_task_id_only_completions_settle_all(self) -> None:
        for text_blocks in (False, True):
            with self.subTest(text_blocks=text_blocks):
                notification = self.bash_completion(join="task-id")
                first = notification["message"]["content"]
                second = first.replace("task-call", "task-second")
                notification["message"]["content"] = (
                    [{"type": "text", "text": first}, {"type": "text", "text": second}]
                    if text_blocks
                    else first + "\n" + second
                )
                rows = [
                    *self.background_bash()[:2],
                    *self.background_bash(0, "second")[:2],
                    *_turn_records(self.START + 3)[1:],
                    notification,
                ]
                row = self.row(rows)
                self.assertEqual((0, "idle"), (row["delegated_unpaired"], row["state"]))
                self.assertIsNone(row["work_in_flight_until"])

    def test_batched_status_and_result_fields_cannot_cross_blocks(self) -> None:
        for text_blocks in (False, True):
            for completed_first in (False, True):
                for legacy_result in (False, True):
                    with self.subTest(
                        text_blocks=text_blocks,
                        completed_first=completed_first,
                        legacy_result=legacy_result,
                    ):
                        notification = self.bash_completion(join="task-id", status="running")
                        running = notification["message"]["content"]
                        completed = running.replace("task-call", "task-second").replace(
                            "<status>running</status>",
                            "<result>ended</result>"
                            if legacy_result
                            else "<status>completed</status>",
                        )
                        # A status-less block must not borrow the next block's result.
                        if legacy_result:
                            running = running.replace("<status>running</status>", "")
                        blocks = [completed, running] if completed_first else [running, completed]
                        notification["message"]["content"] = (
                            [{"type": "text", "text": block} for block in blocks]
                            if text_blocks
                            else "\n".join(blocks)
                        )
                        rows = [
                            *self.background_bash()[:2],
                            *self.background_bash(100, "second")[:2],
                            notification,
                        ]
                        notification["timestamp"] = self.START + 105
                        row = self.row(rows)
                        self.assertEqual((1, "working"), (row["delegated_unpaired"], row["state"]))
                        self.assertEqual(self.START + 900, row["work_in_flight_until"])

    def test_conflicting_ids_do_not_settle(self) -> None:
        for form in ("user", "attachment"):
            for known_other_task in (False, True):
                with self.subTest(form=form, known_other_task=known_other_task):
                    rows = [
                        *self.background_bash()[:2],
                        *(self.background_bash(0, "second")[:2] if known_other_task else []),
                        *_turn_records(self.START + 3)[1:],
                    ]
                    notification = self.bash_completion(form=form)
                    target = (
                        notification["message"] if form == "user" else notification["attachment"]
                    )
                    key = "content" if form == "user" else "prompt"
                    target[key] = target[key].replace(
                        "task-call", "task-second" if known_other_task else "unknown-task"
                    )
                    row = self.row([*rows, notification])
                    count = 2 if known_other_task else 1
                    self.assertEqual((count, "working"), (row["delegated_unpaired"], row["state"]))
                    self.assertEqual(self.START + 900, row["work_in_flight_until"])
                    rows.extend([notification, self.bash_completion(form=form)])
                    self.assertEqual(count - 1, self.row(rows)["delegated_unpaired"])
                    if known_other_task:
                        second = self.bash_completion(form=form, join="task-id")
                        target = second["message"] if form == "user" else second["attachment"]
                        target[key] = target[key].replace("task-call", "task-second")
                        rows.append(second)
                    row = self.row(rows)
                    self.assertEqual((0, "idle"), (row["delegated_unpaired"], row["state"]))
                    self.assertIsNone(row["work_in_flight_until"])

    def test_single_id_notifications_still_settle(self) -> None:
        for form in ("user", "attachment"):
            for join in ("tool-use-id", "task-id"):
                with self.subTest(form=form, join=join):
                    notification = self.bash_completion(form=form, join=join)
                    if join == "tool-use-id":
                        target = (
                            notification["message"]
                            if form == "user"
                            else notification["attachment"]
                        )
                        key = "content" if form == "user" else "prompt"
                        target[key] = target[key].replace("<task-id>task-call</task-id>", "")
                    row = self.row([*self.background_bash(), notification])
                    self.assertEqual((0, "idle"), (row["delegated_unpaired"], row["state"]))
                    self.assertIsNone(row["work_in_flight_until"])

    def test_sidechain_user_cannot_mask_parent_stop(self) -> None:
        sidechain_user = {
            "type": "user",
            "isSidechain": True,
            "sessionId": TURN_SID,
            "timestamp": self.START + 5,
            "message": {"role": "user", "content": "Synthetic child prompt"},
        }
        row = self.row([*self.background_bash(), sidechain_user, _turn_records(self.START + 6)[-1]])
        self.assertEqual(1, row["delegated_unpaired"])
        self.assertIsNone(row["work_in_flight_until"])
        self.assertEqual("idle", row["state"])

    def test_nonnotification_attachment_cannot_settle(self) -> None:
        notification = self.bash_completion(form="attachment")
        notification["attachment"]["commandMode"] = "other"
        row = self.row([*self.background_bash(), notification])
        self.assertEqual((1, "working"), (row["delegated_unpaired"], row["state"]))
        self.assertEqual(self.START + 900, row["work_in_flight_until"])

    def test_explicit_background_bash_holds_only_headless_rows(self) -> None:
        for entrypoint in ("sdk-cli", "cli", None):
            with self.subTest(entrypoint=entrypoint):
                rows = self.background_bash()
                row = self.row(rows, entrypoint=entrypoint)
                expected = "working" if entrypoint == "sdk-cli" else "idle"
                self.assertEqual(expected, row["state"])
                self.assertEqual(1, row["delegated_launches"])
                self.assertEqual(1, row["delegated_unpaired"])
                self.assertEqual("unattributed", row["delegated_visibility"])
                self.assertEqual(expected, self.overlay_row(row)["state"])

    def test_background_bash_launches_have_independent_caps(self) -> None:
        rows = self.background_bash()[:2]
        row = self.row(rows, age=900)
        self.assertEqual("waiting on 1 background task", row["state_detail"])
        self.assertEqual(self.START + 900, row["work_in_flight_until"])
        self.assertEqual("idle", self.row(rows, age=900.01)["state"])
        row = self.row([*rows, *self.background_bash(850, "new")], age=900)
        self.assertEqual("waiting on 2 background tasks", row["state_detail"])
        row = self.row([*rows, *self.background_bash(850, "new")], age=900.01)
        self.assertEqual("waiting on 1 background task", row["state_detail"])
        self.assertEqual(self.START + 1750, row["work_in_flight_until"])

    def test_completed_newer_bash_does_not_renew_older_wait(self) -> None:
        completion = self.bash_completion()
        completion["timestamp"] = self.START + 952
        completion["message"]["content"] = completion["message"]["content"].replace("call", "new")
        rows = [*self.background_bash()[:2], *self.background_bash(950, "new"), completion]
        row = self.row(rows, age=1000)
        self.assertEqual(1, row["delegated_unpaired"])
        self.assertEqual("idle", row["state"])
        self.assertIsNone(row["work_in_flight_until"])

    def test_background_bash_terminal_notifications_settle_both_completion_joins(self) -> None:
        for form in ("user", "attachment"):
            for join in ("tool-use-id", "task-id"):
                for status in ("completed", "failed", "killed"):
                    with self.subTest(form=form, join=join, status=status):
                        rows = [
                            *self.background_bash(),
                            self.bash_completion(form=form, join=join, status=status),
                        ]
                        row = self.row(rows)
                        self.assertEqual(0, row["delegated_unpaired"])
                        self.assertEqual("recorded", row["delegated_visibility"])
                        self.assertIsNone(row["work_in_flight_until"])
                        self.assertEqual("idle", row["state"])
                        self.assertEqual("idle", self.overlay_row(row)["state"])

    def test_background_bash_ignores_nonterminal_unmatched_and_foreign_completions(self) -> None:
        for form in ("user", "attachment"):
            for change in ({"isSidechain": True}, {"sessionId": "other"}, {"sessionId": None}, {}):
                with self.subTest(form=form, change=change):
                    completion = {**self.bash_completion(form=form), **change}
                    if not change:
                        completion = self.bash_completion(form=form, status="running")
                    row = self.row([*self.background_bash(), completion])
                    self.assertEqual(1, row["delegated_unpaired"])
                    self.assertEqual("working", self.overlay_row(row)["state"])
            notification = self.bash_completion(form=form, join="task-id")
            target = notification["message"] if form == "user" else notification["attachment"]
            key = "content" if form == "user" else "prompt"
            target[key] = target[key].replace("task-call", "unknown-task")
            self.assertEqual("working", self.row([*self.background_bash(), notification])["state"])

    def test_background_bash_wait_retires_on_new_prompt_interruption_and_session_end(self) -> None:
        for text in ("do something else", "[Request interrupted by user]"):
            with self.subTest(boundary=text):
                rows = [
                    *self.background_bash(),
                    {
                        "type": "user",
                        "sessionId": TURN_SID,
                        "timestamp": self.START + 6,
                        "message": {"role": "user", "content": text},
                    },
                    *_turn_records(self.START + 8)[1:],
                ]
                row = self.row(rows)
                self.assertEqual(1, row["delegated_unpaired"])
                self.assertIsNone(row["work_in_flight_until"])
                self.assertEqual("idle", self.overlay_row(row, stop_at=8)["state"])
        self.assertEqual(
            "idle", self.overlay_row(self.row(self.background_bash()), end=True)["state"]
        )

    def test_background_bash_requires_parent_owned_successful_acknowledgement(self) -> None:
        for other in ({"isSidechain": True}, {"sessionId": "other"}, {"sessionId": None}):
            for foreign_call in (False, True):
                with self.subTest(other=other, foreign_call=foreign_call):
                    call, result, *stop = self.background_bash()
                    row = self.row(
                        [{**call, **(other if foreign_call else {})}, {**result, **other}, *stop]
                    )
                    self.assertIsNone(row["work_in_flight_until"])
                    self.assertEqual("idle", self.overlay_row(row)["state"])
        call, result, *stop = self.background_bash()
        result["message"]["content"][0]["is_error"] = True
        self.assertEqual("idle", self.row([call, result, *stop])["state"])
        self.assertEqual("idle", self.row([call, *stop])["state"])

    def test_previous_turn_background_agent_does_not_hold_later_completed_turn_open(self) -> None:
        rows = [*self.background(), *_turn_records(self.START + 60)]
        row = self.row(rows, age=61)
        self.assertEqual(1, row["delegated_unpaired"])
        self.assertEqual(("idle", "awaiting your message"), (row["state"], row["state_detail"]))
        self.assertIsNone(row["work_in_flight_until"])

    def test_pre_tool_use_summary_does_not_retire_background_wait(self) -> None:
        rows = [
            *self.background(),
            _turn_records(self.START + 5, hookLabel="PreToolUse")[-1],
        ]
        row = self.row(rows)
        self.assertEqual("waiting on 1 background task", row["state_detail"])
        self.assertEqual(self.START + 900, row["work_in_flight_until"])
        self.assertEqual("working", self.overlay_row(row)["state"])

    def test_stop_continuation_feedback_does_not_retire_background_wait(self) -> None:
        for errors in ([], ["tests still fail"]):
            with self.subTest(hook_errors=errors):
                reply, stop = _turn_records(self.START + 6, hookErrors=errors)[1:]
                feedback = {
                    "type": "user",
                    "sessionId": TURN_SID,
                    "timestamp": self.START + 5.95,
                    "isMeta": True,
                    "message": {"role": "user", "content": "Stop hook feedback: tests still fail"},
                }
                rows = [*self.background(), reply, feedback, stop]
                row = self.row(rows)
                self.assertIsNone(row["turn_end_at"])
                self.assertEqual("waiting on 1 background task", row["state_detail"])
                self.assertEqual("working", self.overlay_row(row)["state"])
                ended = self.row([*rows, *_turn_records(self.START + 8)[1:]])
                self.assertEqual("idle", ended["state"])
                self.assertIsNone(ended["work_in_flight_until"])

    def test_human_prompts_without_intent_text_retire_in_flight_work(self) -> None:
        boundaries: list[dict[str, Any]] = [
            {
                "type": "attachment",
                "attachment": {
                    "type": "queued_command",
                    "commandMode": "prompt",
                    "origin": {"kind": "human"},
                    "prompt": "change direction",
                },
            },
            {
                "type": "user",
                "message": {
                    "role": "user",
                    "content": [{"type": "image", "source": {"type": "base64", "data": ""}}],
                },
            },
        ]
        for boundary in boundaries:
            for background in (False, True):
                with self.subTest(boundary=boundary["type"], background=background):
                    rows = [
                        *(self.background() if background else [self.call()]),
                        {"sessionId": TURN_SID, "timestamp": self.START + 6, **boundary},
                    ]
                    row = self.row(rows)
                    self.assertEqual("idle", row["state"])
                    self.assertIsNone(row["work_in_flight_until"])
                    rows.extend(_turn_records(self.START + 8)[1:])
                    ended = self.row(rows)
                    self.assertEqual(
                        ("idle", "awaiting your message"),
                        (ended["state"], ended["state_detail"]),
                    )
                    self.assertEqual("idle", self.overlay_row(ended, stop_at=8)["state"])

    def test_unvalidated_queued_attachments_do_not_retire_in_flight_work(self) -> None:
        attachment = {
            "type": "queued_command",
            "commandMode": "prompt",
            "origin": {"kind": "human"},
            "prompt": "change direction",
        }
        for change in (
            {"origin": {"kind": "task-notification"}},
            {"origin": None},
            {"commandMode": "command"},
            {"commandMode": None},
            {"type": "other"},
        ):
            for background in (False, True):
                with self.subTest(change=change, background=background):
                    rows = [
                        *(self.background() if background else [self.call()]),
                        {
                            "type": "attachment",
                            "sessionId": TURN_SID,
                            "timestamp": self.START + 6,
                            "attachment": {**attachment, **change},
                        },
                    ]
                    self.assertEqual("working", self.row(rows)["state"])

    def test_unacknowledged_or_retired_background_launch_does_not_suppress_stop(self) -> None:
        call = self.call(name="Agent", run_in_background=True)
        for acknowledged in (False, True):
            for text in (None, "[Request interrupted by user]", "do something else"):
                if acknowledged and text is None:
                    continue
                with self.subTest(acknowledged=acknowledged, boundary=text):
                    rows = [call, *([self.result(agentId="child")] if acknowledged else [])]
                    if text is not None:
                        rows.append(
                            {
                                "type": "user",
                                "sessionId": TURN_SID,
                                "timestamp": self.START + 2,
                                "message": {"role": "user", "content": text},
                            }
                        )
                        interrupted = self.row(rows)
                        self.assertIsNone(interrupted["work_in_flight_until"])
                        self.assertEqual("idle", interrupted["state"])
                    rows.extend(_turn_records(self.START + 3)[1:])
                    row = self.row(rows)
                    self.assertIsNone(row["work_in_flight_until"])
                    self.assertEqual("idle", row["state"])
                    self.assertEqual("idle", self.overlay_row(row)["state"])

    def test_background_launch_and_acknowledgement_must_belong_to_the_parent(self) -> None:
        for other in ({"isSidechain": True}, {"sessionId": "other-session"}, {"sessionId": None}):
            for foreign_call in (False, True):
                with self.subTest(other=other, foreign_call=foreign_call):
                    rows = [
                        {
                            **self.call(name="Agent", run_in_background=True),
                            **(other if foreign_call else {}),
                        },
                        {**self.result(agentId="child"), **other},
                        *_turn_records(self.START + 3)[1:],
                    ]
                    row = self.row(rows)
                    self.assertIsNone(row["work_in_flight_until"])
                    self.assertEqual("idle", self.overlay_row(row)["state"])

    def test_foreign_background_completion_and_boundaries_do_not_retire_parent_work(self) -> None:
        for other in ({"isSidechain": True}, {"sessionId": "other-session"}, {"sessionId": None}):
            completion: dict[str, Any] = {
                "type": "user",
                "sessionId": TURN_SID,
                "timestamp": self.START + 5,
                "message": {
                    "content": "<task-notification><tool-use-id>call</tool-use-id><status>completed</status></task-notification>"
                },
            }
            boundaries = [
                *_turn_records(self.START + 50),
                {
                    "type": "user",
                    "timestamp": self.START + 51,
                    "message": {"role": "user", "content": "[Request interrupted by user]"},
                },
            ]
            attachment = {
                "type": "attachment",
                "sessionId": TURN_SID,
                "timestamp": self.START + 5,
                "attachment": {
                    "type": "queued_command",
                    "commandMode": "task-notification",
                    "prompt": completion["message"]["content"],
                },
            }
            for records_ in ([completion], [attachment], boundaries):
                with self.subTest(other=other, records=records_):
                    row = self.row([*self.background(), *[{**r, **other} for r in records_]])
                    self.assertEqual("working", self.overlay_row(row)["state"])
                    self.assertEqual(self.START + 900, row["work_in_flight_until"])

    def test_waiting_detail_counts_only_current_turn_agent_task_and_explicit_bash_launches(
        self,
    ) -> None:
        rows = [
            *self.background(),
            _turn_records(self.START + 60)[0],
        ]
        for at, name in ((30, "Agent"), (32, "Task"), (34, "Bash"), (36, "Monitor")):
            rows.extend(
                [
                    self.call(at, name=name, call_id=name, run_in_background=True),
                    self.result(at + 1, call_id=name, agentId=f"child-{name}"),
                ]
            )
        rows.extend(_turn_records(self.START + 60)[1:])
        row = self.row(rows)
        self.assertEqual(5, row["delegated_unpaired"])
        self.assertEqual("waiting on 3 background tasks", row["state_detail"])
        self.assertEqual(self.START + 934, row["work_in_flight_until"])

    def test_waiting_detail_excludes_current_turn_launches_past_their_cap(self) -> None:
        rows = [
            *self.background(),
            self.call(850, name="Agent", call_id="new", run_in_background=True),
            self.result(851, call_id="new", agentId="new-child"),
        ]
        self.assertEqual("waiting on 2 background tasks", self.row(rows, age=900)["state_detail"])
        row = self.row(rows, age=900.01)
        self.assertEqual(2, row["delegated_unpaired"])
        self.assertEqual("waiting on 1 background task", row["state_detail"])
        self.assertEqual(self.START + 1750, row["work_in_flight_until"])
        self.assertEqual("idle", self.row(rows, age=1750.01)["state"])

    def test_task_output_completion_keeps_its_existing_pairing(self) -> None:
        rows = [
            *self.background(),
            self.call(5, name="TaskOutput", call_id="output", task_id="child"),
            self.result(6, call_id="output", task={"status": "completed"}),
            *_turn_records(self.START + 7)[1:],
        ]
        row = self.row(rows, age=8)
        self.assertEqual(0, row["delegated_unpaired"])
        self.assertEqual(("idle", "awaiting your message"), (row["state"], row["state_detail"]))

    def test_foreground_work_does_not_extend_the_background_stop_exception(self) -> None:
        rows = [*self.background(), self.call(850, name="Read", call_id="read")]
        row = self.row(rows, age=890)
        self.assertEqual(self.START + 900, row["work_in_flight_until"])
        row = self.row(rows, age=1000)
        self.assertEqual("running Read", row["state_detail"])
        self.assertIsNone(row["work_in_flight_until"])
        self.assertEqual("idle", self.overlay_row(row, age=1000, stop_at=860)["state"])

    def test_background_work_does_not_extend_the_foreground_detail(self) -> None:
        rows = [
            self.call(message_id="parallel"),
            self.call(
                850, name="Agent", call_id="agent", message_id="parallel", run_in_background=True
            ),
            self.result(851, call_id="agent", agentId="child"),
        ]
        row = self.row(rows, age=1000)
        self.assertEqual("waiting on 1 background task", row["state_detail"])
        self.assertEqual(self.START + 1750, row["work_in_flight_until"])

    def test_background_work_outlives_the_parent_stop_and_a_quiet_child(self) -> None:
        row = self.row(self.background(), child_age=120)
        self.assertEqual(1, row["delegated_unpaired"])
        self.assertEqual(
            ("working", "waiting on 1 background task"), (row["state"], row["state_detail"])
        )
        self.assertIsNone(row["turn_end_at"])
        row = self.overlay_row(row)
        self.assertEqual(
            ("working", "waiting on 1 background task"), (row["state"], row["state_detail"])
        )
        self.assertIsNone(row["finished_at"])
        self.assertEqual(
            "idle", self.overlay_row(self.row(self.background(), age=1000), age=1000)["state"]
        )

    def test_completion_and_real_stops_still_settle_without_waiting_for_freshness(self) -> None:
        rows = self.background()
        completion: dict[str, Any] = {
            "type": "user",
            "sessionId": TURN_SID,
            "timestamp": self.START + 5,
            "message": {
                "content": "<task-notification><tool-use-id>call</tool-use-id><status>completed</status></task-notification>"
            },
        }
        attachment = {
            "type": "attachment",
            "sessionId": TURN_SID,
            "timestamp": self.START + 5,
            "attachment": {
                "type": "queued_command",
                "commandMode": "task-notification",
                "prompt": completion["message"]["content"],
            },
        }
        for notification in (completion, attachment):
            with self.subTest(form=notification["type"]):
                row = self.row([*rows, notification, *_turn_records(self.START + 7)[1:]], age=8)
                self.assertEqual(0, row["delegated_unpaired"])
                self.assertEqual(
                    ("idle", "awaiting your message"), (row["state"], row["state_detail"])
                )
                self.assertEqual("idle", self.overlay_row(row, age=8)["state"])
        self.assertEqual("idle", self.row(_turn_records(self.START + 3), age=4)["state"])

    def test_newer_completed_launch_does_not_renew_an_older_outstanding_launch(self) -> None:
        rows = [
            *self.background(),
            self.call(950, name="Agent", call_id="new", run_in_background=True),
            self.result(951, call_id="new", agentId="new-child"),
            {
                "type": "user",
                "sessionId": TURN_SID,
                "timestamp": self.START + 952,
                "message": {
                    "content": "<task-notification><tool-use-id>new</tool-use-id><status>completed</status></task-notification>"
                },
            },
            *_turn_records(self.START + 955)[1:],
        ]
        self.assertEqual("idle", self.row(rows, age=1000)["state"])

    def test_input_tools_and_permission_notifications_outrank_the_extended_work(self) -> None:
        for rows in (
            [self.call(), self.call(10, name="AskUserQuestion", call_id="ask")],
            self.background(),
            self.background_bash(),
        ):
            with self.subTest(background=len(rows) > 2):
                state_of().hook_notifications[TURN_SID[:8]] = {
                    "ts": self.START + 100,
                    "message": "permission requested",
                    "notification_type": "permission_prompt",
                }
                row = self.row(rows)
                self.assertEqual("needs_input", row["state"])
                self.assertIsNotNone(row["blocked_since"])
                self.assertIsNone(row["turn_end_at"])

    def test_permission_overlay_outranks_tools_and_background_work(self) -> None:
        for rows in ([self.call()], self.background(), self.background_bash()):
            with self.subTest(background=len(rows) > 1):
                row = self.overlay_row(self.row(rows), prompt=True)
                self.assertEqual("needs_input", row["state"])
                self.assertEqual(self.START + 100, row["blocked_since"])

    def test_observed_end_stops_tool_and_background_work_including_fresh_child_tail(self) -> None:
        for rows in ([self.call()], self.background()):
            with self.subTest(background=len(rows) > 1):
                row = self.overlay_row(self.row(rows, child_age=10), end=True)
                self.assertEqual("idle", row["state"])
                self.assertFalse(row["active"])
                self.assertEqual(self.START + 110, row["ended_at"])
                self.assertIsNone(row["work_in_flight_until"])

    def test_configured_cap_is_measured_from_launch_not_recent_bookkeeping(self) -> None:
        with config_patch(claude_tool_in_flight_max_sec=100):
            for rows in ([self.call()], self.background()):
                with self.subTest(background=len(rows) > 1):
                    self.assertEqual("idle", self.row(rows)["state"])


class TheTurnStopRecordIsTheScorersRecordTest(unittest.TestCase):
    """`claude_data.is_turn_stop_record` and the scorer's `_transcript_stop`, over one table."""

    # Each row: a change to the summary, the conversation records before it, and the verdict.
    # A `user` record between the last reply and the summary is a hook's or a goal's feedback,
    # which keeps the turn going (verifier S1); a summary with no reply before it vouches for
    # nothing.
    TABLE: tuple[tuple[dict[str, Any], tuple[str, ...], bool], ...] = (
        ({}, ("user", "assistant"), True),
        ({"preventedContinuation": True}, ("user", "assistant"), True),
        ({}, ("user", "assistant", "user"), False),
        ({}, ("assistant", "user"), False),
        ({}, (), False),
        ({"isSidechain": True}, ("assistant",), False),
        ({"subtype": "away_summary"}, ("assistant",), False),
        ({"type": "user"}, ("assistant",), False),
        ({"isSidechain": None}, ("assistant",), False),
        ({"preventedContinuation": None}, ("assistant",), False),
        ({"sessionId": None}, ("assistant",), False),
        # Verifier S2: only the Stop hooks' summary is a stop. 2.1.287's Stop path writes no
        # `hookLabel`; its reader knows a PreToolUse one, written mid-turn.
        ({"hookLabel": "Stop"}, ("user", "assistant"), True),
        ({"hookLabel": "PreToolUse"}, ("user", "assistant"), False),
        ({"hookLabel": "SubagentStop"}, ("user", "assistant"), False),
        ({"hookLabel": None}, ("user", "assistant"), False),
    )

    def test_both_readers_agree_on_every_shape(self) -> None:
        import sys  # noqa: PLC0415 - the scorer is only imported here

        scripts = str(Path(__file__).parents[4] / "scripts")
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
        import mark_abstention  # noqa: PLC0415 - the scorer is only measured here

        stamp = "2026-01-01T00:00:05Z"
        for change, before, expected in self.TABLE:
            replies = [
                {"type": kind, "sessionId": TURN_SID, "timestamp": "2026-01-01T00:00:04Z",
                 "message": {"role": kind, "content": "x"}}
                for kind in before
            ]  # fmt: skip
            record = {
                "type": "system",
                "subtype": "stop_hook_summary",
                "isSidechain": False,
                "preventedContinuation": False,
                "sessionId": TURN_SID,
                "timestamp": stamp,
                **change,
            }
            with self.subTest(change=change, before=before), tempfile.TemporaryDirectory() as tmp:
                after = before[-1] if before else None
                self.assertIs(expected, claude_data.is_turn_stop_record(record, after))
                path = Path(tmp) / "t.jsonl"
                path.write_text("".join(json.dumps(row) + "\n" for row in [*replies, record]))
                scored = mark_abstention._transcript_stop(
                    str(path), TURN_SID[:8], records.parse_ts(stamp) or 0.0
                )
                self.assertIs(expected, scored)
