"""Synthetic metadata for docs/captures/codex/forks-0.172.0-macos.jsonl."""

from __future__ import annotations

from typing import Any


def exec_meta(sid: str, cwd: str, timestamp: str) -> dict[str, Any]:
    return {
        "timestamp": timestamp,
        "type": "session_meta",
        "payload": {
            "id": sid,
            "session_id": sid,
            "cwd": cwd,
            "timestamp": timestamp,
            "cli_version": "0.172.0",
            "originator": "codex_exec",
            "source": "exec",
            "thread_source": "user",
            "history_mode": "paginated",
        },
    }


def subagent_fork_meta(spawner: dict[str, Any], sid: str, timestamp: str) -> dict[str, Any]:
    payload = spawner["payload"]
    parent = payload["id"]
    return {
        **spawner,
        "timestamp": timestamp,
        "payload": {
            **payload,
            "id": sid,
            "timestamp": timestamp,
            "source": {
                "subagent": {
                    "thread_spawn": {
                        "parent_thread_id": parent,
                        "depth": 1,
                        "agent_path": None,
                        "agent_nickname": "Volta",
                        "agent_role": None,
                    }
                }
            },
            "thread_source": "subagent",
            "parent_thread_id": parent,
            "forked_from_id": parent,
            "agent_nickname": "Volta",
            "subagent_history_start_ordinal": 3,
            "multi_agent_version": "v1",
        },
    }


def user_fork_meta(
    parent: dict[str, Any], sid: str, timestamp: str, *, end_ordinal: int, end_byte: int
) -> dict[str, Any]:
    fork = exec_meta(sid, parent["payload"]["cwd"], timestamp)
    parent_id = parent["payload"]["id"]
    fork["payload"].update(
        forked_from_id=parent_id,
        forked_from_ordinal_exclusive=end_ordinal,
        history_base={
            "thread_id": parent_id,
            "end_ordinal_exclusive": end_ordinal,
            "end_byte_offset": end_byte,
        },
        multi_agent_version="v1",
    )
    return fork
