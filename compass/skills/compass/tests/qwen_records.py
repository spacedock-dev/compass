"""Qwen Code's files, in the shapes `docs/captures/qwen/store-shapes-0.35.1-macos.jsonl` holds."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from . import fixtures

if TYPE_CHECKING:
    from pathlib import Path

SID = "0f8fad5b-d9cb-469f-a165-70867728950e"
PROVENANCE = {
    "user": "real_user",
    "assistant": "assistant_output",
    "tool_result": "tool_result",
    "system": "system",
}


def record(uuid: str, parent: str | None, kind: str, at: float, **extra: Any) -> dict[str, Any]:
    return {
        "uuid": uuid,
        "parentUuid": parent,
        "sessionId": SID,
        "timestamp": fixtures._iso(at),
        "type": kind,
        "provenance": PROVENANCE[kind],
        "cwd": "/work/app",
        "version": "0.35.1",
        **extra,
    }


def said(uuid: str, parent: str | None, at: float, text: str, **extra: Any) -> dict[str, Any]:
    message = {"role": "user", "parts": [{"text": text}]}
    return record(uuid, parent, "user", at, message=message, **extra)


def answered(uuid: str, parent: str, at: float, tokens: Any, **extra: Any) -> dict[str, Any]:
    return record(
        uuid,
        parent,
        "assistant",
        at,
        model="qwen3-coder",
        message={"role": "model", "parts": [{"text": "Looking", "thought": True}]},
        usageMetadata={"candidatesTokenCount": tokens, "thoughtsTokenCount": 7},
        **extra,
    )


def tool_done(uuid: str, parent: str, at: float) -> dict[str, Any]:
    response = {"id": "call-1", "name": "run_shell_command", "response": {}}
    message = {"role": "user", "parts": [{"functionResponse": response}]}
    return record(uuid, parent, "tool_result", at, message=message)


def system(uuid: str, parent: str | None, at: float, subtype: str) -> dict[str, Any]:
    return record(uuid, parent, "system", at, subtype=subtype, systemPayload={})


def helper_meta(agent: str, sid: str, at: float, **extra: Any) -> dict[str, Any]:
    return {
        "agentId": agent,
        "agentType": "general-purpose",
        "description": f"Task of {agent}",
        "parentSessionId": sid,
        "parentAgentId": None,
        "createdAt": fixtures._iso(at),
        "status": "running",
        "lastUpdatedAt": fixtures._iso(at),
        "persistedCliFlags": {"model": "qwen3-small"},
        "subagentName": "general-purpose",
        "depth": 1,
        **extra,
    }


def helper_said(last: float) -> dict[str, Any]:
    """A helper's own record, which carries no `provenance`."""
    work = record("h1", None, "user", last, message={"role": "user", "parts": [{"text": "Go"}]})
    del work["provenance"]
    return work


def transcript(projects: Path, sid: str) -> Path:
    return projects / "-work-app" / "chats" / f"{sid}.jsonl"


def store(
    projects: Path,
    sid: str,
    entries: list[dict[str, Any]],
    when: float,
    *,
    helper: str | None = None,
    model: str = "qwen3-small",
) -> Path:
    """One session, and one finished helper beside it when `helper` names it."""
    path = transcript(projects, sid)
    fixtures._jsonl(path, [{**entry, "sessionId": sid} for entry in entries], when)
    if helper is not None:
        meta = helper_meta(
            "h",
            sid,
            when,
            description=helper,
            status="completed",
            persistedCliFlags={"model": model},
        )
        folder = projects / "-work-app" / "subagents" / sid
        fixtures._jsonl(folder / "agent-h.meta.json", [meta], when)
        fixtures._jsonl(folder / "agent-h.jsonl", [helper_said(when)], when)
    return path
