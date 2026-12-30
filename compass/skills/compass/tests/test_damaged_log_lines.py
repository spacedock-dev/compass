"""A line Compass can't read costs that line, never the rest of the board."""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest import mock

from compass_runtime import claude_data, helper_states, transcripts, turns
from compass_runtime.collectors import claude as claude_collector

from .support import RuntimeTestCase, build_app, make_runtime, store_patch

if TYPE_CHECKING:
    from collections.abc import Callable

    from compass_runtime.config import RuntimeConfig
    from compass_runtime.state import RuntimeState

DEPTH = 50_000
DAMAGED = "aaaaaaaa-1111-4111-8111-111111111111"
HEALTHY = "bbbbbbbb-2222-4222-8222-222222222222"
MATE = "cccccccc-3333-4333-8333-333333333333"
# Every word a reader looks for before it decodes a line, so none passes the damaged one by.
WORDS = (
    '"type":"user","n":"assistant","aiTitle":"x","agentSetting":"x","cwd":"/x","timestamp":"x",'
    '"goal":"/goal","last-prompt":"x","entrypoint":"cli","compass":"x"'
)
NESTED = "{" + WORDS + ',"deep":' + "[" * DEPTH + "]" * DEPTH + "}"
CUT_OFF = "{" + WORDS + ',"deep":['
# Cut off too, because a reader that replaces what is not text would find the rest of it whole.
NOT_TEXT = ("{" + WORDS + ',"n":"').encode() + b"bad-\xff"
# Python converts no number longer than 4,300 digits.
LONG_NUMBER = "{" + WORDS + ',"n":' + "7" * 5_000 + "}"
DAMAGE = {
    "nested": NESTED.encode(),
    "cut off": CUT_OFF.encode(),
    "not text": NOT_TEXT,
    "long number": LONG_NUMBER.encode(),
}


def said(role: str, content: Any, *, age: float = 60, **extra: Any) -> dict[str, Any]:
    at = datetime.fromtimestamp(time.time() - age, UTC).isoformat()
    return {"type": role, "timestamp": at, "message": {"role": role, "content": content}, **extra}


PROMPT = said("user", "Add retry to the webhook", uuid="prompt-1", cwd="/work/hull", age=90)
RUNNING = said("assistant", [{"type": "tool_use", "id": "call-1", "name": "Bash", "input": {}}])
NAMED = {**PROMPT, "agentName": "map-reader", "teamName": "session-aaaaaaaa"}

_LOADS = json.loads


def refuse_deep(raw: str | bytes, **options: Any) -> Any:
    """`json.loads` with one nesting limit: Python 3.14 decodes what 3.12 refuses."""
    if (b"[[[" if isinstance(raw, bytes) else "[[[") in raw:  # type: ignore[operator]
        raise RecursionError
    return _LOADS(raw, **options)


type Read = Callable[[RuntimeConfig, RuntimeState, str], Any]


def helper_calls(config: RuntimeConfig, state: RuntimeState, path: str) -> list[str]:
    log = helper_states.read_log(config, state, path)
    return [] if log is None else [call.name for call in log.calls.values()]


def turn_start(config: RuntimeConfig, _state: RuntimeState, path: str) -> bool:
    size = os.path.getsize(path)
    return turns._latest_turn_context(config, path, size, "claude")["turn_start"] is not None


def scanned(config: RuntimeConfig, state: RuntimeState, path: str) -> bool:
    scan = turns.scan_turns(config, state, path, "claude")
    return scan is not None and scan["scanned_from_zero"]


def typed_words(_config: RuntimeConfig, _state: RuntimeState, path: str) -> str | None:
    read = claude_data._prompt_read(path)
    return read.words if read else None


# What each reader finds, where the damaged line sits, and what a reader of the board gets.
READERS: dict[str, tuple[Read, tuple[dict[str, Any], ...], str, Any]] = {
    "when a helper started": (
        lambda c, s, p: claude_data.transcript_started_at(c, p, state=s) is not None,
        (PROMPT,),
        "first",
        True,
    ),
    "when a helper started, with no time in its log": (
        lambda c, s, p: claude_data.transcript_started_at(c, p, state=s),
        ({"type": "mode"},),
        "first",
        None,
    ),
    "the generated title": (
        claude_data.session_title,
        ({"type": "ai-title", "aiTitle": "Webhook retry"},),
        "last",
        "Webhook retry",
    ),
    "the title from the first prompt": (
        claude_data._prompt_title,
        (PROMPT,),
        "first",
        "Add retry to the webhook",
    ),
    "the newest instruction": (
        lambda c, s, p: (claude_data.session_instruction(c, s, p) or {}).get("text"),
        (PROMPT,),
        "last",
        "Add retry to the webhook",
    ),
    "the newest user record": (claude_data.last_user_event, (PROMPT,), "last", "prompt-1"),
    "the running tool": (
        lambda c, s, p: claude_data.analyze_transcript(c, s, p)["last_tool"],
        (PROMPT, RUNNING),
        "last",
        "Bash",
    ),
    "the last typed prompt": (typed_words, (PROMPT,), "last", "Add retry to the webhook"),
    "the folder": (lambda c, _s, p: claude_data.head_cwd(c, p), (PROMPT,), "first", "/work/hull"),
    "the start": (
        lambda c, _s, p: claude_data.head_start(c, p) is not None,
        (PROMPT,),
        "first",
        True,
    ),
    "whether it is a session": (claude_data.has_conversation, (PROMPT,), "first", True),
    "which team it is on": (
        claude_data.agent_identity,
        (NAMED,),
        "first",
        (True, "map-reader", "aaaaaaaa"),
    ),
    "its Spacedock role": (
        claude_data.agent_setting,
        ({"type": "agent-setting", "agentSetting": "spacedock:ensign"},),
        "first",
        "spacedock:ensign",
    ),
    "the first prompt": (
        lambda c, s, p: transcripts.first_prompt(c, s, p, "claude")["first_prompt"],
        (PROMPT,),
        "first",
        "Add retry to the webhook",
    ),
    "what a helper is doing": (helper_calls, (PROMPT, RUNNING), "last", ["Bash"]),
    "the turns": (scanned, (PROMPT, RUNNING), "last", True),
    "the turn a long log is in": (turn_start, (PROMPT, RUNNING), "last", True),
}


@mock.patch.object(json, "loads", refuse_deep)
class OneDamagedLineTest(unittest.TestCase):
    def test_a_reader_still_gets_the_rest_of_a_log_with_one_damaged_line(self) -> None:
        for what, (read, rows, where, expected) in READERS.items():
            for kind, damaged in DAMAGE.items():
                with self.subTest(what, line=kind), tempfile.TemporaryDirectory() as tmp:
                    lines = [json.dumps(row).encode() for row in rows]
                    lines.insert(0 if where == "first" else len(lines), damaged)
                    path = os.path.join(tmp, "log.jsonl")
                    Path(path).write_bytes(b"\n".join(lines) + b"\n")
                    # Wide enough that the head readers meet the whole damaged line.
                    config, state = make_runtime(
                        claude_agent_scan_bytes=1_000_000,
                        claude_cwd_line_bytes=1_000_000,
                        first_line_json_cap_bytes=1_000_000,
                    )
                    self.assertEqual(expected, read(config, state, path))


@mock.patch.object(json, "loads", refuse_deep)
class TheBoardWithADamagedLogTest(RuntimeTestCase):
    def setUp(self) -> None:
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.project = self.root / "projects" / "sample"
        stores = store_patch(
            PROJECTS_DIR=str(self.root / "projects"),
            TASKS_DIR=str(self.root / "tasks"),
            TEAMS_DIR=str(self.root / "teams"),
        )
        stores.start()
        self.addCleanup(stores.stop)
        self.logs = {
            "session": self.project / f"{DAMAGED}.jsonl",
            "helper": self.project / DAMAGED / "subagents" / "agent-one.jsonl",
            "teammate": self.project / f"{MATE}.jsonl",
            "teammate's helper": self.project / MATE / "subagents" / "agent-two.jsonl",
            "healthy": self.project / f"{HEALTHY}.jsonl",
        }
        for name, log in self.logs.items():
            log.parent.mkdir(parents=True, exist_ok=True)
            rows = (NAMED if name == "teammate" else PROMPT, RUNNING)
            log.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    def listed(self) -> dict[str, int]:
        """Each Claude Code session on the board and how many helpers it lists."""
        rows = build_app().collect(show_all=False)["sessions"]
        return {row["sid"]: len(row["subagents"]) for row in rows if row["harness"] == "claude"}

    def test_a_reader_still_sees_every_session_and_helper(self) -> None:
        whole = {DAMAGED[:8]: 3, HEALTHY[:8]: 0}
        self.assertEqual(whole, self.listed())
        for name in ("helper", "session", "teammate", "teammate's helper"):
            for kind, damaged in DAMAGE.items():
                with self.subTest(damaged=name, line=kind):
                    before = self.logs[name].read_bytes()
                    self.logs[name].write_bytes(before + damaged + b"\n")
                    self.assertEqual(whole, self.listed())
                    self.logs[name].write_bytes(before)

    def test_a_reader_still_sees_every_session_beside_a_damaged_team_or_task_file(self) -> None:
        for path in (
            self.root / "teams" / f"session-{DAMAGED}" / "config.json",
            self.root / "tasks" / DAMAGED / "1.json",
        ):
            with self.subTest(path.name):
                path.parent.mkdir(parents=True)
                path.write_text("[" * DEPTH + "]" * DEPTH, encoding="utf-8")
                self.assertEqual({DAMAGED[:8]: 3, HEALTHY[:8]: 0}, self.listed())
                path.unlink()

    def test_a_damaged_name_beside_a_helpers_log_leaves_it_listed_without_one(self) -> None:
        log = self.logs["helper"]
        log.with_name(log.stem + ".meta.json").write_text("[" * DEPTH, encoding="utf-8")
        self.assertIsNone(claude_collector.agent_label(str(log)))
        self.assertEqual(3, self.listed()[DAMAGED[:8]])


if __name__ == "__main__":
    unittest.main()
