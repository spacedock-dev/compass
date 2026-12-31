"""Qwen Code hook payloads with the captured fields, and a board to send them to.

The fields are in `docs/captures/qwen/hook-waits-0.35.1-macos.jsonl`. Every one of them that can
hold words is given `PLANTED`, so a test can tell whether any left the hook.
"""

from __future__ import annotations

import dataclasses
import itertools
import json
from pathlib import Path
from typing import Any
from unittest import mock

import event_hook
from compass_runtime import aggregate, observation, terminal_sessions

from .fixtures import _iso
from .qwen_records import SID, answered, said
from .support import REGISTRY
from .test_qwen import NOW, QwenStoreTest

CAPTURES = Path(__file__).parents[4] / "docs/captures/qwen"
PLANTED = "PLANTED-WORDS"
QUESTION = "ask_user_question"
COMMAND = "run_shell_command"


def records(name: str) -> list[dict[str, Any]]:
    text = (CAPTURES / f"{name}-0.35.1-macos.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()]


SHAPES = {r["event"]: r["shape"] for r in records("hook-waits") if r["record"] == "hook_shape"}
_FILLER: dict[str, Any] = {
    "str": PLANTED,
    "int": 7,
    "float": 0.5,
    "bool": False,
    "list": [PLANTED],
    "object": {"questions": [PLANTED], "answer": PLANTED},
}


def asks_for(tool: str) -> str:
    return f"Qwen Code needs your permission to use {tool}"


def payload(event: str, at: float, **fields: Any) -> dict[str, Any]:
    """One hook's stdin in the main session, with every captured field present."""
    out = {name: _FILLER[kind] for name, kind in SHAPES[event].items() if name != "agent_id"}
    out.update(
        hook_event_name=event,
        session_id=SID,
        timestamp=_iso(at),
        cwd="/work/app",
        transcript_path=f"/store/chats/{SID}.jsonl",
        **fields,
    )
    return out


def asked(at: float, tool: str = QUESTION, **fields: Any) -> dict[str, Any]:
    return payload(
        "Notification",
        at,
        **{"notification_type": "permission_prompt", "message": asks_for(tool), **fields},
    )


def at_the_prompt(at: float) -> dict[str, Any]:
    return payload("Notification", at, notification_type="idle_prompt")


def tool_ended(at: float, tool: str = QUESTION) -> dict[str, Any]:
    return payload("PostToolUse", at, tool_name=tool)


def replayed(steps: list[dict[str, Any]], start: float) -> list[tuple[float, dict[str, Any]]]:
    """A captured arm as (time, payload). Its actions and helper events are left out."""
    out = []
    tool = COMMAND
    for step in steps:
        name = str(step.get("event"))
        if name not in SHAPES:
            continue
        at = start + step["ms"] / 1000
        # A record that does not say which tool its prompt names has one tool, on the hook before.
        named = step.get("message") or step.get("message_names") or step.get("tool")
        if "message_names_question_tool" in step:
            named = QUESTION if step["message_names_question_tool"] else COMMAND
        if named:
            tool = QUESTION if QUESTION in named else COMMAND
        if name == "Notification":
            kind = step["notification_type"]
            fields = {"notification_type": kind}
            if kind == "permission_prompt":
                fields["message"] = asks_for(tool)
        else:
            fields = {"tool_name": step["tool"]} if "tool" in step else {}
        out.append((at, payload(name, at, **fields)))
    return out


class QwenBoardTest(QwenStoreTest):
    """One Qwen session in its real files, and hooks posted to a real coordinator."""

    def setUp(self) -> None:
        super().setUp()
        self.config = dataclasses.replace(
            self.config, state_home=str(self.root.parent), state_dir=self.root.parent
        )
        self.now = NOW
        self.start_board()
        self.write(said("a", None, NOW - 40, "Fix the menu"), answered("b", "a", NOW - 30, 10))

    def start_board(self) -> None:
        ticks = itertools.count(0, 1000)
        self.app = aggregate.Application(
            self.config,
            self.state,
            tuple(spec for spec in REGISTRY if spec.key == "qwen"),
            native_notifier=lambda _p: "",
            popup_notifier=lambda _t, _b: None,
            diagnostic_sink=lambda _m: None,
            clock=lambda: self.now,
            monotonic=lambda: float(next(ticks)),
        )
        self.board = observation.Observation(
            self.app,
            clock=lambda: self.now,
            monotonic=lambda: self.now,
            diagnostic_sink=lambda _m: None,
        )
        self.app.overlays = self.board
        # Reading a folder's git state would start a process for a folder that is not there.
        self.enterContext(mock.patch.object(self.board, "_spawn", lambda _run: None))

    def fire(self, hook: dict[str, Any], *, arrives: float | None = None) -> str | None:
        """Send one hook's payload through the hook script's own reduction to the board."""
        if arrives is not None:
            self.now = arrives
        sent = event_hook.read_event(json.dumps(hook).encode(), "qwen")
        return None if sent is None else self.board.submit("qwen", sent)

    def published(self) -> dict[str, Any]:
        data: dict[str, Any] = json.loads(self.app.collect_json(show_all=False)[1])
        return data

    def shown(self) -> dict[str, Any]:
        (row,) = self.published()["sessions"]
        return dict(row)

    def waiting(self) -> bool:
        return bool(self.shown()["state"] == "needs_input")

    def terminal(self) -> str:
        return "\n".join(
            terminal_sessions.render_sessions(terminal_sessions.list_payload(self.published()))
        )
