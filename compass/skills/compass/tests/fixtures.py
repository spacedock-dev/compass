from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sqlite3
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from . import kilo_fixture, kimi_records, qwen_records

if TYPE_CHECKING:
    from pathlib import Path


def protobuf_varint(value: int) -> bytes:
    encoded = bytearray()
    while value > 0x7F:
        encoded.append((value & 0x7F) | 0x80)
        value >>= 7
    encoded.append(value)
    return bytes(encoded)


def protobuf_bytes_field(number: int, value: bytes) -> bytes:
    return protobuf_varint((number << 3) | 2) + protobuf_varint(len(value)) + value


def protobuf_int_field(number: int, value: int) -> bytes:
    return protobuf_varint(number << 3) + protobuf_varint(value)


def write_antigravity_metadata(path: Path, blob: bytes) -> None:
    with contextlib.closing(sqlite3.connect(path)) as connection:
        connection.execute("CREATE TABLE trajectory_metadata_blob (id TEXT PRIMARY KEY, data BLOB)")
        connection.execute("INSERT INTO trajectory_metadata_blob VALUES ('main', ?)", (blob,))
        connection.commit()


STORE_CONSTANTS = (
    "PROJECTS_DIR",
    "TASKS_DIR",
    "TEAMS_DIR",
    "CODEX_SESSIONS_DIR",
    "PI_SESSIONS_DIR",
    "OMP_SESSIONS_DIR",
    "GEMINI_TMP",
    "ANTIGRAVITY_CLI_DIR",
    "COPILOT_DIR",
    "OPENCODE_DATA",
    "CURSOR_CHATS",
    "GOOSE_DB",
    "FACTORY_PROJECTS",
    "KILO_DB",
    "KIMI_SESSIONS_DIR",
    "QWEN_PROJECTS_DIR",
)


def _iso(when: float) -> str:
    return datetime.fromtimestamp(when, tz=UTC).isoformat()


def _jsonl(path: Path, records: list[dict[str, Any]], when: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(record) for record in records) + "\n", encoding="utf-8")
    os.utime(path, (when, when))


def _sqlite(path: Path, statements: list[tuple[str, tuple[Any, ...]]], when: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path))
    try:
        for sql, params in statements:
            con.execute(sql, params)
        con.commit()
    finally:
        con.close()
    os.utime(path, (when, when))


def build_claude(root: Path, when: float, sid: str, title: str) -> dict[str, str]:
    projects = root / "projects"
    _jsonl(
        projects / "-w-proj" / f"{sid}.jsonl",
        [
            {"type": "user", "uuid": "u1", "timestamp": _iso(when), "message": {"content": title}},
            {
                "type": "assistant",
                "timestamp": _iso(when),
                "message": {"usage": {"output_tokens": 10}, "content": []},
            },
        ],
        when,
    )
    return {"PROJECTS_DIR": str(projects), "TASKS_DIR": str(root / "tasks")}


def build_codex(root: Path, when: float, sid: str, title: str) -> dict[str, str]:
    _jsonl(
        root / "2024" / "01" / "02" / "rollout-1.jsonl",
        [
            {
                "type": "session_meta",
                "timestamp": _iso(when),
                "payload": {"id": sid, "cwd": "/w/proj"},
            },
            {
                "type": "event_msg",
                "timestamp": _iso(when),
                "payload": {"type": "task_started", "started_at": when},
            },
            {
                "type": "event_msg",
                "timestamp": _iso(when),
                "payload": {"type": "user_message", "message": title},
            },
        ],
        when,
    )
    return {"CODEX_SESSIONS_DIR": str(root)}


def build_pi(root: Path, when: float, sid: str, title: str) -> dict[str, str]:
    _jsonl(
        root / "--w-proj--" / f"2026-07-29_{sid}.jsonl",
        [
            {"type": "session", "version": 3, "id": sid, "timestamp": _iso(when), "cwd": "/w/proj"},
            {
                "type": "message",
                "id": "user0001",
                "parentId": None,
                "timestamp": _iso(when),
                "message": {"role": "user", "content": title, "timestamp": int(when * 1000)},
            },
        ],
        when,
    )
    return {"PI_SESSIONS_DIR": str(root)}


def build_omp(root: Path, when: float, sid: str, title: str) -> dict[str, str]:
    _jsonl(
        root / "-w-proj" / f"2026-07-29_{sid}.jsonl",
        [
            {"type": "title", "title": title, "v": 1},
            {"type": "session", "version": 3, "id": sid, "timestamp": _iso(when), "cwd": "/w/proj"},
            {
                "type": "message",
                "id": "user0001",
                "parentId": None,
                "timestamp": _iso(when),
                "message": {"role": "user", "content": title, "timestamp": int(when * 1000)},
            },
        ],
        when,
    )
    return {"OMP_SESSIONS_DIR": str(root)}


def build_gemini(root: Path, when: float, sid: str, title: str) -> dict[str, str]:
    _jsonl(
        root / "proj" / "chats" / f"session-{sid}.jsonl",
        [
            {"sessionId": sid, "kind": "main", "directories": ["/w/proj"]},
            {"type": "user", "timestamp": _iso(when), "content": title},
        ],
        when,
    )
    return {"GEMINI_TMP": str(root)}


def build_antigravity(root: Path, when: float, sid: str, title: str) -> dict[str, str]:
    conversations = root / "conversations"
    _sqlite(
        conversations / f"{sid}.db",
        [("CREATE TABLE steps (idx INTEGER, step_type INTEGER, metadata BLOB)", ())],
        when,
    )
    cache = root / "cache" / "last_conversations.json"
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({f"/w/{title}": sid}), encoding="utf-8")
    # The CLI log is where the prompt comes from, and without one this fixture
    # produced a row with no `title` and no `last_prompt` at all. Every
    # cross-harness assertion about published prompt text passed on it by
    # asserting nothing. `workspaceDirs` names `/w/proj` rather than the title,
    # so the cached workspace above still decides `project` and this only adds
    # the prompt.
    log = root / "log" / "cli-1.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(
        "\n".join(
            (
                "workspaceDirs=[/w/proj] appDataDir=/x",
                f"HandleUserInput called with text: {json.dumps(title)}",
                f"Forwarding user message to conversation {sid}",
            )
        )
        + "\n",
        encoding="utf-8",
    )
    os.utime(log, (when, when))
    # The collector derives conversations/, log/ and cache/ from the one root.
    return {"ANTIGRAVITY_CLI_DIR": str(root)}


def build_copilot(root: Path, when: float, sid: str, title: str) -> dict[str, str]:
    _jsonl(
        root / "session-state" / sid / "events.jsonl",
        [
            {
                "type": "session.start",
                "timestamp": _iso(when),
                "data": {"context": {"cwd": "/w/proj"}},
            },
            {"type": "user.message", "timestamp": _iso(when), "data": {"text": title}},
        ],
        when,
    )
    return {"COPILOT_DIR": str(root)}


# The model an OpenCode store reports. The store holds it as the `id` inside a
# JSON object in `session.model` — the shape 1.18.20's own
# `Session.setAgentModel` writes — so this is the published value, not the
# column verbatim.
OPENCODE_MODEL = "claude-sonnet-4-5"


def build_opencode(root: Path, when: float, sid: str, title: str) -> dict[str, str]:
    # The schema OpenCode 1.18.20 actually creates, measured on 2026-09-07: a
    # store built by `opencode db` plus `opencode import` had `session_message`
    # empty and the rows in `message` and `part`. `message` has no `type`
    # column — the role is inside `data` — and the prompt text is inside
    # `part.data`. This fixture used to create `session_message (session_id,
    # type, time_created, data)` and put the only user row there, a schema no
    # OpenCode build writes, so the read that went to it passed here and
    # published nothing at all against a real store. `session_message` is
    # created and left empty because the real store creates it too.
    millis = int(when * 1000)
    _sqlite(
        root / "opencode.db",
        [
            (
                "CREATE TABLE session (id TEXT, parent_id TEXT, directory TEXT, title TEXT, time_updated INTEGER, time_archived INTEGER, model TEXT)",
                (),
            ),
            (
                "INSERT INTO session VALUES (?, NULL, '/w/proj', ?, ?, NULL, ?)",
                (
                    sid,
                    title,
                    millis,
                    json.dumps(
                        {
                            "id": OPENCODE_MODEL,
                            "providerID": "anthropic",
                            "variant": "default",
                        }
                    ),
                ),
            ),
            (
                "CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT, time_created INTEGER, time_updated INTEGER, data TEXT)",
                (),
            ),
            (
                "CREATE TABLE part (id TEXT PRIMARY KEY, message_id TEXT, session_id TEXT, time_created INTEGER, time_updated INTEGER, data TEXT)",
                (),
            ),
            (
                "CREATE TABLE session_message (id TEXT PRIMARY KEY, session_id TEXT, type TEXT, seq INTEGER, time_created INTEGER, time_updated INTEGER, data TEXT)",
                (),
            ),
            (
                "INSERT INTO message VALUES ('msg_user', ?, ?, ?, ?)",
                (sid, millis, millis, json.dumps({"role": "user", "agent": "build"})),
            ),
            (
                "INSERT INTO part VALUES ('prt_user', 'msg_user', ?, ?, ?, ?)",
                (sid, millis, millis, json.dumps({"type": "text", "text": title})),
            ),
        ],
        when,
    )
    return {"OPENCODE_DATA": str(root)}


# The model a Cursor store reports. Cursor writes its own codename rather than a
# marketing name, so this is what a real store says and what the card shows.
CURSOR_MODEL = "vega"


def build_cursor(root: Path, when: float, sid: str, title: str) -> dict[str, str]:
    # `blobs (id TEXT PRIMARY KEY, data BLOB)` is the real schema, and the ids
    # are content-addressed sha256 of the bytes they hold. The chain the reader
    # walks is meta -> latestRootBlobId -> root blob -> its children -> the
    # message carrying `providerOptions.cursor.modelName`, so the fixture builds
    # every hop: a store that merely holds the bytes without the pointer would
    # publish no model and the read would look green while testing nothing.
    message = json.dumps(
        {
            "role": "user",
            "providerOptions": {"cursor": {"modelName": CURSOR_MODEL}},
            "content": [{"type": "text", "text": title}],
        }
    ).encode()
    message_id = hashlib.sha256(message).hexdigest()
    # One child id: protobuf field 1, wire type 2, length 32 — the framing a
    # root blob lists its messages with.
    root_blob = b"\x0a\x20" + bytes.fromhex(message_id)
    root_id = hashlib.sha256(root_blob).hexdigest()
    _sqlite(
        root / "w" / sid / "store.db",
        [
            ("CREATE TABLE meta (value TEXT)", ()),
            (
                "INSERT INTO meta VALUES (?)",
                (json.dumps({"name": title, "latestRootBlobId": root_id}).encode().hex(),),
            ),
            ("CREATE TABLE blobs (id TEXT PRIMARY KEY, data BLOB)", ()),
            ("INSERT INTO blobs VALUES (?, ?)", (root_id, root_blob)),
            ("INSERT INTO blobs VALUES (?, ?)", (message_id, message)),
        ],
        when,
    )
    return {"CURSOR_CHATS": str(root)}


def build_goose(root: Path, when: float, sid: str, title: str) -> dict[str, str]:
    stamp = datetime.fromtimestamp(when, tz=UTC).strftime("%Y-%m-%d %H:%M:%S")
    database = root / "sessions.db"
    _sqlite(
        database,
        [
            (
                "CREATE TABLE sessions (id TEXT, description TEXT, working_dir TEXT, updated_at TEXT, session_type TEXT, parent_session_id TEXT, archived_at TEXT)",
                (),
            ),
            (
                "INSERT INTO sessions VALUES (?, ?, '/w/proj', ?, NULL, NULL, NULL)",
                (sid, title, stamp),
            ),
            (
                "CREATE TABLE messages (session_id TEXT, role TEXT, created_timestamp INTEGER, content_json TEXT)",
                (),
            ),
            (
                "CREATE TABLE usage_ledger (session_id TEXT, created_timestamp INTEGER, output_tokens INTEGER)",
                (),
            ),
        ],
        when,
    )
    return {"GOOSE_DB": str(database)}


def build_droid(root: Path, when: float, sid: str, title: str) -> dict[str, str]:
    _jsonl(
        root / "proj" / f"{sid}.jsonl",
        [
            {
                "type": "session_start",
                "id": sid,
                "sessionTitle": title,
                "cwd": "/w/proj",
                "timestamp": _iso(when),
            },
            {
                "type": "message",
                "timestamp": _iso(when),
                "message": {"role": "user", "content": title},
            },
        ],
        when,
    )
    return {"FACTORY_PROJECTS": str(root)}


def build_kilo(root: Path, when: float, sid: str, title: str) -> dict[str, str]:
    path = root / "kilo.db"
    with kilo_fixture.store(path) as db:
        # The OpenCode model name, so one patch plants text in either store.
        kilo_fixture.add_session(db, sid, when=when, title=title, model=OPENCODE_MODEL)
        kilo_fixture.add_prompt(db, sid, title, when=when)
    os.utime(path, (when, when))
    return {"KILO_DB": str(path)}


def build_kimi(root: Path, when: float, sid: str, title: str) -> dict[str, str]:
    kimi_records.KimiStore(root).session(
        sid,
        kimi_records.metadata(when),
        kimi_records.profile_bind(when),
        kimi_records.prompt(when),
        kimi_records.usage(when, 10),
        when=when,
        title=title,
        lastPrompt=title,
        cwd="/w/proj",
    )
    return {"KIMI_SESSIONS_DIR": str(root)}


def build_qwen(root: Path, when: float, sid: str, title: str) -> dict[str, str]:
    entries = [
        qwen_records.said("a", None, when, title),
        qwen_records.answered("b", "a", when, 10),
    ]
    qwen_records.store(root, sid, entries, when)
    return {"QWEN_PROJECTS_DIR": str(root)}


# (harness key reported in /api/data, fixture builder)
HARNESSES: tuple[tuple[str, Any], ...] = (
    ("claude", build_claude),
    ("codex", build_codex),
    ("pi", build_pi),
    ("omp", build_omp),
    ("gemini", build_gemini),
    ("antigravity", build_antigravity),
    ("copilot", build_copilot),
    ("opencode", build_opencode),
    ("cursor", build_cursor),
    ("goose", build_goose),
    ("droid", build_droid),
    ("kilo", build_kilo),
    ("kimi", build_kimi),
    ("qwen", build_qwen),
)
