"""Synthetic values in the committed Codex capture shapes; no live store reads."""

from __future__ import annotations

import copy
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import mark_abstention as marker  # noqa: E402

marker._reading()

from compass_runtime import config as runtime_config  # noqa: E402

# Appended, not prepended: `tests` here may already resolve to scripts/tests, and the dashboard's
# test folder must not shadow anything the scripts suite imports.
sys.path.append(str(ROOT / "compass/skills/compass/tests"))
from codex_fork_support import (  # type: ignore[import-not-found]  # noqa: E402 (path set above)
    exec_meta,
    subagent_fork_meta,
    user_fork_meta,
)

SID = "00000000-0000-4000-8000-000000000001"
CHILD = "00000000-0000-4000-8000-000000000002"
USER_FORK = "00000000-0000-4000-8000-000000000003"
RESUMED = "00000000-0000-4000-8000-000000000004"
AT = 1794000000.0


def stamp(delta: float) -> str:
    return datetime.fromtimestamp(AT + delta, UTC).isoformat()


def config(home: Path) -> Any:
    return runtime_config.build_runtime_config(
        environ={
            "HOME": str(home),
            "COMPASS_HOME": str(home / "packet"),
            "CODEX_HOME": str(home / "codex"),
        },
        platform_name=sys.platform,
        os_name="posix",
        launcher_path=ROOT / "compass/skills/compass/server.py",
    )


def message(
    text: str = "Please repair the example and verify it.", *, tagged: bool = True, delta: float = 1
) -> dict[str, Any]:
    capture = ROOT / "docs/captures/codex/skill-action-shapes-0.167.0-macos.jsonl"
    shape = next(
        json.loads(line)["record"]
        for line in capture.read_text().splitlines()
        if '"provenance": {"type": "user"}' in line
    )
    row = copy.deepcopy(shape)
    row["timestamp"] = stamp(delta)
    row["ordinal"] = 1
    row["payload"].update(id=f"person-{delta}", content=[{"type": "input_text", "text": text}])
    row.pop("metadata", None)
    if not tagged:
        row["payload"].pop("internal_chat_message_metadata_passthrough", None)
    return cast("dict[str, Any]", row)


def event(kind: str, delta: float, **fields: Any) -> dict[str, Any]:
    return {
        "timestamp": stamp(delta),
        "type": "event_msg",
        "payload": {"type": kind, "turn_id": "turn-a", **fields},
    }


def command(delta: float, code: int = 0, command_text: str = "python3 -m pytest") -> dict[str, Any]:
    capture = ROOT / "docs/captures/codex/tool-calls-0.149-0.164-macos.jsonl"
    shape = next(
        json.loads(line)
        for line in capture.read_text().splitlines()
        if '"shape": "CommandExecution"' in line
    )
    item: dict[str, Any] = dict.fromkeys(shape["item"], "")
    item.update(
        type="CommandExecution",
        id=f"check-{delta}",
        command=["/bin/bash", "-lc", command_text],
        cwd="file:///synthetic/project",
        exit_code=code,
        status="completed" if code == 0 else "failed",
        aggregated_output="one synthetic check",
        duration={"secs": 0, "nanos": 0},
    )
    return event(
        "item_completed",
        delta,
        item=item,
        thread_id=SID,
        started_at_ms=int((AT + delta - 0.1) * 1000),
        completed_at_ms=int((AT + delta) * 1000),
    )


def rollout(
    folder: Path,
    *,
    sid: str = SID,
    parent: str = "",
    tagged: bool = True,
    session: str | None = None,
) -> Path:
    """A synthetic rollout. A child records its chain root as `session_id`, as every one of the
    owner's 697 subagent rollouts did when measured (metadata only, 2026-11-09); a root records its
    own id."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"rollout-2026-11-07T00-00-00-{sid}.jsonl"
    rows = [
        {
            "timestamp": stamp(0),
            "type": "session_meta",
            "payload": {
                "id": sid,
                "session_id": (session or SID) if parent else sid,
                "cli_version": "0.167.0",
                "cwd": "/synthetic/project",
                "source": {"subagent": {"thread_spawn": {"parent_thread_id": parent}}}
                if parent
                else "cli",
            },
        },
        event("task_started", 0.5),
        message(tagged=tagged),
        command(3, 1),
        command(4),
        {
            "timestamp": stamp(5),
            "type": "response_item",
            "payload": {
                "type": "message",
                "id": "answer-a",
                "role": "assistant",
                "phase": "final_answer",
                "content": [
                    {"type": "output_text", "text": "The example is repaired; the check passed."}
                ],
            },
        },
        event("task_complete", 6),
    ]
    write(path, rows)
    return path


def write(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


def forked_rollouts(root: Path) -> tuple[Path, Path, Path, Path]:
    folder = root / "2026/11/07"
    spawner = rollout(folder)
    spawner_rows = [json.loads(line) for line in spawner.read_text().splitlines()]
    cwd = spawner_rows[0]["payload"]["cwd"]
    spawner_head = exec_meta(SID, cwd, stamp(0))
    spawner_rows[0] = spawner_head
    write(spawner, spawner_rows)

    child = folder / f"rollout-2026-11-07T00-00-02-{CHILD}.jsonl"
    child_check = command(3, 1, "python3 -m pytest tests/test_child.py")
    child_check["payload"]["thread_id"] = CHILD
    write(
        child,
        [
            subagent_fork_meta(spawner_head, CHILD, stamp(2)),
            spawner_head,
            event("task_started", 2.5),
            child_check,
            event("task_complete", 4),
        ],
    )

    resumed = folder / f"rollout-2026-11-07T00-00-00-{RESUMED}.jsonl"
    resumed_head = exec_meta(RESUMED, cwd, stamp(0))
    write(resumed, [resumed_head, event("task_started", 0.5), message(), event("task_complete", 2)])
    user_fork = folder / f"rollout-2026-11-07T00-00-03-{USER_FORK}.jsonl"
    write(
        user_fork,
        [
            user_fork_meta(
                resumed_head, USER_FORK, stamp(3), end_ordinal=4, end_byte=resumed.stat().st_size
            ),
            event("task_started", 3.5),
            message("Review the sample instead.", delta=4),
            event("task_complete", 5),
        ],
    )
    with resumed.open("a") as handle:
        for row in (
            event("task_started", 7, turn_id="turn-b"),
            message("Resume the sample repair.", delta=8),
            event("task_complete", 9, turn_id="turn-b"),
        ):
            handle.write(json.dumps(row) + "\n")
    return spawner, child, user_fork, resumed


def entry(root: Path, path: Path) -> dict[str, Any]:
    return {
        "harness": "codex",
        "sid": SID,
        "sessions_root": str(root),
        "transcript": str(path),
        "children": [],
        "captured_at": AT + 20,
        "intent": {
            "n": 3,
            "at": AT + 1,
            "goal": "Repair the example",
            "lines": ["The example passes its check."],
        },
        "row": {"state": "idle", "turn_end_at": AT + 6},
    }


def review_receipt(study: Any, batch: int, checkpoint: dict[str, Any]) -> dict[str, Any]:
    return {
        "v": 1,
        "grant": study.binding,
        "batch": batch,
        "checkpoint": checkpoint,
        "review": {"model": "gemini-3.8-flash-medium", "effort": "medium"},
    }
