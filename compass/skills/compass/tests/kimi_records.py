"""Kimi Code session files with the captured 2.11.1 shapes, so no test writes a shape twice.

Each builder copies the `json_shape` record of that type in
`docs/captures/kimi/wire-waits-2.11.1-macos.jsonl`, and `state` copies its
`state_file` and `state_file_agent_entry` records. The capture holds field
names and types, so every value here is made up.
"""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pathlib import Path

MODEL = "kimi-code/kimi-for-coding"
Record = dict[str, Any]


def ms(at: float) -> int:
    return int(at * 1000)


def _record(record_type: str, at: float, agent: str = "main", /, **fields: Any) -> Record:
    return {"type": record_type, "agentId": agent, "time": ms(at), **fields}


def metadata(at: float, version: str = "1.5") -> Record:
    return {
        "type": "metadata",
        "protocol_version": version,
        "min_protocol_version": version,
        "created_at": ms(at),
    }


def profile_bind(at: float, model: str = MODEL, *, agent: str = "main") -> Record:
    return _record("profile.bind", at, agent, modelAlias=model, profileName="default")


def prompt(at: float, *, origin: str = "user", agent: str = "main", text: str = "go") -> Record:
    return _record(
        "turn.prompt",
        at,
        agent,
        input=[{"type": "text", "text": text}],
        origin={"kind": origin, "name": origin},
        promptId="prompt-1",
        trigger="prompt",
        turnId=1,
    )


def _loop(at: float, agent: str, **event: Any) -> Record:
    return _record("context.append_loop_event", at, agent, event=event)


def forked(at: float, *, agent: str = "main") -> Record:
    """What `kimi fork` appends to the copy it makes (keys seen on 2.11.1; not in the capture)."""
    return _record("forked", at, agent)


def undone(at: float, *, agent: str = "main") -> Record:
    """What `/undo` appends (keys seen on 2.11.1; not in the capture)."""
    return _record("context.undone", at, agent, fromTurnId=1, turns=1)


def task_started(at: float, agent: str, *, parent: str = "main", detached: bool = True) -> Record:
    """What Kimi appends to the parent's log for a helper in the background, moved there with
    Ctrl+B or started there (keys seen on 2.11.1; not in the capture)."""
    info = {
        "agentId": agent,
        "detached": detached,
        "kind": "agent",
        "parentToolCallId": "call-9",
        "status": "running",
        "taskId": f"task-{agent}",
    }
    return _record("task.started", at, parent, info=info)


def lost(at: float, agent: str) -> Record:
    """What Kimi appends to the parent's log on reopening a session whose helper died with the
    process (keys seen on 2.11.1; not in the capture)."""
    said = prompt(at, origin="task")
    return {**said, "origin": {"kind": "task", "taskId": f"task-{agent}", "status": "lost"}}


def message(at: float, text: str = "", *, agent: str = "main") -> Record:
    """A message added to the model's context outside a turn, as a `!` command leaves."""
    said = {
        "id": "msg-1",
        "role": "user",
        "content": [{"type": "text", "text": text}],
        "origin": {"kind": "user", "name": "user"},
        "toolCalls": [],
    }
    return _record("context.append_message", at, agent, message=said)


def step_begin(at: float, *, agent: str = "main") -> Record:
    return _loop(at, agent, type="step.begin", step=1, turnId="1", uuid="step-1")


def step_end(at: float, output: int, *, agent: str = "main") -> Record:
    usage = {"inputOther": 1, "output": output, "inputCacheCreation": 0}
    return _loop(at, agent, type="step.end", step=1, turnId="1", usage=usage, model=MODEL)


def tool_call(
    at: float, call: str = "call-1", name: str = "Bash", *, agent: str = "main", text: str = ""
) -> Record:
    return _loop(
        at,
        agent,
        type="tool.call",
        toolCallId=call,
        name=name,
        args={"command": text},
        argsRaw=text,
        display={"kind": "command", "command": text},
        turnId="1",
    )


def tool_result(at: float, call: str = "call-1", *, agent: str = "main", text: str = "") -> Record:
    result = {"output": text, "isError": False, "durationMs": 1.0}
    return _loop(at, agent, type="tool.result", toolCallId=call, result=result)


def approval(at: float, request: str = "req-1", *, agent: str = "main", text: str = "") -> Record:
    return _record(
        "interaction.request",
        at,
        agent,
        id=request,
        kind="approval",
        toolCallId="call-1",
        request={"action": text, "display": {"command": text}, "toolName": "Bash", "id": request},
    )


def question(at: float, request: str = "req-2", *, agent: str = "main", text: str = "") -> Record:
    asked = {"question": text, "header": text, "options": [{"label": text}]}
    return _record(
        "interaction.request",
        at,
        agent,
        id=request,
        kind="question",
        toolCallId="call-2",
        request={"turnId": 1, "toolCallId": "call-2", "questions": [asked]},
    )


def resolved(
    at: float, request: str = "req-1", decision: str = "approved", *, agent: str = "main"
) -> Record:
    return _record(
        "interaction.resolved",
        at,
        agent,
        id=request,
        response={"decision": decision, "method": "k"},
    )


def cancel(at: float) -> Record:
    return _record("turn.cancel", at, turnId=1, target="turn", reason="user_cancelled")


def ended(at: float, reason: str = "completed", *, agent: str = "main") -> Record:
    return _record("turn.ended", at, agent, turnId=1, reason=reason, durationMs=1000)


def prompt_aborted(at: float) -> Record:
    return _record("prompt.aborted", at, promptId="prompt-1", abortedAt="2027-01-15T00:00:00Z")


def usage(
    at: float, output: int, model: str = MODEL, *, scope: str = "turn", agent: str = "main"
) -> Record:
    spent = {"inputOther": 1, "output": output, "inputCacheCreation": 0, "inputCacheRead": 0}
    return _record("usage.record", at, agent, model=model, usage=spent, usageScope=scope)


def spawned(
    at: float,
    agent: str,
    *,
    parent: str = "main",
    name: str = "explore",
    description: str = "Look at the tests",
    background: bool = False,
) -> Record:
    return {
        "type": "subagent.spawned",
        "time": ms(at),
        "subagentId": agent,
        "subagentName": name,
        "parentAgentId": parent,
        "callerAgentId": parent,
        "parentToolCallId": "call-9",
        "description": description,
        "runInBackground": background,
    }


def subagent_completed(at: float, agent: str, output: int) -> Record:
    return {
        "type": "subagent.completed",
        "time": ms(at),
        "subagentId": agent,
        "resultSummary": "done",
        "usage": {"inputOther": 1, "output": output, "inputCacheCreation": 0},
    }


def _write(path: Path, records: list[Record], when: float, mode: str = "w") -> None:
    # Not `fixtures._jsonl`: `fixtures.py` builds its Kimi store from this module.
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open(mode, encoding="utf-8") as out:
        out.writelines(json.dumps(record) + "\n" for record in records)
    os.utime(path, (when, when))


class KimiStore:
    """`sessions/<workspace>/<session>/`, as Kimi Code lays it out below its data folder."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def folder(self, sid: str, workspace: str = "wd_app") -> Path:
        return self.root / workspace / sid

    def log(self, sid: str, agent: str = "main", workspace: str = "wd_app") -> Path:
        return self.folder(sid, workspace) / "agents" / agent / "wire.jsonl"

    def session(
        self,
        sid: str,
        *records: Record,
        when: float,
        helpers: dict[str, list[Record]] | None = None,
        workspace: str = "wd_app",
        parents: dict[str, str] | None = None,
        **fields: Any,
    ) -> None:
        """One session: its `state.json`, its main log and one log for each helper.

        Every helper log in a real session opens with `metadata`, so one given without it
        gets it here.
        """
        helpers = {
            agent: lines
            if lines[:1] and lines[0]["type"] == "metadata"
            else [metadata(when), *lines]
            for agent, lines in (helpers or {}).items()
        }
        folder = self.folder(sid, workspace)
        agents: dict[str, Any] = {"main": {"homedir": str(folder / "agents/main"), "type": "main"}}
        for agent in helpers:
            agents[agent] = {
                "homedir": str(folder / "agents" / agent),
                "labels": {},
                "parentAgentId": (parents or {}).get(agent, "main"),
                "type": "sub",
            }
        state = {
            "id": sid,
            "title": "Fix the flaky test",
            "lastPrompt": "Run the tests again",
            "cwd": "/work/app",
            "createdAt": ms(when - 600),
            "updatedAt": ms(when),
            "archived": False,
            "agents": agents,
            **fields,
        }
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "state.json"
        path.write_text(json.dumps(state), encoding="utf-8")
        os.utime(path, (when, when))
        if records:
            _write(self.log(sid, "main", workspace), list(records), when)
        for agent, lines in helpers.items():
            _write(self.log(sid, agent, workspace), lines, when)

    def append(self, sid: str, *records: Record, when: float, agent: str = "main") -> None:
        _write(self.log(sid, agent), list(records), when, "a")
