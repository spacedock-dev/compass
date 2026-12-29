"""Whether a drift press from inside a session follows the person's own typed command.

The `compass` skill's `drift` and `drift again` actions run `--drift` inside the Claude Code session
they read, and Claude Code runs them without a permission prompt. So an agent that starts the skill
on its own could spend a reading, and that reading would feed the session's later readings. The
client marks a press from inside a session with `typed_action`; the reading route then reads the
session's transcript tail at press time, not the collection, and admits the press only when the
latest main-thread prompt is the person's typed `/compass:compass` command for that action. A
Codex session is read the same way from its rollout (`codex_decide`): the newest person message
must be the whole typed `$compass <action>`. Each
typed record with a readable timestamp less than 24 hours old pays for one press that starts,
remembered beside the reading permission store for at least that long, so a
retry, a loop or a second call cannot spend again on it; a press refused before it starts gives
the record back. The owner ruled it on 2026-11-06, after the pre-approval;
docs/design-reading-a-session.md records the ruling.

This is not a hard boundary: a process that can write the transcript can forge a record.
"""

from __future__ import annotations

import json
import math
import os
import re
from time import time
from typing import TYPE_CHECKING, Any, Final

from . import harness_prompts, records
from . import io as runtime_io

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from .config import RuntimeConfig

# What a press from inside a session may name, and the typed actions each accepts. A plain `drift`
# presses only when no reading is stored, so the person who typed `drift again` asked for at least
# that much.
ACCEPTS: Final[dict[str, tuple[str, ...]]] = {
    "summary": ("summary",),
    "summary update": ("summary update",),
    "summary again": ("summary again",),
    "monitor on": ("monitor on",),
    "auto-steer on": ("auto-steer on",),
    "auto-steer ask": ("auto-steer ask",),
    "auto-steer finish": ("auto-steer finish",),
    "auto-steer keep": ("auto-steer keep",),
    "auto-steer now": ("auto-steer now",),
    "drift": ("drift", "drift again"),
    "drift again": ("drift again",),
}
# The closed reasons a refused press answers with: no typed command backs it, or Compass could not
# read what would say so. Neither spends.
REQUIRED: Final = "typed-command-required"
UNCONFIRMED: Final = "typed-command-unconfirmed"
# The typed command is the turn's first record and the press comes from its first tool call, so
# the tail between them is the skill body and one call. The skill body measured 145,219 bytes on
# this release; four MiB leaves room for a long session's last records without reading it whole.
TAIL_BYTES: Final = 4 * 1024 * 1024
STORE_NAME: Final = "compass-typed-presses.json"
# A day bounds pending consent and keeps every consumed id for its entire admission window,
# so count-based pruning can never make a still-admissible typed command spend twice.
COMMAND_MAX_AGE_SEC: Final = 24 * 60 * 60
# Soft count cap: retain the newest 512 plus every consumption younger than the age limit.
KEEP: Final = 512
LOCK_WAIT_SEC: Final = 2.0

_ARGS_RE = re.compile(r"<command-args>\s*(.*?)\s*</command-args>\s*\Z", re.DOTALL)
_UUID_RE = re.compile(r"[!-~]{1,200}")


def tail_lines(path: str, limit: int = TAIL_BYTES) -> list[bytes] | None:
    """The complete tail lines, or None when unreadable or still being written.

    A first line cut by the `limit` byte window is left out.
    """
    try:
        with os.fdopen(runtime_io.open_harness(path), "rb") as source:
            size = os.fstat(source.fileno()).st_size
            start = max(0, size - limit)
            source.seek(start)
            data = source.read()
    except OSError:
        return None
    # An unfinished line may be the person's next message, which revokes pending consent.
    if data and not data.endswith(b"\n"):
        return None
    lines = data.split(b"\n")
    lines.pop()  # empty after the final newline
    if start:
        lines = lines[1:]
    return lines


def _nonhuman_origin(record: dict[str, Any]) -> bool:
    """Whether harness provenance excludes this record from the person's prompts."""
    # Closed admission: absent turnOrigin keeps legacy records eligible; human is measured
    # in docs/captures/claude/scheduled-command-shapes-2.1.319-macos.jsonl, sdk in
    # docs/captures/claude/headless-command-shapes-2.1.319-macos.jsonl (claude -p).
    # scheduled was measured in the first capture; it and every unknown value refuse.
    origin = records.as_dict(record.get("origin"))
    return (
        ("turnOrigin" in record and record["turnOrigin"] not in ("human", "sdk"))
        or any(key in record for key in ("scheduledTaskId", "scheduledFireId", "wakeupSource"))
        or ("kind" in origin and origin["kind"] != "human")
    )


def latest_prompt(lines: Sequence[bytes]) -> dict[str, Any] | None:
    """The newest main-thread prompt, excluding established harness-generated records.

    A model-started skill is a Skill tool call and its result, never a prompt record
    (docs/captures/claude/skill-action-shapes-2.1.318-macos.jsonl).
    """
    for raw in reversed(lines):
        if b'"user"' not in raw and b'"queued_command"' not in raw:
            continue
        try:
            record = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        if isinstance(record, dict) and _nonhuman_origin(record):
            # A scheduled firing is neither consent nor the person's next message:
            # skip it without revoking an earlier pending typed command. Measured in
            # docs/captures/claude/scheduled-command-shapes-2.1.319-macos.jsonl.
            continue
        # A message sent while the agent works has no user turn. The capture distinguishes it
        # from queued background notifications by these closed values, as `message_records` reads it
        # (docs/captures/claude/mid-turn-and-answer-shapes-2.1.305-macos.jsonl).
        if isinstance(record, dict) and not record.get("isSidechain"):
            attachment = records.as_dict(record.get("attachment"))
            if (
                record.get("type") == "attachment"
                and attachment.get("type") == "queued_command"
                and attachment.get("commandMode") == "prompt"
                and records.as_dict(attachment.get("origin")).get("kind") == "human"
            ):
                return record  # revokes the earlier command; cannot itself authorize a press
        if (
            isinstance(record, dict)
            and "toolUseResult" not in record
            and records.claude_prompt_record(record)
        ):
            # The committed corpus fixtures in test_claude, test_compass_skill_action and
            # test_delegated_work establish these non-meta forms. Keep this narrower than
            # `injected_prompt`: an interrupt or an unfamiliar prompt must revoke consent.
            # Inspect the complete tail-bounded content, never the publication extractor's
            # truncated text. Images or other blocks beside the envelope may be reader input.
            content = records.message_dict(record).get("content")
            body = content.strip() if isinstance(content, str) else ""
            if isinstance(content, list) and all(
                isinstance(block, dict)
                and block.get("type") == "text"
                and isinstance(block.get("text"), str)
                for block in content
            ):
                body = " ".join(block["text"] for block in content).strip()
            if record.get("isCompactSummary") or (
                body.startswith("<task-notification>")
                and body.endswith("</task-notification>")
                and body.count("</task-notification>") == 1
            ):
                continue
            return record
    return None


def typed_action(record: dict[str, Any] | None) -> str | None:
    """The typed action, with spaces and letter case folded; None for any other command."""
    if record is None or not records.compass_command_record(record):
        return None
    content = records.message_dict(record).get("content")
    found = _ARGS_RE.search(content) if isinstance(content, str) else None
    return " ".join(found.group(1).split()).casefold() if found else ""


def decide(lines: Sequence[bytes], action: str) -> tuple[str, str]:
    """`(reason, uuid)`: `""` and the typed record's uuid when it backs `action`, else a reason."""
    record = latest_prompt(lines)
    typed = typed_action(record)
    uuid = record.get("uuid") if record is not None else None
    if typed not in ACCEPTS.get(action, ()) or not isinstance(uuid, str):
        return REQUIRED, ""
    if not _UUID_RE.fullmatch(uuid):
        return REQUIRED, ""
    stamp = records.iso_epoch(record.get("timestamp")) if record is not None else None
    if stamp is None or not 0 <= time() - stamp < COMMAND_MAX_AGE_SEC:
        return REQUIRED, ""
    return "", uuid


# The harness's own user-role messages: the project instructions and the harness's added context
# (docs/captures/codex/skill-action-shapes-0.167.0-macos.jsonl and the image capture beside it,
# provenance `agents_md` and `harness`). Any other provenance, or none, is read as the person's
# message, so an unfamiliar shape revokes consent instead of passing it.
_CODEX_INJECTED: Final = frozenset({"agents_md", "harness"})


def _codex_provenance(payload: dict[str, Any]) -> list[str]:
    meta = records.as_dict(payload.get("internal_chat_message_metadata_passthrough"))
    items = meta.get("content_item_metadata")
    kinds = [
        records.as_dict(records.as_dict(item).get("provenance")).get("type")
        for item in (items if isinstance(items, list) else [])
    ]
    return [kind if isinstance(kind, str) else "" for kind in kinds]


def codex_latest_prompt(lines: Sequence[bytes]) -> dict[str, Any] | None:
    """The newest Codex user message that is not the harness's own injected instructions.

    The rollout's `response_item` user messages only: the `event_msg` copy of the same message
    adds nothing, and an agent's call or output is never a user message.
    """
    for raw in reversed(lines):
        if b'"user"' not in raw:
            continue
        try:
            record = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        if not isinstance(record, dict) or record.get("type") != "response_item":
            continue
        payload = records.as_dict(record.get("payload"))
        if payload.get("type") != "message" or payload.get("role") != "user":
            continue
        kinds = _codex_provenance(payload)
        if kinds and all(kind in _CODEX_INJECTED for kind in kinds):
            continue
        return record
    return None


def codex_decide(lines: Sequence[bytes], action: str) -> tuple[str, str]:
    """`(reason, id)` as `decide` answers for a Codex rollout, the id namespaced `codex:`.

    The typed message must be a whole `$compass <action>` with provenance `user`, carry a message
    id, a turn id and a readable timestamp under a day old, and be the newest message the person
    sent. The capture records the ids and provenance, and no value of them is assumed.
    """
    record = codex_latest_prompt(lines)
    payload = records.as_dict(record.get("payload")) if record is not None else {}
    typed = harness_prompts.codex_compass_action(payload.get("content"))
    turn = records.as_dict(payload.get("internal_chat_message_metadata_passthrough")).get("turn_id")
    message = payload.get("id")
    uuid = f"codex:{turn}:{message}"
    if (
        typed not in ACCEPTS.get(action, ())
        or "user" not in _codex_provenance(payload)
        or not isinstance(turn, str)
        or not isinstance(message, str)
        or not turn
        or not message
        or not _UUID_RE.fullmatch(uuid)
    ):
        return REQUIRED, ""
    stamp = records.iso_epoch(record.get("timestamp")) if record is not None else None
    if stamp is None or not 0 <= time() - stamp < COMMAND_MAX_AGE_SEC:
        return REQUIRED, ""
    return "", uuid


def store_path(config: RuntimeConfig) -> Path:
    return config.state_dir / STORE_NAME


def _consumed(path: Path) -> dict[str, float] | None:
    """Consumed ids and hold times, oldest first; None when unreadable.

    Legacy ids have no hold time: retain them for a full window from migration.
    """
    try:
        with os.fdopen(runtime_io.open_regular(path, root=str(path.parent)), "rb") as handle:
            raw = handle.read()
    except FileNotFoundError:
        return {}
    except OSError:
        return None
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    held = data.get("consumed") if isinstance(data, dict) else None
    if not isinstance(held, list) or not all(isinstance(item, str) for item in held):
        return None
    stamps = data.get("consumed_at")
    if stamps is None:
        stamps = dict.fromkeys(held, time())
    if not isinstance(stamps, dict) or any(
        not isinstance(stamp := stamps.get(uuid), (int, float))
        or isinstance(stamp, bool)
        or not math.isfinite(stamp)
        or stamp <= 0
        for uuid in held
    ):
        return None
    return {uuid: float(stamps[uuid]) for uuid in held}


def _write(path: Path, consumed: dict[str, float]) -> bool:
    cutoff = time() - COMMAND_MAX_AGE_SEC
    retained = {
        uuid: stamp
        for index, (uuid, stamp) in enumerate(consumed.items())
        if index >= len(consumed) - KEEP or stamp > cutoff
    }
    try:
        runtime_io.atomic_write_owner_only(
            str(path), json.dumps({"consumed": list(retained), "consumed_at": retained})
        )
    except OSError:
        return False
    return True


def consume(config: RuntimeConfig, uuid: str) -> str:
    """Hold `uuid` for the press it admits: `""`, or the reason it cannot.

    Under the file lock, so two presses on one typed record, from two tabs or two dashboards, admit
    one. Only a lock actually held counts: an unsupported lock is refused like a busy one, because
    unlocked, every concurrent press could read the store before any wrote it. A store that cannot
    be read or written refuses rather than admit twice. The caller gives it back with `release`
    when the press does not start.
    """
    path = store_path(config)
    try:
        runtime_io.ensure_owner_dir(str(path.parent), root=str(config.state_dir))
    except OSError:
        return UNCONFIRMED
    with runtime_io.held_file_lock(f"{path}.lock", wait=LOCK_WAIT_SEC) as held:
        if held != runtime_io.LOCK_HELD:
            return UNCONFIRMED
        consumed = _consumed(path)
        if consumed is None:
            return UNCONFIRMED
        if uuid in consumed:
            return REQUIRED
        if not _write(path, {**consumed, uuid: time()}):
            return UNCONFIRMED
    return ""


def release(config: RuntimeConfig, uuid: str) -> None:
    """Give `uuid` back after its press was refused or failed before a reading started.

    Best effort: a store that cannot be locked, read or written keeps the id, which costs the
    person a retype and never a second press.
    """
    path = store_path(config)
    with runtime_io.held_file_lock(f"{path}.lock", wait=LOCK_WAIT_SEC) as held:
        if held != runtime_io.LOCK_HELD:
            return
        consumed = _consumed(path)
        if consumed and uuid in consumed:
            _write(path, {item: stamp for item, stamp in consumed.items() if item != uuid})


def admit(
    config: RuntimeConfig, transcript: str | None, action: str, harness: str = "claude"
) -> tuple[str, str]:
    """`("", uuid)` when the typed record `uuid` backs this press and is now held for it.

    `harness` names whose transcript it is: Claude Code's, read as `decide` reads it, or Codex's,
    read as `codex_decide` does.

    Otherwise `(reason, "")`. The caller releases the uuid when the press does not start.
    """
    lines = tail_lines(transcript) if transcript else None
    if lines is None:
        return UNCONFIRMED, ""
    reason, uuid = (codex_decide if harness == "codex" else decide)(lines, action)
    if not reason:
        reason = consume(config, uuid)
    return (reason, "") if reason else ("", uuid)
