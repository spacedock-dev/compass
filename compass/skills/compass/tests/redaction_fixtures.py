"""Synthetic harness stores. Only neutral, equal-width placeholders reach the input files."""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
from typing import TYPE_CHECKING, Any
from unittest import mock

from compass_runtime import sessions
from compass_runtime.collectors import antigravity, cursor, opencode

from . import (
    fixtures,
    kilo_fixture,
    kimi_records,
    qwen_records,
    test_copilot,
    test_gemini_antigravity,
)

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

BODY = "Q" * 36
MARKER = "gh" + "p_" + BODY
SLOT = "slot" + "Z" * 36
MODEL = "model " + SLOT
CHILD = "child " + SLOT
PROMPT = "Investigate " + SLOT
TITLE = "title " + SLOT
INPUT = "inspect " + SLOT
OUTPUT = "result " + SLOT
TASK = "task " + SLOT
TOOL = "tool " + SLOT
TRANSCRIPTS = ("claude", "codex", "pi", "omp", "gemini", "copilot", "droid", "kimi", "qwen")
CHILD_ID = "12345678-1234-4567-abcd-123456789abc"


def _witnesses(text: str, data: Any, decoded_tools: set[tuple[str, str]]) -> None:
    # Most tool arguments never reach a card. Check their presence at
    # the read boundary so dropping a fixture cannot make this pass.
    if SLOT in text:
        for key in TRANSCRIPTS:
            for field in ("input", "output"):
                if f"{key} {field} {SLOT}" in text:
                    decoded_tools.add((key, field))
    if isinstance(data, dict):
        if data.get("type") == "custom-title" and data.get("customTitle") == "title " + MARKER:
            decoded_tools.add(("claude", "title"))
        if data.get("type") == "tool" and data.get("tool") == "tool " + MARKER:
            decoded_tools.add(("opencode", "tool"))


@contextlib.contextmanager
def planted() -> Iterator[set[tuple[str, str]]]:
    """Substitute before extraction, including the binary model and lineage reads."""
    decoded_tools: set[tuple[str, str]] = set()
    isdir = os.path.isdir
    decode = json.JSONDecoder.decode
    connect = sqlite3.connect
    session_text = opencode._session_text
    blob = cursor._blob
    tail = antigravity._model_tail
    field = antigravity.protobuf_first

    fallback = sessions.bounded_project_label

    def encoded(config: Any, dirname: str) -> str:
        label = fallback(config, dirname.replace(SLOT, MARKER))
        if dirname == SLOT and "REDACTED" in label and BODY not in label:
            decoded_tools.add(("droid", "encoded"))
        return label

    def decoded(decoder: json.JSONDecoder, text: str) -> Any:
        data = decode(decoder, text.replace(SLOT, MARKER))
        _witnesses(text, data, decoded_tools)
        return data

    def opened(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        db: sqlite3.Connection = connect(*args, **kwargs)
        db.text_factory = lambda raw: raw.decode().replace(SLOT, MARKER)
        return db

    def binary(value: Any) -> Any:
        return value.replace(SLOT.encode(), MARKER.encode()) if isinstance(value, bytes) else value

    def message(*args: Any, **kwargs: Any) -> tuple[bytes, bool]:
        data, clipped = blob(*args, **kwargs)
        return binary(data), clipped

    def generation(con: Any) -> tuple[bool, bytes | None]:
        ok, data = tail(con)
        return ok, binary(data)

    with (
        # Cursor admits only an existing workspace. Keep the on-disk name neutral.
        mock.patch.object(
            os.path,
            "isdir",
            lambda path: isdir(path.replace(MARKER, SLOT) if isinstance(path, str) else path),
        ),
        mock.patch.object(sessions, "bounded_project_label", encoded),
        mock.patch.object(json.JSONDecoder, "decode", decoded),
        mock.patch.object(sqlite3, "connect", opened),
        mock.patch.object(opencode, "_session_text", lambda raw: session_text(binary(raw))),
        mock.patch.object(cursor, "_blob", message),
        mock.patch.object(antigravity, "_model_tail", generation),
        mock.patch.object(antigravity, "protobuf_first", lambda *a: binary(field(*a))),
    ):
        yield decoded_tools


def _cursor(root: Path, sid: str, cwd: str, when: float) -> None:
    (root / SLOT).mkdir()
    for identity in (sid, CHILD_ID):
        if identity != sid:
            with mock.patch.object(fixtures, "CURSOR_MODEL", MODEL):
                fixtures.build_cursor(root, when, identity, PROMPT)
        with contextlib.closing(sqlite3.connect(root / "w" / identity / "store.db")) as db:
            meta = json.loads(bytes.fromhex(db.execute("SELECT value FROM meta").fetchone()[0]))
            meta.update(workspacePath=cwd, name=TITLE)
            if identity != sid:
                meta["subagentInfo"] = {"rootParentAgentId": sid, "typeName": CHILD}
            db.execute("UPDATE meta SET value=?", (json.dumps(meta).encode().hex(),))
            db.commit()


def _qwen(root: Path, sid: str, cwd: str, when: float) -> None:
    call = qwen_records.answered("b", "a", when, 10)
    call["model"] = MODEL
    call["message"]["parts"].append(
        {"functionCall": {"name": TOOL, "args": {"path": f"qwen input {SLOT}"}}}
    )
    result = qwen_records.tool_done("c", "b", when)
    result["message"]["parts"][0]["functionResponse"].update(
        name=TOOL, response={"output": f"qwen output {SLOT}"}
    )
    entries = [
        qwen_records.said("a", None, when, TITLE),
        call,
        result,
        qwen_records.said("d", "c", when, PROMPT),
    ]
    for entry in entries:
        entry["cwd"] = cwd
    qwen_records.store(root, sid, entries, when, helper=CHILD, model=MODEL)


def _database(key: str, root: Path, sid: str, cwd: str, when: float) -> None:
    if key == "copilot":
        test_copilot.write_ledger(root, [])
        test_copilot.add_model_row(root, sid, None, MODEL, 10, fixtures._iso(when))
    elif key == "antigravity":
        directory = root / "conversations"
        main = directory / f"{sid}.db"
        fixtures.write_antigravity_metadata(main, b"")
        with contextlib.closing(sqlite3.connect(main)) as db:
            step = (
                fixtures.protobuf_bytes_field(1, fixtures.protobuf_int_field(1, int(when)))
                + fixtures.protobuf_bytes_field(30, OUTPUT.encode())
                + fixtures.protobuf_bytes_field(31, INPUT.encode())
            )
            db.execute("INSERT INTO steps VALUES (0,15,?)", (step,))
            db.commit()
        child = directory / f"{CHILD_ID}.db"
        field = fixtures.protobuf_bytes_field
        fixtures.write_antigravity_metadata(
            child, field(5, sid.encode()) + field(8, field(2, CHILD.encode()))
        )
        for path in directory.glob("*.db"):
            test_gemini_antigravity._write_antigravity_generations(
                path, [test_gemini_antigravity._generation_blob(MODEL.encode())]
            )
        (root / "cache/last_conversations.json").write_text(
            json.dumps({cwd: sid}), encoding="utf-8"
        )
    elif key == "cursor":
        _cursor(root, sid, cwd, when)
    elif key == "goose":
        with contextlib.closing(sqlite3.connect(root / "sessions.db")) as db:
            db.execute("UPDATE sessions SET working_dir=?, description=?", (cwd, TITLE))
            db.execute(
                "INSERT INTO sessions SELECT ?, ?, working_dir, updated_at, 'subagent', id, NULL FROM sessions",
                (CHILD_ID, CHILD),
            )
            for role, content in (("user", PROMPT), ("assistant", OUTPUT)):
                db.execute(
                    "INSERT INTO messages VALUES (?,?,?,?)",
                    (sid, role, int(when), json.dumps([{"type": "text", "text": content}])),
                )
            db.commit()
    elif key == "kimi":
        kimi_records.KimiStore(root).session(
            sid,
            kimi_records.metadata(when),
            kimi_records.prompt(when),
            kimi_records.spawned(when, "agent-0", description=CHILD),
            kimi_records.usage(when, 10, MODEL),
            kimi_records.tool_call(when, name=TOOL, text=f"kimi input {SLOT}"),
            kimi_records.tool_result(when, "call-x", text=f"kimi output {SLOT}"),
            helpers={"agent-0": [kimi_records.profile_bind(when, MODEL, agent="agent-0")]},
            when=when,
            title=TITLE,
            lastPrompt=PROMPT,
            cwd=cwd,
        )
    elif key == "kilo":
        with kilo_fixture.store(root / "kilo.db") as db:
            db.execute("UPDATE session SET directory=?, title=?", (cwd, TITLE))
            kilo_fixture.add_session(
                db, CHILD_ID, when=when, title=CHILD, parent=sid, directory=cwd, model=MODEL
            )
            reply = kilo_fixture.add_reply(db, sid, when=when + 0.001)
            tool = kilo_fixture.tool_data(
                "bash", "completed", started=when, tool_input={"command": INPUT}
            )
            kilo_fixture.add_tool(db, sid, reply, tool, when=when + 0.001)
    elif key == "opencode":
        with contextlib.closing(sqlite3.connect(root / "opencode.db")) as db:
            db.execute("UPDATE session SET directory=?, title=?", (cwd, TITLE))
            db.execute(
                "INSERT INTO session SELECT ?,id,directory,?,time_updated,NULL,model FROM session",
                (CHILD_ID, CHILD),
            )
            millis = int(when * 1000)
            db.execute(
                "INSERT INTO message VALUES ('reply',?,?,?,?)",
                (sid, millis + 1, millis + 1, json.dumps({"role": "assistant", "modelID": MODEL})),
            )
            db.execute(
                "INSERT INTO part VALUES ('tool','msg_user',?,?,?,?)",
                (
                    sid,
                    millis + 1,
                    millis + 1,
                    json.dumps(
                        {
                            "type": "tool",
                            "tool": TOOL,
                            "state": {"input": {"command": INPUT}, "output": OUTPUT},
                        }
                    ),
                ),
            )
            db.commit()


def _transcript(key: str, path: Path, sid: str, cwd: str, when: float) -> None:
    stamp = fixtures._iso(when)
    rows = [
        json.loads(line.replace("/w/proj", cwd.replace("\\", "\\\\")))
        for line in path.read_text(encoding="utf-8").splitlines()
    ]
    tool_input = f"{key} input {SLOT}"
    tool_output = f"{key} output {SLOT}"
    use = {"type": "tool_use", "id": "call", "name": "Bash", "input": {"command": tool_input}}
    result = {"type": "tool_result", "tool_use_id": "call", "content": tool_output}
    if key in ("claude", "droid"):
        assistant = {
            "type": "assistant" if key == "claude" else "message",
            "timestamp": stamp,
            "message": {
                "role": "assistant",
                "model": MODEL,
                "content": [{"type": "text", "text": OUTPUT}, use],
                "usage": {"output_tokens": 10},
            },
        }
        if key == "claude":
            rows[0].update(cwd=cwd, sessionId=sid)
            rows[0]["message"]["role"] = "user"
            member = path.with_name(CHILD_ID + ".jsonl")
            teammate = {"teamName": "session-" + sid[:8], "sessionId": CHILD_ID, "agentName": CHILD}
            fixtures._jsonl(member, [{**rows[0], **teammate}, {**assistant, **teammate}], when)
            worker = member.with_suffix("") / "subagents/agent-def456.jsonl"
            fixtures._jsonl(worker, [assistant], when)
            worker.with_suffix(".meta.json").write_text(
                json.dumps({"name": CHILD}), encoding="utf-8"
            )
            rows[1] = {"type": "custom-title", "customTitle": TITLE}
            child = path.with_suffix("") / "subagents/agent-abc123.jsonl"
            fixtures._jsonl(child, [{**assistant, "isSidechain": True}], when)
            child.with_suffix(".meta.json").write_text(
                json.dumps({"name": CHILD}), encoding="utf-8"
            )
        else:
            rows[0].pop("cwd", None)
            rows[0]["sessionTitle"] = TITLE
        rows.extend(
            [
                assistant,
                {
                    "type": rows[0]["type"] if key == "claude" else "message",
                    "timestamp": stamp,
                    "message": {"role": "user", "content": [result]},
                },
            ]
        )
        if key == "claude":
            rows.append(
                {
                    **rows[0],
                    "uuid": "u2",
                    "message": {"role": "user", "content": "Continue " + SLOT},
                }
            )
            rows[0]["timestamp"] = fixtures._iso(when - 2)
    elif key == "codex":
        model = {
            "type": "turn_context",
            "timestamp": stamp,
            "payload": {"model": MODEL, "cwd": cwd},
        }
        child_meta = {
            **rows[0],
            "payload": {
                "id": CHILD_ID,
                "cwd": cwd,
                "thread_source": "subagent",
                "agent_nickname": CHILD,
                "source": {"subagent": {"thread_spawn": {"parent_thread_id": sid}}},
            },
        }
        fixtures._jsonl(path.with_name("rollout-child.jsonl"), [child_meta, model, rows[1]], when)
        rows.append(model)
        items = (
            {
                "type": "function_call",
                "name": "update_plan",
                "arguments": json.dumps({"plan": [{"step": TASK, "status": "in_progress"}]}),
            },
            {
                "type": "function_call",
                "name": "exec_command",
                "arguments": json.dumps({"cmd": tool_input}),
                "call_id": "call",
            },
            {"type": "function_call_output", "call_id": "call", "output": tool_output},
            {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": OUTPUT}],
            },
        )
        rows.extend(
            {"type": "response_item", "timestamp": stamp, "payload": item} for item in items
        )
    elif key in ("pi", "omp"):
        rows.extend(
            [
                {
                    "type": "session_info",
                    "id": "info",
                    "parentId": "user0001",
                    "timestamp": stamp,
                    "name": TITLE,
                },
                {
                    "type": "message",
                    "id": "call",
                    "parentId": "info",
                    "timestamp": stamp,
                    "message": {
                        "role": "assistant",
                        "provider": "provider " + SLOT,
                        "model": MODEL,
                        "content": [
                            {"type": "toolCall", "name": TOOL, "arguments": {"command": tool_input}}
                        ],
                    },
                },
                {
                    "type": "message",
                    "id": "reply",
                    "parentId": "call",
                    "timestamp": stamp,
                    "message": {
                        "role": "toolResult",
                        "content": [{"type": "text", "text": tool_output}],
                    },
                },
            ]
        )
        if key == "omp":
            task_header = {**rows[1], "id": CHILD_ID, "parentSession": sid, "forkTrigger": "task"}
            # OMP names a worker by filename, not by a field decoded from JSON.
            filename = CHILD.replace(SLOT, MARKER) + ".jsonl"
            fixtures._jsonl(path.with_suffix("") / filename, [task_header, *rows[2:]], when)
    elif key == "gemini":
        rows.append(
            {
                "type": "gemini",
                "timestamp": stamp,
                "toolCalls": [
                    {"name": TOOL, "args": {"command": tool_input}, "result": tool_output}
                ],
            }
        )
    elif key == "copilot":
        for kind, data in (
            ("tool.execution_start", {"toolName": TOOL, "arguments": {"command": tool_input}}),
            ("tool.execution_complete", {"result": {"content": tool_output}}),
            ("subagent.started", {"agentName": CHILD, "model": MODEL, "toolCallId": "call"}),
        ):
            rows.append({"type": kind, "timestamp": stamp, "data": data})
    fixtures._jsonl(path, rows, when)


def stores(home: Path, when: float) -> dict[str, str]:
    paths = {name: str(home / "empty" / name) for name in fixtures.STORE_CONSTANTS}
    for i, (key, builder) in enumerate(fixtures.HARNESSES, 1):
        root = home / key
        sid = f"{i:08d}-3456-4890-abcd-ef1234567890"
        cwd = str(home / key / SLOT)
        with mock.patch.multiple(fixtures, CURSOR_MODEL=MODEL, OPENCODE_MODEL=MODEL):
            paths.update(builder(root, when, sid, PROMPT))
        if key == "claude":
            (root / SLOT / ".git").mkdir(parents=True)
            cwd = str(root / SLOT / ".claude" / "worktrees" / SLOT)
        if key == "droid":
            (root / "proj").rename(root / SLOT)
        for path in list(root.rglob("*.jsonl")):
            _transcript(key, path, sid, cwd, when)
        if key == "claude":
            task = root / "tasks" / sid / "1.json"
            task.parent.mkdir(parents=True)
            task.write_text(
                json.dumps(
                    {
                        "id": "1",
                        "subject": TASK,
                        "activeForm": "active " + SLOT,
                        "status": "in_progress",
                    }
                ),
                encoding="utf-8",
            )
        if key == "qwen":
            _qwen(root, sid, cwd, when)
        _database(key, root, sid, cwd, when)
        for path in root.rglob("*"):
            if path.is_file():
                os.utime(path, (when, when))
    return paths
