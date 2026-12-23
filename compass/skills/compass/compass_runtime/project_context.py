"""Read-only observer, gate, and captain-instruction context for one project."""

from __future__ import annotations

import contextlib
import contextvars
import copy
import dataclasses
import functools
import hashlib
import heapq
import json
import math
import os
import re
import shlex
import stat
import subprocess
import tempfile
import threading
import time
from collections import Counter, OrderedDict, deque
from collections.abc import Callable, Iterable, Iterator, Mapping
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Final, NamedTuple, cast
from urllib.parse import unquote

from . import (
    ci_read,
    claude_data,
    declared_sessions,
    entry_numbers,
    events,
    observer,
    project_scripts,
    reader_checks,
    reading_policy,
    reading_route,
    records,
    rooted_path,
    semantic_history,
    spacedock,
    transcripts,
)
from . import io as runtime_io
from . import sessions as runtime_sessions
from . import state as runtime_state
from .redaction import output as redaction_output
from .redaction import patterns, prose, recognition
from .redaction import rows as redaction_rows
from .redaction import words as redaction_words

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

    from . import git_status, record_pages
    from .config import RuntimeConfig
    from .state import RuntimeState

MAX_PROJECT_EVENTS = 100
MAX_PROJECT_OBSERVERS = 3
MAX_PROJECT_ATTENTION_SESSIONS = 64
MAX_ACTIVE_CHILD_OBSERVERS = 3
MAX_SEMANTIC_LINE = 112
# A reading's bound on one reader message: about nine titles, so a correction's later sentences
# arrive (owner ruling, 2026-10-01). How many go whole is the prompt's to decide, not this cap's:
# `reading.WORDS_SHARE_DIVISOR` gives them half the 16 KiB: seven full-length ASCII messages,
# or two CJK ones at three bytes a character, measured beside a failed check and a write.
READER_WORDS_CAP_CHARS = 1_000
# The fact field holding them, named so `for_page` can strip it at any depth without colliding.
READER_WORDS_FIELD = "reader_words"
# The agent's own messages, read whole by a reading as evidence of what it said, claimed and
# reported (owner ruling, 2026-10-03). The reader's bound, in a field of its own so the ledger
# keeps the two apart and `for_page` strips both:
# docs/design-reading-a-session.md#amended-2026-10-03-owner-the-agents-own-words-are-evidence
AGENT_WORDS_CAP_CHARS = 1_000
AGENT_WORDS_FIELD = "agent_words"
AGENT_WORDS_TOTAL_FIELD = "agent_words_total"
# The title a message's fact id was hashed from, on an event whose published title is not it. Only a
# paste whose tag shares a line with typed words has one, and it still carries the tag.
ID_TITLE_FIELD = "id_title"
# Every server-side-only words field, which no page route may publish.
_SERVER_ONLY_FIELDS = frozenset(
    {
        READER_WORDS_FIELD,
        ID_TITLE_FIELD,
        AGENT_WORDS_FIELD,
        AGENT_WORDS_TOTAL_FIELD,
        records.GOAL_SOURCE_CUT_FIELD,
        "request_source_digest",
        "request_source_stamp",
        "request_words_digest",
    }
)
# The harnesses whose top-level assistant text this module reads as the agent's messages.
# Claude Code only for now; Codex's final answers are a follow-up.
AGENT_MESSAGE_HARNESSES = ("claude",)
_AGENT_SAY = "agent_say"
SEMANTIC_CURRENT_HORIZON_SEC = 15 * 60
SEMANTIC_BURST_EPSILON_SEC = 2
MAX_PRIMARY_ACTIVITY_NODES = 5
MAX_PRIMARY_STEERING_NODES = 3
SEMANTIC_HISTORY_HORIZON_SEC = 24 * 60 * 60
SEMANTIC_BACKFILL_MAX_BYTES = 32 * 1024 * 1024
# The newest-final lookup reads recent source only, never more than the other press-only
# lookups, and refuses an assistant record too large to be a reply that could fit the prompt:
# a whole reply must fit the 4,096-byte agent share, so a megabyte-scale record never could.
FINAL_WORDS_SCAN_MAX_BYTES = SEMANTIC_BACKFILL_MAX_BYTES
FINAL_WORDS_RECORD_MAX_BYTES = 1024 * 1024
FINAL_WORDS_STOP_REASON = "end_turn"
_ASSISTANT_TYPE_RE = re.compile(rb'"type"\s*:\s*"assistant"')
# The most a candidate's whole words may hold in memory: the reading's prompt cap
# (`observer.OBSERVER_MODEL_MAX_PROMPT_BYTES`) counts bytes and a character is at least one,
# so a reply past it could never fit. It is named apart so a candidate that long is recognised
# without being kept. And the most assistant UUIDs one scan tracks for conflicting duplicates.
FINAL_WORDS_MAX_CHARS = 16_384
FINAL_WORDS_UUIDS_MAX = 100_000
WORKFLOW_DISCOVERY_TIMEOUT_SEC = 2.0
WORKFLOW_DISCOVERY_CACHE_SEC = 30.0
CODEX_CHECK_CACHE_SEC = runtime_state.CODEX_CHECK_CACHE_SEC
CODEX_CHECK_CACHE_ENTRIES = runtime_state.CODEX_CHECK_CACHE_ENTRIES
WORKFLOW_DISCOVERY_MAX_BYTES = 64 * 1024
WORKFLOW_DISCOVERY_MAX_DIRS = 64
WORKFLOW_DISCOVERY_SOURCE = "spacedock status --discover"

_DIRECTIVE_PREFIX_RE = re.compile(
    r"^(?:please\s+|captain(?:\s+(?:says|asks|adds|clarifies|refines|clarification|refinement|correction))?\s*[:—-]\s*)+",
    re.IGNORECASE,
)
_DIRECTIVE_TAGS = (
    ("corrected", ("correction", "correct this", "fix the")),
    ("reframed", ("reframe", "refinement", "clarification", "change direction")),
    ("answered", ("answer to", "answered")),
    ("generated", ("new acceptance", "add a new", "create a new")),
)
_TASK_DIRECTIVE_RE = re.compile(
    r"^(?:add|append|build|compare|create|design|diagnose|fix|implement|inspect|make|"
    r"prepare|remove|replace|review|revise|run|test|update|verify|write)\b",
    re.IGNORECASE,
)
_AUTHORIZATION_ANSWER_RE = re.compile(
    r"\b(?:approve|authorize)(?:d)?\b[^.\n]*\bpush(?:ing)?\b[^.\n]*\bPR\b",
    re.IGNORECASE,
)
_AUTHORIZATION_RESULT_RE = re.compile(
    r"\bpush(?:ed|ing)\b[^.\n]*\b(?:created|opened|published)\b[^.\n]*\bPR\b",
    re.IGNORECASE,
)
_SEMANTIC_FACT_TYPES = {
    "steer": "user_message",
    _AGENT_SAY: "agent_message",
    "prepared_dispatch": "prepared_dispatch",
    "task_started": "work_birth",
    "task_result": "work_result",
    "outcome": "result",
    "gate": "gate_decision",
    "checkpoint": "result",
    "decision": "decision",
    "test_result": "result",
    "ask_resolution": "decision",
    # One fact type for a check and a write; `subject` tells them apart. The
    # ruling `claude_tool_reports` cites, item 6.
    "check_run": "tool_report",
    "path_written": "tool_report",
    "background_launch": "tool_report",
    # Two more subjects of the same type (owner, 2026-10-23):
    # [DEC-23](docs/design-reading-a-session.md#amended-2026-10-23-owner-pr-and-skill-facts)
    "pr_created": "tool_report",
    "skill_used": "tool_report",
    "helper_finished": "tool_report",
    # A command that is neither a closed-list check nor on the read-only list, and the two CI
    # reads that carry an exit status: a subject apart from `check`, never reusing it. The tiers:
    # [DEC-29](docs/design-reading-a-session.md#dec-29-a-commands-result-is-evidence-by-tier-and-a-command-that-cannot-fail-never-passes)  # noqa: E501
    "command_run": "tool_report",
}
_DISPATCH_BUILD_RE = re.compile(r"^\s*spacedock\s+dispatch\s+build(?:\s+(.*))?$", re.IGNORECASE)
_DISPATCH_VALUE_OPTIONS = {
    "--entity-path",
    "--checklist-file",
    "--host",
    "--stage",
    "--workflow-dir",
}
_CODEX_ENSIGN_TASK_RE = re.compile(r"^(?:spacedock_ensign_)?([a-z0-9][a-z0-9_-]*?)(?:_cycle\d+)?$")


def _discovery_result(state: str, reason: str = "") -> dict[str, Any]:
    result: dict[str, Any] = {
        "state": state,
        "source": WORKFLOW_DISCOVERY_SOURCE,
        "workflows": [],
    }
    if reason:
        result["reason"] = reason
    return result


def _parse_discovery_output(
    config: RuntimeConfig,
    state: RuntimeState,
    root: str,
    stdout: object,
) -> dict[str, Any]:
    if not isinstance(stdout, str) or (
        len(stdout.encode("utf-8", "replace")) > WORKFLOW_DISCOVERY_MAX_BYTES
    ):
        return _discovery_result("error", "Spacedock discovery returned invalid output")
    raw_paths = [line.strip() for line in stdout.splitlines() if line.strip()]
    base = os.path.realpath(os.path.join(root, ".spacedock"))
    workflows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw_path in raw_paths[:WORKFLOW_DISCOVERY_MAX_DIRS]:
        if not os.path.isabs(raw_path):
            continue
        candidate = os.path.realpath(raw_path)
        try:
            contained = os.path.commonpath((base, candidate)) == base
        except ValueError:
            contained = False
        name = os.path.basename(candidate)
        if (
            not contained
            or os.path.dirname(candidate) != base
            or not name
            or name in seen
            or not os.path.isdir(candidate)
        ):
            continue
        seen.add(name)
        definition = spacedock.read_workflow(
            config,
            state,
            candidate,
            definition_root=base,
        )
        workflows.append(
            {
                "workflow": name,
                "goal": str((definition or {}).get("goal") or ""),
                "stages": list((definition or {}).get("stages") or []),
                "definition": "read" if definition is not None else "unavailable",
            }
        )
    if raw_paths and not workflows:
        return _discovery_result(
            "error", "Spacedock discovery returned no valid project workflow paths"
        )
    result = _discovery_result("observed" if workflows else "none")
    result["workflows"] = workflows
    return result


def _run_project_workflow_discovery(
    config: RuntimeConfig,
    state: RuntimeState,
    root: str,
    runner: Any,
    binary_resolver: Any = rooted_path.which,
) -> dict[str, Any]:
    executable = os.environ.get("SPACEDOCK_BIN") or binary_resolver("spacedock")
    # Rooted rather than `os.path.isabs`, for the override and the lookup alike: the command
    # runs with the project root as its working directory, and on Windows a driveless
    # `\spacedock.exe` is absolute to `isabs` at the 3.12 floor yet resolves on the current drive.
    if not executable or not rooted_path.rooted(executable):
        return _discovery_result(
            "unavailable", "Spacedock discovery command requires an absolute path"
        )
    argv = [executable, "status", "--discover"]
    try:
        completed = runner(
            argv,
            cwd=root,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=WORKFLOW_DISCOVERY_TIMEOUT_SEC,
            check=False,
            shell=False,
            # `os.defpath` is `.;C:\bin` on Windows, the current directory first.
            env=rooted_path.child_environment(
                {"PATH": os.defpath, "HOME": config.home, "LANG": "C.UTF-8"}
            ),
        )
    except FileNotFoundError:
        return _discovery_result("unavailable", "Spacedock discovery command unavailable")
    except subprocess.TimeoutExpired:
        return _discovery_result("error", "Spacedock discovery timed out")
    except (OSError, ValueError):
        return _discovery_result("error", "Spacedock discovery could not run")
    if completed.returncode != 0:
        return _discovery_result(
            "error", f"Spacedock discovery exited with status {completed.returncode}"
        )
    return _parse_discovery_output(config, state, root, completed.stdout)


def discover_project_workflows(
    config: RuntimeConfig,
    state: RuntimeState,
    project_root: str,
    *,
    now: float,
    runner: Any = subprocess.run,
    binary_resolver: Any = rooted_path.which,
    force: bool = False,
) -> dict[str, Any]:
    """Discover commissioned workflows from one verified project root.

    Spacedock owns workflow discovery. Compass invokes its fixed read-only
    command without a shell, then accepts only immediate children of this
    project's ``.spacedock`` directory. The browser receives derived plan
    scalars, never filesystem paths or a way to invoke the command itself.
    """
    if not config.spacedock_enabled:
        return _discovery_result("unavailable", "Spacedock observation is disabled")
    root = os.path.realpath(project_root)
    if not os.path.isabs(project_root) or not os.path.isdir(root):
        return _discovery_result("unavailable", "project root unavailable")
    with state.cache_lock:
        cached = state.spacedock_discovery_cache.get(root)
    if cached and not force and now - cached[0] < WORKFLOW_DISCOVERY_CACHE_SEC:
        return copy.deepcopy(cached[1])

    result = _run_project_workflow_discovery(config, state, root, runner, binary_resolver)

    detached = copy.deepcopy(result)
    with state.cache_lock:
        runtime_state.bounded_put(
            state.spacedock_discovery_cache,
            root,
            (now, detached),
            limit=config.max_cache_entries,
        )
    return copy.deepcopy(detached)


def _transcript_cwd(
    config: RuntimeConfig,
    state: RuntimeState,
    harness: str,
    transcript_path: str,
) -> str:
    if harness == "claude":
        return claude_data.session_cwd(config, state, transcript_path)
    if harness == "codex":
        return str(transcripts.codex_meta(config, state, transcript_path).get("cwd") or "")
    if harness == "pi":
        return str(transcripts.pi_meta(config, state, transcript_path).get("cwd") or "")
    return ""


def session_folder(
    config: RuntimeConfig, state: RuntimeState, harness: str, transcript_path: str
) -> str:
    """The working directory a session's own transcript records, or an empty string."""
    return _transcript_cwd(config, state, harness, transcript_path)


def focused_transcript(
    config: RuntimeConfig, state: RuntimeState, row: Mapping[str, Any]
) -> str | None:
    harness, sid = str(row.get("harness")), str(row.get("sid"))
    path = observer.resolve_transcript(config, state, harness, sid)
    if path and harness == "claude":
        native = row.get("resume_id")
        if not native or os.path.basename(path) != f"{native}.jsonl":
            return None
    if path and harness == "pi":
        cwd = _transcript_cwd(config, state, harness, path)
        key = runtime_sessions.project_identity(config, cwd).get("key")
        if not key or key != row.get("project_key"):
            return None
    return path


def _project_workflow_discovery(  # noqa: PLR0913 - apply the same focus binding to discovery
    config: RuntimeConfig,
    state: RuntimeState,
    analysis_sessions: Sequence[Mapping[str, Any]],
    project: str,
    *,
    now: float,
    refresh: bool,
    runner: Any = subprocess.run,
    binary_resolver: Any = rooted_path.which,
    focus: tuple[str, str] | None = None,
) -> dict[str, Any]:
    for session in analysis_sessions:
        harness = str(session.get("harness") or "")
        sid = str(session.get("sid") or "")
        transcript_path = (
            focused_transcript(config, state, session)
            if (harness, sid) == focus
            else observer.resolve_transcript(config, state, harness, sid)
        )
        if transcript_path is None:
            continue
        cwd = _transcript_cwd(config, state, harness, transcript_path)
        identity = runtime_sessions.project_identity(config, cwd)
        root = runtime_sessions.project_root(cwd)
        recorded_key = str(session.get("project_key") or "")
        recorded_label = str(session.get("project") or "")
        if not root or not identity:
            continue
        # The transcript cwd must agree with the collector's stable identity.
        # A label-only legacy request remains valid only for its own session.
        if recorded_key and recorded_key != identity.get("key"):
            continue
        if project not in {identity.get("key"), recorded_key, recorded_label}:
            continue
        return discover_project_workflows(
            config,
            state,
            root,
            now=now,
            runner=runner,
            binary_resolver=binary_resolver,
            force=refresh,
        )
    return _discovery_result("unavailable", "project root unavailable from observed sessions")


def _semantic_id(prefix: str, *parts: object) -> str:
    payload = "\x1f".join(str(part) for part in parts).encode("utf-8", "replace")
    return f"{prefix}:{hashlib.sha256(payload).hexdigest()[:16]}"


def _transcript_signature(transcript_path: str) -> dict[str, int] | None:
    try:
        info = os.stat(transcript_path)
    except OSError:
        return None
    return {"size": info.st_size, "mtime_ns": info.st_mtime_ns}


def _cached_text(value: Any, cap: int) -> str | None:
    """One re-read sidecar string, bounded and scrubbed, or nothing.

    The isinstance was once the whole check, on the argument that the observer
    had already bounded what it wrote. That holds on the fresh path and not
    here, where the sidecar is re-read under `state_read_cap_bytes` from a file
    any local process could have rewritten: a type check is not a bound. One
    cap for all three rather than a threshold each, because nobody would tune a
    stage name apart from a reason literal and `config.py` grows a field per
    feature as it is.
    """
    return redaction_rows.safe_text(value, cap) if isinstance(value, str) else None


# Which arm produced a published goal. "unknown" is for a sidecar written
# before the field existed, and is never inferred into one of the other two.
_GOAL_SOURCES = frozenset({"deterministic", "model"})


def _observe_session(  # noqa: PLR0913 - a focused refresh may stage multiple snapshots
    config: RuntimeConfig,
    state: RuntimeState,
    transcript_path: str,
    identity: tuple[str, str],
    *,
    now: float,
    refresh: bool,
    child_activity_fallback: bool = False,
    model_consent: bool = False,
    goal_call: reading_policy.GoalCall | None = None,
) -> dict[str, Any] | None:
    harness, sid = identity
    signature = _transcript_signature(transcript_path)
    cached = observer.read_sidecar(config, harness, sid)
    cached_payload = cached if isinstance(cached, dict) else {}
    raw_cached_model = cached_payload.get("model")
    cached_model = raw_cached_model if isinstance(raw_cached_model, dict) else {}
    if not refresh:
        observed_at = cached_payload.get("observed_at")
        goal = cached_payload.get("goal")
        if not isinstance(observed_at, (int, float)) or not isinstance(goal, str):
            return None
        model_metadata = dict(cached_model)
        model_metadata["status"] = (
            "cached" if cached_payload.get("transcript") == signature else "cached-stale"
        )
        # A sidecar written before goal provenance existed carries neither
        # field. "unknown" rather than "deterministic": defaulting to the
        # latter would relabel every already-cached model goal as something a
        # source published, which is the one substitution DRC-4509 forbids.
        cached_source = cached_payload.get("goal_source")
        # Every one of these is re-read from a file any local process could have
        # rewritten, so each is checked on the way out rather than only on the
        # way in. `goal` above was already checked and `goal_source` is checked
        # against a frozen set; these four were not, and a dict here reaches the
        # served payload verbatim. `deterministic_goal` is a goal line, so it
        # carries the same bound a freshly derived one does.
        raw_deterministic = cached_payload.get("deterministic_goal")
        return {
            "goal": goal,
            "deterministic_goal": (
                redaction_rows.safe_text(raw_deterministic, config.observer_goal_cap_chars)
                if isinstance(raw_deterministic, str)
                else None
            ),
            "goal_source": cached_source if cached_source in _GOAL_SOURCES else "unknown",
            "stage": _cached_text(cached_payload.get("stage"), config.observer_block_cap_chars),
            "block": _cached_text(cached_payload.get("block"), config.observer_block_cap_chars),
            "reason": _cached_text(cached_payload.get("reason"), config.observer_block_cap_chars),
            "model": model_metadata,
            "observed_at": observed_at,
            "snapshot_status": model_metadata["status"],
        }

    if goal_call is not None and goal_call.stopped.is_set():
        raise goal_call.stop_error()
    caller = observer.CodexGoalModel(
        config,
        child_assignment=child_activity_fallback,
        consent=model_consent,
        goal_call=goal_call,
        session_key=f"{harness}:{sid}",
        resolve_destination=lambda: reading_route.destination(reading_route.CODEX),
        clock=lambda: now,
    )
    model = caller if config.observer_model_enabled and model_consent else None
    result = observer.analyze(
        config,
        state,
        transcript_path,
        now=now,
        window_sec=config.window_hours * 3600,
        model=model,
    )
    # analyze treats provider failures as a local fallback. A stopped press
    # must not try another child prompt or replace a previous answer.
    if goal_call is not None and goal_call.stopped.is_set():
        raise goal_call.stop_error()
    if child_activity_fallback and model is not None and result.get("goal") == observer.NO_GOAL:
        result["goal"] = observer.derive_child_assignment(config, transcript_path, model)
        if result["goal"] != observer.NO_GOAL:
            result["reason"] = "derived-from-readable-child-activity"
            # A third writer of `goal`, and a model wrote it: this arm is only
            # reached with a caller in hand.
            result["goal_source"] = "model"
    # Stop the entire refresh, including any remaining children and the parent.
    # A deterministic fallback would overwrite the last sidecar after a pause.
    if caller.status in ("stopped-by-pause", "unstopped-after-pause"):
        raise reading_policy.GoalStoppedError(caller.status)
    model_metadata = caller.metadata()
    sidecar = {
        **result,
        "model": model_metadata,
        "transcript": signature,
        "observed_at": now,
    }
    if goal_call is None:
        observer.publish_sidecar(config, harness, sid, sidecar)
    else:
        goal_call.sidecars[identity] = sidecar
    return {
        **result,
        "model": model_metadata,
        "observed_at": now,
        "snapshot_status": "refreshed",
        **({"notice": caller.notice} if caller.notice is not None else {}),
    }


_MESSAGE_CHECKPOINT: contextvars.ContextVar[Callable[[], None] | None] = contextvars.ContextVar(
    "compass_message_checkpoint", default=None
)


@contextlib.contextmanager
def message_checkpoints(checkpoint: Callable[[], None]) -> Iterator[None]:
    """Give a background focused read a chance to pause between messages."""
    token = _MESSAGE_CHECKPOINT.set(checkpoint)
    try:
        yield
    finally:
        _MESSAGE_CHECKPOINT.reset(token)


def _before_message() -> None:
    checkpoint = _MESSAGE_CHECKPOINT.get()
    if checkpoint is not None:
        checkpoint()


def _set_instruction_identity(
    event: dict[str, Any], record: Mapping[str, Any], harness: str
) -> None:
    record_id = record.get("id")
    if isinstance(record_id, str) and record_id:
        event["record_id"] = record_id
        event["turn_id"] = record_id
        event["branch_id"] = record_id
    elif harness == "claude":
        uuid = record.get("uuid")
        if isinstance(uuid, str) and uuid:
            event["record_id"] = uuid
    parent_id = record.get("parentId")
    if isinstance(parent_id, str) and parent_id:
        event["parent_id"] = parent_id


def _instruction_event(
    config: RuntimeConfig,
    record: Any,
    harness: str,
    sid: str,
) -> dict[str, Any] | None:
    """One timestamped user-role message, excluding known tool/meta records."""
    _before_message()
    if not isinstance(record, dict):
        return None
    if harness in observer.DIRECTION_HARNESSES:
        return _direction_event(config, record, harness, sid)
    message = (
        observer.parse_reader_record(record, cap=len(json.dumps(record)))
        if observer.reader_record_candidate(record)
        else None
    )
    if message is None or message.get("role") != "user":
        return None
    at = records.parse_ts(_reader_stamp(record) or record.get("timestamp") or "")
    # Parse against the original record before applying the extraction bound. A sentinel
    # character is insufficient: the parser strips trailing whitespace, including that sentinel.
    text_clipped = len(message["text"]) > records.EXTRACT_TEXT_CAP_CHARS
    text = message["text"][: records.EXTRACT_TEXT_CAP_CHARS].strip()
    if at is None or not text:
        return None
    title = _message_title(config, text, harness)
    if not title:
        return None
    hashed = _unstripped_title(config, record, harness, title)
    event: dict[str, Any] = {
        "at": at,
        "kind": "steer",
        "phase": "user-role instruction",
        "title": title,
        "title_truncated": text_clipped
        or len(_message_title(config, text, harness, limit=len(title) + 1)) > len(title),
        **({ID_TITLE_FIELD: hashed} if hashed else {}),
        READER_WORDS_FIELD: _message_words(config, text, harness),
        "source": message.get("source") or "timestamped non-meta user-role record",
        "harness": harness,
        "sid": sid,
        # An answer is the reader's choice among the agent's options and names no work alone.
        "intent_promotable": message.get("source") != observer.ANSWER_SOURCE
        and _intent_promotable(text, title),
    }
    _set_instruction_identity(event, record, harness)
    lower = text.casefold()
    for tag, markers in _DIRECTIVE_TAGS:
        if any(marker in lower for marker in markers):
            event["steering_tag"] = tag
            event["tag_source"] = "explicit user-role wording"
            break
    return event


def _unstripped_title(
    config: RuntimeConfig, record: dict[str, Any], harness: str, title: str
) -> str:
    """The title the message had before its paste tags came off, when that is not `title`, else "".

    A fact id hashes the title (`_semantic_fact_from_event`), so a title the strip changed would
    move the id a stored reading cites. A message with no paste tag costs one failed substring
    test per text and never reaches the second parse. The tag is looked for in a string content
    (the shape recorded in docs/captures/claude/paste-wrapper-shape-2.1.305-macos.jsonl) and in
    the text blocks of a list content, which the strip reads the same way.
    """
    if not _carries_paste_tag(record):
        return ""
    held = observer.parse_reader_record(record, paste_tags=True)
    if held is None:
        return ""
    before = _message_title(config, held["text"].strip(), harness)
    return before if before and before != title else ""


def _carries_paste_tag(record: dict[str, Any]) -> bool:
    """Whether a message's content, or one of its text blocks, names a paste tag."""
    content = records.message_dict(record).get("content")
    if content is None:
        content = records.as_dict(record.get("payload")).get("content")
    if isinstance(content, str):
        return "pasted_content" in content
    if not isinstance(content, list):
        return False
    return any(
        isinstance(block, dict)
        and isinstance(block.get("text"), str)
        and "pasted_content" in block["text"]
        for block in content
    )


def _reader_stamp(record: dict[str, Any]) -> Any:
    """When the reader typed a message the agent took in mid-turn, from the attachment itself.

    The queue records the message when it is absorbed, which can be minutes after it was sent
    (measured: 2 m 44 s on one session). The reader's direction dates from the typing, and the
    attachment carries that time under its own `timestamp`.
    """
    attachment = record.get("attachment")
    if isinstance(attachment, dict) and attachment.get("type") == "queued_command":
        return attachment.get("timestamp")
    return None


def _message_title(
    config: RuntimeConfig, text: str, harness: str, *, limit: int | None = None
) -> str:
    """A user message's one-line title, or "" when it names nothing."""
    if limit is None:
        limit = min(MAX_SEMANTIC_LINE, config.observer_goal_cap_chars)
    # A slash command is the reader's direction in the harness's markup, every
    # line of which opens with `<` and so reads as empty to `_semantic_line`
    # (DRC-4764). `records`' note on the command tags is the other half.
    command = transcripts.command_direction(config, text) if harness == "claude" else None
    if command is None:
        return _semantic_line(text, limit)
    return redaction_rows.safe_text(command, limit)


def _message_words(config: RuntimeConfig, text: str, harness: str) -> str:
    """A user message whole, as a reading reads it: one line, redacted, bounded.

    Never the page's: `for_page` drops it from a published context, and the history store's
    field allowlist does not name it. Why it exists, in its own amendment:
    docs/design-reading-a-session.md#amended-2026-10-01-a-reading-sees-the-readers-whole-message
    """
    command = transcripts.command_direction(config, text) if harness == "claude" else None
    return redaction_rows.safe_text(" ".join((command or text).split()), READER_WORDS_CAP_CHARS)


def whole_message_words(
    config: RuntimeConfig, record: dict[str, Any], harness: str, cap: int
) -> str:
    """Source words use the same parser and slash-command normalization, without a prompt cap."""
    message = observer.parse_reader_record(record, cap=cap)
    text = str(message["text"]) if message else ""
    # Rendering a slash command folds line breaks. Preserve them until the raw-prose
    # masker has removed split credentials; both summary and requested reading use this text.
    masked = _masked_window_words(config, text, harness)
    return redaction_rows.safe_text(" ".join(masked.split()), cap)


def _agent_message_event(
    config: RuntimeConfig,
    record: Any,
    harness: str,
    sid: str,
    *,
    text_cap: int = records.EXTRACT_TEXT_CAP_CHARS,
) -> dict[str, Any] | None:
    """One timestamped top-level assistant text message, as what the agent said.

    `observer.parse_message_record` already refuses sidechain and meta records and yields
    no text for a thinking or a tool_use block. A record Claude Code wrote itself rather
    than the model (`claude_data.SYNTHETIC_MODEL`: a cancellation notice, an error banner)
    is not the agent speaking, so it stays out, by value as `model_reported` tests it.
    """
    _before_message()
    if (
        harness not in AGENT_MESSAGE_HARNESSES
        or not isinstance(record, dict)
        or record.get("type") != "assistant"
        or records.message_dict(record).get("model") == claude_data.SYNTHETIC_MODEL
    ):
        return None
    message = observer.parse_message_record(record)
    if message is None or message.get("role") != "assistant":
        return None
    at = records.parse_ts(record.get("timestamp") or "")
    text = message["text"].strip()
    if at is None or not text:
        return None
    title = _semantic_line(text, min(MAX_SEMANTIC_LINE, config.observer_goal_cap_chars))
    if not title:
        return None
    full = observer.parse_message_record(record, cap=text_cap)
    words = redaction_rows.safe_text(
        " ".join(prose.mask_prose(full["text"] if full else text).split()), text_cap
    )
    event: dict[str, Any] = {
        "at": at,
        "kind": _AGENT_SAY,
        "phase": "assistant message",
        "title": title,
        AGENT_WORDS_FIELD: words[:AGENT_WORDS_CAP_CHARS],
        "source": "timestamped top-level assistant text record",
        "harness": harness,
        "sid": sid,
    }
    if full is not None and len(full["text"]) < text_cap:
        event[AGENT_WORDS_TOTAL_FIELD] = len(words)
    # Claude spells a record's identity `uuid`. A new fact type has no stored citation to
    # keep, so it joins the id here: two text blocks in one second opening with the same
    # sentence stay two entries.
    record_id = record.get("uuid")
    if isinstance(record_id, str) and record_id:
        event["record_id"] = record_id
    return event


def _agent_message_lines(
    config: RuntimeConfig, lines: Iterable[str], harness: str, sid: str
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    seen: set[tuple[float, str, str]] = set()
    for raw in lines:
        if not raw or not raw.lstrip().startswith("{"):
            continue
        try:
            record = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        event = _agent_message_event(config, record, harness, sid, text_cap=len(raw))
        if event is None:
            continue
        key = (event["at"], event["title"], str(event.get("record_id") or ""))
        if key in seen:
            continue
        seen.add(key)
        events.append(event)
    return events


def agent_message_events(
    config: RuntimeConfig, transcript_path: str, harness: str, sid: str
) -> list[dict[str, Any]]:
    """The agent's top-level text messages from the bounded transcript tail.

    Live only: `collect` appends them, and `_semantic_history_source_events` never calls
    this, so the history store never sees one (its `_FACT_EVENT_TYPES` naming no
    `agent_message` is the second wall).
    """
    if harness not in AGENT_MESSAGE_HARNESSES:
        return []
    return _agent_message_lines(config, runtime_io.read_tail(config, transcript_path), harness, sid)


# A press stops reading back once this many timestamped records in a row are older than the
# window. One older record is not enough: a resumed transcript can rewrite earlier records after
# newer ones (see the note in `observer`), and stopping there would drop what sits before them.
PRESS_OLDER_RUN = 16
# A press does not read a message whose text is longer than this. Redaction is not linear in the
# worst case (a megabyte of token-like text took seconds), the clock is only asked between records,
# and a message worth reading is a few kilobytes. It counts as an unread region, as a skipped
# oversized line does. The text is measured, not the record: a pasted screenshot makes a user record
# several megabytes of image data around a short question, and parsing that costs milliseconds.
PRESS_TEXT_MAX_CHARS = 256 * 1024
# How many turns' closing agent messages a press keeps beyond the newest messages and the project
# cap. A long session's first turns are what an early Goal rests on, and what the agent said it had
# done is the last message of a turn, not its first. Twelve is about what the prompt's anchor share
# (an eighth of the budget) carries at 130 to 190 bytes a row.
PRESS_ANCHORS = 12


class MessageReach(NamedTuple):
    """How far a press read back, measured from the records it visited and nothing else.

    `reached` is whether the window's start was read: a record older than it, or the file's start,
    with no unread region inside the window. `earliest` is where the contiguous read began: the
    oldest timestamp seen when it reached, else the oldest in-window time before the first thing it
    could not read (None when it read none). `stopped_by` says why the read ended. `lost` is the
    newest message the read saw and did not keep, which is where a whole record would begin after.
    """

    reached: bool
    earliest: float | None
    stopped_by: str
    lost: float | None = None


class PressMessages(NamedTuple):
    events: list[dict[str, Any]]
    reach: MessageReach
    # The message keys of the turn-closing agent messages the read kept past its newest messages, so
    # the project cap can reserve them without a marker on the event, which a page would carry.
    anchors: frozenset[tuple[object, ...]] = frozenset()


class PressWindow(NamedTuple):
    """A press's request to read messages back: the window's start and the file it stamped.

    `cap` is how many of the session's messages and checks the press keeps: the reader's
    `settings.analyze_record_events`. The project page keeps `MAX_PROJECT_EVENTS`.
    """

    start: float
    stamp: tuple[int, int, int, int] | None
    cap: int = MAX_PROJECT_EVENTS
    # How many of the focused session's checks and writes the press lists: the reader's
    # `settings.analyze_listed_checks`. None keeps the page's `TOOL_REPORT_MAX_ENTRIES`.
    listed: int | None = None
    # How many bytes of the session and its subagents' transcripts the press scans for checks: the
    # reader's `settings.analyze_scan_megabytes`. None keeps `turn_scan_max_bytes`.
    scan_bytes: int | None = None


def _message_text_chars(record: Mapping[str, Any]) -> int:
    """The characters of text a transcript record carries, which is what a reading would redact."""
    answered = observer.answer_text_chars(record)
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if content is None:
        # A mid-turn message holds its words in the attachment, beside any pasted image's bytes.
        attachment = record.get("attachment")
        content = attachment.get("prompt") if isinstance(attachment, dict) else None
    if isinstance(content, str):
        return answered + len(content)
    if not isinstance(content, list):
        return answered
    return answered + sum(
        len(block["text"])
        for block in content
        if isinstance(block, dict) and isinstance(block.get("text"), str)
    )


def _ordinary_message_over_limit(record: dict[str, Any]) -> bool:
    """Raw ordinary-message admission, before any canonical text redaction.

    A resource candidate is a parent-file shape the canonical reader may redact.
    Source identity refusal still belongs to the later exact word join; skipping
    a foreign ID here would leave its canonical redaction unbounded.
    """
    reader = observer.reader_record_candidate(record)
    agent = (
        record.get("type") == "assistant"
        and records.message_dict(record).get("model") != claude_data.SYNTHETIC_MODEL
        and observer.message_record_role(record) == "assistant"
    )
    return (reader or agent) and _message_text_chars(record) > PRESS_TEXT_MAX_CHARS


class _MessageRead:
    """The visitor for one press read. Its fields are the read's whole state.

    `begun` is where the contiguous read of the window began: the oldest in-window time seen before
    any region the read could not take. A record older than the window never lowers it, so one
    replayed record cannot make a partial read look complete, and an unread region freezes it.
    """

    def __init__(
        self,
        config: RuntimeConfig,
        harness: str,
        sid: str,
        window_start: float,
        cap: int = MAX_PROJECT_EVENTS,
    ) -> None:
        self.config, self.harness, self.sid = config, harness, sid
        self.window_start = window_start
        self.cap = cap
        self.found: list[dict[str, Any]] = []
        # Turn-closing agent messages found after `found` was full, each with the reader's message
        # that followed it, newest first and bounded: the oldest `PRESS_ANCHORS` stay, which are
        # the earliest turns' evidence. The reader's message rides with it because the prompt
        # finds a turn's close by the reader's message after it, and the history store may not
        # hold that one.
        self.anchors: deque[tuple[dict[str, Any], dict[str, Any] | None]] = deque(
            maxlen=PRESS_ANCHORS
        )
        self.anchored: set[tuple[object, ...]] = set()
        self.keys: set[tuple[object, ...]] = set()
        # The latest reader's message seen after `found` was full, not yet kept with an anchor.
        self.pending: dict[str, Any] | None = None
        # Going back, a reader's message ends one turn's messages and the next agent message found
        # closes the turn before it; the scan's first agent message closes the newest turn.
        self.closing = True
        self.lost: float | None = None
        self.older = 0
        self.seen_older = False
        self.earliest: float | None = None
        self.begun: float | None = None
        self.gap = False
        self._before: float | None = None

    @property
    def at_window(self) -> bool:
        return self.older >= PRESS_OLDER_RUN

    @property
    def full(self) -> bool:
        # One past the cap, as before: a window of exactly the cap's size is whole.
        return len(self.found) > self.cap

    def stop(self, skipped: bool = False) -> bool:
        if skipped:
            self.unread(self._before)
        return self.at_window

    def unread(self, begun: float | None) -> None:
        """A region the read could not take. Only one inside the window matters: once a record older
        than the window has been seen, what lies further back is outside it."""
        if not (self.gap or self.seen_older):
            self.gap, self.begun = True, begun

    def visit(self, raw: bytes) -> None:
        self._before = self.begun
        if not (_ASSISTANT_TYPE_RE.search(raw) or _could_be_instruction(raw, self.harness)):
            return
        text = raw.decode("utf-8", "replace")
        try:
            record = json.loads(text)
        except (ValueError, RecursionError):
            return
        at = _record_timestamp(record) if isinstance(record, dict) else None
        if at is None:
            return
        if _message_text_chars(record) > PRESS_TEXT_MAX_CHARS:
            self._seen(at)
            if at >= self.window_start:
                self.lost = max(at, self.lost or at)
            self.unread(self.begun)
            return
        self._seen(at)
        if at < self.window_start:
            self.older += 1
            self.seen_older = True
            return
        self.older = 0
        if not self.gap and (self.begun is None or at < self.begun):
            self.begun = at
        self._take("instruction", _instruction_event(self.config, record, self.harness, self.sid))
        if self.full and self.lost is not None and not self.closing:
            # Neither kept nor the newest loss, so building and redacting its event would only cost.
            return
        said = _agent_message_event(self.config, record, self.harness, self.sid, text_cap=len(text))
        self._take("agent", said)

    def _seen(self, at: float) -> None:
        if self.earliest is None or at < self.earliest:
            self.earliest = at

    def _take(self, kind: str, event: dict[str, Any] | None) -> None:
        if event is None:
            return
        key = (kind, event["at"], event["title"], str(event.get("record_id") or ""))
        if key in self.keys:
            return
        if kind == "instruction":
            self.closing = True
            if not self.full:
                self.keys.add(key)
                self.found.append(event)
                return
            self._lose_pending()
            self.pending = event
            return
        anchor, self.closing = self.closing, False
        if not self.full:
            self.keys.add(key)
            self.found.append(event)
        elif not anchor:
            self._lose(event)
        else:
            self._keep_anchor(key, event)

    def _keep_anchor(self, key: tuple[object, ...], event: dict[str, Any]) -> None:
        """Keep a turn's closing message with the reader's message after it."""
        boundary, self.pending = self.pending, None
        if len(self.anchors) == PRESS_ANCHORS:
            # A newer anchor goes to make room; whatever the read does not keep is lost.
            gone, gone_boundary = self.anchors[0]
            self.anchored.discard(_message_key(gone))
            for lost in (gone, gone_boundary):
                if lost is not None:
                    self._lose(lost)
                    self.keys.discard(_scan_key(lost))
        self.keys.add(key)
        if boundary is not None:
            self.keys.add(_scan_key(boundary))
        self.anchors.append((event, boundary))
        self.anchored.add(_message_key(event))

    def _lose_pending(self) -> None:
        if self.pending is not None:
            self._lose(self.pending)
            self.pending = None

    def finish(self) -> None:
        self._lose_pending()

    def _lose(self, event: Mapping[str, Any]) -> None:
        at = float(event["at"])
        if self.lost is None or at > self.lost:
            self.lost = at


def _scan_key(event: Mapping[str, Any]) -> tuple[object, ...]:
    """The read's own dedupe key, whose kind is the scan's word for it, not the event's."""
    kind = "instruction" if event.get("kind") == "steer" else "agent"
    return (kind, event["at"], event["title"], str(event.get("record_id") or ""))


def press_message_events(
    config: RuntimeConfig,
    transcript_path: str,
    harness: str,
    sid: str,
    window: PressWindow,
) -> PressMessages | None:
    """The session's person and agent messages, read back from the end to the window's start.

    A reader's Analyze press only. The tail reads above cover 400,000 bytes, which a long session
    outgrows before its first turn: measured on a 1.82 MB transcript the tail began four minutes
    after the Goal, so what the agent said it had done was outside it. This reads backward under
    the press bounds (`direction_scan_max_*`) and stops at `PRESS_OLDER_RUN` records older than the
    window. It keeps the newest `window.cap` messages (the reader's `analyze_record_events`, which
    the press's timeline keeps too), and goes on reading for the closing agent message of each
    earlier turn, the oldest `PRESS_ANCHORS` of them: stopping at the cap read only the newest
    messages and never reached the first turns an early Goal rests on. What it saw and did not
    keep is `MessageReach.lost`. Enlarging `tail_bytes` instead is a recorded rejection:
    docs/design-session-record-pages.md, "Rejected alternatives".

    Both kinds are emitted although the history store also supplies person messages: coverage
    claims the whole message record was read, and that claim cannot rest on a backfill this read
    did not measure. Nothing is retained after it returns. None means the file moved or could not
    be read, so the caller keeps its tail reads and its tail coverage.
    """
    if harness not in AGENT_MESSAGE_HARNESSES:
        return None
    from . import record_pages  # noqa: PLC0415 - shared reader imports the fact builders

    read = _MessageRead(config, harness, sid, window.start, window.cap)
    scan = record_pages.scan_source(
        config,
        transcript_path,
        read.visit,
        max_bytes=config.direction_scan_max_bytes,
        deadline=time.monotonic() + config.direction_scan_max_seconds,
        expected_stamp=window.stamp,
        stop=read.stop,
    )
    if scan.state != "ok":
        return None
    # A region skipped after the last visited line never reached `stop`.
    read.stop(scan.skipped)
    read.finish()
    if read.gap:
        stopped_by = "skipped"
    elif read.at_window:
        stopped_by = "window"
    else:
        stopped_by = scan.bound or "start"
    reached = stopped_by in {"window", "start"}
    kept = [event for pair in read.anchors for event in pair if event is not None]
    # Oldest first, and file order among equal times, as the tail reads give them.
    events = sorted([*reversed(kept), *reversed(read.found)], key=lambda event: float(event["at"]))
    return PressMessages(
        events,
        MessageReach(reached, read.earliest if reached else read.begun, stopped_by, read.lost),
        frozenset(read.anchored & {_message_key(event) for event in events}),
    )


def for_page(value: Any) -> Any:
    """A project context with every message's whole words removed, for a page route.

    The reader's `reader_words` and the agent's `agent_words` alike. Walks the whole context
    rather than naming `events` and `semantic.facts`, so a projection that later copies a fact
    cannot publish them by being missed.
    """
    if isinstance(value, dict):
        page = {
            key: for_page(item) for key, item in value.items() if key not in _SERVER_ONLY_FIELDS
        }
        # Keep a loaded citation resolvable without describing a read as a forced exit.
        if value.get("type") == "tool_report":
            read_only = records.read_only_report(value)
            if read_only or value.get("subject") in ("check", "command"):
                page["read_only"] = read_only
        return page
    if isinstance(value, list):
        return [for_page(item) for item in value]
    return value


def _direction_event(
    config: RuntimeConfig, record: dict[str, Any], harness: str, sid: str
) -> dict[str, Any] | None:
    """One Antigravity direction as a steer event, under the same bounds as a
    user-role message; `transcripts.antigravity_direction` is the only read."""
    direction = transcripts.antigravity_direction(record)
    if direction is None:
        return None
    text = direction.text.strip()
    title = _semantic_line(text, min(MAX_SEMANTIC_LINE, config.observer_goal_cap_chars))
    if not title:
        return None
    event: dict[str, Any] = {
        "at": direction.at,
        "kind": "steer",
        "phase": "user-role instruction",
        "title": title,
        "title_truncated": len(_semantic_line(text, len(title) + 1)) > len(title),
        READER_WORDS_FIELD: _message_words(config, text, harness),
        "source": "timestamped explicit user input record",
        "harness": harness,
        "sid": sid,
        "intent_promotable": _intent_promotable(text, title),
    }
    if direction.record_id:
        event["record_id"] = direction.record_id
        event["turn_id"] = direction.record_id
        event["branch_id"] = direction.record_id
    lower = text.casefold()
    for tag, markers in _DIRECTIVE_TAGS:
        if any(marker in lower for marker in markers):
            event["steering_tag"] = tag
            event["tag_source"] = "explicit user-role wording"
            break
    return event


def _intent_promotable(text: str, title: str) -> bool:
    """Reject rows that cannot stand alone as a useful semantic directive."""
    normalized = re.sub(r"[^a-z0-9]+", " ", title.casefold()).strip()
    if normalized in {
        "continue",
        "do it",
        "go ahead",
        "no",
        "ok",
        "okay",
        "why do we need that",
        "why do we need this",
        "yes",
    }:
        return False
    lowered = text.lstrip().casefold()
    stripped_title = title.strip()
    looks_like_non_intent = (
        re.match(r"^[,.;:)}\]]", stripped_title) is not None
        or re.match(
            r"^(?:raise\s+[a-z_][a-z0-9_]*\s*\(|(?:find|ls|cat|sed|rg)\s+(?:~?/|\.\.?/))",
            stripped_title,
            re.IGNORECASE,
        )
        is not None
        or re.match(r"^(?:saved|wrote|written|created)\b.*\s(?:to|at)\s+/", lowered) is not None
    )
    if looks_like_non_intent:
        return False
    if lowered.startswith(
        (
            "command failed",
            "error:",
            "exception:",
            "fatal:",
            "traceback (most recent call last)",
        )
    ):
        return False
    if re.match(
        r"^(?:\.?\.?/|\.venv/|python(?:3)?\s|uv\s+run\s|npm\s|pytest(?:\s|$))",
        lowered,
    ):
        return False
    words = re.findall(r"[a-z0-9]+", normalized)
    return len(words) >= 3 and len(normalized) >= 12


def _semantic_line(text: str, limit: int) -> str:
    """A short directive/task label from real text, without its envelope prose."""
    candidates: list[str] = []
    for raw in text.splitlines():
        line = raw.strip().lstrip("#*- ").strip()
        if not line or line.startswith(("<", "```", "Message Type:", "Task name:", "Sender:")):
            continue
        line = _DIRECTIVE_PREFIX_RE.sub("", line)
        if not line:
            continue
        candidates.append(line)
    if not candidates:
        return ""
    chosen = candidates[0]
    sentence = re.split(r"(?<=[.!?])\s+", chosen, maxsplit=1)[0]
    sentence = re.sub(r"\s+", " ", sentence).strip()
    return redaction_rows.safe_text(sentence, limit)


def _task_assignment(text: str, artifact: str) -> str:
    """Select the current task directive, not a preceding status sentence."""
    if artifact:
        return ""
    candidates: list[tuple[int, int, str]] = []
    for index, raw in enumerate(text.splitlines()):
        line = raw.strip().lstrip("#*- ").strip()
        if not line or line.startswith(("```", "Message Type:", "Task name:", "Sender:")):
            continue
        task_match = re.match(r"^Task:\s*(.+)$", line, re.IGNORECASE)
        if task_match:
            candidates.append((4, index, task_match.group(1)))
            continue
        if _TASK_DIRECTIVE_RE.match(line):
            priority = 5 if "stage report" in line.casefold() else 3
            candidates.append((priority, index, line))
    if candidates:
        _priority, _index, chosen = max(candidates, key=lambda item: (item[0], -item[1]))
        return _semantic_line(chosen, MAX_SEMANTIC_LINE)
    return _semantic_line(text, MAX_SEMANTIC_LINE)


def _record_timestamp(record: dict[str, Any]) -> float | None:
    message = record.get("message")
    message_ts = message.get("timestamp") if isinstance(message, dict) else None
    return records.parse_ts(record.get("timestamp") or message_ts or _reader_stamp(record) or "")


def _dispatch_tokens(command_line: str) -> list[str] | None:
    """The dispatch's own arguments: those before the first shell command boundary."""
    match = _DISPATCH_BUILD_RE.match(command_line)
    if match is None:
        return None
    try:
        tokens = shlex.split(match.group(1) or "")
    except ValueError:
        return None
    index = 0
    while index < len(tokens):
        part = tokens[index]
        if part in {"|", "&&", ";"} or part.startswith((">", "1>", "2>")):
            return tokens[:index]
        index += 2 if part in _DISPATCH_VALUE_OPTIONS else 1
    return tokens


def _dispatch_identity(command_line: str) -> tuple[str, str, str] | None:
    tokens = _dispatch_tokens(command_line)
    return None if tokens is None else _dispatch_argument_identity(tokens)


def _dispatch_advances(command_line: str) -> bool:
    # Only this dispatch's own flags: a later `&& ... --advance` names another worker's file.
    return "--advance" in (_dispatch_tokens(command_line) or [])


def _dispatch_argument_identity(tokens: list[str]) -> tuple[str, str, str] | None:
    slug = ""
    stage = ""
    workflow_binding = ""
    index = 0
    while index < len(tokens):
        part = tokens[index]
        if part in _DISPATCH_VALUE_OPTIONS:
            value = tokens[index + 1] if index + 1 < len(tokens) else ""
            if part == "--stage" and spacedock.SD_STAGE_RE.fullmatch(value):
                stage = value
            elif part == "--workflow-dir":
                workflow_binding = value
            elif part == "--entity-path":
                candidate = os.path.basename(value).removesuffix(".md")
                if spacedock.SD_STAGE_RE.fullmatch(candidate):
                    slug = candidate
            index += 2
            continue
        if part.startswith("-"):
            index += 1
            continue
        if not slug and spacedock.SD_STAGE_RE.fullmatch(part):
            slug = part
        index += 1
    return (workflow_binding, slug, stage) if slug else None


def _subagent_tasks(arguments: dict[str, Any]) -> list[str]:
    tasks: list[str] = []
    task = arguments.get("task")
    if isinstance(task, str) and task.strip():
        tasks.append(task)
    batch = arguments.get("tasks")
    if isinstance(batch, list):
        for item in batch:
            if not isinstance(item, dict):
                continue
            value = item.get("task")
            if isinstance(value, str) and value.strip():
                tasks.append(value)
    return tasks


def _dispatch_artifact(text: str) -> str:
    for directory in spacedock.dispatch_directories():
        pattern = re.escape(directory + "/") + r"[A-Za-z0-9][A-Za-z0-9._-]*\.md"
        for match in re.finditer(pattern, text):
            if spacedock.dispatch_artifact_identity(match.group(0)) is not None:
                return match.group(0)
    return ""


def _read_dispatch_artifact(artifact: str) -> str:
    """Decoded text through `spacedock.read_dispatch_artifact`, the one checked reader."""
    return spacedock.read_dispatch_artifact(artifact).decode("utf-8", "replace")


def _dispatch_file_assignment(artifact: str) -> str:
    """Read the bounded human work title from one exact dispatch artifact."""
    if spacedock.dispatch_artifact_identity(artifact) is None:
        return ""
    prefix = "You are working on:"
    for raw in _read_dispatch_artifact(artifact).splitlines()[:40]:
        line = raw.strip()
        if line.startswith(prefix):
            return redaction_rows.safe_text(line[len(prefix) :].strip(), MAX_SEMANTIC_LINE)
    return ""


def _subagent_specs(arguments: dict[str, Any]) -> list[tuple[str, str, str, str]]:
    specs: list[tuple[str, str, str, str]] = []
    task = arguments.get("task")
    if isinstance(task, str) and task.strip():
        contributor = arguments.get("agent") or arguments.get("name") or ""
        binding = arguments.get("work_item") or arguments.get("task_id") or ""
        specs.append((task, str(contributor), str(binding), _dispatch_artifact(task)))
    batch = arguments.get("tasks")
    if isinstance(batch, list):
        for item in batch:
            if not isinstance(item, dict):
                continue
            value = item.get("task")
            if not isinstance(value, str) or not value.strip():
                continue
            contributor = item.get("agent") or item.get("name") or ""
            binding = item.get("work_item") or item.get("task_id") or ""
            specs.append((value, str(contributor), str(binding), _dispatch_artifact(value)))
    return specs


def _work_records(
    config: RuntimeConfig,
    transcript_path: str,
    *,
    max_bytes: int | None = None,
    follow_links: bool = False,
) -> list[dict[str, Any]]:
    transcript: list[dict[str, Any]] = []
    bounded = list(
        runtime_io.reverse_lines(
            config,
            transcript_path,
            max_bytes=max_bytes or config.turn_scan_max_bytes,
            follow_links=follow_links,
        )
    )
    for raw_bytes in reversed(bounded):
        raw = raw_bytes.decode("utf-8", "replace")
        if not raw or not raw.lstrip().startswith("{"):
            continue
        try:
            record = json.loads(raw)
        except (ValueError, json.JSONDecodeError, RecursionError):
            continue
        if isinstance(record, dict):
            transcript.append(record)
    return transcript


def _result_text(message: dict[str, Any]) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return redaction_rows.safe_text(content, 16_000)
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict) and isinstance(block.get("text"), str):
            parts.append(block["text"])
    return redaction_rows.safe_text("\n".join(parts), 16_000)


def _paired_results(transcript: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    results: dict[str, dict[str, Any]] = {}
    for record in transcript:
        message = record.get("message")
        if not isinstance(message, dict) or message.get("role") != "toolResult":
            continue
        call_id = message.get("toolCallId")
        if isinstance(call_id, str):
            results[call_id] = {
                "succeeded": message.get("isError") is not True,
                "is_error": message.get("isError"),
                "text": _result_text(message),
                "at": _record_timestamp(record),
                **_pi_status(message),
            }
    return results


# Pi 0.87.1's bash tool throws on a nonzero exit, a timeout, an abort and a
# missing exit code, and appends exactly one of these lines after any
# truncation notice; the agent loop then sets `isError`. Measured in
# docs/captures/pi/validation-results-0.87.1-macos.jsonl: `isError` was set on
# exactly the runs that carried one, and every nonzero exit carried the first.
_PI_EXITED_RE = re.compile(r"(?:\A|\n\n)Command exited with code ([1-9]\d*)\Z")
_PI_STOPPED_RE = re.compile(
    r"(?:\A|\n\n)(?:Command timed out after \d+ seconds|Command aborted"
    r"|Command terminated without an exit code)\Z"
)


def _pi_status(message: dict[str, Any]) -> dict[str, Any]:
    """The call's status line, and the output tail before it.

    Read from the whole text rather than `_result_text`, which keeps the head:
    Pi's own truncation keeps the tail, and both the summary and the status
    line sit at the end.
    """
    content = message.get("content")
    blocks = content if isinstance(content, list) else [content]
    text = "\n".join(
        block if isinstance(block, str) else str(block.get("text"))
        for block in blocks
        if isinstance(block, str)
        or (isinstance(block, dict) and isinstance(block.get("text"), str))
    )
    status, body = "", text
    if (found := _PI_EXITED_RE.search(text)) is not None:
        status, body = "exited", text[: found.start()]
    elif (found := _PI_STOPPED_RE.search(text)) is not None:
        status, body = "stopped", text[: found.start()]
    return {"status": status, "tail": redaction_rows.redact_secrets(body)[-TOOL_REPORT_TAIL_CHARS:]}


def _dispatch_count(command: str) -> int:
    return sum(_dispatch_identity(line) is not None for line in command.splitlines())


def _dispatch_events(
    command: str,
    *,
    at: float,
    result: dict[str, Any] | None,
    harness: str,
    sid: str,
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for command_line in command.splitlines():
        identity = _dispatch_identity(command_line)
        if identity is None:
            continue
        workflow_binding, slug, stage = identity
        title = slug + (f" → {stage}" if stage else " dispatched")
        suffix = "-advance" if stage and _dispatch_advances(command_line) else ""
        candidates = spacedock.dispatch_candidates(f"{slug}-{stage}{suffix}")
        events.append(
            {
                "at": at,
                "kind": "prepared_dispatch",
                "phase": "Spacedock dispatch preparation",
                "title": title,
                "source": "Pi bash tool call"
                + (" and paired result" if result is not None else ""),
                "harness": harness,
                "sid": sid,
                "entity": slug,
                "workflow_binding": workflow_binding,
                "stage": stage,
                "dispatch_artifact": candidates[0] if stage and candidates else "",
                "dispatch_artifacts": list(candidates) if stage else [],
                "dispatch_artifact_prefixes": (
                    [path.removesuffix(".md") for path in candidates] if not stage else []
                ),
                "succeeded": result.get("succeeded") if result is not None else None,
            }
        )
    return events


# Counts only; which result a run had is `_ToolReportTally._outcome`'s to say.
_PI_FAILED_COUNT_RE = re.compile(r"\b([1-9]\d*) failed\b|^\u2139 fail ([1-9]\d*)\s*$", re.MULTILINE)
_PI_PASSED_COUNT_RE = re.compile(r"\b([1-9]\d*) passed\b|^\u2139 pass ([1-9]\d*)\s*$", re.MULTILINE)
_PI_READ_ONLY_TOOLS = frozenset({"read", "grep", "find", "ls"})


def _pi_flag(result: Mapping[str, Any]) -> bool | None:
    """What Pi's error flag says about the call, as the 0.87.1 capture shows it.

    A clear flag is an exit of 0 for the whole call. A set flag with the
    exit line is a nonzero exit. Anything else flagged is not an exit: `None`.
    So is a flag that is not set beside Pi's own exit line: a `tool_result`
    extension may clear it on a call that threw, and the capture shows the two
    only agreeing.
    """
    if result.get("status") == "exited":
        return True if result.get("is_error") is True else None
    if result.get("is_error") is False:
        return False
    return None


def _pi_count(pattern: re.Pattern[str], tail: str) -> int:
    found = pattern.search(tail)
    return int(next(group for group in found.groups() if group)) if found else 0


def _checks_word(count: int) -> str:
    return "check" if count == 1 else "checks"


def _pi_check_title(result: str, *, failed: int, passed: int) -> str:
    if result == "failed":
        return (
            f"{failed} validation {_checks_word(failed)} failed" if failed else "Validation failed"
        )
    if result == "passed":
        return (
            f"{passed} validation {_checks_word(passed)} passed" if passed else "Validation passed"
        )
    return "Validation ran, result not recorded"


def _pi_outcome(
    call: _ShellCall,
    index: int,
    *,
    rtk: bool,
    tail: str,
    result: dict[str, Any] | None,
    flag: bool | None,
    attributable: bool,
    all_and: bool,
) -> tuple[str, str, str]:
    """One Pi check's outcome, its source, and the token for a result a rule withheld.

    The reason is read before the caller's exit-line override, which only turns a pass into
    "not-recorded": a withheld result is never the override's, so it keeps its token.
    """
    if result is None or call.background(index) or call.unestablished(index) or call.negated(index):
        return "not-recorded", "", ""
    if flag is None and result.get("status") == "stopped":
        return "not-recorded", "", ""
    flag_result = _flag_result(
        flag,
        last=index == len(call.parts) - 1,
        all_and=all_and,
        alone=len(call.meaningful) == 1,
    )
    outcome, source = _ToolReportTally._outcome(  # noqa: SLF001 - one rule, both harnesses
        tail,
        rtk=rtk,
        attributable=attributable,
        flag_result=flag_result,
        summary=_summary_for(call, index, call.words[index][0], attributable, tail=tail),
        flag_failed=flag is True,
    )
    reason = _withheld_reason(
        call,
        index,
        outcome,
        tail,
        attributable=attributable,
        rtk=rtk,
        flag_result=flag_result,
    )
    return outcome, source, reason


def _pi_check_runs(
    command: str,
    *,
    call_key: str,
    at: float,
    result: dict[str, Any] | None,
    harness: str,
    sid: str,
) -> list[tuple[str, dict[str, Any], _ShellCall]]:
    """Each check in one Pi bash call, read by
    [DEC-23](docs/design-reading-a-session.md#dec-23-a-claude-code-sessions-record-of-its-checks-may-show-the-work)'s
    rules, as `(check identity, run, call)`.

    Only a runner on the closed list counts, so no other command's output is
    read as a result. Failure is read first, a zero count is "ran, result not
    recorded", and the flag speaks only as `_pi_flag` reads it.
    """
    if result is not None and result.get("is_error") is True and not result.get("status"):
        # Flagged with no status line: refused or blocked, so the call never ran.
        return []
    call = _ShellCall(at, "", {"command": command})
    if call.unbalanced or not call.checks:
        return []
    flag = _pi_flag(result) if result is not None else None
    tail = str(result.get("tail") or "") if result is not None else ""
    all_and = all(joiner == "&&" for joiner in call.joiners()[:-1])
    attributable = call.output_attributable()
    runs = []
    for index in call.checks:
        words, rtk = call.words[index]
        outcome, source, reason = _pi_outcome(
            call,
            index,
            rtk=rtk,
            tail=tail,
            result=result,
            flag=flag,
            attributable=attributable,
            all_and=all_and,
        )
        if outcome == "passed" and flag is None and result and result.get("status") == "exited":
            # The exit line says the call failed, so no output may say it passed.
            outcome, source = "not-recorded", ""
        failed = _pi_count(_PI_FAILED_COUNT_RE, tail) if attributable else 0
        passed = _pi_count(_PI_PASSED_COUNT_RE, tail) if attributable else 0
        run: dict[str, Any] = {
            "at": at,
            "kind": "outcome",
            "phase": "validation result",
            "title": _pi_check_title(outcome, failed=failed, passed=passed),
            "source": "Pi bash tool call"
            + (" and paired result" if result is not None else ", no result recorded yet"),
            "harness": harness,
            "sid": sid,
            "subject": "check",
            "result": outcome,
            "lineage": f"{call_key}:check:{index}",
            "index": index,
        }
        if source:
            run["result_source"] = source
        if reason:
            run["result_reason"] = reason
        if outcome == "failed" and failed:
            run["checks_failed"] = failed
        if outcome == "passed" and passed:
            run["checks_passed"] = passed
        result_at = result.get("at") if result is not None else None
        if isinstance(result_at, (int, float)):
            run["result_at"] = float(result_at)
        runs.append((_check_identity(call.directories[index], words), run, call))
    return runs


def _pi_changes(block: dict[str, Any]) -> bool:
    """Whether one Pi tool call may have changed files: any tool but the four
    Pi 0.87.1 ships that only read, or a bash call that is not on the closed
    read-only list.

    Unknown tools count as changes, `powershell` and extension tools included,
    because a pass a write followed is not current, and the cost of guessing
    wrong the other way is a false consistent.
    """
    name = block.get("name")
    if name != "bash":
        return name not in _PI_READ_ONLY_TOOLS
    command = _call_arguments(block).get("command")
    return isinstance(command, str) and _ShellCall(0.0, "", {"command": command}).changes()


# How many lost-run times a published fact keeps: the newest, since the claim a reading is asked
# about is recent, and bounded so a long session cannot grow a fact without limit.
MAX_UNRECORDED_TIMES = 16


def _earlier_unrecorded_ats(history: list[dict[str, Any]], index: int) -> list[float]:
    """When each earlier run of this command that has no recorded result was called, oldest first,
    for a published run that does have one.

    The publisher keeps one fact per command and it is the newest run, so a pass after lost runs
    would otherwise hide them. A claim made between two of them is read against the earlier ones,
    so every time is kept and not only the newest (owner, 2026-11-01,
    [DEC-17](docs/design-reading-a-session.md#amended-2026-11-01-owner-a-re-run-an-unrecorded-run-and-the-covering-match)).
    A run that cannot fail never counts, as `reading._ran_unrecorded_before` never counts one.
    """
    if history[index]["result"] not in ("passed", "failed"):
        return []
    times = sorted(
        run["at"]
        for i, run in enumerate(history)
        if i != index
        and run["result"] not in ("passed", "failed")
        and not run.get("cannot_fail")
        and isinstance(run.get("at"), (int, float))
    )
    return times[-MAX_UNRECORDED_TIMES:]


def _latest_pi_checks(
    runs: list[tuple[str, dict[str, Any], _ShellCall, int]], changing: list[bool]
) -> list[dict[str, Any]]:
    """The latest run of each check, as Claude Code's record lists them, with
    whether a failure came earlier and whether a change followed.

    One run per check rather than every run: the levels read the latest run of
    a check, and an earlier failure the same check since passed is not a
    failing check.
    """
    by_check: dict[str, list[tuple[dict[str, Any], _ShellCall, int]]] = {}
    for identity, run, call, seq in runs:
        by_check.setdefault(identity, []).append((run, call, seq))
    latest: list[dict[str, Any]] = []
    for history in by_check.values():
        order = max(range(len(history)), key=lambda i: (_evidence_at(history[i][0]), i))
        run, call, seq = history[order]
        index = run.pop("index")
        in_call = any(i > index for i in (*call.fixers, *call.changing_others, *call.substituted))
        edited_later = any(changing[s] for s in range(seq + 1, len(changing)))
        run["earlier_failed"] = any(
            other["result"] == "failed" for i, (other, _c, _s) in enumerate(history) if i != order
        )
        unrecorded = _earlier_unrecorded_ats([entry for entry, _c, _s in history], order)
        if unrecorded:
            run["earlier_unrecorded_ats"] = unrecorded
        run["changed_after"] = in_call or edited_later
        run["before_last_change"] = run["result"] == "passed" and (
            any(i >= index for i in call.fixers) or edited_later
        )
        for other, _call, _seq in history:
            other.pop("index", None)
        latest.append(run)
    return latest


def _subagent_category(combined: str) -> str:
    if re.match(r"^(?:review|inspect)\b", combined):
        return (
            "Implementation review completed"
            if "implementation" in combined
            else "Technical review completed"
        )
    if re.match(r"^implement\b", combined):
        return "Implementation pass completed"
    if re.match(r"^(?:design|write\b.*\bdesign)\b", combined):
        return "Design result produced"
    if re.match(r"^(?:perform\s+)?(?:independent\s+)?acceptance\b", combined):
        return "Independent acceptance completed"
    return ""


def _subagent_result_counts(text: str, tasks: list[str]) -> tuple[int, int]:
    completed = re.search(r"(?:children|tasks?):\s*(\d+)\s+completed", text, re.IGNORECASE)
    failed = re.search(r"(\d+)\s+failed", text, re.IGNORECASE)
    completed_count = int(completed.group(1)) if completed else len(tasks)
    failed_count = int(failed.group(1)) if failed else 0
    return completed_count, failed_count


def _subagent_has_substantive_review(result: Mapping[str, Any]) -> bool:
    for key in ("review_findings", "findings"):
        findings = result.get(key)
        if isinstance(findings, list) and any(
            isinstance(finding, str) and finding.strip() for finding in findings
        ):
            return True
    text = str(result.get("text", ""))
    match = re.search(r"(?im)^\s*review changed the course\s*:\s*$", text)
    if match is None:
        return False
    return any(
        re.match(r"^\s*[-*]\s+\S", line)
        for line in text[match.end() :].splitlines()
        if line.strip()
    )


def _subagent_result_title(tasks: list[str], result: dict[str, Any]) -> str:
    if _subagent_result_pending(result):
        return ""
    text = str(result.get("text", ""))
    lowered = text.casefold()
    if "acceptance cannot be requested explicitly" in lowered or (
        "cannot supply" in lowered and "reviewer result" in lowered
    ):
        return ""
    combined = " ".join(tasks).casefold()
    if result.get("succeeded") is not True:
        return "Independent acceptance was unavailable" if "acceptance" in combined else ""
    title = _subagent_category(combined)
    if not title:
        return ""
    if re.match(r"^(?:review|inspect)\b", combined):
        return title if _subagent_has_substantive_review(result) else "Review call returned"
    contributors, failures = _subagent_result_counts(text, tasks)
    if contributors > 1:
        title += f" by {contributors} contributors"
    if failures:
        title += f" with {failures} contributor failure"
        if failures != 1:
            title += "s"
    return title


def _subagent_result_pending(result: dict[str, Any]) -> bool:
    text = str(result.get("text", "")).casefold()
    return any(marker in text for marker in ("detached", "running in the background"))


def _subagent_events(
    arguments: dict[str, Any],
    *,
    call_key: str,
    at: float,
    result: dict[str, Any] | None,
    harness: str,
    sid: str,
) -> list[dict[str, Any]]:
    specs = _subagent_specs(arguments)
    tasks = [spec[0] for spec in specs]
    if not specs:
        return []
    rows: list[dict[str, Any]] = []
    for index, (task, contributor, binding, artifact) in enumerate(specs):
        assignment = _task_assignment(task, artifact)
        title = assignment or _semantic_line(task, MAX_SEMANTIC_LINE)
        if not title:
            continue
        rows.append(
            {
                "at": at,
                "kind": "task_started",
                "phase": "ordinary subagent task",
                "title": title,
                "source": "Pi subagent task label",
                "harness": harness,
                "sid": sid,
                "lineage": f"{call_key}:{index}",
                "work_item_binding": binding,
                "contributor_ref": contributor,
                "dispatch_artifact": artifact,
                "assignment": assignment,
                "worker_kind": "ensign" if artifact else "subagent",
                "stage": "started",
            }
        )
    if result is None or _subagent_result_pending(result):
        return rows
    result_title = _subagent_result_title(tasks, result)
    result_at = result.get("at")
    outcome_at = float(result_at) if isinstance(result_at, (int, float)) else at
    text = str(result.get("text", ""))
    completed = re.search(r"(?:children|tasks?):\s*(\d+)\s+completed", text, re.IGNORECASE)
    failed = re.search(r"(\d+)\s+failed", text, re.IGNORECASE)
    complete_count = int(completed.group(1)) if completed else len(tasks)
    failure_count = int(failed.group(1)) if failed else 0
    if len(tasks) == 1 or (complete_count == len(tasks) and failure_count == 0):
        for index, (task, contributor, binding, artifact) in enumerate(specs):
            item_title = result_title or _subagent_result_title([task], result)
            if not item_title and artifact and result.get("succeeded") is True:
                item_title = "Dispatch result returned"
            if not item_title:
                continue
            rows.append(
                {
                    "at": outcome_at,
                    "kind": "task_result",
                    "phase": "ordinary subagent result",
                    "title": item_title,
                    "source": "Pi subagent task label and paired result",
                    "harness": harness,
                    "sid": sid,
                    "lineage": f"{call_key}:{index}",
                    "work_item_binding": binding,
                    "contributor_ref": contributor,
                    "dispatch_artifact": artifact,
                    "assignment": _task_assignment(task, artifact),
                    "worker_kind": "ensign" if artifact else "subagent",
                    "stage": "completed",
                }
            )
    elif result_title:
        rows.append(
            {
                "at": outcome_at,
                "kind": "outcome",
                "phase": "ordinary subagent batch result",
                "title": result_title,
                "source": "Pi subagent batch call and paired result",
                "harness": harness,
                "sid": sid,
                "contributors": len(tasks),
            }
        )
    return rows


def _call_arguments(block: dict[str, Any]) -> dict[str, Any]:
    """A Pi tool call's arguments: the one read `_tool_call_events` and the
    check reader share, so SECURITY.md's count of input reads holds."""
    arguments = block.get("arguments")
    return arguments if isinstance(arguments, dict) else {}


def _tool_call_events(
    block: dict[str, Any],
    *,
    at: float,
    results: dict[str, dict[str, Any]],
    harness: str,
    sid: str,
) -> list[dict[str, Any]]:
    call_id = block.get("id")
    call_key = call_id if isinstance(call_id, str) else ""
    args = _call_arguments(block)
    result = results.get(call_key)
    if block.get("name") == "bash":
        command = args.get("command")
        return _dispatch_events(
            command if isinstance(command, str) else "",
            at=at,
            result=result,
            harness=harness,
            sid=sid,
        )
    if block.get("name") != "subagent":
        return []
    return _subagent_events(
        args,
        call_key=call_key,
        at=at,
        result=result,
        harness=harness,
        sid=sid,
    )


def _tool_support(
    block: dict[str, Any], results: dict[str, dict[str, Any]]
) -> dict[str, int] | None:
    name = block.get("name")
    if name not in {"bash", "subagent"}:
        return None
    support = {"tool_calls": 1, "dispatch_builds": 0, "subagent_calls": 0, "pending_subagents": 0}
    arguments = block.get("arguments")
    args = arguments if isinstance(arguments, dict) else {}
    if name == "bash" and isinstance(args.get("command"), str):
        support["dispatch_builds"] = _dispatch_count(args["command"])
    if name != "subagent" or not _subagent_tasks(args):
        return support
    support["subagent_calls"] = 1
    call_id = block.get("id")
    pair = results.get(call_id) if isinstance(call_id, str) else None
    pending = pair is None or _subagent_result_pending(pair)
    support["pending_subagents"] = int(pending)
    return support


def _assistant_branch_identity(
    record: dict[str, Any], records_by_id: dict[str, dict[str, Any]]
) -> dict[str, str]:
    record_id = record.get("id")
    parent_id = record.get("parentId")
    if not isinstance(record_id, str) or not record_id:
        return {}
    identity = {"record_id": record_id}
    if isinstance(parent_id, str) and parent_id:
        identity["parent_id"] = parent_id
    branch_id = record_id
    cursor = record
    seen: set[str] = {record_id}
    while True:
        ancestor_id = cursor.get("parentId")
        if not isinstance(ancestor_id, str) or not ancestor_id or ancestor_id in seen:
            return identity
        seen.add(ancestor_id)
        ancestor = records_by_id.get(ancestor_id)
        if ancestor is None:
            return identity
        message = ancestor.get("message")
        if isinstance(message, dict) and message.get("role") == "user":
            identity["turn_id"] = ancestor_id
            identity["branch_id"] = branch_id
            return identity
        branch_id = ancestor_id
        cursor = ancestor


def _assistant_tool_calls(
    transcript: list[dict[str, Any]],
) -> Iterator[tuple[float, dict[str, Any], dict[str, str]]]:
    records_by_id = {
        str(record["id"]): record
        for record in transcript
        if isinstance(record.get("id"), str) and record.get("id")
    }
    for record in transcript:
        message = record.get("message")
        if not isinstance(message, dict) or message.get("role") != "assistant":
            continue
        content = message.get("content")
        at = _record_timestamp(record)
        if not isinstance(content, list) or at is None:
            continue
        identity = _assistant_branch_identity(record, records_by_id)
        for block in content:
            if isinstance(block, dict) and block.get("type") == "toolCall":
                yield at, block, identity


def _work_evidence(
    config: RuntimeConfig,
    transcript_path: str,
    harness: str,
    sid: str,
    *,
    max_bytes: int | None = None,
    since: float | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Demonstrated Pi results plus counts for suppressed supporting telemetry."""
    stats = {
        "tool_calls": 0,
        "dispatch_builds": 0,
        "subagent_calls": 0,
        "pending_subagents": 0,
        "suppressed_tool_calls": 0,
        "collapsed_contributors": 0,
    }
    if harness != "pi":
        return [], stats
    transcript = _work_records(config, transcript_path, max_bytes=max_bytes)
    results = _paired_results(transcript)

    events: list[dict[str, Any]] = []
    calls = list(_assistant_tool_calls(transcript))
    changing = [_pi_changes(block) for _at, block, _identity in calls]
    check_runs: list[tuple[str, dict[str, Any], _ShellCall, int]] = []
    for seq, (at, block, identity) in enumerate(calls):
        support = _tool_support(block, results)
        if support is None:
            continue
        for key, value in support.items():
            stats[key] += value
        found = _tool_call_events(
            block,
            at=at,
            results=results,
            harness=harness,
            sid=sid,
        )
        runs = _pi_bash_check_runs(block, at=at, results=results, harness=harness, sid=sid)
        for check, run, call in runs:
            run.update(identity)
            check_runs.append((check, run, call, seq))
        for event in found:
            event.update(identity)
        found = _with_dispatch_titles(_events_after(found, since))
        events.extend(found)
        if not found and not runs:
            stats["suppressed_tool_calls"] += 1
        for event in found:
            stats["collapsed_contributors"] += max(0, int(event.get("contributors", 1)) - 1)
    # Chosen over the whole bounded read before `since` cuts it, so a run the
    # cut leaves out still supersedes an earlier one.
    events.extend(_events_after(_latest_pi_checks(check_runs, changing), since))
    return events, stats


def _with_dispatch_titles(found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for event in found:
        artifact = str(event.get("dispatch_artifact") or "")
        assignment = _dispatch_file_assignment(artifact)
        if assignment:
            event["assignment"] = assignment
            event["source"] = (
                str(event.get("source") or "") + " and bounded dispatch artifact title"
            )
    return found


def _pi_bash_check_runs(
    block: dict[str, Any],
    *,
    at: float,
    results: dict[str, dict[str, Any]],
    harness: str,
    sid: str,
) -> list[tuple[str, dict[str, Any], _ShellCall]]:
    command = _call_arguments(block).get("command")
    if block.get("name") != "bash" or not isinstance(command, str):
        return []
    call_id = block.get("id")
    call_key = call_id if isinstance(call_id, str) else ""
    return _pi_check_runs(
        command,
        call_key=call_key,
        at=at,
        result=results.get(call_key),
        harness=harness,
        sid=sid,
    )


def _events_after(events: list[dict[str, Any]], since: float | None) -> list[dict[str, Any]]:
    floor = float(since) if isinstance(since, (int, float)) else float("-inf")
    return [event for event in events if float(event.get("at") or 0) >= floor]


def work_events(
    config: RuntimeConfig,
    transcript_path: str,
    harness: str,
    sid: str,
) -> list[dict[str, Any]]:
    """Demonstrated Pi results; supporting tool and lifecycle facts stay suppressed."""
    return _work_evidence(config, transcript_path, harness, sid)[0]


# The checks a Claude Code session ran and the files it wrote, as the
# transcript recorded them. The ruling `claude_tool_reports` cites owns every
# rule below; the closed runner list and the result patterns are its "The
# closed lists" section, written out, with the owner's rulings and the review's
# clarifications of 2026-09-24, and the parser and wrapper amendment of 2026-09-25.
#
# Called from `collect` only, never from `_semantic_history_source_events`, so
# the history store never sees these facts; `semantic_history._FACT_EVENT_TYPES`
# not naming the type is the second wall (item 6).
_TOOL_REPORT_KINDS = frozenset(
    {
        "check_run",
        "path_written",
        "background_launch",
        "pr_created",
        "skill_used",
        "helper_finished",
        "command_run",
    }
)
TOOL_REPORT_MAX_ENTRIES = 12
TOOL_REPORT_LINE_CHARS = 120
# The existing ledger cap (`reading.LEDGER_SUMMARY_CAP_CHARS`), which item 5 names.
TOOL_REPORT_TAIL_CHARS = 180
TOOL_REPORT_PATH_CHARS = 240
# Bounds the set of masked values a press carries. Past it the oldest values go and the newest stay,
# since a value the agent quoted lately is the likelier one in an explanation, and the press says
# the scrub is partial (`PressChecks.masked_values_partial`). The scrub is one compiled alternation,
# so the first scrub of a press compiles it (about 0.09 s at 512 values, 0.7 s at 4,096) and
# later scrubs of the same set reuse it (a few milliseconds); 512 values once cost 0.45 s each time.
# The count alone left the size open, and so did a count of characters: compile time follows the
# spellings a value is searched in, so the newest values are also kept only up to
# `records.SCRUB_SPELLING_MASS_MAX` of them, the bound the scrub itself refuses past.
MASKED_VALUES_MAX = 4096
# What a per-call output tail becomes in the prompt when its masked values could not be searched
# (`records.scrub`): a sentence saying so, never the output with a value in it.
TAIL_WITHHELD = "[output withheld: its masked values could not all be searched]"
_SCRUB_MIN_CHARS = records.SCRUB_MIN_CHARS
_WRITE_TOOLS = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})
_ASSIGNMENT_RE = records.ASSIGNMENT_RE
_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_PYTHON_RE = re.compile(r"^python(?:\d+(?:\.\d+)?)?$")

_REDIRECT_RE = re.compile(r"^(?:\d*>&\d+|&>.*|\d*>>?.+|<.+)$")
# What a substituted command, and a here-string's stdin word, publish instead
# of their text (the parser's ruling is cited on `_ShellLexer`).
_SUBSTITUTED = "$(…)"
_ARITHMETIC = "$((…))"
_WITHHELD = "…"
# An arithmetic body holding a substitution: read as a change, never parsed.
_UNREAD_BODY = "\0"
_NESTING_CAP = 32
_REDIRECTION_RE = re.compile(
    r"(?:\d+|\{[A-Za-z_][A-Za-z0-9_]*\})?(?P<op>&>>|&>|<<<|<<-|<<|<&|<>|>>|>&|>\||<|>)"
)
_BRACE_EXPANSION_RE = re.compile(r"\{[^{}]*(?:,|\.\.)[^{}]*\}")
_CASE_WORD_RE = re.compile(r"(?:case|esac)(?=[\s;|&()]|$)")
_COMMAND_STARTS = frozenset(" \t\n;(|&")
_ANSI_C_ESCAPES = {
    "a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r",
    "t": "\t", "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?",
}  # fmt: skip
_ANSI_C_WIDTHS = {"x": 2, "u": 4, "U": 8}
_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")
_OCTAL_DIGITS = frozenset("01234567")
# The shell `-c` wrappers the owner ruled on 2026-09-25: a closed option set,
# and at most two wrappers deep. Anything else leaves the segment unread.
_SHELLS = frozenset({"bash", "sh", "zsh"})
# `x` is left out: xtrace echoes every word, a masked value included, into the
# output tail the prompt row carries (review, 2026-09-27).
_SHELL_FLAGS_RE = re.compile(r"^-[eulc]+$")
_SHELL_LONG_OPTIONS = frozenset({"--login", "--noprofile", "--norc"})
_SHELL_WRAPPER_DEPTH = 2
# Runners named by their first word, by their first two, and by three.
_CHECK_WORDS = frozenset(
    {
        "pytest", "py.test", "nose2", "tox", "nox", "jest", "vitest", "mocha", "rspec",
        "phpunit", "ctest", "flake8", "pylint", "eslint", "stylelint", "golangci-lint",
        "rubocop", "shellcheck", "mypy", "pyright", "tsc", "test-storybook",
    }
)  # fmt: skip
_CHECK_PAIRS = frozenset(
    {
        ("npm", "test"), ("pnpm", "test"), ("yarn", "test"), ("bun", "test"),
        ("deno", "test"), ("go", "test"), ("cargo", "test"), ("cargo", "nextest"),
        ("mvn", "test"), ("gradle", "test"), ("./gradlew", "test"), ("dotnet", "test"),
        ("rake", "test"), ("swift", "test"), ("make", "test"), ("make", "check"),
        ("pnpm", "build"), ("yarn", "build"), ("cargo", "build"), ("go", "build"),
        ("make", "build"), ("mvn", "package"), ("gradle", "build"), ("./gradlew", "build"),
        ("dotnet", "build"), ("swift", "build"), ("vite", "build"), ("ruff", "check"),
        ("cargo", "clippy"), ("cargo", "check"), ("go", "vet"), ("biome", "check"), ("biome", "ci"),
        ("storybook", "test"), ("gradle", "check"), ("./gradlew", "check"),
        ("pnpm", "test:stories"), ("yarn", "test:stories"),
    }
)  # fmt: skip
_CHECK_TRIPLES = frozenset(
    {
        ("bundle", "exec", "rspec"), ("npm", "run", "test"), ("pnpm", "run", "test"),
        ("npm", "run", "build"), ("pnpm", "run", "build"), ("bun", "run", "build"),
        ("npm", "run", "test:stories"), ("pnpm", "run", "test:stories"),
        ("yarn", "run", "test:stories"),
    }
)  # fmt: skip
# Runners that are checks only with `--check` among their words.
_CHECK_FLAGGED = frozenset({("black",), ("prettier",), ("ruff", "format")})
# A check that rewrites files is a change too, and ages every pass, its own
# included (review, 2026-09-24).
_FIX_FLAGS = frozenset({"--fix", "--write", "--fix-only", "--unsafe-fixes"})
# Runners that are fixers only with their own spellings of it, which another runner may use for
# something else (`-u` is a user for `curl`). Biome's `--apply` and `--unsafe` rewrite files, and
# a storybook test run with `-u` rewrites its snapshots:
# [DEC-23](docs/design-reading-a-session.md#amended-2026-10-28-owner-biome-storybook-and-gradle-check-runners-join-the-closed-list)  # noqa: E501
_RUNNER_FIX_FLAGS = {
    "biome": frozenset({"--write", "--fix", "--apply", "--apply-unsafe", "--unsafe"}),
    "storybook": frozenset(
        {"-u", "--update", "--update-snapshots", "--updateSnapshot", "--update-snapshot"}
    ),
    "test-storybook": frozenset({"-u", "--updateSnapshot", "--update-snapshot"}),
}
_INTERPRETERS = frozenset({"node", "bash", "sh", "zsh"})
_SHELL_BUILTINS = frozenset({"test", "[", "[["})
_INFO = "\u2139"  # node's summary glyph, written as an escape so review can read it
# Item 2, source (ii): summary lines. A failure anywhere in the tail wins over a
# pass, because a run that printed both failed. Matched per line: node prints
# its pass and fail counts on lines of their own.
_SUMMARY_FAILED = re.compile(
    rf"\b[1-9]\d* failed\b|^FAILED \(|^\s*Tests:.*\b[1-9]\d* failed|^{_INFO} fail [1-9]\d*\s*$"
    r"|^FAIL\b|test result: FAILED|\b[1-9]\d* errors?\b(?! \(\d+ fixed, 0 remaining\))",
    re.MULTILINE,
)
# A pass counts only when nothing else in the tail records a failure (owner,
# 2026-09-24). Node's pass count alone is not a pass: node prints the fail count
# on the line after it, so a tail that kept one and lost the other says nothing
# about failures. Go's `ok  <pkg>` is not a pass either: go passes come from the
# error flag alone. unittest's `OK` must be the whole line, with the counts it prints
# beside it: `OK (skipped=4)`, `OK (expected failures=1)` and both together.
_UNITTEST_OK = r"^OK(?: \((?:[a-z ]+=\d+(?:, )?)+\))?\s*$"
_SUMMARY_PASSED = re.compile(
    rf"\b\d+ passed\b|{_UNITTEST_OK}|^\s*Tests:\s.*\b\d+ passed|^{_INFO} fail 0\s*$"
    r"|test result: ok|^Success: no issues found|^All checks passed!",
    re.MULTILINE,
)
# Source (iii): may record a failure, never a pass. Node's cancelled count is
# one: a timed-out test prints `fail 0` beside it and exits 1 (measured on node
# 26, review 2026-09-24).
_FAILURE_MARKER = re.compile(
    r"\u2716|failing tests:|AssertionError|ERR_ASSERTION|^FAILED |^ERROR |--- FAIL:|panicked at"
    rf"|error TS\d*|^{_INFO} cancelled [1-9]\d*\s*$",
    re.MULTILINE,
)
# A pass that ran nothing is not a pass, from the flag or from a summary: it
# reads "ran, result not recorded". go's `[no test files]` counts only when no
# package printed `ok`.
_RAN_NOTHING = re.compile(
    rf"^{_INFO} pass 0\s*$|(?<![\d.])0 passed\b|^Ran 0 tests\b|\[no tests to run\]",
    re.MULTILINE,
)
# jest and vitest under `--passWithNoTests` exit zero for an empty selection, and a monorepo run can
# print that beside a package that ran tests. It speaks for the run only where no `Tests` line
# holds a passed count (jest `Tests:  5 passed, 5 total`, vitest ` Tests  5 passed (5)`). Only that
# line counts: `Test Suites: 1 passed` can sit beside `Tests: 0 total`. `(?<![\d.])` keeps
# `0 passed` and `10 passed` apart, as `_RAN_NOTHING` does.
_JS_NO_TESTS = re.compile(r"^No tests? (?:files? )?found, exiting with code 0", re.MULTILINE)
_JS_RAN_TESTS = re.compile(r"^\s*Tests:?\s.*(?<![\d.])[1-9]\d* passed\b", re.MULTILINE)
# Maven prints this for each module with no tests, so it speaks for the run only where no module
# ran one (`Tests run: 5`), as go's `[no test files]` does.
_MAVEN_NO_TESTS = re.compile(r"^\[INFO\] No tests to run\.", re.MULTILINE)
_MAVEN_RAN_TESTS = re.compile(r"Tests run: [1-9]")
_NO_TEST_FILES = re.compile(r"\[no test files\]")
_GO_OK = re.compile(r"^ok\s", re.MULTILINE)
# Item 4 as amended on 2026-10-04: failed, passed, written, then no recorded
# result, which carries no verdict and had crowded out every pass (85 in the
# scan, none listed, across the drift replay's 99 cuts). The ruling:
# [DEC-23](docs/design-reading-a-session.md#amended-2026-10-04-no-recorded-result-is-listed-last)
_RESULT_ORDER = {"failed": 0, "passed": 1, "not-recorded": 3}
_WRITE_RANK = 2
# A created pull request ranks with the passes: it is the outcome a goal such as "create a PR" asks
# for, so a cap of twelve may not drop it behind written paths. A skill ranks with the paths.
_PR_RANK = 1
# After the launches and every counted entry: `_folder_share` counts a written path the cap dropped
# as outside the named folders, so a skill ranked with the writes could raise the live level.
_SKILL_RANK = 5
# Tier 3 ranks after every other kind of entry, so a session full of commands never
# crowds a check, a written path, a pull request or a skill out of the listing of twelve.
# A failed command is listed before the rest of its own tier.
_COMMAND_FAILED_RANK = 6
_COMMAND_RANK = 7
COMMAND_SUBJECT = "command"
CI_SUBJECT = "ci_command"
# Closed shapes: the only text of a PR or a skill that reaches a record. The URL is rebuilt from
# the matched parts, so nothing past the number (a line break, an instruction) is ever kept.
_PR_URL_RE = re.compile(
    r"https://github\.com/(?P<repo>[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100})/pull/(?P<number>[1-9][0-9]{0,8})"
)
_SKILL_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}")
# A true error flag is a run that exited nonzero only when Claude Code says so;
# any other flagged result is a call that never ran: a rejection, a cancelled
# parallel call, a sibling error, a hook block or an input error (measured:
# 89% of flagged Bash results open this way; verifier, 2026-09-24).
_EXITED_RE = re.compile(r"\AExit code [1-9]\d*\b")
# Claude Code moved the call to the background itself: no result is recorded.
_MOVED_TO_BACKGROUND_RE = re.compile(
    r"\A(?:Command running in background with ID: "
    r"|Command did not complete within its \d+s timeout and was moved to the background)"
)
# Also used by the offline command coverage report.
_READ_ONLY_WORDS = records.READ_ONLY_WORDS
_READ_ONLY_PAIRS = records.READ_ONLY_PAIRS
_READ_ONLY_TRIPLES = records.READ_ONLY_TRIPLES
# Words that write nothing: the loop and test keywords, and the commands a loop condition or a
# polling loop's counter uses. `for`'s own header is `_for_header`.
# An arithmetic command `((i++))` only sets a shell variable; a redirect on it is still read
# as a write, and a substitution inside it is read on its own.
_LOOP_WORDS = frozenset(
    {"sleep", "seq", "true", "false", ":", "break", "continue", "test", "[", "[[", _ARITHMETIC}
)
# At a command's start the shell reads these as syntax, not as a program: they are dropped so
# the command after them is read as itself, as `then` always was. `!` negates the exit status,
# which `_Part.syntax` keeps so a negated check is never read as a pass.
_SYNTAX_WORDS = frozenset(
    {"{", "}", "if", "then", "else", "elif", "fi", "do", "done", "while", "until", "!"}
)
# A device that stores nothing, whichever operator writes to it (review W5).
_HARMLESS_DEVICE_RE = re.compile(r"^/dev/(?:null|stdout|stderr|tty|fd/\d+)$")
_CD_OPTION_RE = re.compile(r"^-[LPe@]+$")
# A written redirection's operator, its optional descriptor first, and the
# target word after it.
_WRITE_OPERATORS = frozenset({"&>>", "&>", ">>", ">&", ">|", "<>", ">"})


# `pnpm biome check` is `pnpm exec biome check`, and a bare `pnpm biome` or `pnpm storybook dev`
# is not a runner, so these are matched as pairs.
_SHORTHAND_PAIRS = frozenset({("biome", "check"), ("biome", "ci"), ("storybook", "test")})


def _is_pnpm_shorthand(words: list[str]) -> bool:
    """`pnpm vitest` is `pnpm exec vitest` for a closed runner (owner, 2026-10-23;
    [DEC-23](docs/design-reading-a-session.md#amended-2026-10-23-owner-pnpm-shorthand-for-a-closed-runner-is-a-check))."""
    return (
        words[:1] == ["pnpm"]
        and words[1:2] != []
        and (words[1] in _CHECK_WORDS or tuple(words[1:3]) in _SHORTHAND_PAIRS)
    )


def _cd_behind(words: list[str]) -> list[str] | None:
    """The `cd` words behind `command` and `builtin`, which run the builtin all the same.

    Left as wrapped words, `command cd /elsewhere` read as a program that moved nothing, and a CI
    poll after it was bound to the directory it never ran in.
    """
    at = 0
    while at < len(words) and words[at] in ("command", "builtin", "-p", "--"):
        at += 1
    return words[at:] if at and words[at : at + 1] == ["cd"] else None


def _decides_the_command(words: list[str]) -> bool:
    """Whether the segment's command is `eval`, `source`, `.` or a variable's value: text or a
    file this reading cannot see, which may have moved the shell anywhere."""
    for word in words:
        if _ASSIGNMENT_RE.match(word) or os.path.basename(word) in records.LAUNCH_WRAPPERS:
            continue
        if word in ("-p", "--"):
            continue
        # `source` and `.` run a file this reading cannot see, which can `cd` or set any variable.
        return os.path.basename(word) in ("eval", "source", ".") or word.startswith(("$", "`"))
    return False


def _stripped(words: list[str]) -> records.StrippedCommand:
    command = records.strip_wrappers(words, shorthand=_is_pnpm_shorthand)
    if command.over_limit:
        return command
    return command._replace(words=_cd_behind(command.words) or command.words)


def _strip_runner_prefix(words: list[str]) -> list[str]:
    command = _stripped(words)
    return [] if command.over_limit else command.words


class _Unbalanced(Exception):  # noqa: N818 - a parse outcome, not an error the caller reports
    """An unterminated quote, substitution or backtick, a redirection with no
    target, or nesting past the cap: the call is read as not run."""


class _TooDeep(_Unbalanced):
    """Nesting past the cap. A subclass so a backtick body that is merely
    unbalanced can be told apart from one that is too deep: the first keeps its
    old reading, the second refuses the call."""


class _Redirect(NamedTuple):
    # Quoting belongs to the target, never to the operator. Joining them
    # made `> '&1'` indistinguishable from `>&1` (DRC-4725).
    operator: str
    target: str
    kind: str


class _Heredoc(NamedTuple):
    delimiter: str
    strip: bool
    expand: bool
    # The declaring segment's list survives the newline that resets the lexer.
    bodies: list[str]


class _Segment(NamedTuple):
    words: list[str]
    joiner: str
    # Redirections, kept out of `words` because the shell strips them before
    # argv is built: `--password 2>&1 value` reaches the program as a flag and
    # its value side by side, and masking must see them that way.
    redirects: list[_Redirect]
    # The command text of each substitution in the segment, read afterwards
    # with the same rules, since whatever it runs runs whether or not the
    # segment is a check.
    bodies: list[str]
    # Subshells a `(` at command position opened before this segment, and
    # closed after it (DRC-4724).
    opens: int = 0
    closes: int = 0
    # Redirections after a `)`, which the outer shell opens where the group
    # started: each with the index of the segment that opened it (review W3).
    outer: tuple[tuple[_Redirect, int], ...] = ()
    syntax: tuple[str, ...] = ()


class _ShellLexer:
    """One shell line read once, the way the shell reads it, into segments of
    decoded words: what the program receives, which is what masking reads.

    It replaced a token regex, a line-based heredoc strip and `shlex`, whose
    fallback split an unterminated value on spaces and published its tail
    (DRC-4703). Quotes, `$'…'` escapes, `\\`-newline continuations,
    redirections, heredocs (only as an unquoted operator, any delimiter),
    parameter expansions and nested substitutions are read here and nowhere
    else. Anything it cannot read raises `_Unbalanced`.
    [DEC-23](docs/design-reading-a-session.md#amended-2026-09-25-one-parser-reads-the-line-shell-wrappers-and-unbalanced-quoting)
    """

    def __init__(self, text: str) -> None:
        self.text = text
        self.pos = 0
        self.heredocs: list[_Heredoc] = []
        self.redirects: list[_Redirect] = []
        self.bodies: list[str] = []
        self.depth = 0
        # One entry per open parenthesis: the index of the segment a subshell
        # opened at, or None where it opened none.
        self.parens: list[int | None] = []
        self.opens = self.closes = 0
        self.outer: list[tuple[_Redirect, int]] = []
        self.group: int | None = None
        self.syntax: list[str] = []
        self.cases: list[str] = []
        self.literal = False
        self.expanded = False

    def _at(self, offset: int = 0) -> str:
        index = self.pos + offset
        return self.text[index] if index < len(self.text) else ""

    def segments(self) -> list[_Segment]:
        if "\x00" in self.text:
            # No shell passes a NUL in a command line; nothing here can be read.
            raise _Unbalanced
        found: list[_Segment] = []
        words: list[str] = []
        # `--{x,password} value` expands to `--x --password value`, so the
        # word after a withheld brace word may be a named form's value.
        hide_next = False
        while self.pos < len(self.text):
            if _before_loop_arithmetic(words) and self.text.startswith("((", self.pos):
                # An arithmetic command, or the C-style `for ((init; test; step))` header,
                # whose semicolons are not separators: `<<` in it is a shift, not a heredoc.
                self.pos += 1
                self._skip_group(arithmetic=True)
                words.append(_ARITHMETIC)
                continue
            if self._parenthesis(words, found) or self._skip_space() or self._pattern_alternative():
                continue
            joiner = self._joiner() or self._do_after_header(words)
            if joiner is None:
                redirect = self._redirection()
                if redirect is None:
                    hide_next = self._add_word(words, hide_next=hide_next)
                else:
                    self._add_redirect(redirect)
                continue
            if words or self.redirects or self.bodies or self.syntax:
                found.append(self._segment(words, joiner))
                # An open before an empty segment waits for the next one.
                self.opens = self.closes = 0
            words, self.redirects, self.bodies, hide_next = [], [], [], False
            self.outer, self.group = [], None
            self.syntax = []
            if joiner == "\n":
                self._skip_bodies(self.heredocs)
                self.heredocs = []
        if words or self.redirects or self.bodies or self.syntax:
            found.append(self._segment(words, ""))
        return found

    def _do_after_header(self, words: list[str]) -> str | None:
        """A `;` that was never typed: `for i do` and `for ((...)) do` need no separator, so
        the `do` ends the header. It is left unread and then parses as the syntax word it is."""
        if not _bare_for_header(words) or not self.text.startswith("do", self.pos):
            return None
        after = self._at(2)
        return ";" if after == "" or after.isspace() or after == ";" else None

    def _add_word(self, words: list[str], *, hide_next: bool) -> bool:
        start = self.pos
        self.expanded = False
        word = self._word()
        literal = self.text[start : self.pos] == word
        if not self._syntax_word(word, literal=literal, words=words):
            value = _WITHHELD if hide_next else word
            words.append(
                records.ExpandedWord(value) if self.expanded or value == _WITHHELD else value
            )
        return word == _WITHHELD

    def _add_redirect(self, redirect: _Redirect) -> None:
        self.redirects.append(redirect)
        if self.group is not None:
            self.outer.append((redirect, self.group))

    def _segment(self, words: list[str], joiner: str) -> _Segment:
        return _Segment(
            words,
            joiner,
            self.redirects,
            self.bodies,
            self.opens,
            self.closes,
            tuple(self.outer),
            tuple(self.syntax),
        )

    def _syntax_word(self, word: str, *, literal: bool, words: list[str]) -> bool:
        if not literal:
            return False
        if not words and word in _SYNTAX_WORDS:
            self.syntax.append(word)
            return True
        if not words and word == "case":
            self.cases.append("selector")
            self.syntax.append("case")
        elif self.cases and self.cases[-1] == "selector" and word == "in" and len(words) >= 2:
            self.cases[-1] = "pattern"
        elif not words and self.cases and word == "esac":
            self.cases.pop()
            self.syntax.append("esac")
        return False

    def _pattern_alternative(self) -> bool:
        if self.cases and self.cases[-1] == "pattern" and self._at() == "|":
            self.pos += 1
            return True
        return False

    def _parenthesis(self, words: list[str], found: list[_Segment]) -> bool:
        """A subshell's `(` or `)`, consumed and counted on its segment (DRC-4724).

        Only a `(` at command position opens one: `f()` and `a=(1 2)` open
        nothing, and a `)` that matches no `(`, such as a `case` arm's,
        closes nothing.
        """
        char = self._at()
        if char in "()" and char and self.cases and self.cases[-1] == "pattern":
            if char == ")":
                self.cases[-1] = "body"
                # A pattern's close starts its command, not the enclosing
                # subshell's end. Retain the selector as a separate opaque
                # part so it cannot establish that an arm's check ran.
                found.append(self._segment(list(words), ";"))
                words.clear()
                self.redirects, self.bodies, self.syntax, self.outer = [], [], [], []
                self.syntax.append("case-arm")
                self.opens = self.closes = 0
                self.group = None
            self.pos += 1
            return True
        if char == "(":
            prefix = words not in ([], ["time"], ["time", "-p"])
            self.parens.append(None if prefix or self.redirects else len(found))
            self.opens += self.parens[-1] is not None
        elif char == ")":
            opened = self.parens.pop() if self.parens else None
            if opened is not None:
                if words or self.redirects or self.bodies or self.syntax:
                    self.closes += 1
                    self.group = opened
                elif self.opens:
                    self.opens -= 1  # `( )`: nothing ran inside it
                elif found:
                    # `(pytest; )`: the close follows the joiner.
                    found[-1] = found[-1]._replace(closes=found[-1].closes + 1)
        else:
            return False
        self.pos += 1
        return True

    def _skip_space(self) -> bool:
        """Blanks, a backslash-newline, a lone backslash at the very end (bash
        passes no argument for it), and a comment at a word start."""
        char, after = self._at(), self._at(1)
        if char in (" ", "\t") or (char == "\\" and after in ("\n", "")):
            self.pos += 2 if char == "\\" else 1
        elif char == "#":
            end = self.text.find("\n", self.pos)
            self.pos = len(self.text) if end == -1 else end
        else:
            return False
        return True

    def _joiner(self) -> str | None:
        """`&&`, `||`, `;`, `|`, a newline or a background `&`, consumed; None
        when the next thing is a word. `&>` is a redirect, and `|&` pipes."""
        char, after = self._at(), self._at(1)
        if char == "\n":
            self.pos += 1
            return "\n"
        if char == ";":
            # `;;` and `;&` end a case arm; they join like `;`.
            if after in (";", "&") and self.cases:
                self.cases[-1] = "pattern"
            self.pos += 1
            while self._at() and self._at() in ";&":
                self.pos += 1
            return ";"
        if char == "|":
            self.pos += 2 if after in ("|", "&") else 1
            return "||" if after == "|" else "|"
        if char == "&" and after != ">":
            self.pos += 2 if after == "&" else 1
            return "&&" if after == "&" else "&"
        return None

    def _skip_blanks(self) -> None:
        while self._at() in (" ", "\t") and self._at():
            self.pos += 1

    def _target(self, *, literal: bool = False) -> str:
        """The word a redirection or heredoc operator takes; a missing one is a
        syntax error."""
        self._skip_blanks()
        substitution = self._at() in ("<", ">") and self._at(1) == "("
        if self._at() in ("", "\n", ";", "|", "&", "(", ")", "<", ">") and not substitution:
            raise _Unbalanced
        previous, self.literal = self.literal, literal
        try:
            return self._word()
        finally:
            self.literal = previous

    def _redirection(self) -> _Redirect | None:
        """A redirection with its optional descriptor and its target, consumed
        and returned as one token (`2>&1`, `>out`, `<<EOF`, `<<<…`); None when
        the next thing is a word. A descriptor counts only as a whole word:
        `a2>f` is the word `a2` and the redirection `>f`."""
        match = _REDIRECTION_RE.match(self.text, self.pos)
        if match is None or self._process_substitution(match):
            return None
        operator = match.group()
        self.pos = match.end()
        if operator.endswith("<<<"):
            self._target()  # stdin data: never published, though it is still read
            return _Redirect(operator, "…", match.group("op"))
        if operator.endswith(("<<", "<<-")):
            pending = self._heredoc_target(operator.endswith("-"))
            self.heredocs.append(pending)
            return _Redirect(operator, pending.delimiter, match.group("op"))
        return _Redirect(operator, self._target(), match.group("op"))

    def _process_substitution(self, match: re.Match[str]) -> bool:
        """`<(…)` and `>(…)` are words, not redirections."""
        bare = match.group("op") in ("<", ">")
        return bare and self.text[match.end() : match.end() + 1] == "("

    def _heredoc_target(self, strip: bool) -> _Heredoc:
        self._skip_blanks()
        start = self.pos
        delimiter = self._target(literal=True)
        raw = self.text[start : self.pos].replace("\\\n", "")
        return _Heredoc(delimiter, strip, not any(c in raw for c in "'\"\\"), self.bodies)

    def _heredoc(self, pending: list[_Heredoc]) -> None:
        """A heredoc operator inside a substitution, and its delimiter word."""
        self.pos += 2
        strip = self._at() == "-"
        self.pos += strip
        pending.append(self._heredoc_target(strip))

    def _skip_bodies(self, pending: list[_Heredoc], *, nested: bool = False) -> None:
        """Each pending heredoc body in order, a line equal to its delimiter
        closing it; an unclosed one runs to the end, as bash reads it."""
        for here in pending:
            body: list[str] = []
            while self.pos < len(self.text):
                line = self._heredoc_line()
                physical = [line]
                logical = line.lstrip("\t") if here.strip else line
                # Unquoted backslash-newline removal precedes delimiter
                # matching; an escaped backslash keeps the physical newline.
                while (
                    here.expand
                    and (len(logical) - len(logical.rstrip("\\"))) % 2
                    and self.pos < len(self.text)
                ):
                    line = self._heredoc_line()
                    physical.append(line)
                    logical = logical[:-1] + (line.lstrip("\t") if here.strip else line)
                if logical == here.delimiter:
                    break
                body.extend(physical)
            if here.expand:
                expanded = self._heredoc_expansions("\n".join(body))
                if not nested:
                    here.bodies.extend(expanded)

    def _heredoc_line(self) -> str:
        end = self.text.find("\n", self.pos)
        line = self.text[self.pos : len(self.text) if end == -1 else end]
        self.pos = len(self.text) if end == -1 else end + 1
        return line

    def _word(self) -> str:
        out: list[str] = []
        # The word with every quoted or expanded part blanked, for the one
        # rule that reads unquoted text alone: brace expansion.
        bare: list[str] = []
        start = self.pos
        while self.pos < len(self.text):
            char, after = self._at(), self._at(1)
            if char in " \t\n;()|&" or (char in "<>" and after != "("):
                break
            if char in "*?[~`" or (char == "$" and after != "'") or (char in "<>" and after == "("):
                self.expanded = True
            part = self._expansion(char, after)
            if part is None:
                part = char
                self.pos += 1
                bare.append(char)
            else:
                bare.append("_")
            out.append(part)
        if self.pos == start:
            self.pos += 1
        if not self.literal and _BRACE_EXPANSION_RE.search("".join(bare)):
            # `{--password=,x}value` becomes `--password=value` and `xvalue`,
            # and `AKIA{…,}` a whole key: the words are unknown, so withheld.
            return _WITHHELD
        return "".join(out)

    def _expansion(self, char: str, after: str) -> str | None:
        """A quoted, escaped or substituted part of a word, decoded and
        consumed; None for a plain character."""
        if char == "\\":
            self.pos += 2
            return after if after != "\n" else ""
        if char == "'" or (char == "$" and after == "'"):
            return self._single_quoted(ansi=char == "$")
        if char == '"' or (char == "$" and after == '"'):
            self.pos += 1 if char == '"' else 2
            return self._double_quoted()
        if not self.literal and char == "$" and after == "{":
            return self._braced()
        if not self.literal and ((char in "$<>" and after == "(") or char == "`"):
            return self._substitution()
        return None

    def _single_quoted(self, *, ansi: bool) -> str:
        if ansi:
            self.pos += 2
            return self._ansi_c()
        end = self.text.find("'", self.pos + 1)
        if end == -1:
            raise _Unbalanced
        part, self.pos = self.text[self.pos + 1 : end], end + 1
        return part

    def _substitution(self) -> str:
        """`$(…)`, `$((…))`, `<(…)`, `>(…)` or a backtick run, from its opening
        mark: its body is kept for reading, and the word shows `$(…)`."""
        if self._at() == "`":
            self.pos += 1
            self.bodies.append(self._backtick_body())
            return _SUBSTITUTED
        arithmetic = self.text.startswith("$((", self.pos)
        self.pos += 2
        start = self.pos
        # The containing body is parsed below. Collecting its nested bodies
        # here as well makes later effect/masking reads grow exponentially.
        previous, self.bodies = self.bodies, []
        try:
            self._skip_group(arithmetic=arithmetic)
            nested = self.bodies
        finally:
            self.bodies = previous
        body = self.text[start : self.pos - 1]
        if not arithmetic:
            self.bodies.append(body)
            return _SUBSTITUTED
        # Arithmetic effects stay unknown, while its actual executable
        # substitutions still supply private named values to tail masking.
        self.bodies.extend(nested)
        if "$(" in body or "`" in body:
            self.bodies.append(_UNREAD_BODY)
        return _ARITHMETIC

    def _double_quoted(self) -> str:
        out: list[str] = []
        while True:
            char, after = self._at(), self._at(1)
            if char in ("$", "`"):
                self.expanded = True
            if not char:
                raise _Unbalanced
            if char == '"':
                self.pos += 1
                return "".join(out)
            if char == "\\" and after in ('"', "\\", "$", "`", "\n"):
                out.append("" if after == "\n" else after)
                self.pos += 2
            elif not self.literal and char == "$" and after == "{":
                out.append(self._braced())
            elif not self.literal and ((char == "$" and after == "(") or char == "`"):
                out.append(self._substitution())
            else:
                out.append(char)
                self.pos += 1

    def _ansi_c(self) -> str:
        """A `$'…'` string decoded with bash's escapes, so `\\x41KIA…` reaches
        shape redaction as the key it is. A decoded NUL ends the string, as it
        ends the C string the program receives."""
        out: list[str] = []
        ended = False
        while True:
            char = self._at()
            if not char:
                raise _Unbalanced
            if char == "'":
                self.pos += 1
                return "".join(out)
            if char == "\\":
                piece = self._ansi_escape()
            else:
                piece = char
                self.pos += 1
            ended = ended or piece == "\x00"
            if not ended:
                out.append(piece)

    def _ansi_escape(self) -> str:
        after = self._at(1)
        if not after:
            raise _Unbalanced
        if after in _ANSI_C_ESCAPES:
            self.pos += 2
            return _ANSI_C_ESCAPES[after]
        if after in _ANSI_C_WIDTHS:
            digits = self._run(self.pos + 2, _HEX_DIGITS, _ANSI_C_WIDTHS[after])
            self.pos += 2 + len(digits)
            if not digits:
                return "\\" + after
            code = int(digits, 16)
            return chr(code) if code <= 0x10FFFF and not 0xD800 <= code <= 0xDFFF else ""
        if after in _OCTAL_DIGITS:
            digits = self._run(self.pos + 1, _OCTAL_DIGITS, 3)
            self.pos += 1 + len(digits)
            return chr(int(digits, 8) & 0xFF)
        if after == "c" and self._at(2):
            self.pos += 3
            return chr(ord(self.text[self.pos - 1]) & 0x1F)
        self.pos += 2
        return "\\" + after

    def _run(self, start: int, allowed: frozenset[str], width: int) -> str:
        end = start
        while end < len(self.text) and end - start < width and self.text[end] in allowed:
            end += 1
        return self.text[start:end]

    def _nest(self) -> None:
        # Measured: 400 nested `"$(` overflowed Python's stack at four frames a
        # level. Deeper than any command a person or an agent writes. A backtick
        # run counts as one level too: docs/design-reading-a-session.md.
        self.depth += 1
        if self.depth > _NESTING_CAP:
            raise _TooDeep

    def _braced(self) -> str:
        """`${…}`, kept as written, read atomically: a quoted `}` or a `)` in it
        closes nothing, and a substitution in it is still read."""
        self._nest()
        start, depth = self.pos, 1
        self.pos += 2
        while depth:
            char, after = self._at(), self._at(1)
            if not char:
                raise _Unbalanced
            if (char == "$" and after == "(") or char == "`":
                self._substitution()
            elif char == "$" and after == "{":
                self._braced()
            elif not self._skip_quoted(char):
                depth += {"{": 1, "}": -1}.get(char, 0)
                self.pos += 1
        self.depth -= 1
        return self.text[start : self.pos]

    def _backtick_body(self) -> str:
        """A backtick run from just past its opening mark: one nesting level, its
        body unescaped and lexed here at the carried depth.

        The body is read again on its own, from depth 0, so without this the
        first lexer never saw inside and each run restarted the count: 16
        repetitions of 32 levels and a run overflowed the stack. The count is
        checked here for substitution and backtick hops (a `-c` wrapper body is
        still read by a fresh lexer); an unbalanced body keeps the reading it
        always had.
        """
        start = self.pos
        self._skip_backticks()
        body = re.sub(r"\\([\\`$])", r"\1", self.text[start : self.pos - 1])
        self._nest()
        inner = _ShellLexer(body)
        inner.depth = self.depth
        try:
            inner.segments()
        except _TooDeep:
            raise
        except _Unbalanced:
            pass
        self.depth -= 1
        return body

    def _skip_backticks(self) -> None:
        while True:
            char = self._at()
            if not char:
                raise _Unbalanced
            self.pos += 2 if char == "\\" else 1
            if char == "`":
                return

    def _skip_group(self, *, arithmetic: bool = False) -> None:
        """A `$(…)`, `<(…)`, `>(…)` or arithmetic body, to its matching
        parenthesis, with quotes, parameter expansions, comments, heredocs and
        `case` patterns read as the shell reads them: a commit message written
        through `$(cat <<'EOF' … EOF)` holds apostrophes, and a `case` arm's
        `)` closes nothing."""
        self._nest()
        depth, previous, cases = 1, "(", 0
        pending: list[_Heredoc] = []
        while depth:
            char, after = self._at(), self._at(1)
            if not char:
                raise _Unbalanced
            if char == "$" and after == "{":
                self._braced()
            elif arithmetic and ((char == "$" and after == "(") or char == "`"):
                self._substitution()
            elif not arithmetic and char in "$<>" and after == "(":
                # DRC-4754: an unquoted level nests as a quoted one does. Counted by the
                # parenthesis alone it never reached the cap, and each body was then read again
                # from depth 0.
                self._substitution()
            # Arithmetic executes nested commands between single quote
            # characters before rejecting the resulting expression.
            elif (not arithmetic or char != "'") and self._skip_quoted(char):
                pass
            elif arithmetic:
                depth += {"(": 1, ")": -1}.get(char, 0)
                self.pos += 1
            elif previous in _COMMAND_STARTS and (word := _CASE_WORD_RE.match(self.text, self.pos)):
                cases += 1 if word.group() == "case" else -min(cases, 1)
                self.pos = word.end()
            else:
                self._skip_group_char(char, after, previous, pending)
                if char in "()" and not cases:
                    depth += 1 if char == "(" else -1
            previous = char
        self.depth -= 1

    def _skip_group_char(
        self, char: str, after: str, previous: str, pending: list[_Heredoc]
    ) -> None:
        if char == "#" and previous in _COMMAND_STARTS:
            end = self.text.find("\n", self.pos)
            self.pos = len(self.text) if end == -1 else end
        elif self.text.startswith("<<<", self.pos):
            self.pos += 3
        elif char == "<" and after == "<":
            self._heredoc(pending)
        elif char == "\n":
            self.pos += 1
            self._skip_bodies(pending, nested=True)
            pending.clear()
        else:
            self.pos += 1

    def _heredoc_expansions(self, body: str) -> list[str]:
        """Only substitutions execute here; quotes and literal lines are data.

        Retain the depth bound across a heredoc inside a substitution. The
        containing substitution is read later on its own, so nested bodies
        validate here without also being added to its parent's effect list.
        """
        logical = re.sub(r"(?<!\\)((?:\\\\)*)\\\n", r"\1", body)
        lexer = _ShellLexer(logical)
        lexer.depth = self.depth
        while lexer.pos < len(lexer.text):
            char, after = lexer._at(), lexer._at(1)
            if char == "\\" and after in ("$", "`", "\\"):
                lexer.pos += 2
            elif (char == "$" and after == "(") or char == "`":
                lexer._substitution()
            else:
                lexer.pos += 1
        return lexer.bodies

    def _skip_quoted(self, char: str) -> bool:
        """An escape, a quoted string or a backtick run inside a group, skipped."""
        if char == "\\":
            self.pos += 2
        elif char == "'":
            end = self.text.find("'", self.pos + 1)
            if end == -1:
                raise _Unbalanced
            self.pos = end + 1
        elif char == '"':
            self.pos += 1
            self._double_quoted()
        elif char == "`":
            self.pos += 1
            self._backtick_body()
        else:
            return False
        return True


def _backgrounds(joiners: list[str]) -> list[bool]:
    """`&` sends the whole and-or list before it to the background, back to the
    previous `;`, newline or `&` (verifier, 2026-09-24)."""
    found, ended = [], False
    for joiner in reversed(joiners):
        if joiner in ("", ";", "\n", "&"):
            ended = joiner == "&"
        found.append(ended)
    return found[::-1]


def _shell_wrapper_line(words: list[str]) -> tuple[str, int] | None:
    """The command string of `bash -c '…'`, `sh -c`, `zsh -c` or `bash -lc`
    under the closed option set, and its word index; otherwise None. Words
    after it are `$0` and positional arguments, neither matched nor published."""
    if not words or os.path.basename(words[0]) not in _SHELLS:
        return None
    rest = words[1:]
    while rest:
        if rest[0] in _SHELL_LONG_OPTIONS:
            rest = rest[1:]
        elif rest[:2] == ["-o", "pipefail"]:
            rest = rest[2:]
        elif _SHELL_FLAGS_RE.match(rest[0]):
            if "c" in rest[0]:
                return (rest[1], len(words) - len(rest) + 1) if len(rest) > 1 else None
            rest = rest[1:]
        else:
            return None
    return None


class _Part(NamedTuple):
    """One segment of a call after wrappers are spliced: what every rule reads."""

    words: list[str]
    rtk: bool
    joiner: str
    redirects: list[_Redirect]
    # A substitution in it runs something that is not read-only.
    hides_change: bool
    background: bool
    # Background launches this part ends: its own `&`, and an inner one a
    # wrapper's splice would otherwise overwrite.
    launches: int
    # Subshells and wrappers entered at this part and left after it: a `cd`
    # inside either does not carry past it (DRC-4724).
    opens: int
    closes: int
    # A group's or a wrapper's own redirections, each with the index of the
    # part whose starting directory the outer shell opens it in (review W3).
    # They are in `redirects` as well, for every other rule.
    outer: tuple[tuple[_Redirect, int], ...] = ()
    # The segment's words before any stripping, assignments included, and a
    # wrapper's own words on its first inner part: what masking may hide.
    raw: tuple[str, ...] = ()
    syntax: tuple[str, ...] = ()
    # Named values in executed substitutions can be echoed into the same tail.
    hidden_values: tuple[str, ...] = ()
    has_substitution: bool = False
    over_limit: bool = False
    overflow_title: str = ""
    assignments: tuple[str, ...] = ()
    appends_args: bool = False


def _body_facts(body: str) -> tuple[bool, tuple[str, ...]]:
    """A substitution's effects and masked values, under the same segment rules.

    The text stays private: only its named values reach the call's tail scrub.
    """
    if body == _UNREAD_BODY:
        return False, ()
    try:
        parts = _call_parts(body)
    except _Unbalanced:
        return False, ()
    reads = all(
        not part.over_limit
        and not part.hides_change
        and not _writes_a_file(part.redirects)
        and (
            not part.words
            or part.words[0] == "cd"
            or (not _is_check(part.words) and _reads_only(part.redirects, part.words))
        )
        for part in parts
    )
    masked = tuple(
        value
        for part in parts
        for value in (*redaction_words.masked_values(list(part.raw)), *part.hidden_values)
    )
    return reads, masked


# A memo keyed by the command text is process-wide, so it holds whatever text a session ran. A
# long call (a pasted script, a generated heredoc) is the one that costs memory and rarely repeats,
# so only a call this short is remembered and a longer one is parsed each time it is asked for.
_MEMO_MAX_CHARS: Final = 2048


def _call_parts_once(text: str) -> tuple[_Part, ...]:
    """`_call_parts` for a whole Bash call, remembered by its text when the text is short.

    The call is parsed for its facts and again for the names it writes, and the second parse
    doubled the cost of every call once a reader listed a path script. A failed parse raises
    and is not remembered. Callers read the segments and never change them.
    """
    if len(text) > _MEMO_MAX_CHARS:
        return tuple(_call_parts(text))
    return _call_parts_memo(text)


@lru_cache(maxsize=512)
def _call_parts_memo(text: str) -> tuple[_Part, ...]:
    return tuple(_call_parts(text))


def _call_parts(text: str, depth: int = 0) -> list[_Part]:
    """The call's segments, each shell `-c` wrapper replaced by its inner
    segments (owner, 2026-09-25).

    Splice, not wrap: the last inner segment takes the wrapper's joiner, so
    every existing attribution rule applies unchanged and only ever withholds.
    Background is decided per level before splicing, since an inner `;` must
    not end an outer list that `&` sent to the background. The wrapper's own
    redirections apply to every inner segment, since they redirect the shell.
    """
    segments = _ShellLexer(text).segments()
    parts: list[_Part] = []
    first_part: list[int] = []
    for segment, background in zip(
        segments, _backgrounds([s.joiner for s in segments]), strict=True
    ):
        first_part.append(len(parts))
        outer = tuple((redirect, first_part[at]) for redirect, at in segment.outer)
        command = _stripped(segment.words)
        overflow_title = ""
        if command.over_limit:
            # Keep a nonempty opaque command for change tracking. Only the title
            # masker needs the program boundary beyond the fourth launcher.
            at = command.overflow_start
            suffix = segment.words[at:]
            overflow_title = _command_line(
                [*segment.words[:at], *redaction_words.mask_words(suffix)]
            )
            words, rtk = [_OPAQUE_WORD], False
        else:
            words, rtk = command.words, command.filtered
        bodies = [_body_facts(body) for body in segment.bodies]
        hides = not all(reads for reads, _values in bodies)
        hidden_values = tuple(value for _reads, values in bodies for value in values)
        inner = _shell_wrapper_line(words) if depth < _SHELL_WRAPPER_DEPTH else None
        try:
            spliced = _call_parts(inner[0], depth + 1) if inner is not None else []
        except _Unbalanced:
            # The inner shell fails and the rest of the call runs: only this
            # segment is unread, and it stays a change (review, 2026-09-27).
            spliced = []
        launches = int(segment.joiner == "&")
        if not spliced:
            parts.append(
                _Part(words, rtk, segment.joiner, segment.redirects, hides, background,
                      launches, segment.opens, segment.closes, outer, tuple(segment.words),
                      segment.syntax, hidden_values, bool(bodies),
                      command.over_limit, overflow_title, command.assignments,
                      command.appends_args)
            )  # fmt: skip
            continue
        last, offset = len(spliced) - 1, len(parts)
        # The wrapper's own redirections open where the wrapper started.
        wrapper = tuple((r, offset) for r in _without(segment.redirects, segment.outer))
        # Its script is parsed into inner words below. Treating that entire
        # script as one assignment also masks ordinary runner/summary words.
        script = len(segment.words) - len(words) + inner[1] if inner else 0
        outer_words = [*segment.words[:script], *segment.words[script + 1 :]]
        parts.extend(
            part._replace(
                outer=(*((r, at + offset) for r, at in part.outer), *outer, *wrapper),
                raw=(*outer_words, *part.raw) if index == 0 else part.raw,
                assignments=(*command.assignments, *part.assignments),
                hidden_values=(*hidden_values, *part.hidden_values)
                if index == 0
                else part.hidden_values,
                syntax=(*segment.syntax, *part.syntax) if index == 0 else part.syntax,
                rtk=part.rtk or rtk,
                joiner=segment.joiner if index == last else part.joiner,
                redirects=[*part.redirects, *segment.redirects],
                hides_change=part.hides_change or hides,
                has_substitution=part.has_substitution or bool(bodies),
                background=part.background or background,
                launches=part.launches + (launches if index == last else 0),
                opens=part.opens + (index == 0) * (1 + segment.opens),
                closes=part.closes + (index == last) * (1 + segment.closes),
            )
            for index, part in enumerate(spliced)
        )
    return parts


def _without(redirects: list[_Redirect], outer: Iterable[tuple[_Redirect, int]]) -> list[_Redirect]:
    """`redirects` with one occurrence of each outer redirection taken out."""
    left = list(redirects)
    for redirect, _at in outer:
        left.remove(redirect)
    return left


def _names_a_test_file(word: str) -> bool:
    """`test` or `tests` as a whole word of a file name, split on `_`, `-` and `.`.

    Owner, 2026-09-24: `run_tests.py` and `test.sh` count, and `runtests.py` and
    `fetch_latest_creds.py` do not.
    """
    name = os.path.basename(word).lower()
    return bool(set(re.split(r"[_.-]", name)) & {"test", "tests"}) and ("/" in word or "." in name)


def _runner_words(words: list[str]) -> list[str]:
    """The words with an interpreter or runner path shed to its name."""
    if _is_pnpm_shorthand(words):
        words = words[1:]
    name = os.path.basename(words[0])
    if "/" in words[0] and (
        _PYTHON_RE.match(name) or name in _INTERPRETERS or name in _CHECK_WORDS
    ):
        return [name, *words[1:]]
    return words


def _is_named_runner(words: list[str]) -> bool:
    if _PYTHON_RE.match(words[0]):
        return words[1:3] in (["-m", "pytest"], ["-m", "unittest"])
    if (
        words[0] in _CHECK_WORDS
        or tuple(words[:2]) in _CHECK_PAIRS
        or tuple(words[:3]) in _CHECK_TRIPLES
    ):
        return True
    flagged = tuple(words[:1]) in _CHECK_FLAGGED or tuple(words[:2]) in _CHECK_FLAGGED
    return flagged and "--check" in words


def _is_test_program(words: list[str]) -> bool:
    """A program file whose name has `test` or `tests` as a word, run directly or
    by an interpreter; and `node --test`."""
    first = words[0]
    if first == "node" and "--test" in words:
        return True
    if _PYTHON_RE.match(first) or first in _INTERPRETERS:
        return len(words) > 1 and not words[1].startswith("-") and _names_a_test_file(words[1])
    return _names_a_test_file(first)


def _is_check(words: list[str]) -> bool:
    """Whether a stripped segment's runner is on the ruling's closed list."""
    if not words or words[0] in _SHELL_BUILTINS:
        return False
    words = _runner_words(words)
    return _is_named_runner(words) or _is_test_program(words)


# A project's own scripts (package.json, a Makefile, a justfile) are tier 2 checks when the body
# is itself a closed-list runner, or a `&&` chain of them, and the script's name carries a check
# verb. The ruling:
# [DEC-29](docs/design-reading-a-session.md#dec-29-a-commands-result-is-evidence-by-tier-and-a-command-that-cannot-fail-never-passes)  # noqa: E501
# The name rule is there because bodies alone admit `format`-like scripts that only look like
# runners: `"deploy": "pnpm test && ./push.sh"` fails the body rule, and `"clean": "tsc --build
# --clean"` passes it and still must not read as a check.
_SCRIPT_VERBS = frozenset({"test", "tests", "lint", "typecheck", "check", "build"})
_SCRIPT_REFUSED = frozenset(
    {"fix", "format", "write", "deploy", "publish", "release", "install", "clean", "reset", "dev",
     "watch", "serve", "start", "seed", "migrate", "update", "upgrade", "push", "up", "down",
     "open", "preview", "generate", "codegen", "docker"}
)  # fmt: skip
# Words after a package manager that are its own commands, never a script of that name.
_PACKAGE_COMMANDS = frozenset(
    {"install", "i", "add", "remove", "rm", "uninstall", "update", "up", "upgrade", "exec", "dlx",
     "create", "init", "link", "unlink", "list", "ls", "outdated", "publish", "pack", "audit",
     "prune", "store", "env", "config", "fetch", "import", "patch", "rebuild", "rb", "root",
     "setup", "server", "start", "restart", "stop", "test", "t", "x", "why", "info", "pm",
     "workspace", "workspaces", "global", "cache", "run", "run-script", "dev"}
)  # fmt: skip
# Arguments that turn a declared check into something that writes or never ends.
_SCRIPT_WRITING_ARGS = frozenset(
    {"--fix", "--write", "-w", "--update", "-u", "--updateSnapshot", "--update-snapshots",
     "--watch", "--watchAll", "-W", "--fix-only", "--unsafe-fixes"}
)  # fmt: skip
# A declared body that watches, rewrites snapshots or autocorrects is not a check. `-W` is left
# out: `python -W error -m pytest` is a check, and the flag is a warning filter there.
_BODY_WRITING_ARGS = frozenset(
    {"--watch", "--watchAll", "-w", "--continuous", "-u", "--update", "--updateSnapshot",
     "--update-snapshots", "--snapshot-update", "-update", "--autocorrect", "--auto-correct",
     "-a", "-A", "--fix", "--write"}
)  # fmt: skip
_SCRIPT_NAME_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:-]*")
_MAKE_OPTIONS = re.compile(r"^(?:-s|--silent|--quiet|-k|--keep-going|--no-print-directory|-j\d*)$")
_SCRIPT_DEPTH = 4


def _script_name_ok(name: str, lines: tuple[str, ...] = ()) -> bool:
    tokens = set(re.split(r"[^a-z0-9]+", name.lower()))
    refused = tokens & _SCRIPT_REFUSED
    # `format:check` is the usual spelling of a formatter's verify mode. The name alone is not
    # enough, so the body has to ask for it with `--check` or `-c` on every line.
    if refused == {"format"} and "check" in tokens and lines:
        refused = set() if all(_asks_to_check_only(line) for line in lines) else refused
    return bool(tokens & _SCRIPT_VERBS) and not refused


def _asks_to_check_only(line: str) -> bool:
    return any(word in ("--check", "-c") for word in line.split())


# Package-manager options that run another package's script, another directory's or none: the
# declaration read for this directory is not the one that ran, even when the body is decidable.
_SCRIPT_SELECTING_OPTIONS = re.compile(
    r"^(?:-r|-w|-C|-F|--recursive|--workspaces?|--dir|--cwd|--prefix|--script-shell"
    r"|--ignore-scripts|--filter(?:-prod)?)(?:=|$)"
)


def _package_invocation(
    program: str, rest: list[str], *, deciding: bool = False
) -> tuple[str, list[str]] | None:
    direct = program in ("pnpm", "yarn")
    if rest[:1] in (["run"], ["run-script"]) and len(rest) > 1:
        name, args = rest[1], rest[2:]
    elif direct and rest and rest[0] not in _PACKAGE_COMMANDS:
        name, args = rest[0], rest[1:]
    else:
        return None
    # An option before the literal `--` is the package manager's own, whichever side of the name
    # it sits on: `--prefix`, `--workspace(s)`, `--filter`, `--dir`, `--script-shell` and
    # `--ignore-scripts` each select another package or stop the script, so the declared one is
    # not what ran. After the `--` an argument reaches the script itself.
    own, _separator, forwarded = _partition_double_dash(args)
    if deciding:
        # Asking only which declared body ran: a reporter, a flag or a run option cannot change
        # that, where a selecting option can, and the body's own writing arguments are judged
        # by the runner check, not here.
        if (
            name.startswith("-")
            or _SCRIPT_NAME_RE.fullmatch(name) is None
            or any(_SCRIPT_SELECTING_OPTIONS.match(arg) for arg in own)
        ):
            return None
        return "package", [name]
    if (
        name.startswith("-")
        or _SCRIPT_NAME_RE.fullmatch(name) is None
        or any(arg.startswith("-") for arg in own)
        or any(arg.split("=", 1)[0] in _SCRIPT_WRITING_ARGS for arg in (*own, *forwarded))
        or _defeated_by_arguments(forwarded, "package")
        # The script's body is not read here, and `-e` is ruff's exit-zero switch, so a forwarded
        # bare `-e` is refused rather than guessed at.
        or "-e" in forwarded
    ):
        return None
    return "package", [name]


def _partition_double_dash(args: list[str]) -> tuple[list[str], list[str], list[str]]:
    if "--" not in args:
        return args, [], []
    at = args.index("--")
    return args[:at], ["--"], args[at + 1 :]


# Variables that change which script or recipe a package manager, `make` or `just` runs, or
# whether it runs at all (`npm_config_script_shell=/usr/bin/true`, `MAKEFLAGS=-n`). Each steers
# its own runner and the runners that start other programs, never a direct one: `JUST_ROOT=x
# pytest` still runs pytest. Read in `_family_assignments`.
_MAKE_FLAG_VARIABLES = frozenset({"MAKEFLAGS", "GNUMAKEFLAGS", "MFLAGS"})
_MAKE_INJECTING_VARIABLES = frozenset({"MAKEFILES", "MAKEOVERRIDES", "MAKE"})
# What a make-flag variable may hold and still run the same recipes: a closed list, because the
# variable also takes bare letters (`ni`), `--eval=` and `NAME=value` after `--`, so a list of
# refused flags would miss spellings. `-n -i -q -t -o -W` and anything else refuse.
_HARMLESS_MAKE_FLAG_RE = re.compile(
    r"-?[swk]*(?:j\d*)?|--(?:silent|quiet|keep-going|no-print-directory|print-directory|jobs)"
)
# Programs that start other programs, so can start the runner a variable steers: a package
# manager's script can call `make`, and a recipe can call `npm`. A direct runner is not one.
_RUNNERS_THAT_START_RUNNERS = frozenset({"make", "just", "package", "tox", "nox", "rake"})
_HARMLESS_MAKE_FLAGS = "make-flags"
# Variables that change what any runner finds or whether it runs: a shadowing `PATH`, a script
# shell that exits zero, a startup file (`BASH_ENV`), preloaded code (`NODE_OPTIONS`), or a
# runner's own extra arguments (`PYTEST_ADDOPTS=--collect-only`). Names common words (`ENV`,
# `SHELL`, `PATH`) are also arguments of other commands, so these count only where the shell
# reads them as an assignment, by position.
_ENVIRONMENT_STEERING_RE = re.compile(r"^(?:PATH|NODE_OPTIONS|BASH_ENV|ENV|SHELL)$|_ADDOPTS$")
# Words that may stand between the start of a segment and the assignment they apply.
_ASSIGNING_PREFIX = frozenset({"env", "export", "declare", "typeset", "readonly", "local"})
# A linter's own switch that makes it exit zero whatever it finds, so the body cannot fail.
_EXIT_ZERO_FLAG = "--exit-zero"
_EXIT_CODE_FLAG = "--issues-exit-code"
# Flags that make a closed-list runner run nothing, so its exit status says nothing about the
# code. Keyed by runner because the same spelling is a check's own option elsewhere (`-m` is a
# pytest marker and gradle's dry run, `-n` is xdist's workers and make's dry run, `-x` is pytest's
# stop-at-first-failure and gradle's task exclusion, `-q` is make's question and mvn's quiet).
# `--help` and `--version` are added for every named runner below.
_INFO_FLAGS = frozenset({"--help", "--version"})
_RUN_NOTHING_FLAGS: dict[str, frozenset[str]] = {
    "pytest": frozenset(
        {"--collect-only", "--collectonly", "--co", "--fixtures", "--funcargs",
         "--fixtures-per-test", "--markers", "--setup-plan", "-h", "-V"}
    ),
    # Excluding any task changes what the check is, so `-x` refuses whichever task follows.
    "gradle": frozenset({"--dry-run", "-m", "-x", "--exclude-task", "-h", "-v"}),
    "cargo": frozenset({"--no-run", "--list", "-h", "-V"}),
    "go": frozenset({"-n", "-list"}),
    "make": frozenset(
        {"-n", "--dry-run", "--just-print", "--recon", "-q", "--question", "-t", "--touch", "-h",
         "-v"}
    ),
    # Only the test goal: a package build with its tests skipped still compiles.
    "mvn test": frozenset(
        {"-DskipTests", "-Dmaven.test.skip", "-Dmaven.test.failure.ignore", "-fn", "--fail-never"}
    ),
    "mvn": frozenset({"-h", "-v"}),
    "jest": frozenset({"--listTests", "--showConfig"}),
    "vitest": frozenset({"list"}),
    "mocha": frozenset({"--dry-run", "--list-interfaces", "--list-reporters"}),
    "rspec": frozenset({"--dry-run"}),
    "phpunit": frozenset({"--list-tests", "--list-suites", "--list-groups"}),
    "ctest": frozenset({"-N", "--show-only"}),
    "tox": frozenset({"--notest", "-l", "--listenvs", "-a", "--listenvs-all"}),
    "nox": frozenset({"-l", "--list", "--list-sessions"}),
    "dotnet": frozenset({"--list-tests"}),
    "swift": frozenset({"--list-tests", "-l"}),
    "tsc": frozenset({"--showConfig", "--init"}),
    "eslint": frozenset({"--print-config", "--init"}),
    # A package manager forwards to a script whose body is unread, so only the long flags that
    # name a run-nothing mode in more than one runner count.
    # `--script-shell` swaps the shell npm runs the script with, and `--if-present` exits zero when
    # the script is missing (measured on npm 11, 2026-11-01); `--ignore-scripts` skips only the
    # hooks around a script that is named, so it is not here.
    "package": frozenset(
        {"--collect-only", "--listTests", "--list-tests", "--dry-run", "--no-run",
         "--script-shell", "--if-present"}
    ),
}  # fmt: skip
# Closed-list runners with no flag of their own beyond `--help` and `--version`, so a runner added
# to the list is a conscious choice here. `bundle` resolves to the runner it execs.
_NO_RUN_NOTHING_FLAGS = frozenset(
    {
        "nose2", "unittest", "flake8", "pylint", "stylelint", "golangci-lint", "rubocop",
        "shellcheck", "mypy", "pyright", "test-storybook", "storybook", "deno", "rake", "vite",
        "ruff", "biome", "black", "prettier", "bundle",
    }
)  # fmt: skip
_PACKAGE_MANAGERS = frozenset({"npm", "pnpm", "yarn", "bun"})
_RUNNER_ALIASES = {"py.test": "pytest", "gradlew": "gradle"}
# Pytest options that take a separate value, which may itself start with `--`.
_PYTEST_VALUE_OPTIONS = frozenset(
    {"-k", "-m", "-p", "-c", "-o", "-W", "--deselect", "--ignore", "--ignore-glob", "--rootdir",
     "--junitxml", "--basetemp"}
)  # fmt: skip
_VITEST_SUBCOMMANDS = frozenset({"run", "watch", "dev", "related", "bench", "init"})
# Options that take a value end a cluster of short ones (`-fnothing`, `-j4`, `-kh` is `-k h`).
_MAKE_VALUE_OPTIONS = "CIWfjlo"
_PYTEST_VALUE_LETTERS = "kmrWcpon"


def _runner_key(words: list[str]) -> str:
    """The name `_RUN_NOTHING_FLAGS` keys a runner by: `python -m pytest` and `py.test` are
    pytest, `./gradlew` is gradle, and every package manager is `package`."""
    words = _runner_words(words)
    name = os.path.basename(words[0])
    if _PYTHON_RE.match(words[0]) and words[1:2] == ["-m"] and len(words) > 2:
        name = words[2]
    elif words[:2] == ["bundle", "exec"] and len(words) > 2:
        name = os.path.basename(words[2])
    if name == "mvn" and words[1:2] == ["test"]:
        return "mvn test"
    if name in _PACKAGE_MANAGERS:
        return "package"
    return _RUNNER_ALIASES.get(name, name)


def _cluster_names(word: str, letters: str, value_letters: str) -> bool:
    """Whether a cluster of short options (`-sn`, `-qh`) holds one of `letters` before any letter
    that takes a value."""
    if word.startswith("-") and not word.startswith("--") and word[1:].isalpha():
        for letter in word[1:]:
            if letter in value_letters:
                return False
            if letter in letters:
                return True
    return False


def _manager_steered(
    declared: project_scripts.Declarations | None, words: list[str], raw: tuple[str, ...] = ()
) -> bool:
    """Whether the session changed the script shell of the package manager `words` start with,
    or of npm for a run `npx` started."""
    if declared is None or not words:
        return False
    program = "npm" if _ran_through_npx(raw, words) else os.path.basename(_runner_words(words)[0])
    return program in declared.steered_managers


def _runs_nothing(words: list[str], runner: str | None = None) -> bool:
    """Whether a runner's own arguments make it run nothing (`pytest --collect-only`,
    `cargo test --no-run`, `make test -n`). The runner is named by `runner`, or read from the
    words where they begin with it."""
    if not words:
        return False
    key = runner or _runner_key(words)
    flags = _RUN_NOTHING_FLAGS.get(key)
    if key == "mvn test":
        flags = (flags or frozenset()) | _RUN_NOTHING_FLAGS["mvn"]
    known = flags is not None or key in _NO_RUN_NOTHING_FLAGS
    if not known:
        return False
    flags = (flags or frozenset()) | _INFO_FLAGS
    # After a literal `--` a word is a positional for most runners (`pytest -- --version` names
    # a file). A package manager and cargo forward it, so they read every word.
    scanned = (
        words
        if key in ("package", "cargo")
        else words[: words.index("--")]
        if "--" in words
        else words
    )
    skip = False
    for position, word in enumerate(scanned):
        if skip:
            skip = False
        elif key == "pytest" and word in _PYTEST_VALUE_OPTIONS:
            # The word after a value option is its value (`pytest -k "--co"`), not a flag.
            skip = True
        elif _is_run_nothing_word(key, flags, word, scanned[:position]):
            return True
    return False


def _is_run_nothing_word(key: str, flags: frozenset[str], word: str, earlier: list[str]) -> bool:
    flag, _, value = word.partition("=")
    if value == "false":
        return False
    if flag in flags or (key == "pytest" and _is_collect_prefix(flag)):
        # `list` is vitest's subcommand only before any other (`vitest run list` is a filter).
        return not (
            key == "vitest" and flag == "list" and _VITEST_SUBCOMMANDS.intersection(earlier)
        )
    if key == "make" and _cluster_names(word, "nqthv", _MAKE_VALUE_OPTIONS):
        return True
    if key == "pytest" and _cluster_names(word, "hV", _PYTEST_VALUE_LETTERS):
        return True
    # `-xtest` is `-x test` with the task attached.
    return key == "gradle" and word.startswith("-x") and not word.startswith("--")


def _is_collect_prefix(flag: str) -> bool:
    """`--collect` and longer, which argparse accepts for `--collect-only`."""
    return len(flag) >= len("--coll") and "--collect-only".startswith(flag)


def _exits_zero_by_flag(words: list[str]) -> bool:
    """Whether a command's own arguments make it exit zero (`ruff check --exit-zero`,
    `golangci-lint run --issues-exit-code=0`), which `|| true` and `exit 0` do from outside."""
    # `-e` is ruff's short spelling, and means something else to other tools, so it counts only
    # in a command that names ruff (`uv run ruff check -e .`).
    names_ruff = any(os.path.basename(word) == "ruff" for word in words)
    for index, word in enumerate(words):
        flag, _, value = word.partition("=")
        if flag == _EXIT_ZERO_FLAG or (names_ruff and word == "-e"):
            return True
        if flag == _EXIT_CODE_FLAG:
            given = value if "=" in word else (words[index + 1] if index + 1 < len(words) else "")
            if given == "0":
                return True
    return False


def _defeated_by_arguments(words: list[str], runner: str | None = None) -> bool:
    """Whether a runner's own arguments stop it failing or stop it running, so its exit status
    is no evidence. The one predicate typed, declared and listed commands all meet."""
    return _exits_zero_by_flag(words) or _runs_nothing(words, runner)


# An assignment as the shell reads it, which includes the appending `NAME+=value` that
# `_ASSIGNMENT_RE` (the wrapper stripper's) does not.
_SHELL_ASSIGNMENT_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\+?=")


def _assigns_environment(raw: tuple[str, ...]) -> bool:
    """Whether a segment starts with an assignment of a variable that steers any runner, read
    by position so `echo PATH=x; pytest` is not caught."""
    in_env = False
    skip = False
    for word in raw:
        if skip:
            skip = False
            continue
        assigned = _SHELL_ASSIGNMENT_RE.match(word)
        if assigned:
            if _ENVIRONMENT_STEERING_RE.search(assigned.group(1)):
                return True
            continue
        if os.path.basename(word) == "env":
            in_env = True
        elif in_env and word in ("-u", "--unset"):
            # The name after it is the option's value, not the command `env` runs.
            skip = True
        elif word not in _ASSIGNING_PREFIX and not word.startswith("-"):
            return False
    return False


def _steering_family(name: str, value: str) -> str | None:
    """The family of runners a variable steers, or None for any other variable."""
    upper = name.upper()
    if upper in _MAKE_FLAG_VARIABLES:
        harmless = not set(value) & set("$`=") and all(
            _HARMLESS_MAKE_FLAG_RE.fullmatch(token) for token in value.split()
        )
        return _HARMLESS_MAKE_FLAGS if harmless else "make"
    if upper in _MAKE_INJECTING_VARIABLES:
        return "make"
    for prefix, family in (("NPM_CONFIG_", "package"), ("YARN_", "yarn"), ("JUST_", "just")):
        if upper.startswith(prefix):
            return family
    return None


def _assigned_family(word: str) -> str | None:
    assigned = _SHELL_ASSIGNMENT_RE.match(word)
    return _steering_family(assigned.group(1), word.split("=", 1)[1]) if assigned else None


def _family_assignments(raw: tuple[str, ...]) -> tuple[frozenset[str], bool]:
    """The steering families a segment assigns, and whether they outlast it.

    An assignment before the program (`MAKEFLAGS=-n make test`, `env JUST_ROOT=x just test`) steers
    its own segment only; an assignment-only segment or an `export` steers every later one. A word
    after the program is an assignment only to `make`, whose command line takes them."""
    in_env = skip = False
    program_at = len(raw)
    for index, word in enumerate(raw):
        if skip:
            skip = False
        elif _SHELL_ASSIGNMENT_RE.match(word):
            continue
        elif os.path.basename(word) == "env":
            in_env = True
        elif in_env and word in ("-u", "--unset"):
            skip = True
        elif word in _ASSIGNING_PREFIX:
            continue
        elif not (word.startswith("-") or os.path.basename(word) in records.LAUNCH_WRAPPERS):
            program_at = index
            break
    scanned = raw[:program_at]
    if raw[program_at : program_at + 1] and os.path.basename(raw[program_at]) == "make":
        scanned = raw
    found = {family for word in scanned if (family := _assigned_family(word))}
    return frozenset(found), program_at == len(raw) and not in_env


def _segment_steering(parts: list[_Part]) -> list[frozenset[str]]:
    """The steering families that reach each segment: its own and every earlier persisting one."""
    inherited: frozenset[str] = frozenset()
    reaching = []
    for part in parts:
        own, persists = _family_assignments(part.raw)
        reaching.append(inherited | own)
        if persists:
            inherited |= own
    return reaching


def _ran_through_npx(raw: tuple[str, ...], words: list[str]) -> bool:
    """Whether `npx` stood before the runner in the segment, which the wrapper stripper has
    removed from `words`. `npx foo` is `npm exec foo`, so npm's own settings decide whether it
    runs (measured on npm 11, 2026-11-01), unlike `pnpm exec` and `bunx`, which still run it."""
    return any(os.path.basename(word) == "npx" for word in raw[: max(0, len(raw) - len(words))])


def _family_reaches(
    families: frozenset[str], words: list[str] | None, raw: tuple[str, ...] = ()
) -> bool:
    """Whether a steering family reaches the runner `words` start with. With no words, whether any
    family could reach some runner."""
    if words is None:
        return bool(families - {_HARMLESS_MAKE_FLAGS})
    if words and _ran_through_npx(raw, words):
        return "package" in families
    if not families or not words or _runner_key(words) not in _RUNNERS_THAT_START_RUNNERS:
        return False
    # A harmless make flag changes nothing for make itself, but a package manager's script
    # could call make under it with the value read by a recipe nobody read.
    return bool(families - {_HARMLESS_MAKE_FLAGS}) or _runner_key(words) != "make"


def _steers_a_script(
    raw: tuple[str, ...],
    words: list[str] | None = None,
    steering: frozenset[str] | None = None,
) -> bool:
    """Whether a segment's words, before stripping, assign a variable that steers the run `words`
    start. `steering` is what reaches the segment, where an earlier export adds to its own."""
    families = _family_assignments(raw)[0] if steering is None else steering
    return _assigns_environment(raw) or _family_reaches(families, words, raw)


def _script_invocation(words: list[str], *, deciding: bool = False) -> tuple[str, list[str]] | None:
    """The declaring-file kind and script names a command runs, or None for anything else.

    Only the plain forms: no package-manager option on either side of the script's name before a
    literal `--` (`--filter`, `-r`, `-C`, `--dir`, `--prefix` and `--workspace` select another
    package or directory, whose declarations are not read, and `--script-shell` can stop the script
    running), and no argument that writes.
    """
    if not words:
        return None
    program, rest = words[0], words[1:]
    if program in ("npm", "pnpm", "yarn", "bun"):
        return _package_invocation(program, rest, deciding=deciding)
    if program == "make":
        rest = [word for word in rest if not _MAKE_OPTIONS.match(word)]
    elif program != "just":
        return None
    if not rest or any(_SCRIPT_NAME_RE.fullmatch(word) is None for word in rest):
        return None
    return program, rest


def _script_line_is_check(
    declared: project_scripts.Declarations, line: str, depth: int, trail: tuple[str, ...]
) -> bool:
    """Whether one declared command line is a `&&` chain of closed-list runners and checks."""
    try:
        parts = _call_parts(line)
    except _Unbalanced:
        return False
    steering = _segment_steering(parts)
    for index, part in enumerate(parts):
        words = part.words
        if (
            part.over_limit
            or not words
            or part.hides_change
            or part.background
            or part.opens
            or part.closes
            or part.syntax
            or _writes_a_file(part.redirects)
            or (index < len(parts) - 1 and part.joiner != "&&")
            or _is_fixer(words)
            or _always_zero(words)
            or _defeated_by_arguments(words)
            or _assigns_environment(part.assignments)
            or _steers_a_script(part.raw, words, steering[index])
            or _manager_steered(declared, words, part.raw)
            or any(word.split("=", 1)[0] in _BODY_WRITING_ARGS for word in words)
        ):
            return False
        if _is_check(words):
            continue
        invoked = _script_invocation(words)
        if invoked is None or depth >= _SCRIPT_DEPTH:
            return False
        kind, names = invoked
        if not all(_script_is_check(declared, kind, name, depth + 1, trail) for name in names):
            return False
    return bool(parts)


def _script_is_check(
    declared: project_scripts.Declarations,
    kind: str,
    name: str,
    depth: int = 0,
    trail: tuple[str, ...] = (),
    *,
    named: bool = True,
) -> bool:
    key = (kind, name, named)
    if key in declared.memo:
        return declared.memo[key]
    top = not trail
    identity = f"{kind}:{name}"
    script = declared.kind(kind).get(name)
    result = False
    if (
        script is not None
        and not script.withdrawn
        and identity not in trail
        and (not named or _script_name_ok(name, script.lines))
    ):
        trail = (*trail, identity)
        result = (
            bool(script.lines or script.needs)
            and all(
                _script_is_check(declared, kind, need, depth + 1, trail) for need in script.needs
            )
            and all(_script_line_is_check(declared, line, depth, trail) for line in script.lines)
            # `npm` and `pnpm` run `pre<name>` and `post<name>` around a script, so a hook that is
            # not itself a check makes the script something else.
            and (
                kind != "package"
                or all(
                    hook not in declared.package
                    or _script_is_check(declared, kind, hook, depth + 1, trail, named=False)
                    for hook in (f"pre{name}", f"post{name}")
                )
            )
        )
    # Only an answer reached from the top is kept: one reached under a cycle guard or the depth
    # limit is a fact about that path, and would poison a later direct ask.
    if top:
        declared.memo[key] = result
    return result


def _declared_check(
    declared: project_scripts.Declarations | None,
    directory: str,
    words: list[str],
    raw: tuple[str, ...] = (),
    steering: frozenset[str] | None = None,
) -> bool:
    """Whether a segment runs a script the project's own declarations make a check.

    Only in the toplevel of the work tree the declarations were read from: a command in a
    subfolder runs that folder's own scripts, which are not read.
    """
    if (
        declared is None
        or not words
        or not declared.at(directory)
        or _steers_a_script(raw, words, steering)
        or _manager_steered(declared, words, raw)
    ):
        return False
    invoked = _script_invocation(words)
    if invoked is None:
        return False
    kind, names = invoked
    return all(_script_is_check(declared, kind, name) for name in names)


# Every bash and zsh builtin: a listed one runs in the shell and tests nothing of the project's.
# The whole set rather than a hand-picked subset, because an owner ruling names the class and a
# missing name (`shopt`, `exec`, `exit 1`) counted as a check. `echo`, `true`, `:` and `printf` are
# refused first, as cannot-fail commands with their own reason.
_LISTED_BUILTINS = frozenset(
    {"alias", "bg", "bind", "break", "builtin", "caller", "cd", "command", "compgen", "complete",
     "compopt", "continue", "coproc", "declare", "dirs", "disown", "echo", "enable", "eval", "exec",
     "exit", "export", "false", "fc", "fg", "getopts", "hash", "help", "history", "jobs", "kill",
     "let", "local", "logout", "mapfile", "popd", "printf", "pushd", "pwd", "read", "readarray",
     "readonly", "return", "set", "shift", "shopt", "source", "suspend", "test", "times", "trap",
     "true", "type", "typeset", "ulimit", "umask", "unalias", "unset", "wait", "[", "[[", ".", ":"}
)  # fmt: skip


def _listed_part(entry: str) -> _Part | None:
    """The words of one command a reader listed, as a session's segment would carry them, or none
    where it is not one plain command."""
    try:
        parts = _call_parts(entry)
    except Exception:  # noqa: BLE001 - any parser fault is an entry that does not count
        return None
    if len(parts) != 1:
        return None
    part = parts[0]
    if (
        not part.words
        or part.hides_change
        or part.background
        or part.opens
        or part.closes
        or part.syntax
        or part.redirects
        or part.joiner
    ):
        return None
    return part


def _listed_words(entry: str) -> tuple[str, ...]:
    part = _listed_part(entry)
    return tuple(part.words) if part and not part.over_limit else ()


def listed_entry_refusal(entry: str) -> tuple[str, str]:
    """Why a command a reader listed can never count as a check, and the program it names.

    The reason is empty where it can. Whatever cannot fail or only reads never passes, whatever
    its tier
    ([DEC-29](docs/design-reading-a-session.md#dec-29-a-commands-result-is-evidence-by-tier-and-a-command-that-cannot-fail-never-passes)),
    and a listed command is held to the same rules as a declared script's body: one plain command,
    no redirect, no fixer.
    """
    part = _listed_part(entry)
    if not part:
        return reader_checks.NOT_ONE_COMMAND_REASON, reader_checks.program_of(entry.split(None, 16))
    if part.over_limit:
        return reader_checks.WRAPPER_LIMIT_REASON, reader_checks.program_of(entry.split(None, 16))
    program = reader_checks.program_of(part.words)
    # The first walk already counted the entire chain. Strip the retained
    # listing suffix only to judge the program at its end.
    command = records.strip_wrappers(part.words, shorthand=_is_pnpm_shorthand, listed=True)
    if not command.words or command.appends_args:
        return reader_checks.NOT_ONE_COMMAND_REASON, program
    return _listed_program_refusal(command.words, part.raw), program


def _listed_program_refusal(listed: list[str], raw: tuple[str, ...]) -> str:
    reason = ""
    if _always_zero(listed) or _exits_zero_by_flag(listed):
        reason = reader_checks.CANNOT_FAIL_REASON
    elif _runs_nothing(listed):
        reason = reader_checks.RUNS_NOTHING_REASON
    elif os.path.basename(listed[0]) in _LISTED_BUILTINS or (
        raw and os.path.basename(raw[0]) in _LISTED_BUILTINS
    ):
        reason = reader_checks.BUILTIN_REASON
    elif records.uncertain_listing(listed):
        reason = reader_checks.UNKNOWN_OPTION_REASON
    elif _reads_only([], listed, check=True):
        reason = (
            reader_checks.SED_PRINT_REASON
            if os.path.basename(listed[0]) == "sed" and not _reads_only([], listed)
            else reader_checks.READ_ONLY_REASON
        )
    elif _is_fixer(listed) or any(w.split("=", 1)[0] in _BODY_WRITING_ARGS for w in listed):
        reason = reader_checks.WRITES_REASON
    return reason


def _listed_check(
    declared: project_scripts.Declarations | None,
    words: list[str],
    raw: tuple[str, ...],
    directory: str,
    steering: frozenset[str] | None = None,
) -> bool:
    """Whether a segment is exactly a command the reader listed for this project.

    `directory` is where the segment ran, or empty where that cannot be placed.

    A program on the PATH, or by an absolute path, counts from any folder. A relative path
    (`./check.sh`) is a file of the project, so it counts only where it ran from the project's
    root, and never when the session wrote that file: the agent could have written the script it
    then ran.
    """
    if (
        declared is None
        or not declared.listed
        or _steers_a_script(raw, words, steering)
        or _manager_steered(declared, words, raw)
        or tuple(words) not in declared.listed
    ):
        return False
    program = words[0]
    if "/" not in program:
        return True
    if os.path.basename(program) in declared.listing_writes:
        return False
    return os.path.isabs(program) or declared.at_listed_root(directory)


def _harmless_redirect(redirect: _Redirect) -> bool:
    if redirect.kind == ">&" and (redirect.target.isdigit() or redirect.target == "-"):
        return True
    return redirect.kind in _WRITE_OPERATORS and bool(
        _HARMLESS_DEVICE_RE.fullmatch(redirect.target)
    )


def _writes_a_file(redirects: list[_Redirect]) -> bool:
    """A `>` into anything but `/dev/null` or another descriptor."""
    return any(r.kind in _WRITE_OPERATORS and not _harmless_redirect(r) for r in redirects)


def _file_targets(redirects: list[_Redirect]) -> list[str]:
    """The target word of each redirection into a file, as written.

    `>&-` and `>&2` name a descriptor, not a file.
    """
    return [r.target for r in redirects if r.kind in _WRITE_OPERATORS and not _harmless_redirect(r)]


def _placeable(target: str) -> bool:
    """Whether a redirection's target is a path as written: an expansion, a
    substitution, `~` or a withheld word is decided by the shell at run time."""
    return (
        bool(target)
        and not target.startswith("~")
        and not any(mark in target for mark in ("$", "`", _WITHHELD))
    )


# Why a check's result is withheld by the attribution rules, as the closed token its published
# entry carries. The page words each one in its reason table (`CHECK_NOT_RECORDED_REASONS` in
# frontend/src/drift/workList.ts); `frontend/test/fixtures/vocabulary.json` pins the two together.
CHECK_NOT_RECORDED_REASONS = {
    "several_checks": "several checks in one call",
    "directory_not_placeable": "directory not placeable",
    "piped_beside_other_commands": "output is piped beside other commands",
    "printed_beside_other_commands": "output is printed beside other commands",
    "ci_poll_unbound": "a CI poll of a pull request or repository this session is not bound to",
}
CI_POLL_UNBOUND = "ci_poll_unbound"
# The most runs of one check a published entry lists, newest kept. A reading that finds this many
# inside its window says "at least", because older ones may be cut.
MAX_PUBLISHED_RUNS = 16


def _withheld_reason(
    call: _ShellCall,
    index: int,
    outcome: str,
    tail: str,
    *,
    attributable: bool,
    rtk: bool,
    flag_result: str,
) -> str:
    """The token for a check whose result a rule withheld, or "" where none did.

    A rule withholds a result only when lifting it would publish one, so a
    check the flag or the output's own wording already leaves unrecorded is
    never blamed on attribution.
    """
    if outcome != "not-recorded" or attributable:
        return ""
    # The same read with attribution lifted: if that still withholds, the rule is not the cause.
    lifted, _source = _ToolReportTally._outcome(  # noqa: SLF001 - one rule, both harnesses
        tail, rtk=rtk, attributable=True, flag_result=flag_result
    )
    return call.unattributed_reason(index) if lifted != "not-recorded" else ""


def _output_redirected(redirects: list[_Redirect], words: list[str]) -> bool:
    return _writes_a_file(redirects) or (
        records.lookup_words(words)[0] == "jq"
        and any(r.kind in _WRITE_OPERATORS for r in redirects)
    )


def _reads_only(redirects: list[_Redirect], words: list[str], *, check: bool = False) -> bool:
    """Whether one segment is on the closed read-only list.

    A redirect into a file writes something the list does not name (review,
    2026-09-24); a substitution is read on its own, by `_body_facts`.
    """
    if _output_redirected(redirects, words):
        return False
    return (
        _for_header(words)
        or words[0] in _LOOP_WORDS
        or records.read_only_command(words, check=check)
    )


# `time -p for ((…))` is the longest header that can precede a `do` without a separator.
_LOOP_HEADER_WORDS = 4


def _time_less(words: list[str]) -> list[str]:
    """The words without a leading `time` or `time -p`, which time the loop and run nothing."""
    if words[:2] == ["time", "-p"]:
        return words[2:]
    return words[1:] if words[:1] == ["time"] else words


def _before_loop_arithmetic(words: list[str]) -> bool:
    """Where a `((` starts an arithmetic command or a C-style `for` header."""
    # The length guard keeps the lexer linear: this runs once per character on a long
    # word list, and `_time_less` copies it.
    return not words or (len(words) <= _LOOP_HEADER_WORDS and _time_less(words) == ["for"])


def _bare_for_header(words: list[str]) -> bool:
    """`for NAME` and `for ((…))` with no `in`: the forms whose `do` may follow without a `;`."""
    if len(words) > _LOOP_HEADER_WORDS:
        return False
    header = _time_less(words)
    return header[:1] == ["for"] and (
        header[1:] == [_ARITHMETIC] or (len(header) == 2 and _NAME_RE.match(header[1]) is not None)
    )


def _for_header(words: list[str]) -> bool:
    """`for NAME in WORDS`, bare `for NAME` and C-style `for ((…))`: each assigns a variable
    and runs nothing itself. A substitution in the word list is read on its own, by
    `_body_facts`."""
    words = _time_less(words)
    if words[:1] != ["for"]:
        return False
    if words[1:] == [_ARITHMETIC]:
        return True
    if len(words) == 2:
        return _NAME_RE.match(words[1]) is not None
    return len(words) >= 3 and words[2] == "in"


_gh_api_reads_only = records.gh_api_reads_only


def _evidence_at(run: dict[str, Any]) -> float:
    """A run's result time, or its call time where no result arrived."""
    result_at = run.get("result_at")
    return float(result_at if result_at is not None else run["at"])


def _changed_directory(current: str, known: bool, args: list[str]) -> tuple[str, bool]:
    """Where a `cd` with these arguments leaves the shell, and whether that is
    known as a path. `-L`, `-P`, `-e`, `-@` and `--` are options."""
    while args and _CD_OPTION_RE.match(args[0]):
        args = args[1:]
    if args[:1] == ["--"]:
        args = args[1:]
    if not args or args[0] == "-":
        return current, False
    target = os.path.normpath(os.path.join(current or "/", args[0]))
    if args[0].startswith("-") or not _placeable(args[0]):
        return target, False
    return target, known or os.path.isabs(args[0])


def _after_loops(loops: list[str], closed: int, current: str, known: bool) -> bool:
    """Whether the directory is still known after `done` closes `closed` loops: a loop that moved
    it may have run once or not at all."""
    for _ in range(min(closed, len(loops))):
        known = known and loops.pop() == current
    return known


def _conditional_directory(
    state: tuple[str, bool, bool], conditions: list[tuple[str, bool, bool]], syntax: tuple[str, ...]
) -> tuple[str, bool, bool]:
    current, known, cdpath = state
    for word in syntax:
        if word in {"if", "case"}:
            conditions.append((current, known, cdpath))
            known = False
        elif word in {"else", "elif", "case-arm"} and conditions:
            current, _known, cdpath = conditions[-1]
            known = False
        elif word in {"fi", "esac"} and conditions:
            conditions.pop()
            known = False
    return current, known, cdpath


def _pipe_filter(part: _Part) -> bool:
    """Only stdin transforms: file operands or an input redirect can print
    an unrelated check summary even though the command is read-only."""
    if any("<" in redirect.kind for redirect in part.redirects) or not part.words:
        return False
    command, *args = part.words
    if command in {"tail", "head"}:
        return (
            re.fullmatch(
                r"(?:(?:-\d+|-[nc](?:\s+)?\d+|--(?:lines|bytes)(?:=|\s+)\d+)\s*)*(?:-)?",
                " ".join(args),
            )
            is not None
        )
    if command != "grep":
        return False
    while args and re.fullmatch(r"-[EFGivwxonqschHab]+|--line-buffered|--color=\w+", args[0]):
        args = args[1:]
    if args[:1] == ["--"]:
        args = args[1:]
    return len(args) == 1 or (len(args) == 2 and args[1] == "-")


def _check_identity(directory: str, words: list[str], *, unplaced: str = "") -> str:
    """Item 4's "same check": the directory it ran in and its stripped segment,
    without redirects (review, 2026-09-24: the directory is part of it)."""
    identity = directory + "\0" + " ".join(word for word in words if not _REDIRECT_RE.match(word))
    # Unknown placement must not erase a failure at a known path, or claim
    # a later unknown run was the same check (DRC-4727/4728).
    return identity + "\0unplaced\0" + unplaced if unplaced else identity


def _check_coverage(
    directory: str, words: list[str], worker: str, raw: tuple[str, ...]
) -> dict[str, Any] | None:
    """Closed explicit Python selectors, hashed before any replay checkpoint.

    Only a matching interpreter, runner, directory and worker may cover a
    narrower selector. Filtering options and implicit discovery prove nothing.
    """
    if not directory or len(words) < 4 or words[1] != "-m":
        return None
    runner = words[2]
    original = next((i for i in range(len(raw) - 1) if raw[i : i + 2] == ("-m", runner)), None)
    if original is None:
        return None
    execution = "\0".join(raw[: original + 2])
    if not _PYTHON_RE.fullmatch(words[0]) or runner not in {"unittest", "pytest"}:
        return None
    selectors = [word for word in words[3:] if word not in {"-v", "-q", "--verbose", "--quiet"}]
    if not selectors or any(word.startswith("-") for word in selectors):
        return None
    pattern = (
        r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*"
        if runner == "unittest"
        else (r"(?:[\w.-]+/)*[\w.-]+\.py(?:::[A-Za-z_]\w*)*")
    )
    if any(re.fullmatch(pattern, word) is None for word in selectors):
        return None

    def digest(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8", "replace")).hexdigest()

    ancestors = []
    for word in selectors:
        segments = word.split("." if runner == "unittest" else "::")
        joiner = "." if runner == "unittest" else "::"
        ancestors.append(
            tuple(digest(joiner.join(segments[:k])) for k in range(1, len(segments) + 1))
        )
    return {
        "scope": digest(f"{directory}\0{execution}\0{worker}"),
        "selectors": tuple(digest(word) for word in selectors),
        "ancestors": tuple(ancestors),
    }


def _covers_check(passed: dict[str, Any], failed: dict[str, Any]) -> bool:
    cover, old = passed.get("coverage"), failed.get("coverage")
    return bool(
        isinstance(cover, dict)
        and isinstance(old, dict)
        and cover["scope"] == old["scope"]
        and _evidence_at(passed) > _evidence_at(failed)
        and all(set(cover["selectors"]) & set(ancestors) for ancestors in old["ancestors"])
    )


class _Result(NamedTuple):
    """A call's `tool_result` block, and the time of the record that holds it."""

    block: dict[str, Any]
    at: float | None
    # The record's own `toolUseResult`, read for `gitOperation.pr` and nothing else.
    meta: dict[str, Any] | None = None
    # The harness's own structured exit code, where it records one (Codex's `CommandExecution`).
    # Claude Code records none: its exit code is only ever the `Exit code N` line of the text.
    exit_code: int | None = None
    # True where the harness records a status that is not known (a Codex exit code that is
    # negative, missing or not an integer): no line of the output is read as the result.
    status_unknown: bool = False


class _CheckResults(dict[str, _Result]):
    """Call and result positions within each Claude transcript, before calls are merged."""

    def __init__(self) -> None:
        super().__init__()
        self.order: dict[tuple[str, str, str], int] = {}

    def index_stream(self, records_: list[dict[str, Any]], stream: str) -> None:
        position = 0
        for record in records_:
            if (record.get("isSidechain") is True) != bool(stream):
                continue
            content = records.message_dict(record).get("content")
            for block in content if isinstance(content, list) else ():
                if not isinstance(block, dict):
                    continue
                kind = block.get("type")
                if kind not in ("tool_use", "tool_result"):
                    continue
                call_id = block.get("id" if kind == "tool_use" else "tool_use_id")
                if isinstance(call_id, str):
                    self.order.setdefault((stream, call_id, kind), position)
                    position += 1


def _tool_result_blocks(
    transcript: list[dict[str, Any]], *, sidechain: bool = False
) -> dict[str, _Result]:
    """Each call's result, by call id. `sidechain` reads a subagent's own
    transcript, where every record is one; a parent's reads none of them."""
    results: dict[str, _Result] = {}
    for record in transcript:
        if record.get("type") != "user" or (record.get("isSidechain") is True) is not sidechain:
            continue
        content = records.message_dict(record).get("content")
        at = _record_timestamp(record)
        for block in content if isinstance(content, list) else ():
            if isinstance(block, dict) and block.get("type") == "tool_result":
                call_id = block.get("tool_use_id")
                if isinstance(call_id, str) and call_id:
                    meta = record.get("toolUseResult")
                    results[call_id] = _Result(block, at, meta if isinstance(meta, dict) else None)
    return results


# Past this a hook's stdout is not read: a rewritten command is a line, and an output that size
# is something else wearing the attachment's name.
_HOOK_STDOUT_MAX_CHARS = 64 * 1024


def _hook_rewritten_commands(transcript: list[dict[str, Any]]) -> dict[str, str]:
    """The command each PreToolUse hook substituted for a Bash call, by call id.

    Claude Code keeps the command the agent typed in the `tool_use` block and records the hook's
    rewrite beside it, as an attachment whose `stdout` carries `updatedInput.command`. The output
    the call returned is the rewritten command's, so a check is the command that ran
    (`docs/design-reading-a-session.md#amended-2026-10-27-the-command-a-hook-rewrote-is-the-command-that-ran`).
    A stdout that is not a JSON object, or carries no non-empty string command, is no rewrite.
    """
    found: dict[str, str] = {}
    for record in transcript:
        attachment = record.get("attachment")
        if (
            record.get("type") != "attachment"
            or not isinstance(attachment, dict)
            or attachment.get("hookName") != "PreToolUse:Bash"
        ):
            continue
        call_id, stdout = attachment.get("toolUseID"), attachment.get("stdout")
        if not isinstance(call_id, str) or not isinstance(stdout, str):
            continue
        if not stdout or len(stdout) > _HOOK_STDOUT_MAX_CHARS:
            continue
        output = _json_dict(stdout.encode("utf-8", "replace"))
        specific = output.get("hookSpecificOutput") if output else None
        updated = specific.get("updatedInput") if isinstance(specific, dict) else None
        command = updated.get("command") if isinstance(updated, dict) else None
        if isinstance(command, str) and command.strip():
            found[call_id] = command
    return found


def _claude_tool_uses(
    transcript: list[dict[str, Any]], *, sidechain: bool = False
) -> Iterator[tuple[float, str, str, str, dict[str, Any], str]]:
    """`(at, cwd, call id, tool name, input, worker)` for one transcript's own
    calls: the root session's, or with `sidechain` a subagent's, whose worker
    is `SUBAGENT_WORKER`. A sidechain record inside a parent's own file is
    read by neither (none in 300 parent transcripts measured, 2026-09-28)."""
    worker = SUBAGENT_WORKER if sidechain else ""
    rewritten = _hook_rewritten_commands(transcript)
    for record in transcript:
        if (
            record.get("type") != "assistant"
            or (record.get("isSidechain") is True) is not sidechain
        ):
            continue
        content = records.message_dict(record).get("content")
        at = _record_timestamp(record)
        if not isinstance(content, list) or at is None:
            continue
        cwd = record.get("cwd")
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            call_id, name, tool_input = block.get("id"), block.get("name"), block.get("input")
            if isinstance(call_id, str) and isinstance(name, str) and isinstance(tool_input, dict):
                if name == "Bash" and call_id in rewritten:
                    tool_input = {**tool_input, "command": rewritten[call_id]}
                yield at, cwd if isinstance(cwd, str) else "", call_id, name, tool_input, worker


def _tool_result_text(block: dict[str, Any]) -> str:
    content = block.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(part.get("text"))
            for part in content
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        )
    return ""


# Lines Claude Code appends to a Bash result, none of them the command's output. A closed list of
# exact shapes, read only at the end of the output: the same words in the middle are the command's.
_CLAUDE_CODE_TRAILERS = (
    re.compile(r"Shell cwd was reset to .+"),
    re.compile(
        r"\[This command modified \d+ files? you've previously read: .*"
        r" Call Read before editing\.\]"
    ),
    re.compile(r"\(Bash completed with no output\)"),
)


def _without_trailer(text: str) -> str:
    """The output without Claude Code's own trailer lines at its end.

    They end most results that print nothing else, and pushed the summary out of the
    window in about a tenth of the no-pattern tails of a 925-tail measurement.
    """
    lines = text.rstrip().split("\n")
    while lines and (
        not lines[-1].strip() or any(shape.fullmatch(lines[-1]) for shape in _CLAUDE_CODE_TRAILERS)
    ):
        lines.pop()
    return "\n".join(lines)


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
_PYTEST_COUNT = r"\d+ (?:passed|failed|skipped|deselected|xfailed|xpassed|warnings?|errors?|rerun)"
_PYTEST_TIMING = r" in [\d.]+s(?: \(\d+:\d{2}:\d{2}\))?(?: =+)?"


def _pytest_line(verdict: str) -> re.Pattern[str]:
    """A pytest summary line holding at least one `verdict` count, with its timing."""
    return re.compile(
        rf"(?:=+ )?(?:{_PYTEST_COUNT}, )*[1-9]\d* {verdict}(?:, {_PYTEST_COUNT})*{_PYTEST_TIMING}"
    )


# Each runner's own last-line summaries, whole line and keyed by runner: (pass, fail). A runner
# that prints nothing (`tsc`, `eslint`) has no row, so it never takes another command's
# line. The rule:
# [DEC-29](docs/design-reading-a-session.md#amended-2026-10-27-owner-a-checks-own-summary-on-the-last-line-records-its-result)  # noqa: E501
_LAST_LINE_SUMMARIES: dict[str, tuple[re.Pattern[str], re.Pattern[str]]] = {
    "unittest": (re.compile(_UNITTEST_OK), re.compile(r"FAILED \(.+\)")),
    "pytest": (_pytest_line("passed"), _pytest_line("(?:failed|errors?)")),
    "mypy": (
        re.compile(r"Success: no issues found in \d+ source files?"),
        re.compile(r"Found [1-9]\d* errors? in \d+ files?(?: \(checked \d+ source files?\))?"),
    ),
    "ruff": (
        re.compile(r"All checks passed!"),
        re.compile(r"Found [1-9]\d* errors?\.|\[\*\] \d+ fixable with the .+|No fixes available.*"),
    ),
    "vitest": (
        re.compile(r"\s*Tests\s+(?:\d+ \w+ \| )*[1-9]\d* passed(?: \| \d+ \w+)*(?: \(\d+\))?\s*"),
        re.compile(r"\s*Tests\s+(?:\d+ \w+ \| )*[1-9]\d* failed(?: \| \d+ \w+)*(?: \(\d+\))?\s*"),
    ),
    "node": (re.compile(rf"{_INFO} fail 0"), re.compile(rf"{_INFO} fail [1-9]\d*")),
    # Biome's last line, measured on 2.5 with and without colour: `Checked N files in Xms. No
    # fixes applied.` for a run that found nothing to report, and either `Found N errors.` or the
    # closing `Some errors were emitted while running checks.` (led by U+00D7 or U+2716, never an
    # ASCII `x`) for one that did. Which of the two ends a failing run depends on how the streams
    # interleave.
    "biome": (
        re.compile(r"Checked [1-9]\d* files? in \S+\. No fixes (?:applied|needed)\."),
        re.compile(
            r"Found [1-9]\d* errors?\.|\s*[\u00d7\u2716] Some errors were emitted while running"
            r" checks\."
        ),
    ),
    # Gradle's own build verdict, which `gradle check` and `gradle test` share. Its `N actionable
    # tasks` line comes after it, so `_TRAILING_LINES` skips that.
    "gradle": (
        re.compile(r"BUILD SUCCESSFUL in (?:\d+(?:ms|[hms]) ?)+"),
        re.compile(r"BUILD FAILED in (?:\d+(?:ms|[hms]) ?)+"),
    ),
}


# Lines a runner prints after its summary line, skipped only from the end of the output.
_TRAILING_LINES: dict[str, re.Pattern[str]] = {
    "vitest": re.compile(r"\s*(?:Start at|Duration)\s"),
    "node": re.compile(rf"{_INFO} (?:cancelled|skipped|todo|duration_ms)\b"),
    "gradle": re.compile(
        r"\d+ actionable tasks?:.*|Configuration cache entry (?:stored|reused)\.?|"
        r"Consider enabling configuration cache.*"
    ),
}
# A pass line is refused when an earlier line of the window already records a failure, because a
# runner whose two streams interleave can print its pass line last.
_FAILS_ANYWHERE: dict[str, re.Pattern[str]] = {
    "biome": re.compile(r"Found [1-9]\d* errors?\.|[\u00d7\u2716] Some errors were emitted"),
}
_NODE_CANCELLED = re.compile(rf"{_INFO} cancelled [1-9]\d*\s*")
_UNITTEST_RAN = re.compile(r"Ran ([1-9]\d*) tests? in \S+")
_LAST_LINE_MAX = 200


def _summary_runner(words: list[str]) -> str:
    """The key in `_LAST_LINE_SUMMARIES` for a stripped check segment, or ""."""
    words = _runner_words(words)
    if _PYTHON_RE.match(words[0]) and words[1:3] == ["-m", "unittest"]:
        return "unittest"
    if _PYTHON_RE.match(words[0]) and _RUN_TESTS_SCRIPT.fullmatch(
        os.path.basename(words[1:2][0] if words[1:2] else "")
    ):
        # A project's own unittest wrapper (`scripts/run_tests.py` here, Django's `runtests.py`):
        # its summary is unittest's, and it is read under unittest's rules, `Ran N tests` and all.
        return "unittest"
    if os.path.basename(words[0]) in ("pytest", "py.test") or (
        _PYTHON_RE.match(words[0]) and words[1:3] == ["-m", "pytest"]
    ):
        return "pytest"
    if words[0] in ("mypy", "vitest"):
        return words[0]
    return _SUMMARY_PREFIXES.get(tuple(words[:2]), _node_or_gradle_runner(words))


_SUMMARY_PREFIXES: dict[tuple[str, ...], str] = {
    ("ruff", "check"): "ruff",
    ("biome", "check"): "biome",
    ("biome", "ci"): "biome",
}


def _node_or_gradle_runner(words: list[str]) -> str:
    if os.path.basename(words[0]) in ("gradle", "gradlew") and words[1:2] in (["check"], ["test"]):
        return "gradle"
    return "node" if words[0] == "node" and "--test" in words else ""


@functools.lru_cache(maxsize=8)
def _redacted(text: str) -> str:
    """`rows.redact_secrets`, which reads nothing but its argument, remembered for the call at
    hand: each check in a shell call redacted the call's whole output again, and on an 18-hour
    session with its subagents that was 22 of 34 seconds (measured 2026-10-28)."""
    return redaction_rows.redact_secrets(text)


def _summary_for(
    call: _ShellCall,
    index: int,
    words: list[str],
    attributable: bool,
    *,
    tail: str,
    trailers: bool = True,
) -> str:
    """The last-line result for one check, where the whole window is not already its own."""
    if attributable or not call.last_line_may_speak(index):
        return ""
    # An earlier check of the same runner prints the same shape of line, and with `&&` the later
    # one may never have run, so the last line cannot be told apart as this check's.
    runner = _summary_runner(words)
    if any(_summary_runner(call.words[c][0]) == runner for c in call.checks if c < index):
        return ""
    return _last_line_summary(words, _redacted(tail), trailers=trailers)


def _last_line_summary(words: list[str], text: str, *, trailers: bool = True) -> str:
    """ "passed" or "failed" when the last non-empty line of the output is a summary the check's
    own runner prints, and "" otherwise. Only that line is read: an earlier line may belong to any
    command in the call (measured: reading the whole window flipped 12 of 139 runs to false
    failures). `trailers` strips Claude Code's own trailer lines first; on another harness's
    output those words are the program's."""
    runner = _summary_runner(words)
    lines = [
        line for line in (_without_trailer(text) if trailers else text).split("\n") if line.strip()
    ]
    if not runner or not lines:
        return ""
    lines = [_ANSI_RE.sub("", line).rstrip() for line in lines[-6:]]
    trailing = _TRAILING_LINES.get(runner)
    # A skipped trailer may still carry a verdict: node prints `fail 0` above a nonzero
    # `cancelled` count when a test timed out, and that run exits 1 (review, 2026-10-27).
    cancelled = False
    while trailing is not None and len(lines) > 1 and trailing.match(lines[-1]):
        cancelled = cancelled or bool(_NODE_CANCELLED.fullmatch(lines.pop()))
    last = lines[-1]
    if len(last) > _LAST_LINE_MAX:
        return ""
    passed, failed = _LAST_LINE_SUMMARIES[runner]
    if failed.fullmatch(last):
        return "failed"
    if not passed.fullmatch(last) or cancelled:
        return ""
    return "" if _pass_is_refused(runner, lines, words) else "passed"


def _pass_is_refused(runner: str, lines: list[str], words: list[str] | None = None) -> bool:
    anywhere = _FAILS_ANYWHERE.get(runner)
    if anywhere is not None and any(anywhere.search(line) for line in lines[:-1]):
        return True
    # unittest prints `OK` after an empty discovery too, so a pass needs a real count before it,
    # unless the command names the tests it runs: a named module, class or method is never an
    # empty discovery (owner, 2026-10-28), and `| tail -1` keeps only the `OK`.
    return (
        runner == "unittest"
        and not (len(lines) > 1 and _UNITTEST_RAN.match(lines[-2]))
        and not _explicit_unittest(words or [])
    )


_UNITTEST_SELECTOR = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*")
_UNITTEST_QUIET_FLAGS = frozenset({"-v", "-q", "--verbose", "--quiet", "-b", "--buffer"})
_RUN_TESTS_SCRIPT = re.compile(r"run_?tests?\.py")
# The last part of a name must read as a test module, class or method. A package (`tests`) names
# no test: on Python 3.11 `python -m unittest tests` printed `Ran 0 tests` and `OK` (review,
# 2026-10-28), the empty discovery the rule refuses.
_UNITTEST_NAMED = re.compile(r"(?!tests?$)(?:test\w*|\w*Tests?\w*|\w*_test)")


def _explicit_unittest(words: list[str]) -> bool:
    """`python -m unittest` naming at least one dotted test name and no discovery or pattern."""
    words = _runner_words(words) if words else []
    if len(words) < 4 or not _PYTHON_RE.match(words[0]) or words[1:3] != ["-m", "unittest"]:
        return False
    named = [word for word in words[3:] if word not in _UNITTEST_QUIET_FLAGS]
    return bool(named) and all(
        _UNITTEST_SELECTOR.fullmatch(word) and _UNITTEST_NAMED.fullmatch(word.rsplit(".", 1)[-1])
        for word in named
    )


def _ran_nothing(tail: str) -> bool:
    return (
        bool(_RAN_NOTHING.search(tail))
        or (bool(_NO_TEST_FILES.search(tail)) and not _GO_OK.search(tail))
        or (bool(_MAVEN_NO_TESTS.search(tail)) and not _MAVEN_RAN_TESTS.search(tail))
        or (bool(_JS_NO_TESTS.search(tail)) and not _JS_RAN_TESTS.search(tail))
    )


def _rtk_outcome(tail: str, flag_result: str) -> tuple[str, str]:
    """rtk may rewrite output, so its runs read the flag alone (owner), and failure text beside
    a passing flag withholds it (V5)."""
    if flag_result == "passed" and (_SUMMARY_FAILED.search(tail) or _FAILURE_MARKER.search(tail)):
        return "not-recorded", ""
    return (flag_result, "flag") if flag_result else ("not-recorded", "")


def _summary_outcome(
    summary: str, flag_result: str, *, flag_failed: bool = False
) -> tuple[str, str]:
    """A last-line result beside the flag: a failing summary overrides a passing flag, and any
    other flag reading stands. A failing flag that speaks for no one check (`flag_result` is
    empty) cannot be outvoted by a passing summary: the failure may be a command whose output
    the last line is not, so the check is withheld."""
    if flag_failed:
        if flag_result == "failed":
            return "failed", "flag"
        return ("failed", "summary") if summary == "failed" else ("not-recorded", "")
    if flag_result == "passed" and summary == "failed":
        return "failed", "summary"
    return (flag_result, "flag") if flag_result else (summary, "summary")


def _tail_result(tail: str) -> tuple[str, str] | None:
    """Sources (ii) and (iii), failure first; a pass needs no failure beside it."""
    if _SUMMARY_FAILED.search(tail):
        return "failed", "summary"
    if _FAILURE_MARKER.search(tail):
        return "failed", "marker"
    if _SUMMARY_PASSED.search(tail) and not _ran_nothing(tail):
        return "passed", "summary"
    return None


_always_zero = records.always_zero


_GH_REPO = r"https://github\.com/[\w.-]+/[\w.-]+/"
_GH_PROJECT = r"https://github\.com/(?:users|orgs)/[\w.-]+/projects/[0-9]+"
_LINEAR = r"https://linear\.app/[\w-]+/"
_CREATION_URLS: dict[tuple[str, ...], str] = {
    ("gh", "issue", "create"): _GH_REPO + r"issues/[0-9]+",
    ("gh", "pr", "create"): _GH_REPO + r"pull/[0-9]+",
    ("gh", "release", "create"): _GH_REPO + r"releases/tag/[\w.%+/-]+",
    ("gh", "project", "create"): _GH_PROJECT,
    ("gh", "project", "item-add"): _GH_PROJECT + r"(?:/views/[0-9]+)?\?(?:[\w=-]+&)*itemId=[0-9]+",
    ("linear", "issue", "create"): _LINEAR + r"issue/[A-Z][A-Z0-9]*-[0-9]+(?:/[\w-]+)?",
    ("linear", "project", "create"): _LINEAR + r"project/[\w-]+",
}


def _creation_url(pattern: str, text: str) -> bool:
    return bool(pattern and re.search(r"(?<!\S)" + pattern + r"(?!\S)", text))


def _creation_target(args: list[str], names: tuple[str, ...]) -> str:
    """One explicit selector, empty for a default and an impossible target for ambiguity."""
    values = []
    for i, word in enumerate(args):
        key, equals, value = word.partition("=")
        if key in names:
            values.append(value if equals else args[i + 1] if i + 1 < len(args) else "")
        elif "-R" in names and word.startswith("-R"):
            values.append(word[2:])
    if not values:
        return ""
    return values[0] if len(values) == 1 and values[0] else "?"


def _creation_operand(args: list[str]) -> str:
    """The release tag or project number, skipping the options that take a value."""
    words = iter(args)
    for word in words:
        if word == "--":
            return next(words, "")
        if word in {
            "-R",
            "--repo",
            "--owner",
            "--url",
            "--format",
            "-F",
            "--notes-file",
            "-n",
            "--notes",
            "--notes-start-tag",
            "--target",
            "-t",
            "--title",
            "--discussion-category",
        }:
            next(words, None)
        elif not word.startswith("-"):
            return word
    return ""


def _project_json_url(text: str) -> str:
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError
        return obj

    def invalid_constant(_value: str) -> None:
        raise ValueError

    try:
        obj = json.loads(text, object_pairs_hook=unique, parse_constant=invalid_constant)
    except (ValueError, RecursionError):
        return ""
    url = obj.get("url") if isinstance(obj, dict) else None
    return url if isinstance(url, str) else ""


_JQ_FIELDS = re.compile(r"\{\s*([A-Za-z_]\w*)(?:\s*,\s*([A-Za-z_]\w*))*\s*\}")


def _selects_url(expression: str) -> bool:
    """A jq that only picks gh's own fields, `url` among them, so the URL is still gh's."""
    if not _JQ_FIELDS.fullmatch(expression.strip()):
        return False
    return "url" in {name.strip() for name in expression.strip()[1:-1].split(",")}


def _created_artifact(words: list[str], text: str, binding: _CiBinding | None, cwd: str) -> bool:
    pattern = _CREATION_URLS.get(tuple(words[:3]))
    if not pattern:
        return False
    args = words[3:]
    project = words[:2] == ["gh", "project"]
    # A help example, preview body or user-defined output can supply any URL. For gh project,
    # -t is --template and -q is --jq; elsewhere -t is a title.
    shaping = {"--template", *(("-t",) if project else ())}
    if any(word.partition("=")[0] in {"-h", "--help", "--dry-run", *shaping} for word in args):
        return False
    jq = _creation_target(args, ("--jq", "-q"))
    if jq and not (project and _selects_url(jq)):
        return False
    # gh prints the link on its own line. Linear can precede it with a status.
    line = text.rstrip().rpartition("\n")[2].strip()
    if words[:3] == ["gh", "project", "create"] and _creation_target(args, ("--format",)) == "json":
        line = _project_json_url(text)
    if not _creation_url(pattern, line):
        return False
    if words[0] == "linear":
        workspace = _creation_target(args, ("--workspace", "-w"))
        return (
            not workspace
            or line.partition("https://linear.app/")[2].partition("/")[0].lower()
            == workspace.lower()
        )
    return _github_creation(words, line, binding, cwd)


def _github_creation(words: list[str], line: str, binding: _CiBinding | None, cwd: str) -> bool:
    args = words[3:]
    if any(c.isspace() for c in line):
        return False
    path = line.partition("?")[0].split("/")[3:]
    if words[1] == "project":
        owner = _creation_target(args, ("--owner",))
        if owner not in ("", "@me") and owner.lower() != path[1].lower():
            return False
        return words[2] == "create" or (
            not any(arg.startswith(("-t", "-q")) for arg in args)
            and _creation_operand(args) == path[3]
        )
    if words[1] == "release" and _creation_operand(args) != unquote("/".join(path[4:])):
        return False
    repo = _creation_target(args, ("-R", "--repo"))
    returned = "/".join(path[:2]).lower()
    if repo:
        return ci_read._poll_repository(repo.lower()) == returned  # noqa: SLF001
    host, remote = binding._remote(cwd) if binding and cwd else ("", "")  # noqa: SLF001
    return not remote or (host.lower() == "github.com" and remote.lower() == returned)


def _artifact_key(kind: str, owner: str, target: str) -> str:
    # The URL came from command output. Only this bounded join key stays in the tally.
    return hashlib.sha256(json.dumps([kind, owner.lower(), target]).encode()).hexdigest()


def _created_key(words: list[str], text: str) -> str:
    if words[0] != "gh" or words[2] != "create":
        return ""
    link = text.rstrip().rpartition("\n")[2].strip()
    if words[1] == "project" and _creation_target(words[3:], ("--format",)) == "json":
        link = _project_json_url(text)
    path = link.split("/")[3:]
    if words[1] == "project":
        return _artifact_key("project", path[1], path[3])
    target = unquote("/".join(path[4:])) if words[1] == "release" else path[3]
    return _artifact_key(words[1], "/".join(path[:2]), target)


def _close_arguments(args: list[str]) -> tuple[list[str], str]:
    """Keep flag values out of the positional target."""
    help_requested = False
    duplicate = False
    positional: list[str] = []
    repo = ""
    words = iter(args)
    for arg in words:
        # Only switches can precede another short flag. In -dcRc/d the R is comment
        # text, and for issues -r takes a reason instead of selecting a rebase.
        switches, attached = ("y", "ctbFAr") if positional[:1] == ["issue"] else ("dmsry", "ctbFA")
        word = re.sub(rf"^-[{switches}]+(?=[hRctbFA])", "-", arg)
        option, equals, value = word.partition("=")
        if word == "--":
            positional.extend(words)
            break
        if option == "--help":
            # gh 2.107.0 honors the last --help value but shows help even for -h=false.
            help_requested = value not in ci_read._FALSE  # noqa: SLF001
            continue
        if option == "--dry-run" or word.startswith("-h"):
            return [], ""
        if option == "--repo" or word.startswith("-R"):
            selector = (
                value if equals else word[2:] if option not in {"-R", "--repo"} else next(words, "")
            )
            repo = "?" if repo or not selector else selector
        elif (
            option
            in {
                "-c",
                "--comment",
                "--reason",
                "-t",
                "--subject",
                "-b",
                "--body",
                "-F",
                "--body-file",
                "-A",
                "--author-email",
                "--match-head-commit",
            }
            or (option == "-r" and positional[:1] == ["issue"])
            or option == "--duplicate-of"
        ):
            # The flag can precede the subcommand, so check its scope after collecting the words.
            duplicate = duplicate or option == "--duplicate-of"
            if not equals:
                next(words, None)
        elif not word.startswith("-"):
            positional.append(word)
        elif not re.fullmatch(r"--?[a-z-]+", option) and not re.match(rf"^-[{attached}]", option):
            # An expanded flag name can request help or select another repo.
            # Expansion in an attached value leaves the flag itself known.
            return [], ""
    misplaced = duplicate and positional[:2] != ["issue", "close"]
    return ([], "") if help_requested or misplaced else (positional, repo)


def _closed_key(
    args: list[str], repo: str, binding: _CiBinding | None, cwd: str, output: str
) -> str:
    if len(args) != 3 or args[:2] not in (["pr", "close"], ["issue", "close"], ["pr", "merge"]):
        return ""
    kind, action, target = args
    owner = ci_read._poll_repository(repo.lower()) or repo  # noqa: SLF001
    path = "pull" if kind == "pr" else "issues"
    link = re.fullmatch(
        rf"https://github\.com/([\w.-]+/[\w.-]+)/{path}/([0-9]+)/?", target, re.IGNORECASE
    )
    if link:
        if repo and owner != link[1].lower():
            return ""
        owner, target = link.groups()
    elif not repo and binding and cwd:
        host, remote = binding._remote(cwd)  # noqa: SLF001
        if remote and host.lower() != "github.com":
            return ""
        owner = remote
    # A PR operand can also name a branch. Only normalize issue numbers to the creation URL.
    target = target.removeprefix("#").lstrip("0") if kind == "issue" else target
    if action == "merge":
        # Exit zero can mean queued. Only the command's own confirmation counts.
        merged = re.search(
            r"^(?:✓ )?(?:(?:Squashed|Rebased) and )?Merged"
            r"(?: pull request ([\w.-]+/[\w.-]+)?#([0-9]+)(?: \(.*\))?)?$",
            output.strip(),
            re.IGNORECASE | re.MULTILINE,
        )
        if not merged or (merged[2] and merged[2] != target):
            return ""
        if merged[1]:
            if owner and owner.lower() != merged[1].lower():
                return ""
            owner = merged[1]
    return _artifact_key(kind, owner, target) if owner else ""


def _deleted_key(
    args: list[str], repo: str, words: list[str], binding: _CiBinding | None, cwd: str
) -> str:
    if args[:2] == ["project", "delete"]:
        owner = _creation_target(words[3:], ("--owner",))
        target = _creation_operand(words[3:])
        return _artifact_key("project", owner, target) if owner and target else ""
    if len(args) != 3 or args[:2] not in (["release", "delete"], ["issue", "delete"]):
        return ""
    kind, _, target = args
    owner = ci_read._poll_repository(repo.lower()) or ""  # noqa: SLF001
    if not repo and binding and cwd:
        host, remote = binding._remote(cwd)  # noqa: SLF001
        owner = remote if host.lower() == "github.com" else ""
    return _artifact_key(kind, owner, target) if owner else ""


# gh's own error shapes. gh prints an error and no check rows, and a check row is tab-separated
# (name, state, time, link), so output holding a tab is a run that reported checks, whatever a
# check name or a line among the rows looks like, and a failing run keeps its failure.
_NOT_A_CI_FAILURE = re.compile(
    r"^(?:\w+: )*(?:no checks reported|HTTP \d{3}\b|could not resolve|authentication\b"
    r"|.*\bgh auth login\b|.*\(HTTP \d{3}\)$)",
    re.IGNORECASE,
)
_GH_FLAG_ERROR = re.compile(
    r"^(?:gh: )?(?:unknown (?:shorthand )?flag:|unknown JSON field:|flag needs an argument:"
    r"|cannot use `--|specify only one of --|invalid argument .* for .* flag\b)",
    re.IGNORECASE,
)
# gh's longest error is the login prompt, three lines; more than this is not one message.
_GH_ERROR_MAX_LINES = 4
# The shapes above backtrack on a long first line (a hundred thousand `a: ` took 23 s), and a gh
# error line is a sentence, so a longer first line is not read as one.
_GH_ERROR_LINE_MAX = 300
_EXIT_CODE_RE = re.compile(r"\AExit code (\d+)\b")


def _gh_error_line(text: str) -> bool:
    """Whether the whole output is one gh error message: short, tab-free, opening on an error."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if lines and _EXIT_CODE_RE.match(lines[0]):
        lines = lines[1:]
    return (
        bool(lines)
        and len(lines) <= _GH_ERROR_MAX_LINES
        and "\t" not in text
        and len(lines[0]) <= _GH_ERROR_LINE_MAX
        and _NOT_A_CI_FAILURE.match(lines[0]) is not None
    )


def _ci_outcome(
    ci: str, outcome: str, source: str, text: str, exit_code: int | None = None
) -> tuple[str, str]:
    """What a CI read's flag result stands for once its exit code is read.

    `exit_code` is the harness's structured code where it records one (Codex). Without it the code
    is read from Claude Code's `Exit code N` line; Codex's output carries no such line, so reading
    only the text would leave every Codex CI read with no result.
    """
    if ci and outcome == "failed" and "\t" not in text:
        # Usage and field lists can follow a flag error for many lines.
        first = _EXIT_CODE_RE.sub("", text, count=1).lstrip()[:_GH_ERROR_LINE_MAX].splitlines()
        if first and _GH_FLAG_ERROR.match(first[0]):
            return "not-recorded", ""
    if ci in ("pr_checks", "run_view") and outcome == "failed":
        # Only exit 1 is a failing check. 8 is pending, 2 a cancelled run and 4 a missing login,
        # and exit 1 also reports a pull request with no CI or a request that failed.
        if exit_code is not None:
            failure = exit_code == 1
        else:
            exited = _EXIT_CODE_RE.match(text)
            # Claude can report a run failure with only the tool error flag.
            # Compare as text since an exit code may contain thousands of digits.
            failure = exited[1].lstrip("0") == "1" if exited else ci == "run_view"
        if not failure or _gh_error_line(text):
            return "not-recorded", ""
    elif ci == "run_view" and outcome == "passed":
        # Exit 0 also means a run still in progress, so only its failure counts.
        return "not-recorded", ""
    return outcome, source


def _flag_result(flag: object, *, last: bool, all_and: bool, alone: bool) -> str:
    """What the call's error flag says about one check in it (review and
    verifier, 2026-09-24).

    The flag is the whole call's status. A pass through `&&` alone passes every
    check, and a pass otherwise speaks for the last segment. A failure speaks
    only for a call of one segment, after `cd`, assignments and wrappers are
    stripped, since any other stage may be the one that failed.
    """
    if not isinstance(flag, bool):
        return ""
    if flag:
        return "failed" if alone else ""
    return "passed" if last or all_and else ""


def _is_pytest(words: list[str]) -> bool:
    if not words:
        return False
    if os.path.basename(words[0]) in ("pytest", "py.test"):
        return True
    return bool(_PYTHON_RE.match(os.path.basename(words[0]))) and words[1:3] == ["-m", "pytest"]


def _chain_passes(
    call: _ShellCall, text: str, added: Mapping[int, dict[str, Any]], *, trailers: bool = True
) -> None:
    """Pass the checks `&&` joins ahead of a later check that is shown to have run.

    `&&` runs what follows only once what precedes it exits 0, so a check whose output's last line
    is its own runner's summary, passing or failing, proves every check chained ahead of it passed.
    That is the measured shape `ruff check . && ruff format --check . && mypy | tail -3` takes: the
    call's status is `tail`'s, so the earlier checks read "ran, result not recorded" although mypy's
    summary shows each of them exited 0 (2,848 runs on one session, 2026-10-28). The last line is
    the later check's only where `last_line_may_speak` allows it and no earlier check shares its
    runner, `_summary_for`'s two conditions, and never through `rtk`, whose output may be rewritten.
    """
    last = call.checks[-1] if call.checks else None
    if last is None or last not in added:
        return
    words, rtk = call.words[last]
    runner = _summary_runner(words)
    if (
        not runner
        or rtk
        or call.background(last)
        or call.negated(last)
        or call.unestablished(last)
        or not call.last_line_may_speak(last)
        or any(_summary_runner(call.words[index][0]) == runner for index in call.checks[:-1])
        or not _last_line_summary(words, _redacted(text), trailers=trailers)
    ):
        return
    joiners = call.joiners()
    for index in call.checks[:-1]:
        run = added.get(index)
        if (
            run is None
            or run["result"] != "not-recorded"
            or run["background"]
            or call.negated(index)
            or call.unestablished(index)
            or _cannot_fail(call.words[index][0])
            or not all(joiner == "&&" for joiner in joiners[index:last])
        ):
            continue
        run.update(result="passed", result_source="chain", result_reason="")


def _cannot_fail(words: list[str]) -> bool:
    """A check whose own arguments make it exit 0 (`ruff check --exit-zero`): `&&` proves nothing
    of it, since it lets what follows run whatever it found."""
    return _defeated_by_arguments(words) or _always_zero(words)


# Setup that cannot print, ahead of the first check (`_check_groups`). A summary-shaped line it
# printed would take the slot of a check that printed none (review, 2026-10-28: `echo OK;` and a
# health-check `curl` did), so only commands that print nothing by construction are admitted.
_QUIET_SETUP = frozenset({"mkdir", "touch", "cp", "mv", "rm", "rmdir", "chmod", "ln"})
_STDOUT_AWAY = frozenset({">", "1>", ">>", "1>>", "&>", "&>>"})


def _quiet_setup(call: _ShellCall, index: int) -> bool:
    part = call.parts[index]
    words = part.words
    if not words or (words[0] == "cd" and index not in call.printing_directories):
        return True
    if any(redirect.operator in _STDOUT_AWAY for redirect in part.redirects):
        return True
    if any(word in ("-v", "--verbose") for word in words[1:]):
        return False
    if words[0] in _QUIET_SETUP or (words[0] == "sed" and "-i" in words[1:]):
        return True
    # An agent's file edit: `python3 - <<'EOF' ... EOF`. Its script is not kept by the parser, so
    # the call's whole text must hold no print at all.
    return (
        bool(_PYTHON_RE.match(words[0]))
        and words[1:] == ["-"]
        and any(redirect.operator.startswith("<<") for redirect in part.redirects)
        and "print(" not in call.text
        and "stdout" not in call.text
    )


def _check_groups(call: _ShellCall) -> list[list[int]] | None:
    """The call's checks as `&&` groups, or None where its shape lets something else print.

    A group is checks joined by `&&` with nothing piped between them; after its last check only
    pipe filters may follow, then `;` (or a newline), `&&` or the end. Before the first check only
    setup that prints nothing may run (`_quiet_setup`): agents edit a file and test it in one call.
    After the first check a `cd` that prints nothing and an assignment may stand anywhere; any other
    command could print a line that reads as the next group's summary, so the call is not read.
    """
    if len(call.checks) < 2 or call.substituted:
        return None
    checks = set(call.checks)
    groups: list[list[int]] = []
    previous_joiner = ""
    previous_check = False
    first = min(checks)
    for index, part in enumerate(call.parts):
        if index < first:
            if not _quiet_setup(call, index):
                return None
            previous_joiner = part.joiner
            continue
        words = call.words[index][0]
        if index in checks:
            if (
                call.words[index][1]
                or call.background(index)
                or call.negated(index)
                or call.unestablished(index)
            ):
                return None
            if previous_check and previous_joiner == "&&" and groups:
                groups[-1].append(index)
            else:
                groups.append([index])
            previous_check = True
        elif (
            (previous_joiner == "|" and _pipe_filter(part))
            or not words
            or (words[0] == "cd" and index not in call.printing_directories)
        ):
            previous_check = False
        else:
            return None
        previous_joiner = ";" if part.joiner == "\n" else part.joiner
        if previous_joiner not in ("", ";", "&&", "|"):
            return None
    return groups if len(groups) > 1 else None


def _ordered_summaries(  # noqa: C901 - each early return is one way the lines can be ambiguous
    call: _ShellCall, text: str, added: Mapping[int, dict[str, Any]], *, trailers: bool = True
) -> None:
    """Results for `;`-separated checks, each from its own summary line, in order (owner,
    2026-10-28).

    Agents run `a | tail -2; b | tail -1; c && d | tail -1`, whose status is the last filter's and
    whose output is every block's tail in a row. Each group's last check takes the one summary line
    its own runner prints, and the checks `&&` joins ahead of it passed, as `_chain_passes` reads
    them. Read only when the lines are unambiguous: every group's last check has a runner, the lines
    any of the call's runners would print number exactly one per group, the k-th is group k's own,
    and the last ends the output. Anything else leaves every check as it was.
    """
    groups = _check_groups(call)
    if groups is None:
        return
    runners = [_summary_runner(call.words[group[-1]][0]) for group in groups]
    if not all(runners):
        return
    # A runner repeated inside a group makes its last line ambiguous, as `_chain_passes` refuses:
    # `pytest a && pytest b | tail -1` prints a's failure when a fails and b never runs.
    if any(
        _summary_runner(call.words[index][0]) == runner
        for group, runner in zip(groups, runners, strict=True)
        for index in group[:-1]
    ):
        return
    involved = {_summary_runner(call.words[index][0]) for index in call.checks} - {""}
    lines = [
        _ANSI_RE.sub("", line).rstrip()
        for line in (_without_trailer(_redacted(text)) if trailers else _redacted(text)).split("\n")
        if line.strip()
    ]
    trailing = _TRAILING_LINES.get(runners[-1])
    while trailing is not None and lines and trailing.match(lines[-1]):
        lines.pop()

    def summary_of(line: str, runner: str) -> str:
        passed, failed = _LAST_LINE_SUMMARIES[runner]
        if len(line) > _LAST_LINE_MAX:
            return ""
        return "failed" if failed.fullmatch(line) else "passed" if passed.fullmatch(line) else ""

    found = [
        at for at, line in enumerate(lines) if any(summary_of(line, runner) for runner in involved)
    ]
    if len(found) != len(groups) or not found or found[-1] != len(lines) - 1:
        return
    # Every group is read before any result is written, so a later group that does not match
    # leaves the earlier ones as they were too.
    updates: list[tuple[int, str, str]] = []
    start = 0
    for group, runner, at in zip(groups, runners, found, strict=True):
        last = group[-1]
        verdict = summary_of(lines[at], runner)
        block = lines[start : at + 1]
        start = at + 1
        if not verdict:
            return
        if verdict == "passed" and _pass_is_refused(runner, block, call.words[last][0]):
            verdict = ""
        updates.extend(
            (index, "passed", "chain")
            for index in group[:-1]
            if not _cannot_fail(call.words[index][0])
        )
        if verdict:
            updates.append((last, verdict, "summary"))
    for index, result, source in updates:
        run = added.get(index)
        if run is not None and run["result"] == "not-recorded":
            run.update(result=result, result_source=source, result_reason="")


def _title_words(
    words: list[str], raw: tuple[str, ...], *, results: recognition.Redactions, expanded: bool
) -> list[str]:
    pytest = _is_pytest(words)
    masked = redaction_words.mask_words(words, pytest=pytest, expanded=expanded, results=results)
    # A launcher option can look like a program once the prefix is gone.
    # Keep the raw mask on the unchanged suffix without undoing the inner mask.
    if words and len(raw) > len(words) and raw[-len(words) :] == tuple(words):
        outer = redaction_words.mask_words(
            list(raw), pytest=pytest, expanded=expanded, results=results
        )[-len(words) :]
        # A launcher flag like command -p can mask the program itself as a password.
        for i in range(1, len(words)):
            if masked[i] == words[i]:
                masked[i] = outer[i]
    return masked


def _check_line(
    words: list[str], raw: tuple[str, ...] = (), *, results: recognition.Redactions | None = None
) -> str:
    """The runner form and the rest of its own segment, masked, redacted, clipped.

    Its own segment only, never the rest of the shell line (owner, 2026-09-24).
    Each word is masked before the words are joined and re-quoted.
    """
    return _render_line(words, raw, results=results)


def _render_line(
    words: list[str],
    raw: tuple[str, ...] = (),
    *,
    opaque: bool = False,
    results: recognition.Redactions | None = None,
) -> str:
    results = results or recognition.Redactions()

    def joined(expanded: bool, results: recognition.Redactions) -> list[str]:
        masked = _title_words(words, raw, expanded=expanded, results=results)
        if opaque:
            masked = _hide_scripts(words, masked, expanded=expanded, results=results)
        return [shlex.quote(word) if re.search(r"\s", word) else word for word in masked]

    distinct = any("-" in word for word in words) or raw
    after = joined(True, results)
    before = joined(False, results) if distinct else after
    # The inner command, launcher and quoted scripts have all been read.
    # Without a new join their earlier renderings are identical.
    earlier = None
    if results.has_joins:
        old_after = joined(True, results.earlier)
        old_before = joined(False, results.earlier) if distinct else old_after
        earlier = (old_before, old_after)
    bounded = redaction_rows.redact_title(
        before, after, TOOL_REPORT_LINE_CHARS, results=results, earlier=earlier
    )
    return redaction_rows.safe_text(bounded, len(bounded), results=results)


# What a word holding whitespace is shown as when it is a script or argument list the masking
# cannot read word by word. It is never a part of the value: a half-shown secret is a leak.
_OPAQUE_WORD = "…"


# A word with no quote or backslash splits on these exactly as `shlex.split` does: it treats no
# other character as whitespace, not a vertical tab, NBSP or U+2028 (none of 200,000 random words
# differed). shlex builds each token a character at a time: 0.68 s for a 200,000-character token.
_SHELL_QUOTING = re.compile(r"['\"\\]")
_SHELL_BLANKS = re.compile(r"[ \t\r\n]+")
# A word holding a quote or a backslash and longer than this is shown as `_OPAQUE_WORD` without
# being parsed. A real one exists (a `gh pr create --body` of more than 4,096 characters), and its
# line loses the preview of its first characters that the 120-character clip would have left. That
# is the safe side.
_READABLE_QUOTED_MAX = 4096


def _readable_word(
    word: str, *, results: recognition.Redactions | None = None, expanded: bool = True
) -> bool:
    """Whether a word holding whitespace splits cleanly and masks to itself.

    A shell's `-c` script that the parser could not unwrap, or a quoted argument list with a
    named flag in it, would otherwise show the half of a value that masking one word at a time
    leaves behind.
    """
    if _SHELL_QUOTING.search(word) is None:
        pieces = [piece for piece in _SHELL_BLANKS.split(word) if piece]
    elif len(word) > _READABLE_QUOTED_MAX:
        return False
    else:
        try:
            pieces = shlex.split(word)
        except ValueError:
            return False
    return redaction_words.mask_words(pieces, expanded=expanded, results=results) == pieces


def _command_line(
    words: list[str], raw: tuple[str, ...] = (), *, results: recognition.Redactions | None = None
) -> str:
    """A tier 3 command's line: masked as a check's is, an unreadable quoted word hidden whole."""
    return _render_line(words, raw, opaque=True, results=results)


def _hide_scripts(
    words: list[str], masked: list[str], *, results: recognition.Redactions, expanded: bool
) -> list[str]:
    scripts = records.inline_script_words(words)
    return [
        scripts[at] + _OPAQUE_WORD
        if at in scripts
        else _OPAQUE_WORD
        if (re.search(r"\s", word) and not _readable_word(word, expanded=expanded, results=results))
        or (
            word != words[at]
            and re.search(r"\s", words[at])
            and not _readable_word(words[at], expanded=expanded, results=results)
        )
        else word
        for at, word in enumerate(masked)
    ]


# Scrubbed tails held across collections. A refresh re-reads every transcript and rebuilds its
# tally, so without this each call's tail compiled its value set again: `records._scrub_patterns`
# keeps 2 sets and Python's regex cache 512 patterns (six per set), and 95 distinct sets took
# 7.4 s per refresh. 4,096 tails of at most `TOOL_REPORT_TAIL_CHARS` characters is about 1 MB.
SCRUBBED_TAILS_MAX: Final = 4096


class _TailCache:
    """A bounded least-recently-used map from (output, masked values) to the scrubbed tail.

    Keyed by digests of both, so it holds no masked value: the key is a hash and the result is the
    text already published. The tail is a pure function of the two, so nothing can go stale.
    """

    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._lock = threading.Lock()
        self._held: OrderedDict[tuple[bytes, bytes], str] = OrderedDict()

    def __len__(self) -> int:
        with self._lock:
            return len(self._held)

    def __iter__(self) -> Iterator[tuple[bytes, bytes]]:
        with self._lock:
            return iter(list(self._held))

    def clear(self) -> None:
        with self._lock:
            self._held.clear()

    def get(self, key: tuple[bytes, bytes]) -> str | None:
        with self._lock:
            found = self._held.get(key)
            if found is not None:
                self._held.move_to_end(key)
            return found

    def put(self, key: tuple[bytes, bytes], tail: str) -> None:
        with self._lock:
            self._held[key] = tail
            self._held.move_to_end(key)
            while len(self._held) > self._limit:
                self._held.popitem(last=False)


_scrubbed_tails: Final = _TailCache(SCRUBBED_TAILS_MAX)


class _CallValues(set[str]):
    def __init__(self) -> None:
        super().__init__()
        self.earlier: set[str] = set()


def _scrubbed_tail(text: str, values: Iterable[str]) -> str:
    """The output tail with every value the call masked removed first:
    an echoed command repeats it, and the tail reaches the prompt row
    (review, 2026-09-27). Redaction then runs over the whole window, and the
    cut comes last (item 5). A scrub that could not finish leaves `TAIL_WITHHELD`.

    Held across collections by digest of the output and of the value set, so a changed set is
    scrubbed again and an unchanged one costs a hash, not a compile (`_scrubbed_tails`)."""
    aliases = sorted(set(values))
    earlier = (
        sorted(set(values.earlier))
        if isinstance(values, (redaction_words.EchoValues, _CallValues))
        else aliases
    )
    key = (
        hashlib.sha256(text.encode("utf-8", "surrogatepass")).digest(),
        hashlib.sha256(repr((aliases, earlier)).encode("utf-8", "surrogatepass")).digest(),
    )
    held = _scrubbed_tails.get(key)
    if held is not None:
        return held
    scrubbed = records.scrub(text, aliases)
    prior = scrubbed if earlier == aliases else records.scrub(text, earlier)
    tail = (
        redaction_output.redact_output(
            text, scrubbed.text, earlier=prior.text, tail_limit=TOOL_REPORT_TAIL_CHARS
        )[-TOOL_REPORT_TAIL_CHARS:]
        if scrubbed.complete and prior.complete
        else TAIL_WITHHELD
    )
    _scrubbed_tails.put(key, tail)
    return tail


def _call_tail(tails: dict[str, str], text: str, values: Iterable[str]) -> str:
    """`_scrubbed_tail` of one call's output, scrubbed once however many runs read it. Keyed by
    the text, because a check reads it with Claude Code's trailer removed and a command does not.
    """
    if text not in tails:
        tails[text] = _scrubbed_tail(text, values)
    return tails[text]


def _written_path(raw: object, cwd: str, session_dir: str = "") -> str | None:
    """A written path relative to the session's directory, or None outside it.

    A relative `raw` is placed where the tool ran it, the record's own `cwd`;
    the result is read from the directory the session began in, because a `cd`
    moves every later record's `cwd` and the documented path is the session's
    ([DEC-23](docs/design-reading-a-session.md#dec-23-a-claude-code-sessions-record-of-its-checks-may-show-the-work)
    item 5, DRC-4884). Reading it from `cwd` published a bare filename for a
    session that had changed folder, and gave two subagents' `src/main.py` one
    identity (DRC-4755). Without a session directory it reads from `cwd`.
    """
    base = os.path.normpath(session_dir or cwd) if session_dir or cwd else ""
    if (
        not isinstance(raw, str)
        or not raw.strip()
        or not base
        or (not os.path.isabs(raw) and not cwd)
    ):
        return None
    target = os.path.normpath(raw if os.path.isabs(raw) else os.path.join(cwd, raw))
    try:
        relative = os.path.relpath(target, base)
    except ValueError:
        return None
    if relative == os.curdir or relative.split(os.sep)[0] == os.pardir:
        return None
    return relative.replace(os.sep, "/")


# The commands that take a file away from where it was, for the press alone: the record a harness's
# "goal met" verdict is tested against. A file a command removes cannot be read back from the
# writes the facts carry, and no write is published for it.
_REMOVING_COMMANDS = {"rm": "deleted", "unlink": "deleted", "rmdir": "deleted", "mv": "moved"}
_GLOB_MARKS = ("*", "?", "[", "{")


def _removed_targets(words: list[str]) -> list[tuple[str, str]]:
    """The operands one segment deletes or moves away, each with `deleted` or `moved`.

    A `mv` removes its sources and not its destination, and one that names its destination with a
    flag (`-t`) is not read, because which operands are sources is then the shell's. A glob is a
    set of files this scan cannot name. `git rm` is not read either: a shipped source names the
    git program only in the one probe the invocation oracle in `test_git_status` permits.
    """
    if not words:
        return []
    head, rest = words[0], words[1:]
    kind = _REMOVING_COMMANDS.get(head)
    if kind is None:
        return []
    operands: list[str] = []
    options_end = False
    for word in rest:
        if not options_end and word == "--":
            options_end = True
        elif not options_end and word.startswith("-"):
            if head == "mv" and (word == "-t" or word.startswith("--target")):
                return []
        else:
            operands.append(word)
    if kind == "moved":
        operands = operands[:-1]
    return [
        (operand, kind)
        for operand in operands
        if _placeable(operand) and not any(mark in operand for mark in _GLOB_MARKS)
    ]


def _is_fixer(words: list[str]) -> bool:
    """A formatter or fixer run: a change that ages every pass (verifier,
    2026-09-24), whether or not it is also a check."""
    if not words:
        return False
    words = _runner_words(words)
    flags = {word.split("=", 1)[0] for word in words[1:]}
    if _FIX_FLAGS & flags:
        return True
    if flags & _RUNNER_FIX_FLAGS.get(words[0], frozenset()) and (
        words[0] != "storybook" or words[1:2] == ["test"]
    ):
        return True
    if (
        words[:2] in (["pnpm", "test:stories"], ["yarn", "test:stories"])
        or words[:3]
        in (
            ["npm", "run", "test:stories"],
            ["pnpm", "run", "test:stories"],
            ["yarn", "run", "test:stories"],
        )
    ) and flags & _RUNNER_FIX_FLAGS["storybook"]:
        return True
    if words[0] == "black" or words[:2] == ["ruff", "format"]:
        return "--check" not in flags
    return words[0] == "prettier" and "-w" in flags


class _ShellCall:
    """One Bash call, split into segments, with the facts every rule reads."""

    def __init__(
        self,
        at: float,
        cwd: str,
        tool_input: dict[str, Any],
        *,
        moved: bool = False,
        declared: project_scripts.Declarations | None = None,
    ) -> None:
        command = tool_input.get("command")
        self.at = at
        # The command as written, which `_quiet_setup` reads for a heredoc script's prints: the
        # parser keeps no heredoc body.
        self.text = command if isinstance(command, str) else ""
        self.all_background = tool_input.get("run_in_background") is True or moved
        # Unbalanced quoting is a syntax error, so the call is not run: nothing
        # of it is listed or published, and it still counts as a change, since
        # bash runs the complete lines before it (owner, 2026-09-25).
        self.unbalanced = False
        try:
            self.parts = list(_call_parts_once(command if isinstance(command, str) else ""))
        except Exception:  # noqa: BLE001 - any parser fault fails closed, as unbalanced does
            self.unbalanced, self.parts = True, []
        self.words: list[tuple[list[str], bool]] = [(p.words, p.rtk) for p in self.parts]
        self.printing_directories: set[int] = set()
        self._titles: dict[str, list[str]] = {}
        self.directories, self.placed = self._directories(cwd)
        self.meaningful = [
            i for i, (words, _rtk) in enumerate(self.words) if words and words[0] != "cd"
        ]
        # An environment variable a segment sets (`export PATH=x; pytest`) steers every later
        # segment, which its own words do not show. A runner's own variable steers the runners it
        # can reach, and only from an export or its own segment (`_segment_steering`).
        steered_from = next(
            (
                i
                for i, part in enumerate(self.parts)
                if _assigns_environment(part.assignments) or _assigns_environment(part.raw)
            ),
            len(self.parts),
        )
        self.steering = _segment_steering(self.parts)
        # A typed runner is held to what a declared one is: its own arguments and the variables
        # before it. The steering segment is itself refused, so `<`; a declared script reads `<=`
        # because it rechecks its own segment's words.
        candidates = [
            i
            for i in self.meaningful
            if not self.parts[i].over_limit
            and not self.parts[i].appends_args
            and not _assigns_environment(self.parts[i].assignments)
        ]
        self.checks = [
            i
            for i in candidates
            if _is_check(self.words[i][0])
            and i < steered_from
            and not _family_reaches(self.steering[i], self.words[i][0], self.parts[i].raw)
            and not _manager_steered(declared, self.words[i][0], self.parts[i].raw)
            and not _defeated_by_arguments(self.words[i][0])
            and not self._declared_body_refuses(
                declared, i, self.directories[i] if self.placed[i] else ""
            )
        ]
        # A declared script is a check, and still a change: its body is not run through this
        # reader, so it ages earlier passes as any command whose effects are not known does
        # (`changes`, `changes_later_in_call`). It is not in `changing_others`, which would stop
        # its own output from being read as the call's one check's.
        self.declared_checks = [
            i
            for i in candidates
            if i not in self.checks
            and i <= steered_from
            and self.placed[i]
            and _declared_check(
                declared,
                self.directories[i],
                self.words[i][0],
                self.parts[i].raw,
                self.steering[i],
            )
        ]
        # A command the reader listed is one too, and the page says it counted because they did.
        self.listed_checks = {
            i
            for i in candidates
            if i not in self.checks
            and i not in self.declared_checks
            and i <= steered_from
            and _listed_check(
                declared,
                self.words[i][0],
                self.parts[i].raw,
                self.directories[i] if self.placed[i] else "",
                self.steering[i],
            )
        }
        self.declared_checks = sorted([*self.declared_checks, *self.listed_checks])
        self.checks = sorted([*self.checks, *self.declared_checks])
        # A check's own redirection into a file is a recorded write by the call
        # (DRC-4709), each target read from the directory its segment ran in,
        # or the group's or wrapper's start for their own (review W3).
        self.redirect_writes = [
            (i, target, at)
            for i in self.checks
            for redirects, at in (
                (_without(self.parts[i].redirects, self.parts[i].outer), i),
                *(([r], at) for r, at in self.parts[i].outer),
            )
            for target in _file_targets(redirects)
        ]
        # Every value masking hides anywhere in the call, as the tail scrub
        # reads them (review W1). Deliberately not pytest-aware: the scrub keeps
        # the unconditional `-p` mask, so a shown `-p no:<plugin>` can still be
        # erased from an echoed output tail (it fails closed).
        self.redactions = recognition.Redactions()
        self.masked_values = _CallValues()
        for part in self.parts:
            aliases = redaction_words.masked_values(list(part.raw), results=self.redactions)
            self.masked_values.update(aliases, part.hidden_values)
            self.masked_values.earlier.update(aliases.earlier, part.hidden_values)
        self.masked = {
            piece
            for value in self.masked_values
            for piece in (value, *value.split())
            if len(piece) >= _SCRUB_MIN_CHARS
        }
        self.fixers = [i for i in self.meaningful if _is_fixer(self.words[i][0])]
        self.changing_others = [
            i for i in self.meaningful if i not in self.checks and not self._reads_only(i)
        ]
        # A changing substitution runs even in a check's own arguments or an
        # assignment-only segment (review, 2026-09-27; DRC-4724).
        self.substituted = [i for i, part in enumerate(self.parts) if part.hides_change]
        self.removals = [
            (i, target, kind)
            for i in self.meaningful
            for target, kind in _removed_targets(self.words[i][0])
        ]
        # `> build/output` alone truncates the file: no words, but a write. So does a `cd` that
        # carries one (`cd sub > out`): the directory shortcut that keeps a `cd` out of
        # `meaningful` is for the move, never for the file its redirection opens.
        self.substituted += [
            i
            for i, part in enumerate(self.parts)
            if (not part.words or part.words[0] == "cd") and _writes_a_file(part.redirects)
        ]

    def _declared_body_refuses(
        self, declared: project_scripts.Declarations | None, index: int, directory: str
    ) -> bool:
        """Whether a closed-list name is also a script the project declares, and that body is
        not a check. The list names the usual runner behind `pnpm test`; a project that declares
        its own `test` made it something else, so its body decides (`echo skipped`, `true` and a
        snapshot-updating run are not checks). Where nothing is declared or read, the list
        stands."""
        if declared is None or not directory or not declared.at(directory):
            return False
        words = self.words[index][0]
        if words[:1] in (["npm"], ["pnpm"], ["yarn"]) and words[1:2] == ["test"]:
            words = [words[0], "run", *words[1:]]
        steered = _steers_a_script(self.parts[index].raw, words, self.steering[index])
        invoked = None if steered else _script_invocation(words, deciding=True)
        if invoked is None:
            return False
        kind, names = invoked
        script = declared.kind(kind)
        if not any(name in script for name in names):
            return False
        return not all(_script_is_check(declared, kind, name) for name in names)

    def _reads_only(self, index: int) -> bool:
        part = self.parts[index]
        return (
            not part.over_limit
            and not part.hides_change
            and _reads_only(part.redirects, part.words)
        )

    def _directories(self, cwd: str) -> tuple[list[str], list[bool]]:
        """The directory each segment runs in, following the call's `cd`s, and
        whether it is known as a path.

        A `cd` the shell resolves at run time (`~`, `$VAR`, a substitution, no
        argument, `-`) and `pushd` or `popd` leave it unknown until a literal
        absolute `cd`, or the close of the group, places it again (review W2).
        The directory string still names the check, as it always did.
        """
        current, known, cdpath = cwd, bool(cwd), False
        found: list[str] = []
        placed: list[bool] = []
        entered: list[tuple[str, bool, bool]] = []
        conditions: list[tuple[str, bool, bool]] = []
        # Where each open loop body started: its `cd` runs again on the next turn, from where
        # the last one ended, and the loop may not run at all.
        loops: list[str] = []
        detached: tuple[str, bool, bool] | None = None
        for index, part in enumerate(self.parts):
            if detached is not None and not part.background:
                current, known, cdpath = detached
                detached = None
            if part.background and detached is None:
                detached = current, known, cdpath
            entered.extend([(current, known, cdpath)] * part.opens)
            current, known, cdpath = _conditional_directory(
                (current, known, cdpath), conditions, part.syntax
            )
            loops.extend([current] * part.syntax.count("do"))
            found.append(current)
            placed.append(known)
            words = part.words
            assigned = next((word[7:] for word in part.raw if word.startswith("CDPATH=")), None)
            if assigned is not None and (not words or words[:1] == ["export"]):
                cdpath = bool(assigned)
            piped = part.joiner == "|" or (index > 0 and self.parts[index - 1].joiner == "|")
            if words[:1] == ["cd"] and not piped:
                lookup = cdpath if assigned is None else bool(assigned)
                if "-" in words[1:] or (lookup and words[1:] and not os.path.isabs(words[-1])):
                    self.printing_directories.add(index)
                if lookup and words[1:] and not os.path.isabs(words[-1]):
                    known = False
                current, known = _changed_directory(current, known, words[1:])
                known = known and not (loops and not os.path.isabs(words[-1]))
            elif words[:1] in (["pushd"], ["popd"]):
                known = False
            for _ in range(part.closes):
                current, known, cdpath = entered.pop()
            known = _after_loops(loops, part.syntax.count("done"), current, known)
        return found, placed

    def written_path(self, target: str, at: int, cwd: str, session_dir: str = "") -> str | None:
        """A check's redirect target relative to the session's directory, or
        None where it is not published: outside it, decided by the shell,
        under an unknown directory, or holding a value the line masks."""
        if (
            not _placeable(target)
            or redaction_words.mask_words([target]) != [target]
            or any(value in target for value in self.masked)
            or (not os.path.isabs(target) and not self.placed[at])
        ):
            return None
        return _written_path(os.path.join(self.directories[at] or "/", target), cwd, session_dir)

    def _raw_prefixes(self) -> tuple[list[int], int, int]:
        """Where each segment's raw words start in the call's raw words in order, the first
        segment whose command is `eval` or a variable, and the count of raw words before the first
        that sets a variable pointing `gh` elsewhere (-1 when none). Built once per call, and
        holding positions instead of the words, so a call of thousands of polls costs a pass."""
        cached = self.__dict__.get("_raw_prefix")
        if cached is None:
            starts: list[int] = []
            first_decided = len(self.parts)
            first_environment = -1
            total = 0
            for at, part in enumerate(self.parts):
                starts.append(total)
                if first_decided == len(self.parts) and _decides_the_command(list(part.raw)):
                    first_decided = at
                if first_environment < 0:
                    found = next(
                        (
                            i
                            for i, word in enumerate(part.raw)
                            if ci_read.sets_poll_environment(word)
                        ),
                        None,
                    )
                    if found is not None:
                        first_environment = total + found
                total += len(part.raw)
            cached = self.__dict__["_raw_prefix"] = (starts, first_decided, first_environment)
        return cached

    def environment_set_before(self, index: int) -> bool:
        """Whether an earlier segment sets `GH_REPO`, `GH_HOST` or the enterprise token."""
        starts, _decided, first = self._raw_prefixes()
        return 0 <= first < starts[index]

    def directory_decided_before(self, index: int) -> bool:
        """Whether an earlier segment runs `eval` or a variable's value, so no directory the call
        names for this one can be relied on."""
        return self._raw_prefixes()[1] < index

    def joiners(self) -> list[str]:
        cached = self.__dict__.get("_joiners")
        if cached is None:
            cached = self.__dict__["_joiners"] = [part.joiner for part in self.parts]
        return cached

    def _forced_from(self) -> list[bool]:
        """Per segment, whether it or any later one forces the call's status to 0. One backward
        pass: asking each segment to rescan the ones after it was quadratic, a minute on a
        100,000-character command."""
        cached = self.__dict__.get("_forced")
        if cached is None:
            joiners = self.joiners()
            count = len(self.parts)
            cached = [False] * (count + 1)
            for j in range(count - 1, 0, -1):
                cached[j] = cached[j + 1] or (
                    joiners[j - 1] in ("||", ";", "\n") and _always_zero(self.parts[j].words)
                )
            self.__dict__["_forced"] = cached
        return cached

    def output_attributable(self) -> bool:
        """A read-only command may print its own summary; only pipe filters
        preserve the check's output provenance (DRC-4733)."""
        if len(self.checks) != 1 or self.changing_others or self.substituted:
            return False
        check = self.checks[0]
        return all(
            i == check
            or (i < check and not words)
            or (
                i < check
                and words[0] == "cd"
                and i not in self.printing_directories
                and all(_placeable(word) for word in words[1:])
            )
            or (
                i > check
                and all(part.joiner == "|" for part in self.parts[check:i])
                and _pipe_filter(self.parts[i])
                and self._reads_only(i)
            )
            for i, (words, _rtk) in enumerate(self.words)
        )

    def last_line_may_speak(self, index: int) -> bool:
        """Whether the last line of the output can be this check's own summary: it is the last
        check, nothing follows it but pipe filters, and no substitution may have printed.
        Setup commands before it may print freely, because only the last line is read.
        """
        if not self.checks or index != self.checks[-1] or self.substituted:
            return False
        return all(
            all(part.joiner == "|" for part in self.parts[index:i])
            and _pipe_filter(self.parts[i])
            and self._reads_only(i)
            for i in range(index + 1, len(self.words))
        )

    def unattributed_reason(self, index: int) -> str:
        """The rule that keeps this check's output from speaking for it, as a
        token in `CHECK_NOT_RECORDED_REASONS`. Read in the order a reader meets
        them: several checks, then a directory the shell places at run time, then
        a pipe, and last any other command that may print beside the check."""
        if len(self.checks) != 1:
            return "several_checks"
        for words, _rtk in self.words[:index]:
            if words[:1] == ["cd"] and not all(_placeable(word) for word in words[1:]):
                return "directory_not_placeable"
        if any(part.joiner == "|" for part in self.parts):
            return "piped_beside_other_commands"
        return "printed_beside_other_commands"

    def background(self, index: int) -> bool:
        return self.all_background or self.parts[index].background

    def negated(self, index: int) -> bool:
        """Whether `!` inverts the segment's exit status. A negated check has no recorded
        result: the flag and the summary no longer say whether the code is sound."""
        if "!" in self.parts[index].syntax:
            return True
        first = self.__dict__.get("_first_negating")
        if first is None:
            first = self.__dict__["_first_negating"] = next(
                (at for at, part in enumerate(self.parts) if self._negates_group(part)),
                len(self.parts),
            )
        return first < index

    @staticmethod
    def _negates_group(part: _Part) -> bool:
        """Whether `!` on this part governs a group it opens, so the parts after it are inside
        the negation. Where the group ends is not tracked: reading the rest of the call as
        negated errs toward "not recorded", which is the safe answer."""
        syntax = part.syntax
        if "!" not in syntax:
            return False
        if part.opens > part.closes:
            return True
        bang = syntax.index("!")
        return part.words[:1] == ["for"] or any(
            word in syntax[bang + 1 :] for word in ("{", "if", "while", "until")
        )

    def unestablished(self, index: int) -> bool:
        """Whether a `||` before the segment leaves its execution unknown."""
        first = self.__dict__.get("_first_or")
        if first is None:
            joiners = self.joiners()
            first = self.__dict__["_first_or"] = (
                joiners.index("||") if "||" in joiners else len(joiners)
            )
        return first < index

    def title_ordinal(self, title: str, identity: str) -> int:
        """Which of this call's segments of the same line, in different places, this one is.

        Two directories running one line (`cd a && pytest -q; cd b && pytest -q`) are two
        facts with one title, record and time, and so one fact id. The first of a title is 0 and
        a segment that merges with an earlier one by identity shares its number, so a call with
        no repeated line keeps the id it had.
        """
        seen = self._titles.setdefault(title, [])
        if identity not in seen:
            seen.append(identity)
        return seen.index(identity)

    def status_masked(self, index: int) -> bool:
        """Whether a later segment forces the call's exit status to 0 (`|| true`, `; true`,
        `; exit 0`), so the status no longer says whether this segment failed."""
        return self._forced_from()[index + 1]

    def changes(self) -> bool:
        """Whether any segment may change files without a recorded write."""
        return bool(
            self.unbalanced
            or self.fixers
            or self.changing_others
            or self.declared_checks
            or self.substituted
        )

    def background_checks(self) -> tuple[int, list[tuple[ci_read.Poll, str]]]:
        """Bind polls at listing time, when all created pull requests are known."""
        tests = 0
        polls = []
        for i in self.meaningful:
            if not self.background(i):
                continue
            if i in self.checks:
                tests += 1
            elif self._reads_only(i) and (poll := self.poll(i)[1]) is not None:
                polls.append((poll, self.poll_directory(i)))
        return tests, polls

    def poll(self, index: int) -> tuple[str, ci_read.Poll | None]:
        return ci_read.recorded_poll(
            self.words[index][0],
            self.parts[index].raw,
            earlier_sets_environment=self.environment_set_before(index),
        )

    def poll_directory(self, index: int) -> str:
        return (
            self.directories[index]
            if self.placed[index] and not self.directory_decided_before(index)
            else ""
        )

    def launches(self) -> int:
        """Background launches: the call, or each `&`-ended list in it."""
        return 1 if self.all_background else sum(part.launches for part in self.parts)


class _CiBinding:
    """What a recorded CI poll is checked against: the folder's remote and the session's records.

    A poll counts only when it reads the session's own repository and, where it names one, a pull
    request or branch the session is bound to
    ([DEC-29](docs/design-reading-a-session.md#amended-2026-10-28-owner-a-ci-poll-counts-only-when-it-reads-the-sessions-own-pull-request)).
    Both reads are lazy, so only a poll or a creation with a repository to check can request a
    remote, and only a poll reads the session records. Without a remote no poll binds.
    """

    def __init__(
        self,
        config: RuntimeConfig,
        transcript_path: str,
        goal_texts: Iterable[str] = (),
        remotes: git_status.StampCache | None = None,
        *,
        claude_records: bool = True,
    ) -> None:
        self._config = config
        self._transcript_path = transcript_path
        self._shared = remotes
        self.goal_texts = tuple(text for text in goal_texts if text)
        self._remotes: dict[str, tuple[str, str]] = {}
        self._frozen_remotes: dict[str, tuple[str, str]] | None = None
        # `ci_read.scan_records` reads Claude Code's `pr-link` rows and `gitOperation` results. A
        # Codex rollout writes neither, so a Codex poll binds through the goal's own link alone.
        self._records: tuple[tuple[tuple[str, int], ...], tuple[str, ...]] | None = (
            None if claude_records else ((), ())
        )

    @classmethod
    def frozen(
        cls,
        config: RuntimeConfig,
        goal_texts: tuple[str, ...],
        recorded: tuple[tuple[tuple[str, int], ...], tuple[str, ...]],
        remotes: Mapping[str, tuple[str, str]],
    ) -> _CiBinding:
        """An independently owned binding with no lazy source or probe fallback."""
        binding = cls(config, "", goal_texts, claude_records=False)
        binding._records = recorded
        binding._frozen_remotes = dict(remotes)
        return binding

    def _remote(self, cwd: str) -> tuple[str, str]:
        if self._frozen_remotes is not None:
            return self._frozen_remotes.get(cwd, ("", ""))
        if cwd not in self._remotes:
            self._remotes[cwd] = ci_read.folder_remote(self._config, cwd, self._shared)
        return self._remotes[cwd]

    def _same_checkout(self, cwd: str, session_dir: str, remote: tuple[str, str]) -> bool:
        """Whether a poll run in `cwd` reads the session's repository where it names none.

        The call's own directory is the session folder, or a checkout of the same remote (a
        worktree or subdirectory). Another clone, or a directory that cannot be placed (empty),
        reads some other repository.
        """
        if not cwd:
            return False
        if os.path.normpath(cwd) == os.path.normpath(session_dir):
            return True
        there = self._remote(cwd)
        return there[1] != "" and (there[0].lower(), there[1].lower()) == (
            remote[0].lower(),
            remote[1].lower(),
        )

    def bound(
        self,
        poll: ci_read.Poll,
        cwd: str,
        session_dir: str,
        created: Iterable[tuple[str, int]],
    ) -> bool:
        """Whether the poll reads the session folder's own repository and pull request.

        The repository is always the session folder's `origin`. A poll that names one is decided
        by it alone, wherever the call ran; one that names none reads the call's directory, which
        must be the session folder or a checkout of the same remote. Git runs only in the session
        folder and in a directory a poll was placed in.
        """
        if not self._config.git_probe_enabled or not session_dir:
            return False
        remote = self._remote(session_dir)
        if not poll.repository and not self._same_checkout(cwd, session_dir, remote):
            return False
        if self._records is None:
            self._records = ci_read.scan_records(self._config, self._transcript_path)
        links, pushes = self._records
        return ci_read.poll_bound(poll, remote, self.goal_texts, (*links, *created), pushes)


class _Edges(NamedTuple):
    """What the shared tally reads differently on each harness whose record lists its commands.

    The tally is harness-shaped only here. Claude Code's trailer lines, its PreToolUse rewrite, its
    structured `gitOperation` record and its background-launch pairing are Claude Code's own and
    are never read on another harness's record, where the same words are the program's.
    """

    harness: str
    # The name a source line gives the harness and its shell tool.
    who: str
    shell: str
    # The tool names whose `file_path` a write is read from.
    write_tools: frozenset[str]
    # Whether Claude Code's trailer lines end a shell result.
    trailers: bool
    # Whether a result's `gitOperation` record is read (a created pull request, a push).
    git_operation: bool
    # Whether a background launch is recorded and paired with its completion.
    launches: bool


_CLAUDE_EDGES = _Edges("claude", "Claude", "Bash call", _WRITE_TOOLS, True, True, True)
# Codex's patch tool, as the Codex adapter names a `FileChange` it yields.
CODEX_PATCH_TOOL = "apply_patch"
# A Codex call whose effect on files Compass does not read: it ages every earlier pass.
CODEX_UNREAD_TOOL = "codex unread call"
_CODEX_EDGES = _Edges(
    "codex", "Codex", "command", frozenset({CODEX_PATCH_TOOL}), False, False, False
)


class ToolReportLimitError(ValueError):
    """A complete canonical listing cannot fit its caller's finite allowance."""

    def __init__(self, eligible: int, limit: int) -> None:
        super().__init__("complete canonical projection exceeds its allowance")
        self.eligible = eligible
        self.limit = limit


class _Listing(NamedTuple):
    """What `_ToolReportTally.listing` chose: the rows a page lists, and every check, file and
    launch's first time, which fixes its position whether or not the listing keeps it."""

    listed: list[dict[str, Any]]
    counted: dict[str, float]
    ambiguous: frozenset[str] = frozenset()


def _assemble_entries(
    harness: str, sid: str, index: Any, listing: _Listing
) -> list[dict[str, Any]]:
    """The published rows of a listing. Apart from `listing` so that a cached read, which holds no
    tally, still takes the page's current message index."""
    positions = (
        entry_numbers.tool_positions(index, listing.counted.items()) if index is not None else {}
    )
    return [
        {
            **{k: v for k, v in row.items() if k not in {"rank", "_key", "_first_at"}},
            "harness": harness,
            "sid": sid,
            # The check's own identity, directory included, hashed as the source does. The page
            # matches a failed run to a later pass by it; the command line alone would let a
            # pass of `pytest -q` in one directory hide a failure of it in another.
            **(
                {"check_id": _semantic_id("check", row["_key"].removeprefix("check:"))}
                if row["_key"].startswith("check:")
                else {}
            ),
            **(
                {"ordinal": position[0], "ordinal_sub": position[1]}
                if row["_key"] not in listing.ambiguous
                and (position := positions.get(row["_key"])) is not None
                else {}
            ),
        }
        for row in listing.listed
    ]


class _ToolReportTally:
    """The full scan of one transcript's calls, and the entries chosen from it."""

    def __init__(
        self,
        results: dict[str, _Result],
        session_dir: str,
        declared: project_scripts.Declarations | None = None,
        ci_binding: _CiBinding | None = None,
        edges: _Edges = _CLAUDE_EDGES,
    ) -> None:
        self.results = results
        self.edges = edges
        self.compass_calls: frozenset[str] = frozenset()
        # Without one nothing a CI poll names can be bound, so no poll counts.
        self._stream = ""
        self._first_source: dict[str, tuple[str, int]] = {}
        self._background_polls: list[tuple[ci_read.Poll, str]] = []
        self._background_tests = 0
        self._recorded_writes: list[tuple[float, str]] = []
        self.ci_binding = ci_binding
        # The project's own check scripts, as the commit the session began on held them.
        self.declared = declared
        # Where a written path is read from: not a record's `cwd`, which a `cd` moves.
        self.session_dir = session_dir
        self.runs: dict[str, list[dict[str, Any]]] = {}
        # Tier 2 CI reads and tier 3 commands, by identity: separate from `runs` so a command is
        # never counted, merged or ranked as a check.
        self.commands: dict[str, list[dict[str, Any]]] = {}
        self._reversals: dict[str, tuple[float, str]] = {}
        self.launches: dict[str, dict[str, Any]] = {}
        self.last_turn_floor = 0.0
        self.completed_launch_calls: dict[str, float] = {}
        self.explicit_background_calls: set[str] = set()
        self._hash_identities = False
        self._last_added_runs: list[tuple[str, dict[str, Any]]] = []
        # Replay asks for entries after every call of its window. A write or changing command can
        # age every pass, so it empties the whole private, bounded candidate cache. A new check
        # changes its own history and may cover or release another's failure, so each check entry
        # is kept with what it was built from (`_entry_sources`) and rebuilt when that differs.
        # Why, and what was rejected:
        # [the incremental listing](docs/design-reading-a-session.md#what-the-incremental-listing-decided-2026-11-02)  # noqa: E501
        self._entry_cache: dict[str, dict[str, Any]] = {}
        self._entry_sources: dict[str, tuple[tuple[str, int], ...]] = {}
        # Each history's length and its latest run when last asked, by `_entry_cache`'s keys.
        self._latest_at: dict[str, tuple[int, int]] = {}
        self.writes: dict[str, dict[str, Any]] = {}
        # Pull requests Claude Code recorded as created, by repository and number, and the skills
        # a Skill call launched, by name. The first of each is kept: it is when the work was done.
        self.prs: dict[str, dict[str, Any]] = {}
        self.helpers: list[dict[str, Any]] = []
        self.skills: dict[str, dict[str, Any]] = {}
        # The latest delete or move away of each path, for the press alone (`removals`).
        self.removed: dict[str, dict[str, Any]] = {}
        # Every value any shell call masked, oldest first, for the press's explanation scrub.
        # A dict keeps the order a set loses, so the cap can drop the oldest.
        self.masked_values: dict[str, None] = {}
        self.masked_values_partial = False
        self.masked_mass = 0
        # (time, call id) of every recorded write and fixer run. A pass is aged
        # by one from another call at or after its own time, since recorded
        # time cannot order two calls that share it (DRC-4709); its own call is
        # ordered by segment instead (`fixes`, `changes_later_in_call`), which
        # is what keeps `black . && pytest` current.
        self.write_calls: list[tuple[float, str]] = []
        # Codex alone: when each call ended, by call id. A change is dated by its end there and a
        # check by its start, so a change still running when a pass began ages it (`_changed_at`).
        self.change_ends: Mapping[str, float] = {}
        self._newest_writes: tuple[int, tuple[tuple[float, str], ...]] = (0, ())
        # Order of the shell calls that ran, and which of them may change files,
        # for the press alone (`changed_after`); layer 1's fields are untouched.
        self.shell_seq = 0
        self.changing_seqs: list[int] = []
        # The reads-from horizon (`_tally_of`): a pass called before it may
        # lack a complete read of later work; no change is established by it.
        self.reads_from: float | None = None
        self.named_unread = False
        self.parent_failed = False
        self.orphan_unread = False
        self.scan: dict[str, Any] = {
            "last_changing_command_at": None,
            **({"reader_checks_written": True} if declared and declared.listed_written else {}),
            **dict.fromkeys(
                (
                    "shell_calls", "check_runs", "distinct_checks", "other_commands",
                    "read_only_commands", "background", "background_checks", "unknown_flags",
                    "written_paths", "outside_paths", "write_attempts", "not_run",
                    "failed", "passed", "not_recorded",
                    "listed", "more", "subagent_transcripts", "subagent_transcripts_unread",
                    "pull_requests", "skills_used",
                    "commands", "command_passed", "command_failed", "command_not_recorded",
                    "ci_passed", "ci_failed", "ci_not_recorded",
                ),
                0,
            ),
        }  # fmt: skip

    def _remember_source(self, key: str, call_id: str, *, confirmed: bool = False) -> None:
        # A pending write or PR has no slot. At equal times its first
        # successful result must follow everything already numbered.
        position = 0
        if isinstance(self.results, _CheckResults):
            kind = "tool_result" if confirmed else "tool_use"
            position = self.results.order.get((self._stream, call_id, kind), 0)
        source = (self._stream, position)
        first = self._first_source.setdefault(key, source)
        if first[0] == self._stream and position < first[1]:
            self._first_source[key] = source

    def add(
        self,
        at: float,
        cwd: str,
        call_id: str,
        name: str,
        tool_input: dict[str, Any],
        worker: str = "",
    ) -> None:
        # The merged call carries stream identity for launch pairing, while
        # published checks retain their existing generic worker label.
        self._stream = stream = worker
        worker = SUBAGENT_WORKER if worker else ""
        self._last_added_runs.clear()
        changes_before = (len(self.write_calls), len(self.changing_seqs))
        if name in self.edges.write_tools:
            self._add_write(at, cwd, call_id, name, tool_input, worker)
        elif name == CODEX_UNREAD_TOOL and self.edges is _CODEX_EDGES:
            self._add_unread(at, call_id)
        elif name == "Bash":
            self._add_shell(at, cwd, call_id, tool_input, worker, stream)
            self._add_pull_request(at, call_id, worker)
        elif name == "Skill":
            self._add_skill(at, call_id, tool_input, worker)
        elif name in {"Agent", "Task", "Monitor"} and tool_input.get("run_in_background") is True:
            found = self.results.get(_launch_record_id(call_id, stream or "parent"))
            if found is None or found.block.get("is_error") is not True:
                self._add_launch(at, call_id, name, 1, worker, stream)
        if changes_before != (len(self.write_calls), len(self.changing_seqs)):
            self._entry_cache.clear()

    def _add_unread(self, at: float, call_id: str) -> None:
        """A call whose effect on files is not read: it ages every earlier pass, publishing nothing.

        The ruling's Pi rule, applied to Codex: guessing that an unknown tool only reads is what
        would produce a false `consistent`.
        [amendment](docs/design-reading-a-session.md#amended-2026-10-30-owner-dec-23-applied-to-codex)
        """
        self.scan["unread_calls"] = self.scan.get("unread_calls", 0) + 1
        self.write_calls.append((self._changed_at(at, call_id), call_id))
        self.shell_seq += 1
        self.changing_seqs.append(self.shell_seq)
        self._note_change(at, call_id)

    def _changed_at(self, at: float, call_id: str) -> float:
        """When a call's change is dated: its start on Claude Code, and its end on Codex.

        Codex writes a call only once it ends, and two of its calls can overlap: a `sed -i` begun a
        second before a pass and ended twenty after it changed files the pass ran against, which its
        start alone would order before the pass. Dating a change by its start and a check by its end
        would trade that for the opposite error, a change made while the check ran read as earlier.
        """
        return self.change_ends.get(call_id, at) if self.edges is _CODEX_EDGES else at

    def _note_change(self, at: float, call_id: str) -> None:
        changed = self._changed_at(at, call_id)
        previous = self.scan["last_changing_command_at"]
        # Codex's calls are ordered by start, so a later one may have ended first.
        if self.edges is _CODEX_EDGES and previous is not None:
            changed = max(previous, changed)
        self.scan["last_changing_command_at"] = changed

    def _add_pull_request(self, at: float, call_id: str, worker: str) -> None:
        """A pull request Claude Code says a ran Bash call created.

        Read from the result's structured `gitOperation.pr` alone, never the command or its output.
        """
        found = self.results.get(call_id)
        if (
            not self.edges.git_operation
            or found is None
            or found.block.get("is_error") is True
            or found.meta is None
        ):
            return
        operation = found.meta.get("gitOperation")
        pr = operation.get("pr") if isinstance(operation, dict) else None
        if not isinstance(pr, dict):
            return
        url = pr.get("url")
        matched = _PR_URL_RE.fullmatch(url) if isinstance(url, str) else None
        if (
            matched is None
            or pr.get("action") != "created"
            or pr.get("number") != int(matched["number"])
            # `.` and `..` are path steps, not names: nothing is built from them.
            or any(set(part) == {"."} for part in matched["repo"].split("/"))
        ):
            return
        key = f"{matched['repo']}#{matched['number']}"
        self._remember_source(f"pr:{key}", call_id, confirmed=True)
        self.prs.setdefault(
            key,
            {
                "at": found.at if found.at is not None else at,
                "record_id": call_id,
                "title": key,
                "repository": matched["repo"],
                "number": int(matched["number"]),
                "url": f"https://github.com/{matched['repo']}/pull/{matched['number']}",
                "worker": worker,
            },
        )

    def _add_skill(self, at: float, call_id: str, tool_input: dict[str, Any], worker: str) -> None:
        """A skill a Skill call launched: its name, never its arguments."""
        found = self.results.get(call_id)
        name = tool_input.get("skill")
        if (
            found is None
            or found.block.get("is_error") is True
            or not isinstance(name, str)
            or _SKILL_NAME_RE.fullmatch(name) is None
        ):
            return
        self._remember_source(f"skill:{name}", call_id, confirmed=True)
        self.skills.setdefault(
            name, {"at": at, "record_id": call_id, "title": name, "worker": worker}
        )

    def _add_launch(
        self,
        at: float,
        call_id: str,
        tool: str,
        count: int,
        worker: str,
        stream: str,
        *,
        explicit_background: bool = False,
    ) -> None:
        raw_id = call_id
        call_id = _launch_record_id(call_id, stream)
        if explicit_background:
            self.explicit_background_calls.add(call_id)
        completed = self.completed_launch_calls.get(call_id)
        if count != 1 or (completed is not None and completed < at):
            completed = None
        self._remember_source(f"launch:{call_id}", raw_id)
        self.launches[call_id] = {
            "kind": "background_launch",
            "subject": "launch",
            "at": at,
            "record_id": call_id,
            "title": f"Background {tool} work launched",
            "source": f"Claude {tool} call",
            "count": count,
            "completed_at": completed,
            "last_activity_at": completed or at,
            "activity_seen": False,
            **({"worker_kind": worker} if worker else {}),
        }

    def _add_write(
        self,
        at: float,
        cwd: str,
        call_id: str,
        name: str,
        tool_input: dict[str, Any],
        worker: str,
    ) -> None:
        found = self.results.get(call_id)
        if found is None or found.block.get("is_error") is True:
            # Not established as written (review, 2026-09-24): an attempt.
            self.scan["write_attempts"] += 1
            return
        removed = tool_input.get("removed")
        if name == CODEX_PATCH_TOOL and removed in ("deleted", "moved"):
            # A patch that took a file away changed the work tree: it ages every earlier pass, and
            # is kept for the press's removals alone, never published as written.
            self.write_calls.append((self._changed_at(at, call_id), call_id))
            path = _written_path(tool_input.get("file_path"), cwd, self.session_dir)
            if path is not None:
                self.removed[path] = {"at": at, "record_id": call_id, "kind": removed}
            return
        # A written file ages every earlier pass wherever it is. Only the path is
        # read: never `content`, `old_string`, `new_string` or `edits`.
        self._record_write(
            at,
            call_id,
            name,
            _written_path(
                tool_input.get("file_path") or tool_input.get("notebook_path"),
                cwd,
                self.session_dir,
            ),
            worker,
        )

    def _record_write(
        self, at: float, call_id: str, tool: str, path: str | None, worker: str
    ) -> None:
        changed = self._changed_at(at, call_id)
        self.write_calls.append((changed, call_id))
        # Only the two newest distinct calls matter: a check excludes its own call.
        newest = {cid: end for end, cid in self._recorded_writes}
        newest[call_id] = max(changed, newest.get(call_id, changed))
        self._recorded_writes = sorted(((end, cid) for cid, end in newest.items()), reverse=True)[
            :2
        ]
        if path is None:
            self.scan["outside_paths"] += 1
            return
        self._remember_source(f"write:{path}", call_id, confirmed=tool != "Bash")
        previous = self.writes.get(path)
        self.writes[path] = {
            "at": at,
            "record_id": call_id,
            "tool": tool,
            "worker": worker,
            # The first write of this path, which is where its fixed position sits: the entry is the
            # latest write, so its own time moves each time the file is written again.
            "first_at": min(previous["first_at"], at) if previous else at,
        }

    def _add_shell(
        self,
        at: float,
        cwd: str,
        call_id: str,
        tool_input: dict[str, Any],
        worker: str,
        stream: str,
    ) -> None:
        found = self.results.get(call_id)
        result = found.block if found is not None else None
        text = _tool_result_text(result) if result is not None else ""
        launch_found = self.results.get(_launch_record_id(call_id, stream or "parent"))
        launch_result = launch_found.block if launch_found is not None else None
        launch_text = _tool_result_text(launch_result) if launch_result is not None else ""
        launch_call = _ShellCall(
            at,
            cwd,
            tool_input,
            moved=self.edges.launches and bool(_MOVED_TO_BACKGROUND_RE.match(launch_text)),
            declared=self.declared,
        )
        launched = not (
            launch_result is not None
            and launch_result.get("is_error") is True
            and not self._exited(launch_found, launch_text)
        )
        if launched and not launch_call.unbalanced and (count := launch_call.launches()):
            self.scan["background"] += count
            tests, polls = launch_call.background_checks()
            self._background_tests += tests
            self._background_polls.extend(polls)
            if self.edges.launches:
                # Paired with its completion from Claude Code's own notifications, which no other
                # harness writes: elsewhere a launch is counted and never listed as unpaired work.
                self._add_launch(
                    at,
                    call_id,
                    "Bash",
                    count,
                    worker,
                    stream,
                    explicit_background=tool_input.get("run_in_background") is True,
                )
        if result is not None and result.get("is_error") is True and not self._exited(found, text):
            # V3: the call never ran, so it is no run and supersedes nothing.
            self.scan["not_run"] += 1
            return
        call = (
            launch_call
            if launch_found is found
            else _ShellCall(
                at,
                cwd,
                tool_input,
                moved=self.edges.launches and bool(_MOVED_TO_BACKGROUND_RE.match(text)),
                declared=self.declared,
            )
        )
        self.shell_seq += 1
        self._keep_masked_values(call.masked_values)
        changes = call.changes() and (bool(stream) or call_id not in self.compass_calls)
        # On Codex every call that may change files is dated as a change, fixer or not, since a
        # call's order by start cannot place one that overlapped a pass (`_changed_at`).
        dated = changes and self.edges is _CODEX_EDGES
        if changes:
            self.changing_seqs.append(self.shell_seq)
            self._note_change(at, call_id)
        if dated:
            self.write_calls.append((self._changed_at(at, call_id), call_id))
        if call.unbalanced:
            self.scan["not_run"] += 1
            return
        self.scan["shell_calls"] += 1
        if call.fixers and not dated:
            self.write_calls.append((at, call_id))
        self._record_removals(call, at, cwd, call_id, text, result)
        for _index, target, start in call.redirect_writes:
            # Owner, 2026-09-27: published only inside the working directory;
            # a target outside it, or one the shell decides, counts as outside.
            self._record_write(
                at, call_id, "Bash", call.written_path(target, start, cwd, self.session_dir), worker
            )
        foreground = [i for i in call.meaningful if not call.background(i)]
        if foreground and not [i for i in call.checks if i in foreground]:
            self.scan["other_commands"] += 1
            self.scan["read_only_commands"] += not changes
        result_at = found.at if found is not None else None
        # The tail is the whole call's output, so its checks and commands share one scrub of it:
        # once per check multiplied a heavy set's compile and scan by the checks in the call.
        tails: dict[str, str] = {}
        self._add_runs(call, call_id, result, text, result_at, worker, tails)
        self._add_commands(call, call_id, result, text, result_at, worker, tails)

    @staticmethod
    def _exited(found: _Result | None, text: str) -> bool:
        """Whether an error-flagged result is a command that ran and exited nonzero, rather than a
        call that never ran: a structured exit code says so, and on Claude Code its text does."""
        return (found is not None and found.exit_code is not None) or bool(_EXITED_RE.match(text))

    def _record_removals(
        self,
        call: _ShellCall,
        at: float,
        cwd: str,
        call_id: str,
        text: str,
        result: dict[str, Any] | None,
    ) -> None:
        """Each path a segment that ran deleted or moved away.

        A call's error flag is its last command's, so an `ls` of the folder just removed marks a
        call whose `rm` worked. The command's own failure is what shows it did not remove: a line
        of the output that begins with its name.
        """
        errored = result is not None and result.get("is_error") is True
        for index, target, kind in call.removals:
            head = call.words[index][0][0]
            if (
                call.background(index)
                or call.unestablished(index)
                or (errored and re.search(rf"(?m)^(?:{re.escape(head)}|fatal|error): ", text))
            ):
                continue
            path = call.written_path(target, index, cwd, self.session_dir)
            if path is not None:
                self.removed[path] = {"at": at, "record_id": call_id, "kind": kind}

    def removals(self) -> tuple[tuple[str, float, str], ...]:
        """(path, time, `deleted` or `moved`) of the latest removal of each path."""
        return tuple(
            sorted(
                ((path, float(row["at"]), str(row["kind"])) for path, row in self.removed.items()),
                key=lambda row: (row[1], row[0]),
            )
        )

    def _add_runs(
        self,
        call: _ShellCall,
        call_id: str,
        result: dict[str, Any] | None,
        text: str,
        result_at: float | None,
        worker: str,
        tails: dict[str, str],
    ) -> None:
        flag = result.get("is_error") if result is not None else None
        # Redaction runs over the whole read window before the tail is cut (item 5).
        text = _without_trailer(text) if result is not None and self.edges.trailers else text
        tail = _redacted(text)[-TOOL_REPORT_TAIL_CHARS:]
        all_and = all(joiner == "&&" for joiner in call.joiners()[:-1])
        found = self.results.get(call_id)
        status_unknown = found is not None and found.status_unknown
        # V8: output speaks for a check only when it is the call's one check,
        # background ones counted, and nothing else in the call may print.
        attributable = call.output_attributable()
        added: dict[int, dict[str, Any]] = {}
        for index in call.checks:
            words, rtk = call.words[index]
            background = call.background(index)
            reason, flag_result = "", ""
            if background:
                outcome, source = "not-recorded", ""
            else:
                self.scan["check_runs"] += 1
                if (
                    result is None
                    or status_unknown
                    or call.unestablished(index)
                    or call.negated(index)
                ):
                    outcome, source = "not-recorded", ""
                else:
                    flag_result = _flag_result(
                        flag,
                        last=index == len(call.parts) - 1,
                        all_and=all_and,
                        alone=len(call.meaningful) == 1,
                    )
                    outcome, source = self._outcome(
                        tail,
                        rtk=rtk,
                        attributable=attributable,
                        flag_result=flag_result,
                        summary=_summary_for(
                            call,
                            index,
                            words,
                            attributable,
                            tail=text,
                            trailers=self.edges.trailers,
                        ),
                        flag_failed=flag is True,
                    )
                    reason = _withheld_reason(
                        call,
                        index,
                        outcome,
                        tail,
                        attributable=attributable,
                        rtk=rtk,
                        flag_result=flag_result,
                    )
                self.scan["unknown_flags"] += (
                    result is not None and not isinstance(flag, bool) and outcome == "not-recorded"
                )
            identity = _check_identity(
                call.directories[index],
                words,
                unplaced=f"{worker}:{call_id}:{index}" if not call.placed[index] else "",
            )
            if self._hash_identities:
                identity = hashlib.sha256(identity.encode("utf-8", "replace")).hexdigest()
            self._remember_source(f"check:{identity}", call_id)
            title = _check_line(words, call.parts[index].raw, results=call.redactions)
            self.runs.setdefault(identity, []).append(
                {
                    "at": call.at,
                    "record_id": call_id,
                    "title": title,
                    "title_n": (
                        0 if call.background(index) else call.title_ordinal(title, identity)
                    ),
                    "segment": index,
                    "result": outcome,
                    "result_source": source,
                    "result_reason": reason,
                    # Whether the check's own pipeline pipes: into the next command, or from the
                    # one before it. A pipe in another command of the same call is not the
                    # check's (review, 2026-10-30). A line about how the check ran is judged from
                    # this (owner, 2026-10-30).
                    "piped": call.parts[index].joiner == "|"
                    or (index > 0 and call.parts[index - 1].joiner == "|"),
                    "recorded": result is not None,
                    # When the result arrived (DRC-4702): it decides the window
                    # and which run is latest, never a change comparison.
                    "result_at": result_at if result is not None and not background else None,
                    "background": background,
                    # Whether the call's output is this one check's own, for the quoted-text test.
                    "attributable": attributable,
                    "listed": index in call.listed_checks,
                    # Held for the press only (`claude_check_tails`); never
                    # copied onto the published entry.
                    "tail": _call_tail(tails, text, call.masked_values)
                    if result is not None
                    else "",
                    "seq": self.shell_seq,
                    "worker": worker,
                    "coverage": _check_coverage(
                        call.directories[index], words, worker, call.parts[index].raw
                    )
                    if call.placed[index]
                    else None,
                    "changes_later_in_call": any(
                        i > index
                        for i in (
                            *call.fixers,
                            *call.changing_others,
                            *call.declared_checks,
                            *call.substituted,
                            *(j for j, _target, _at in call.redirect_writes),
                        )
                    ),
                    "later_redirect": any(j > index for j, _target, _at in call.redirect_writes),
                    # V7: a fixer at or after this check in the call ages its pass,
                    # and so does a later check's redirect into a file (review W6).
                    "fixes": any(i >= index for i in call.fixers)
                    or any(j > index for j, _target, _at in call.redirect_writes),
                }
            )
            self._last_added_runs.append((identity, self.runs[identity][-1]))
            added[index] = self.runs[identity][-1]
        if result is not None and not status_unknown:
            _chain_passes(call, text, added, trailers=self.edges.trailers)
            _ordered_summaries(call, text, added, trailers=self.edges.trailers)

    @staticmethod
    def _outcome(
        tail: str,
        *,
        rtk: bool,
        attributable: bool,
        flag_result: str,
        summary: str = "",
        flag_failed: bool = False,
    ) -> tuple[str, str]:
        """By item 2's order, as the review rounds narrowed it: a result that
        cannot be attributed reads "ran, result not recorded".

        `summary` is the last-line result of the check's own runner (`_last_line_summary`),
        given only where `_ShellCall.last_line_may_speak` allows it. It stands in for the
        window, which another command may have printed into.
        """
        if rtk:
            return _rtk_outcome(tail, flag_result)
        if summary:
            return _summary_outcome(summary, flag_result, flag_failed=flag_failed)
        failed_summary = bool(_SUMMARY_FAILED.search(tail))
        failure_text = failed_summary or bool(_FAILURE_MARKER.search(tail))
        if flag_result == "passed":
            # V4: only a failure summary overrides a passing flag; a marker, or
            # a run of nothing, only withholds it.
            if failed_summary:
                return ("failed", "summary") if attributable else ("not-recorded", "")
            if failure_text or _ran_nothing(tail):
                return "not-recorded", ""
        if flag_result:
            return flag_result, "flag"
        from_tail = _tail_result(tail) if attributable else None
        return from_tail if from_tail is not None else ("not-recorded", "")

    # The tiers, and what cannot fail (item 3):
    # [DEC-29](docs/design-reading-a-session.md#dec-29-a-commands-result-is-evidence-by-tier-and-a-command-that-cannot-fail-never-passes)  # noqa: E501
    def _add_commands(
        self,
        call: _ShellCall,
        call_id: str,
        result: dict[str, Any] | None,
        text: str,
        result_at: float | None,
        worker: str,
        tails: dict[str, str],
    ) -> None:
        """Tier 2 CI reads and tier 3 commands in one call.

        Each foreground segment that is neither a closed-list check nor on the read-only list,
        with the call's exit status where it speaks for it. A segment that cannot fail is never
        listed, and one whose status a later `|| true` or `; exit 0` masks is listed with no
        result and `cannot_fail` set. The same flag rules a check follows read the status.
        """
        flag = result.get("is_error") if result is not None else None
        all_and = all(joiner == "&&" for joiner in call.joiners()[:-1])
        found = self.results.get(call_id)
        if (
            self.edges.git_operation
            and found is not None
            and isinstance(found.meta, dict)
            and found.meta.get("gitOperation")
        ):
            # Claude Code's own structured record of the git operation (a pull request, a push)
            # is the fact: its command line carries free text the record deliberately never does.
            return
        tail = ""
        for index in call.meaningful:
            if index in call.checks or call.background(index):
                continue
            words, _rtk = call.words[index]
            redirected = _output_redirected(call.parts[index].redirects, words)
            reads_only = call._reads_only(index)  # noqa: SLF001
            ci, poll = call.poll(index) if reads_only else ("", None)
            over_limit = call.parts[index].over_limit
            if (reads_only and not ci) or (not over_limit and _always_zero(words)):
                continue
            outcome, source = "not-recorded", ""
            masked = call.status_masked(index)
            if result is not None and not (
                (found is not None and found.status_unknown)
                or call.unestablished(index)
                or call.negated(index)
                or masked
            ):
                flag_result = _flag_result(
                    flag,
                    last=index == len(call.parts) - 1,
                    all_and=all_and,
                    alone=len(call.meaningful) == 1,
                )
                if flag_result:
                    outcome, source = flag_result, "flag"
                if (
                    outcome == "passed"
                    and not reads_only
                    and (
                        over_limit
                        or call.parts[index].appends_args
                        or (not redirected and records.excluded_lookup(words))
                    )
                ):
                    outcome, source = "not-recorded", ""
                outcome, source = _ci_outcome(
                    ci, outcome, source, text, found.exit_code if found is not None else None
                )
            if result is not None:
                tail = _call_tail(tails, text, call.masked_values)
            identity = _check_identity(
                call.directories[index],
                [call.parts[index].overflow_title] if over_limit else words,
                unplaced=f"{worker}:{call_id}:{index}" if not call.placed[index] else "",
            )
            if self._hash_identities:
                identity = hashlib.sha256(identity.encode("utf-8", "replace")).hexdigest()
            title = call.parts[index].overflow_title or _command_line(
                words, call.parts[index].raw, results=call.redactions
            )
            run = {
                "at": call.at,
                "record_id": call_id,
                "title": title,
                "title_n": call.title_ordinal(title, identity),
                "segment": index,
                "result": outcome,
                "result_source": source,
                "recorded": result is not None,
                "result_at": result_at if result is not None else None,
                "background": False,
                "tail": tail,
                "seq": self.shell_seq,
                "worker": worker,
                "subject": CI_SUBJECT if ci else COMMAND_SUBJECT,
                "ci_poll": poll,
                # Output belongs to the whole call. Another segment or substitution can print a URL.
                "created_artifact": outcome == "passed"
                and len(call.parts) == 1
                and not call.parts[index].has_substitution
                and _created_artifact(
                    words,
                    text,
                    self.ci_binding,
                    call.directories[index] if call.placed[index] else "",
                ),
                # An unplaced directory binds nothing: a `cd` the shell decides could be anywhere.
                "cwd": call.poll_directory(index),
                # Titles omit redirects. Keep the distinction without publishing a target.
                "output_redirected": redirected,
                # The displayed title flattens newlines. A comment could then hide a write.
                "multiline_sed_write": records.lookup_words(words)[0] == "sed"
                and any(
                    re.search(r"\n[ \t]*(?:(?:[0-9]+|\$)[ \t]*)?[wW][ \t]+\S", word)
                    for word in words[1:]
                ),
                "cannot_fail": masked,
                "changes_later_in_call": any(
                    i > index
                    for i in (
                        *call.fixers,
                        *call.changing_others,
                        *call.declared_checks,
                        *call.substituted,
                        *(j for j, _target, _at in call.redirect_writes),
                    )
                ),
                "later_redirect": any(j > index for j, _target, _at in call.redirect_writes),
                "fixes": any(i >= index for i in call.fixers)
                or any(j > index for j, _target, _at in call.redirect_writes),
            }
            self._entry_cache.pop(f"command:{identity}", None)
            self._note_artifact(run, call.parts[index], text, len(call.parts) == 1)
            self.commands.setdefault(identity, []).append(run)
            # A call that adds anything beside one check is not a head a checkpoint may drop.
            self._last_added_runs.append((f"command:{identity}", run))

    def _note_artifact(self, run: dict[str, Any], part: _Part, text: str, alone: bool) -> None:
        if run["created_artifact"]:
            run["artifact_key"] = _created_key(part.words, text)
        elif (
            run["result"] == "passed" and not part.has_substitution and run["result_at"] is not None
        ):
            launched = records.strip_wrappers(part.words, listed=True)
            if not launched.words or os.path.basename(launched.words[0]) != "gh":
                return
            args, repo = _close_arguments(launched.words[1:])
            if not repo and not (args and args[-1].lower().startswith("https://github.com/")):
                for assignment in (*part.assignments, *launched.assignments):
                    if assignment.startswith("GH_REPO="):
                        repo = assignment.partition("=")[2]
            action = "deleted"
            key = _deleted_key(args, repo, launched.words, self.ci_binding, run["cwd"])
            if not key:
                key = _closed_key(args, repo, self.ci_binding, run["cwd"], text if alone else "")
                action = "closed"
            if key and run["result_at"] >= run["at"] > self._reversals.get(key, (0.0, ""))[0]:
                self._reversals[key] = (run["at"], action)

    def _reversal(self, key: str, created_at: float) -> dict[str, str]:
        at, action = self._reversals.get(key, (0.0, ""))
        return {"creation_reversal": action} if at > created_at else {}

    def _command_entry(self, history: list[dict[str, Any]]) -> dict[str, Any]:
        index = self._latest(history)
        latest = history[index]
        ci = latest["subject"] == CI_SUBJECT
        source = self._run_source(latest)
        entry: dict[str, Any] = {
            "kind": "command_run",
            "subject": latest["subject"],
            "tier": 2 if ci else 3,
            "at": latest["at"],
            "record_id": latest["record_id"],
            "title": latest["title"],
            "result": latest["result"],
            "earlier_failed": any(
                run["result"] == "failed" for i, run in enumerate(history) if i != index
            ),
            "before_last_change": bool(latest["fixes"]) or self._changed_since(latest),
            **({"written_after": True} if self._written_after(latest) else {}),
            "changed_after": self._changed_after(latest),
            "read_incomplete": self._read_incomplete(latest),
            "source": source,
            "rank": _RESULT_ORDER[latest["result"]]
            if ci
            else (_COMMAND_FAILED_RANK if latest["result"] == "failed" else _COMMAND_RANK),
        }
        entry["cannot_fail"] = bool(latest["cannot_fail"])
        if latest.get("multiline_sed_write"):
            entry["multiline_sed_write"] = True
        if latest.get("output_redirected"):
            entry["output_redirected"] = True
        if latest.get("created_artifact"):
            entry["created_artifact"] = True
            entry.update(
                self._reversal(latest["artifact_key"], latest["result_at"] or latest["at"])
            )
        unrecorded = _earlier_unrecorded_ats(history, index)
        if unrecorded:
            entry["earlier_unrecorded_ats"] = unrecorded
        if latest.get("title_n"):
            entry[ID_TITLE_FIELD] = f"{latest['title']}\x1e{latest['title_n']}"
        if latest["result_source"]:
            entry["result_source"] = latest["result_source"]
        if latest["result_at"] is not None:
            entry["result_at"] = latest["result_at"]
        if latest["worker"]:
            entry["worker_kind"] = latest["worker"]
        return entry

    def _run_source(self, latest: dict[str, Any]) -> str:
        """Where a run's entry came from, in the harness's own words. The page renders no word for
        `worker_kind`, so the source line names the subagent (owner, 2026-09-28)."""
        edges = self.edges
        who = f"{edges.who} subagent" if latest["worker"] else edges.who
        if latest["background"]:
            return f"{who} {edges.shell} run in the background, no result recorded"
        if not latest["recorded"]:
            return f"{who} {edges.shell}, no result recorded yet"
        # Codex writes a command's record only once it has ended, with its exit status in it.
        return f"{who} {edges.shell} and " + (
            "paired result" if edges is _CLAUDE_EDGES else "its exit status"
        )

    @staticmethod
    def _latest(history: list[dict[str, Any]]) -> int:
        """The index of the run whose evidence is newest: its result's time, or
        its call's with none, and call order between equals (DRC-4702)."""
        return max(
            range(len(history)),
            key=lambda i: (_evidence_at(history[i]), i),
        )

    def _latest_index(self, key: str, history: list[dict[str, Any]]) -> int:
        """`_latest` of the history `key` names, extended over the runs appended since last asked.

        A history only grows between listings (`_forget_check` drops one whole), so the latest of
        its first n runs stays the latest of those n, and a later run replaces it when its evidence
        is at least as new: `_latest` breaks ties toward the later run. Found afresh, every history
        was read four times per listing, at every step of the live replay.
        """
        count, best = self._latest_at.get(key, (0, 0))
        if count > len(history):
            count, best = 0, 0
        if count == len(history):
            return best
        newest = _evidence_at(history[best]) if count else float("-inf")
        for i in range(count, len(history)):
            at = _evidence_at(history[i])
            if at >= newest:
                best, newest = i, at
        self._latest_at[key] = (len(history), best)
        return best

    def _check_entry(
        self, history: list[dict[str, Any]], own: list[dict[str, Any]] | None = None
    ) -> dict[str, Any]:
        index = self._latest(history)
        latest = history[index]
        source = self._run_source(latest)
        entry: dict[str, Any] = {
            "kind": "check_run",
            "subject": "check",
            "at": latest["at"],
            "record_id": latest["record_id"],
            "title": latest["title"],
            "result": latest["result"],
            "earlier_failed": any(
                run["result"] == "failed" for i, run in enumerate(history) if i != index
            ),
            # Another call's write or fixer dated at or after this run (DRC-4709). `_changed_since`
            # answers it from the newest two calls that changed files; every write was read per
            # entry per listing before, which the live replay paid at every step (DRC-5062).
            "before_last_change": bool(latest["fixes"]) or self._changed_since(latest),
            **({"written_after": True} if self._written_after(latest) else {}),
            # Whether a command that may change files followed this run, in its
            # own call or a later one, in command order: the press's
            # `changed_after`, published so the live level can block on it
            # (DRC-4692). Timestamps cannot order two segments of one call.
            "changed_after": self._changed_after(latest),
            "read_incomplete": self._read_incomplete(latest),
            "source": source,
            "rank": _RESULT_ORDER[latest["result"]],
        }
        unrecorded = _earlier_unrecorded_ats(history, index)
        if unrecorded:
            entry["earlier_unrecorded_ats"] = unrecorded
        if latest["result"] == "not-recorded" and entry["earlier_failed"]:
            # Its only recorded result is a failure: ranked with the failures,
            # or twelve writes would push the failure out of the listing.
            entry["rank"] = _RESULT_ORDER["failed"]
        if latest.get("title_n"):
            entry[ID_TITLE_FIELD] = f"{latest['title']}\x1e{latest['title_n']}"
        if latest["result_source"]:
            entry["result_source"] = latest["result_source"]
        if latest["result_reason"]:
            entry["result_reason"] = latest["result_reason"]
        if latest["result_at"] is not None:
            entry["result_at"] = latest["result_at"]
        if latest["worker"]:
            entry["worker_kind"] = latest["worker"]
        if latest.get("listed"):
            entry["listed_by_reader"] = True
        # Every run's time and whether its own pipeline piped, oldest first and newest kept: a line
        # about how the check ran is judged from these, not from the latest run alone (owner,
        # 2026-10-30,
        # [DEC-29](docs/design-reading-a-session.md#amended-2026-10-30-owner-a-line-about-how-a-check-ran-is-judged-from-the-records-facts-about-that-run)).  # noqa: E501
        # The check's own runs only: a covered failure joins this history for its result, and its
        # runs are another check's (review, 2026-10-30).
        mine = own if own is not None else history
        runs = sorted(mine, key=lambda run: (run.get("at") or 0.0, run.get("seq", 0)))[
            -MAX_PUBLISHED_RUNS:
        ]
        entry["runs"] = [{"at": run["at"], "piped": run.get("piped") is True} for run in runs]
        return entry

    def _forget_check(self, identity: str) -> None:
        """Remove one check's whole history, and every entry and index kept from it."""
        self._first_source.pop(f"check:{identity}", None)
        del self.runs[identity]
        self._latest_at.pop(identity, None)
        for key, sources in list(self._entry_sources.items()):
            if any(source == identity for source, _count in sources):
                self._entry_cache.pop(key, None)
                del self._entry_sources[key]
        self._entry_cache.pop(identity, None)

    def _histories(self) -> list[tuple[str, list[dict[str, Any]], tuple[str, ...]]]:
        """Each listed check's history, a covered failure's runs joined to the pass that covers it,
        and the identities whose runs it holds, its own first."""
        histories = {
            identity: history
            for identity, history in self.runs.items()
            if not all(run["background"] for run in history)
        }
        sources: dict[str, tuple[str, ...]] = {identity: (identity,) for identity in histories}
        latest = {
            identity: history[self._latest_index(identity, history)]
            for identity, history in histories.items()
        }
        passes = [(identity, run) for identity, run in latest.items() if run["result"] == "passed"]
        for identity, run in latest.items():
            if run["result"] != "failed":
                continue
            covering = [(key, passed) for key, passed in passes if _covers_check(passed, run)]
            if covering:
                key, _passed = max(covering, key=lambda pair: _evidence_at(pair[1]))
                # Copied on its first join only: `runs` itself is never extended.
                if len(sources[key]) == 1:
                    histories[key] = list(histories[key])
                histories[key].extend(histories.pop(identity))
                sources[key] += sources.pop(identity)
        return [(identity, history, sources[identity]) for identity, history in histories.items()]

    def _last_pass_at(self) -> float | None:
        """The call time of the newest foreground check or tier 3 command whose latest run
        passed."""
        latest = [
            *(history[self._latest_index(key, history)] for key, history in self.runs.items()),
            *(
                history[self._latest_index(f"command:{key}", history)]
                for key, history in self.commands.items()
            ),
        ]
        times = [
            run["at"]
            for run in latest
            if run["result"] == "passed"
            and not run["background"]
            and run.get("subject") != CI_SUBJECT
        ]
        return max(times) if times else None

    def report_scan(self) -> dict[str, Any]:
        # A failed open can also lose the mtime, leaving no reads_from horizon.
        return {**self.scan, "parent_failed": True} if self.parent_failed else self.scan

    def entries(
        self,
        sid: str,
        index: Any = None,
        cap: int = TOOL_REPORT_MAX_ENTRIES,
        *,
        require_complete: bool = False,
    ) -> list[dict[str, Any]]:
        # Without a message index no position is published, and the live replay lists at every
        # step of its window, so the positions are not counted for it.
        listing = self.listing(cap, positions=index is not None, require_complete=require_complete)
        return _assemble_entries(self.edges.harness, sid, index, listing)

    def listing(
        self,
        cap: int = TOOL_REPORT_MAX_ENTRIES,
        *,
        positions: bool = True,
        require_complete: bool = False,
    ) -> _Listing:
        """The listed rows and, unless `positions` is off, the fixed positions, once per tally: it
        adds to `scan`. Complete mode refuses before ranked display truncation."""
        if require_complete and (type(cap) is not int or cap < 0):
            raise ValueError("invalid complete listing allowance")
        histories = self._histories()
        candidates = self._ranked(histories)
        if require_complete and len(candidates) > cap:
            raise ToolReportLimitError(len(candidates), cap)
        self._count_results(candidates)
        listed = candidates[:cap]
        # A created pull request is what a goal such as "create a PR" rests on, and the verdict
        # check reads the listing, so newer checks may not evict it: the newest of those the cap
        # dropped are listed beside it, up to the cap again (owner review, 2026-10-23).
        kept = [row for row in candidates[cap:] if row["subject"] == "pr"]
        listed += kept[:cap]
        self.scan.update(
            background_checks=self._background_tests
            + sum(self._poll_bound(poll, cwd) for poll, cwd in self._background_polls),
            distinct_checks=len(histories),
            commands=len(self.commands),
            written_paths=len(self.writes),
            pull_requests=len(self.prs),
            skills_used=len(self.skills),
            **({"helpers_finished": len(self.helpers)} if self.helpers else {}),
            listed=len(listed),
            more=sum(row["subject"] != "launch" and row not in listed for row in candidates[cap:]),
            background_unpaired=sum(
                row["count"] for row in self.launches.values() if row["completed_at"] is None
            ),
            background_more=sum(row["subject"] == "launch" for row in candidates[cap:]),
        )
        # A fixed position for every check, file and launch the transcript holds, counted whether
        # or not the listing keeps it: evicting one leaves a gap and moves no number after it. A
        # failed check a later pass covers, and one that has only run in the background, leave the
        # candidates but keep their place, or the entries after them would move when it happened.
        if not positions:
            return _Listing(listed, {})
        times = {
            row["_key"]: row["_first_at"]
            for row in candidates
            if row["subject"] not in (COMMAND_SUBJECT, CI_SUBJECT)
        }
        for identity, runs in self.runs.items():
            times.setdefault(f"check:{identity}", min(run["at"] for run in runs))
        return self._positions(listed, times)

    def _positions(self, listed: list[dict[str, Any]], times: dict[str, float]) -> _Listing:
        # The ranked listing can move a rewritten file. First appearance
        # orders ties within a transcript. Separate streams share no order,
        # so reserve their places but publish no ambiguous citation.
        counted = {}
        streams: dict[float, set[str]] = {}
        for key, (stream, _) in sorted(self._first_source.items(), key=lambda item: item[1]):
            if key in times:
                at = times[key]
                counted[key] = at
                streams.setdefault(at, set()).add(stream)
        ambiguous = frozenset(key for key, at in counted.items() if len(streams[at]) > 1)
        counted.update(times)
        return _Listing(listed, counted, ambiguous)

    def _write_entry(self, path: str, write: dict[str, Any]) -> dict[str, Any]:
        who = self.edges.who
        return {
            "kind": "path_written",
            "subject": "write",
            "at": write["at"],
            "record_id": write["record_id"],
            "title": redaction_rows.safe_text(path, TOOL_REPORT_PATH_CHARS),
            "source": f"{who} {'subagent ' if write['worker'] else ''}{write['tool']} call",
            "rank": _WRITE_RANK,
            "_key": f"write:{path}",
            "_first_at": write["first_at"],
            **({"worker_kind": write["worker"]} if write["worker"] else {}),
        }

    def _pr_entry(self, key: str, pr: dict[str, Any]) -> dict[str, Any]:
        who = "Claude subagent" if pr["worker"] else "Claude"
        return {
            "kind": "pr_created",
            **self._reversal(_artifact_key("pr", pr["repository"], str(pr["number"])), pr["at"]),
            "subject": "pr",
            "at": pr["at"],
            "record_id": pr["record_id"],
            "title": pr["title"],
            "pr_repository": pr["repository"],
            "pr_number": pr["number"],
            "pr_url": pr["url"],
            "source": f"{who} Bash call result's structured pull request record",
            "rank": _PR_RANK,
            "_key": f"pr:{key}",
            "_first_at": pr["at"],
            **({"worker_kind": pr["worker"]} if pr["worker"] else {}),
        }

    @staticmethod
    def _skill_entry(name: str, skill: dict[str, Any]) -> dict[str, Any]:
        who = "Claude subagent" if skill["worker"] else "Claude"
        return {
            "kind": "skill_used",
            "subject": "skill",
            "at": skill["at"],
            "record_id": skill["record_id"],
            "title": skill["title"],
            "source": f"{who} Skill call",
            "rank": _SKILL_RANK,
            "_key": f"skill:{name}",
            "_first_at": skill["at"],
            **({"worker_kind": skill["worker"]} if skill["worker"] else {}),
        }

    def _count_results(self, candidates: list[dict[str, Any]]) -> None:
        last_pass_at = self._last_pass_at()
        work_commands = work_results = 0
        for entry in candidates:
            if entry["subject"] == "check":
                self.scan[str(entry["result"]).replace("-", "_")] += 1
            elif entry["subject"] in (COMMAND_SUBJECT, CI_SUBJECT):
                # Kept apart from the check counters: the page's "N checks" and the live floor's
                # check blockers read those, and a command is not one.
                if entry.get("result_reason") == CI_POLL_UNBOUND:
                    # Counted nowhere: a poll of a pull request this session never touched
                    # is neither a failure that blocks the floor nor a pass that clears it.
                    continue
                # A later pass can lift a blocker without erasing the earlier command's result.
                if entry["subject"] == COMMAND_SUBJECT:
                    work_commands += 1
                    work_results += entry["result"] in ("passed", "failed")
                prefix = "ci" if entry["subject"] == CI_SUBJECT else "command"
                if (
                    entry["subject"] == COMMAND_SUBJECT
                    and entry["result"] == "failed"
                    and last_pass_at is not None
                    and last_pass_at > entry["at"]
                ):
                    # A tier 3 failure blocks the live floor only while nothing later passed:
                    # commands supersede one another by identical text alone, so a retried
                    # command with another flag would otherwise pin the level for the session.
                    # The fact stays listed and can still support a departure.
                    continue
                self.scan[f"{prefix}_{str(entry['result']).replace('-', '_')}"] += 1
        self.scan.update(work_commands=work_commands, work_results=work_results)

    def _ranked(
        self, histories: list[tuple[str, list[dict[str, Any]], tuple[str, ...]]]
    ) -> list[dict[str, Any]]:
        """Every check's entry and every written path, in the order item 4 keeps them."""
        candidates: list[dict[str, Any]] = []
        for identity, history, joined in histories:
            # What the entry is built from: its own runs and every covered failure's, in the order
            # they were joined. A history only grows, so equal lengths are equal runs, and a check
            # that covers or releases a failure changes the sources of both entries it moves.
            sources = tuple((key, len(self.runs[key])) for key in joined)
            entry = self._entry_cache.get(identity)
            if entry is None or self._entry_sources.get(identity) != sources:
                entry = self._check_entry(history, self.runs[identity])
                self._entry_cache[identity] = entry
                self._entry_sources[identity] = sources
            # Its own first run, not the merged history's: a failed run another pass covers joins
            # that pass's history, and the covered run's earlier time must not move the pass's
            # position.
            candidates.append(
                {
                    **entry,
                    "_key": f"check:{identity}",
                    "_first_at": min(run["at"] for run in self.runs[identity]),
                }
            )
        for identity, history in self.commands.items():
            key = f"command:{identity}"
            entry = self._entry_cache.get(key)
            if entry is None:
                entry = self._command_entry(history)
                self._entry_cache[key] = entry
            # Not counted by `entries` for a fixed place: a command listed there would move the
            # number of every check and file after it in a session already read.
            candidates.append(
                {
                    **self._bound(entry, history[self._latest_index(key, history)]),
                    "_key": key,
                    "_first_at": history[0]["at"],
                }
            )
        candidates.extend(self._write_entry(path, write) for path, write in self.writes.items())
        candidates.extend(self._pr_entry(key, pr) for key, pr in self.prs.items())
        candidates.extend(dict(run) for run in self.helpers)
        candidates.extend(self._skill_entry(name, skill) for name, skill in self.skills.items())
        candidates.extend(
            {**launch, "rank": 4, "_key": f"launch:{call_id}", "_first_at": launch["at"]}
            for call_id, launch in self.launches.items()
        )
        # Item 4, amended 2026-10-04: failed, then passed, then written paths,
        # then no recorded result, newest first within each. The page shows the
        # kept ones in time order (orchestrator, 2026-09-24).
        candidates.sort(
            key=lambda row: (
                row["rank"],
                row["subject"] == "launch",
                -float(row["result_at"] if row["subject"] == "helper" else row["at"]),
            )
        )
        return candidates

    def _bound(self, entry: dict[str, Any], latest: dict[str, Any]) -> dict[str, Any]:
        """A CI poll that reads nothing of this session, put down as the plain command it is.

        It keeps its exit status and loses its tier: `cannot_fail` withdraws it from every
        verdict and level, so a pass or a failure of another pull request's checks is neither.
        Decided here and not when the run is read, because a pull request the session created
        or pushed may be recorded after the poll, and the entry cache never sees that arrive.
        """
        if entry["subject"] != CI_SUBJECT or not self._poll_unbound(latest):
            return entry
        return {
            **entry,
            "subject": COMMAND_SUBJECT,
            "tier": 3,
            "cannot_fail": True,
            "result_reason": CI_POLL_UNBOUND,
            "rank": _COMMAND_FAILED_RANK if entry["result"] == "failed" else _COMMAND_RANK,
        }

    def _poll_unbound(self, run: dict[str, Any]) -> bool:
        """Whether a recorded run is a CI poll this session is not bound to.

        The one decision behind the published entry and behind which output tails are tier 3, so
        the press withholds what the fact declares a plain command.
        """
        poll = run.get("ci_poll")
        if poll is None or run["subject"] != CI_SUBJECT:
            return False
        return not self._poll_bound(poll, run["cwd"])

    def _poll_bound(self, poll: ci_read.Poll, cwd: str) -> bool:
        binding = self.ci_binding
        created = [(pr["repository"], pr["number"]) for pr in self.prs.values()]
        return binding is not None and binding.bound(poll, cwd, self.session_dir, created)

    def passes_and_writes(self) -> tuple[tuple[str, str, float], ...]:
        """(record id, title, time) of every latest passing check and written path.

        For the press alone, like the tails. The reading compares (record id,
        title) with the facts its prompt carried: one call can hold several
        checks and writes under one record id, so the id alone would read a
        sibling as carried. A pass the listing's cap left
        out, or one that arrived after the facts were published, is part of
        the record it did not read, and "not shown by the record" cannot stand
        on it. A check's time is its result's where one arrived. The ruling:
        [DEC-17](docs/design-reading-a-session.md#amended-2026-10-04-owner-what-the-agent-claims-is-its-own-constraint)
        """
        return tuple(
            sorted(
                (
                    str(row["record_id"]),
                    str(row["title"]),
                    float(row.get("result_at") or row["at"]),
                )
                for row in self._ranked(self._histories())
                if row["subject"] == "write" or row.get("result") == "passed"
            )
        )

    def tails(self) -> dict[str, str]:
        """Each check's latest foreground run's redacted output tail, by call id."""
        latest = (history[self._latest(history)] for history in self.runs.values())
        tails = {
            run["record_id"]: run["tail"] for run in latest if not run["background"] and run["tail"]
        }
        # A command's tail is the call's output, so it is keyed by the call as a check's is. It
        # never overrides a check's own, and `tier3_calls` says which calls a different vendor
        # may not be sent.
        for history in self.commands.values():
            run = history[self._latest(history)]
            if run["tail"]:
                tails.setdefault(run["record_id"], run["tail"])
        return tails

    def quotable(self) -> dict[tuple[str, str], str]:
        """(call id, check line) to the redacted output tail the call's rules attribute to that
        one check, for the press and the unasked lane.

        The text a harness verdict's reason quotes is looked for here and nowhere else: the
        evaluator read the whole transcript, so its quote is in some tool output by construction,
        and only output a recorded check owns can show anything. A foreground latest run whose
        call ran that one check and nothing else that may print, with no later command that may
        have changed files. A later Write or Edit tool call is not excluded here: the check
        fact's own stale mark is, and the verdict test reads it. An echo, a read, a second
        check in the call and a tier 3 command are never here. Never published, stored or sent.
        """
        found: dict[tuple[str, str], str] = {}
        for history in self.runs.values():
            run = history[self._latest(history)]
            if (
                run["tail"]
                and run["tail"] != TAIL_WITHHELD
                and run.get("attributable") is True
                and run["recorded"]
                and not run["background"]
                and not self._changed_after(run)
            ):
                found[(run["record_id"], run["title"])] = run["tail"]
        return found

    def _keep_masked_values(self, values: Iterable[str]) -> None:
        """Add a call's masked values as the newest, and drop the oldest past the bound.

        A value met again moves to the newest end, so one the agent keeps typing is not the
        first to go. A value too heavy for the whole budget is dropped alone: evicting first
        would empty the set before reaching it. Dropping anything marks the scrub partial: it
        is said, never silent.
        """
        budget = records.SCRUB_SPELLING_MASS_MAX
        for value in sorted(values):
            mass = records.spelling_mass(value)
            if value in self.masked_values:
                del self.masked_values[value]
                self.masked_mass -= mass
            if mass > budget:
                self.masked_values_partial = True
                continue
            self.masked_values[value] = None
            self.masked_mass += mass
        while len(self.masked_values) > MASKED_VALUES_MAX or self.masked_mass > budget:
            oldest = next(iter(self.masked_values))
            del self.masked_values[oldest]
            self.masked_mass -= records.spelling_mass(oldest)
            self.masked_values_partial = True

    def tier3_calls(self) -> frozenset[str]:
        """The call ids that ever held a listed foreground run of a tier 3 command, not only the
        latest: a command that re-ran in a later call leaves the earlier call's output tail behind,
        and that tail is not a tier 1 or 2 tail either
        ([DEC-31](docs/design-reading-a-session.md#dec-31-the-text-of-a-command-that-is-not-a-check-may-leave-the-machine-by-vendor))."""
        return frozenset(
            run["record_id"]
            for history in self.commands.values()
            for run in history
            if run["subject"] == COMMAND_SUBJECT or self._poll_unbound(run)
        )

    def passing_calls(self) -> frozenset[str]:
        """The call ids that ever held a run that passed, not only the latest run of its check.

        Every run is read, as `tier3_calls` reads every run: a check that failed in a later call
        leaves the earlier call's passing output behind in that call's tail.
        """
        return frozenset(
            run["record_id"]
            for history in self._all_histories()
            for run in history
            if run["result"] == "passed"
        )

    def shared_calls(self) -> frozenset[str]:
        """The call ids whose output tail is not one check's own.

        A call's tail is the whole call's output. It is shared when a run in it is not attributed
        to that one check (a chained or piped call, where a passing run's output sits beside a
        failure's), or when more than one run was recorded for the call, check or command. A
        passing run in such a call is not always recorded as `passed`, because the call's one
        exit status settles none of its runs, so `passing_calls` alone misses the common
        `ruff check . && pytest` that failed.
        """
        seen: dict[str, int] = {}
        shared: set[str] = set()
        for history in self._all_histories():
            for run in history:
                call = run["record_id"]
                seen[call] = seen.get(call, 0) + 1
                if run.get("attributable", True) is not True:
                    shared.add(call)
        shared.update(call for call, count in seen.items() if count > 1)
        return frozenset(shared)

    def _all_histories(self) -> Iterable[list[dict[str, Any]]]:
        return (*self.runs.values(), *self.commands.values())

    def _written_after(self, run: dict[str, Any]) -> bool:
        return bool(run.get("later_redirect")) or any(
            end >= run["at"] and cid != run["record_id"] for end, cid in self._recorded_writes
        )

    def _changed_after(self, run: dict[str, Any]) -> bool:
        # `changing_seqs` only ever grows, so the newest decides: with a command per entry the scan
        # of every changing command made the listing quadratic in a session's commands.
        return (
            bool(run["changes_later_in_call"])
            or (bool(self.changing_seqs) and self.changing_seqs[-1] > run["seq"])
            or (self.edges is _CODEX_EDGES and self._changed_since(run))
        )

    def _changed_since(self, run: dict[str, Any]) -> bool:
        """Whether another call's change is dated at or after the run's start (`_changed_at`).

        Order by start cannot place a change that overlapped the run. Only the newest change of two
        calls is kept, which is all one run's exclusion of its own call needs, so the press stays
        linear in a session's commands.
        """
        count, newest = self._newest_writes
        if count != len(self.write_calls):
            ends: dict[str, float] = {}
            for at, call_id in self.write_calls:
                ends[call_id] = max(at, ends.get(call_id, at))
            newest = tuple(sorted(((at, cid) for cid, at in ends.items()), reverse=True)[:2])
            self._newest_writes = (len(self.write_calls), newest)
        return next(
            (at >= run["at"] for at, call_id in newest if call_id != run["record_id"]), False
        )

    def _read_incomplete(self, run: dict[str, Any]) -> bool:
        return run["result"] == "passed" and (
            self.named_unread
            or self.parent_failed
            or self.orphan_unread
            or (self.reads_from is not None and run["at"] < self.reads_from)
        )

    def read_incomplete(self) -> frozenset[tuple[str, str]]:
        """Latest passes the bounded scan or missing named child cannot vouch for."""
        latest = (history[self._latest(history)] for history in self._all_histories())
        return frozenset(
            (run["record_id"], run["title"]) for run in latest if self._read_incomplete(run)
        )

    def changed_after(self) -> frozenset[tuple[str, str]]:
        """(call id, check line) for each latest run a later command may have changed.

        In command order: a changing segment after the check in its own call,
        or any later call that ran and may change files. A change before the
        check, or a read-only command after it, does not count.
        """
        latest = (history[self._latest(history)] for history in self._all_histories())
        return frozenset(
            (run["record_id"], run["title"]) for run in latest if self._changed_after(run)
        )


class PressChecks(NamedTuple):
    """What a press reads of a session's checks beyond the published facts."""

    tails: dict[str, str]
    changed_after: frozenset[tuple[str, str]]
    read_incomplete: frozenset[tuple[str, str]] = frozenset()
    # (record id, title, time) of each latest pass and each write
    # (`_ToolReportTally.passes_and_writes`): the same titles the facts carry.
    passes_and_writes: tuple[tuple[str, str, float], ...] = ()
    # (path, time, "deleted" or "moved") of the latest removal of each path
    # (`_ToolReportTally.removals`), for testing a harness verdict against.
    removals: tuple[tuple[str, float, str], ...] = ()
    # Every value a shell call's command line masked, so a stored explanation
    # that quotes one is scrubbed the way the output tail is.
    masked_values: frozenset[str] = frozenset()
    # True when the session masked more values than the press carries and the oldest were
    # dropped, so a stored explanation is not known to be scrubbed of all of them.
    masked_values_partial: bool = False
    # The calls whose tail belongs to a tier 3 command, which only the session's own vendor may
    # be sent: a tail of another call is a tier 1 or 2 tail.
    tier3_calls: frozenset[str] = frozenset()
    # (call id, check line) to the tail of the one check that call attributes its output to, read
    # to find the text a harness verdict quotes (`_ToolReportTally.quotable`). For the press and
    # the unasked lane.
    quotable: Mapping[tuple[str, str], str] = {}
    # The calls that ever held a run that passed, a check or any other command. A call's tail is the
    # whole call's output, so a call that also holds a failed run carries a passing run's output
    # too, which the unasked lane must not send.
    passing_calls: frozenset[str] = frozenset()
    # The calls whose tail is not one check's own (`_ToolReportTally.shared_calls`): a run that is
    # not attributed to its call, or a call that held several runs. A passing run in such a call
    # is not always recorded as a pass, so the unasked lane withholds these tails as well.
    shared_calls: frozenset[str] = frozenset()


def claude_check_press(
    config: RuntimeConfig,
    transcript_path: str,
    *,
    max_bytes: int | None = None,
    goal_texts: Iterable[str] = (),
    remotes: git_status.StampCache | None = None,
) -> PressChecks:
    """The output tails, later-command flags and incomplete-read flags a press
    may carry, keyed by the call's record id and check line, and the record
    id and time of each pass and write.

    Read again at the press rather than published: the owner ruled that the
    model sees each check's redacted tail (DRC-4677, Q1), and it stays off the
    fact, the page and history, so only a reading the reader allowed tool
    output for ever holds it. The same scan and bounds as
    `claude_tool_reports`, so both belong to the run that fact lists.
    """
    tally = _claude_tally(
        config, transcript_path, max_bytes=max_bytes, goal_texts=goal_texts, remotes=remotes
    )
    return _press(tally)


def _press(tally: _ToolReportTally) -> PressChecks:
    return PressChecks(
        tally.tails(),
        tally.changed_after(),
        tally.read_incomplete(),
        tally.passes_and_writes(),
        tally.removals(),
        frozenset(tally.masked_values),
        tally.masked_values_partial,
        tally.tier3_calls(),
        tally.quotable(),
        tally.passing_calls(),
        tally.shared_calls(),
    )


def claude_check_tails(
    config: RuntimeConfig, transcript_path: str, *, max_bytes: int | None = None
) -> dict[str, str]:
    """The output tails `claude_check_press` reads, alone."""
    return claude_check_press(config, transcript_path, max_bytes=max_bytes).tails


def scan_of(context: dict[str, Any], harness: str, sid: str) -> dict[str, Any]:
    """The full-scan metadata for this session, beside its bounded fact ledger."""
    work = (context.get("sources") or {}).get("work") or {}
    scans = work.get("tool_reports") if isinstance(work, dict) else None
    return next(
        (
            s
            for s in (scans if isinstance(scans, list) else [])
            if isinstance(s, dict) and s.get("harness") == harness and s.get("sid") == sid
        ),
        {},
    )


def command_counts_of(context: dict[str, Any], harness: str, sid: str) -> dict[str, Any]:
    """Session counts from the scan that produced the listing, including any gaps."""
    scan = scan_of(context, harness, sid)
    counts: dict[str, Any] = {
        k: scan[k]
        for k in ("other_commands", "read_only_commands", "work_commands", "work_results")
        if k in scan
    }
    if (
        scan.get("reads_from") is not None
        or scan.get("parent_failed")
        or scan.get("subagent_transcripts_unread")
        or scan.get("unread_calls")
    ):
        # Seeing none in a partial scan cannot establish a session total of zero.
        for total, subset in (
            ("other_commands", "read_only_commands"),
            ("work_commands", "work_results"),
        ):
            if counts.get(total) == 0:
                counts.pop(total)
                counts.pop(subset, None)
        if counts:
            counts[records.COMMANDS_FLOOR_KEY] = True
    return counts


def helper_counts_of(context: dict[str, Any], harness: str, sid: str) -> dict[str, Any]:
    """How many helper records this session's scan read and left unread, or nothing.

    The cutoff names them (`reading._helpers_note`), so a reader of a session that launched
    helpers learns whether their checks and writes are in the counts (#1411).
    """
    scan = scan_of(context, harness, sid)
    return {
        k: scan[k]
        for k in ("subagent_transcripts", "subagent_transcripts_unread", "ambiguous_parent")
        if k in scan
    }


def session_tail_coverage(
    config: RuntimeConfig,
    state: RuntimeState,
    harness: str,
    sid: str,
    *,
    expected_stamp: tuple[int, int, int, int] | None = None,
) -> dict[str, Any]:
    """`transcript_tail_coverage` for one session's transcript, found as `collect` finds it.

    `expected_stamp` is the stamp taken before the facts were collected. A transcript that grew
    since then is not the file the facts and counts came from, so its coverage is unknown. With no
    stamp given, the file's own is used, which only guards a change during this one read.
    """
    transcript = observer.resolve_transcript(config, state, harness, sid) or ""
    stamp = expected_stamp or transcript_stamp(transcript)
    return transcript_tail_coverage(config, transcript, expected_stamp=stamp) if stamp else {}


def press_checks(
    config: RuntimeConfig,
    state: RuntimeState,
    harness: str,
    sid: str,
    goal_texts: Iterable[str] = (),
    scan_bytes: int | None = None,
    *,
    bound_path: str | None = None,
) -> PressChecks:
    """`claude_check_press` or `codex_check_press` for one session, found as `collect` finds it;
    empty elsewhere.

    `goal_texts` are the session's own, as `goal_texts_of` reads them from its row, so a CI poll
    is bound here exactly as the published fact bound it. With none, a poll naming a pull request
    is unbound and its output is withheld.
    """
    transcript_path = (
        (
            bound_path
            if bound_path is not None
            else observer.resolve_transcript(config, state, harness, sid)
        )
        if harness in ("claude", "codex")
        else None
    )
    if not transcript_path:
        return PressChecks({}, frozenset())
    if scan_bytes:
        # The bound the press's own listing read under, so the tails belong to the checks it lists.
        config = dataclasses.replace(config, turn_scan_max_bytes=scan_bytes)
    if harness == "codex":
        return codex_check_press(
            config,
            transcript_path,
            goal_texts=goal_texts,
            remotes=state.ci_remotes,
            child_paths=observer.codex_child_rollouts(config, state, transcript_path),
            cache=state.codex_check_cache,
        )
    return claude_check_press(
        config, transcript_path, goal_texts=goal_texts, remotes=state.ci_remotes
    )


# A subagent's own transcript sits under its parent's session directory, flat
# for a Task or Agent call and one level deeper for a workflow's run, as the
# collector lists them (`collectors.claude.SUBAGENT_GLOBS`). Only a plain
# `agent-<hex>` file is a subagent: compaction (`agent-acompact-*`), an aside
# question and a prompt suggestion fork the parent's context and replay its
# calls under the parent's own ids, measured 2026-09-28 in 15 of 16 aside
# questions and 21 of 39 compactions that held a call. `_subagent_transcripts`
# cites the ruling.
_SUBAGENT_GLOBS = (
    ("subagents", "agent-*.jsonl"),
    ("subagents", "workflows", "*", "agent-*.jsonl"),
)
_SUBAGENT_FILE_RE = re.compile(r"agent-[0-9a-f]+\.jsonl")
SUBAGENT_WORKER = "subagent"


def _admitted_subagent_path(transcript_path: str, path: str) -> bool:
    session_dir = transcript_path[: -len(".jsonl")]
    try:
        relative = os.path.relpath(path, session_dir)
    except ValueError:
        return False
    parts = relative.split(os.sep)
    shape = (len(parts) == 2 and parts[0] == "subagents") or (
        len(parts) == 4 and parts[:2] == ["subagents", "workflows"]
    )
    return bool(
        transcript_path.endswith(".jsonl")
        and shape
        and _SUBAGENT_FILE_RE.fullmatch(os.path.basename(path))
        and not os.path.islink(path)
        and os.path.realpath(path) == os.path.join(os.path.realpath(session_dir), relative)
    )


def _subagent_transcripts(transcript_path: str) -> list[str]:
    """Every owned, plain-hex child; copied-context forks and links are refused.

    [DEC-23](docs/design-reading-a-session.md#amended-2026-09-28-a-subagents-checks-and-writes-are-the-parents)
    """
    if not transcript_path.endswith(".jsonl"):
        return []
    session_dir = transcript_path[: -len(".jsonl")]
    if not os.path.isdir(session_dir):
        return []
    return [
        path
        for pattern in _SUBAGENT_GLOBS
        for path in runtime_io.glob_under(session_dir, *pattern)
        if _admitted_subagent_path(transcript_path, path)
    ]


def _admitted_subagent_paths(transcript_path: str, supplied: Sequence[str] | None) -> list[str]:
    return (
        _subagent_transcripts(transcript_path)
        if supplied is None
        else [path for path in supplied if _admitted_subagent_path(transcript_path, path)]
    )


def _oldest_at(records_: list[dict[str, Any]]) -> float | None:
    """The first stamped record's time: where a bounded read begins."""
    return next((at for r in records_ if (at := _record_timestamp(r)) is not None), None)


def _later(a: float | None, b: float | None) -> float | None:
    return b if a is None else a if b is None else max(a, b)


def _scan_budget(config: RuntimeConfig, max_bytes: int | None = None) -> runtime_io.ReadBudget:
    limit = config.turn_scan_max_bytes
    return runtime_io.ReadBudget(limit if max_bytes is None else min(limit, max(0, max_bytes)))


def _scan_records(read: runtime_io.TranscriptRead) -> list[dict[str, Any]]:
    return [record for raw in read.lines if (record := _json_dict(raw)) is not None]


_TEAMMATE_SPAWNED = "teammate_spawned"


def _result_agent_id(result: dict[str, Any]) -> str | None:
    """The helper an Agent result names: a plain-hex subagent, or a teammate by its own id.

    A teammate's record is never opened. An in-process one writes `agent-a<name>-<hex>.jsonl`,
    which the plain-hex rule refuses, and a pane one a top-level transcript of its own, so its
    id is never among those read and it counts as a helper whose record was not read (#1503).
    Both shapes are measured in `docs/captures/claude/teammate-launch-2.1.347-macos.jsonl`.
    """
    agent_id = result.get("agentId")
    if not isinstance(agent_id, str) or not agent_id.strip():
        return None
    if result.get("status") == _TEAMMATE_SPAWNED:
        return agent_id
    return agent_id if re.fullmatch(r"[0-9a-f]+", agent_id) else None


def _agent_result_ids(parent: list[dict[str, Any]]) -> tuple[set[str], set[str]]:
    """Pair known Agent results; keep valid orphan results private for clipped reads."""
    calls = {
        call_id
        for _at, _cwd, call_id, name, _tool_input, _worker in _claude_tool_uses(parent)
        if name in {"Agent", "Task"}
    }
    named: set[str] = set()
    orphan: set[str] = set()
    for record in parent:
        if record.get("type") != "user" or record.get("isSidechain") is True:
            continue
        result = record.get("toolUseResult")
        if not isinstance(result, dict):
            continue
        agent_id = _result_agent_id(result)
        if agent_id is None:
            continue
        content = records.message_dict(record).get("content")
        result_ids = (
            {
                block["tool_use_id"]
                for block in content
                if isinstance(block, dict)
                and block.get("type") == "tool_result"
                and isinstance(block.get("tool_use_id"), str)
                and block["tool_use_id"]
            }
            if isinstance(content, list)
            else set()
        )
        if result_ids & calls:
            named.add(agent_id)
        elif result_ids:
            orphan.add(agent_id)
    return named, orphan


def _named_agent_ids(parent: list[dict[str, Any]]) -> set[str]:
    """Only a paired parent Agent/legacy Task result may name missing work."""
    return _agent_result_ids(parent)[0]


def _child_id(path: str) -> str:
    return os.path.basename(path)[len("agent-") : -len(".jsonl")]


def _session_directory(
    config: RuntimeConfig, transcript_path: str, parent: list[dict[str, Any]]
) -> str:
    """The directory the session began in: the transcript head's, since a clipped
    read starts after any `cd`; the first record read stands in when the head
    carries none."""
    return claude_data.head_cwd(config, transcript_path) or next(
        (record["cwd"] for record in parent if isinstance(record.get("cwd"), str)), ""
    )


class _CheckScan(NamedTuple):
    parent: list[dict[str, Any]]
    children: list[list[dict[str, Any]]]
    unread: int
    horizon: float | None
    named_unread: bool
    parent_failed: bool
    orphan_unread: bool
    budget: runtime_io.ReadBudget
    source_reads: tuple[tuple[str, runtime_io.TranscriptRead | None], ...]
    session_dir: str = ""
    declared: project_scripts.Declarations | None = None
    ci_binding: _CiBinding | None = None
    child_ids: tuple[str, ...] = ()


# Programs whose arguments name the files they change, for a listed script's own name.
_NAMING_WRITERS = frozenset(
    {"cp", "mv", "tee", "chmod", "install", "ln", "dd", "rsync", "touch", "truncate"}
)


# Interpreters that run a script given as their first argument; any option before it (`-c`, `-e`,
# `-i`, `-pi`) makes the script text theirs to run or rewrite, so it is not a plain run.
_SCRIPT_RUNNERS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "python", "python3", "node",
                             "perl", "ruby"})  # fmt: skip


def _names_word(word: str, name: str) -> bool:
    """Whether a word is the file `name`, in any folder, or a string that mentions it as a path:
    `open('check.sh', 'w')` in an interpreter's code names it, and `mycheck.sh` does not."""
    if os.path.basename(word) == name:
        return True
    return re.search(rf"(?<![\w.\-]){re.escape(name)}(?![\w\-])", word) is not None


def _part_names_a_write(part: _Part, name: str, listed: frozenset[tuple[str, ...]]) -> bool:
    """Whether one segment that mentions `name` could change it.

    A segment on the closed read-only list only reads it (`cat`, `grep`, `head`, `wc`), and
    running the script is not writing it: the script alone, a listed command, or an interpreter
    given it as its first argument. Anything else that mentions the name withdraws it, an
    interpreter's own code included, since the shell cannot say what that code does.
    """
    words = part.words
    if not words or tuple(words) in listed:
        return False
    if _runs_script(words, name) or not any(_names_word(w, name) for w in (*words[1:], *part.raw)):
        return False
    reads = words[0] in {"cd", "pushd"} or (
        not part.hides_change
        and (
            (_reads_only(part.redirects, words) and not _is_check(words))
            or _views_only(part.redirects, words)
        )
    )
    return not reads


_SHELL_RUNNERS = frozenset({"sh", "bash", "zsh", "dash", "ksh"})
# Viewers outside the closed read-only list that only print or check a file. Kept here, not in
# that list, because the list also decides which commands are timed as checks.
_VIEWERS = frozenset({"jq", "bat", "diff", "nl", "shellcheck"})


def _runs_script(words: list[str], name: str) -> bool:
    """Whether the segment runs the file `name` rather than editing it: the script itself, or an
    interpreter given it as its first operand. A shell may carry options that cannot take code
    (`bash -x check.sh`); any other interpreter's option may (`python3 -c`). `source` and `.`
    run it too."""
    program = os.path.basename(words[0])
    if program == name:
        return True
    rest = words[1:]
    if program in _SHELL_RUNNERS:
        while rest and rest[0].startswith("-") and rest[0] != "--" and "c" not in rest[0]:
            rest = rest[1:]
    elif program not in _SCRIPT_RUNNERS and words[0] not in {"source", "."}:
        return False
    return bool(rest) and os.path.basename(rest[0]) == name


def _views_only(redirects: list[_Redirect], words: list[str]) -> bool:
    """A pure viewer, or an editor-shaped one that was not asked to edit in place."""
    if _writes_a_file(redirects):
        return False
    program = words[0]
    if program in _VIEWERS or " ".join(words[:2]) == "git blame":
        return True
    if program == "sed":
        return records.sed_is_view(words[1:])
    if program == "awk":
        # A program's own `print > "f"`, `print | "cmd"` and `system(...)` write; a comparison
        # that merely contains `>` also withdraws, the safe side of a name-only match. gawk's
        # `-i`, `--include`, `-l` and `--load` (and `@include`, `@load`) load a library such as
        # `inplace`, and `-f` and `-E` read a program from a file this call does not show, so
        # none of those is a view.
        return not any(
            re.match(r"-[ifEl]|--include|--file|--exec|--load", w) is not None
            or "@include" in w
            or "@load" in w
            or re.search(r"[>|]|system\s*\(", w) is not None
            for w in words[1:]
        )
    return False


_STDIN_OPERATORS = ("<<", "<<-", "<<<")
# Programs that take stdin as data and cannot run or save it as a file the call named, so text a
# pipe carries into one is not carried to a segment that can write. Their own redirect targets are
# judged by name elsewhere.
_DATA_FILTERS = frozenset(
    {"cat", "head", "tail", "sort", "uniq", "cut", "tr", "wc", "grep", "egrep", "fgrep", "rg",
     "less", "more", "column", "fold", "nl", "rev", "tac", "jq", "base64", "xxd", "od", "hexdump",
     "md5sum", "sha1sum", "sha256sum", "shasum", "cksum", "paste", "expand", "unexpand",
     "strings", "fmt"}
)  # fmt: skip


def _stdin_text_withdraws(
    parts: Sequence[_Part], name: str, listed: frozenset[tuple[str, ...]], command: str
) -> bool:
    """Whether text that mentions `name` could reach a program that executes it, through stdin.

    The body of a heredoc and a here-string are not words of any segment, and a pipe carries
    an earlier segment's words into the next one, so the per-segment pass cannot see
    `python3 <<'EOF'` with `open('check.sh', 'w')` in the body. A reader on the closed list
    (`cat <<EOF`, `wc -l`) takes the text as data and does not withdraw it.
    """
    # A heredoc body is in no segment, so its text is read from the command: everything after the
    # first line. A name that appears only in another segment of the call is not in it.
    body = command.partition("\n")[2]
    # A here-string's word is blanked in its segment, so its text is the rest of that line.
    in_body = _names_word_in_text(body, name) or any(
        _names_word_in_text(rest.partition("\n")[0], name) for rest in command.split("<<<")[1:]
    )
    # A heredoc inside a substitution is in no segment, only its `$(...)` placeholder is, so a
    # command with a heredoc that hands a placeholder to a program is judged by the program.
    has_heredoc = "<<" in command
    # `fed[i]` is whether a run of pipe-joined segments ending just before `i` carries the text.
    # Built once left to right: walking back from each segment is quadratic in a long pipeline.
    fed = [False] * len(parts)
    carries = False
    for i, part in enumerate(parts):
        fed[i] = carries
        carries = part.joiner.startswith("|") and (
            carries
            or (in_body and any(r.operator.endswith(_STDIN_OPERATORS) for r in part.redirects))
            or bool(
                part.words
                and not _runs_script(part.words, name)
                and any(_names_word(w, name) for w in (*part.words, *part.raw))
            )
        )
    for i, part in enumerate(parts):
        words = part.words
        if not words or tuple(words) in listed or words[0] in {"cd", "pushd"}:
            continue
        if _runs_script(words, name) or words[0] in _DATA_FILTERS:
            continue
        if not part.hides_change and (
            _reads_only(part.redirects, words) or _views_only(part.redirects, words)
        ):
            continue
        if any(r.operator.endswith(_STDIN_OPERATORS) for r in part.redirects) and (
            in_body or any(_names_word(w, name) for w in (*words, *part.raw))
        ):
            return True
        if has_heredoc and in_body and any("(…)" in w or "`" in w for w in words[1:]):
            return True
        if fed[i]:
            return True
    return False


def _names_word_in_text(text: str, name: str) -> bool:
    return re.search(rf"(?<![\w.\-]){re.escape(name)}(?![\w\-])", text) is not None


def _shell_names(
    command: str, names: frozenset[str], listed: frozenset[tuple[str, ...]] = frozenset()
) -> set[str]:
    """Which of `names` a shell command could change: a redirect target, or any segment that
    mentions the file and is not a read of it.

    Matched by the file's name, so a copy in another folder withdraws it too. A command that will
    not parse, or whose substitution changes something, withdraws every name its text mentions.
    A read-only command (`cat`, `grep`, `head`, `wc`) naming the file does not. What this does not
    see is a script or a variable that builds the path.
    """
    mentioned = {n for n in names if n in command}
    if not mentioned:
        return set()
    try:
        parts = _call_parts_once(command)
    except Exception:  # noqa: BLE001 - a command that will not parse is failed closed
        return mentioned
    found: set[str] = set()
    for part in parts:
        if part.hides_change:
            found |= mentioned
        named = {os.path.basename(t) for t in _file_targets(part.redirects)}
        if part.words and os.path.basename(part.words[0]) in _NAMING_WRITERS:
            named |= {os.path.basename(w) for w in part.words[1:]}
        found |= names & named
        found |= {n for n in mentioned if _part_names_a_write(part, n, listed)}
    found |= {n for n in mentioned - found if _stdin_text_withdraws(parts, n, listed, command)}
    return found


# A setting that changes which shell or binary a package manager runs a script with. Neither
# `ignore-scripts` (it skips the hooks around a named script, which `npm test` and `pnpm test` still
# run, measured 2026-11-01) nor a registry or an auth token is one.
_SCRIPT_SETTING_RE = re.compile(r"script[-_]?shell|yarn[-_]?path", re.IGNORECASE)
_SHARED_NPM_CONFIG = ("npm", "pnpm", "yarn")
_WRITTEN_TEXT_KEYS = ("content", "new_string", "old_string", "new_source")


def _script_shell_tokens(managers: Iterable[str]) -> set[str]:
    return {project_scripts.SCRIPT_SHELL_PREFIX + manager for manager in managers}


def _config_command_managers(words: list[str]) -> tuple[str, ...]:
    """The managers a `config set` of a script setting, or a `yarn set version`, steers."""
    if words[:1] == ["corepack"]:
        words = words[1:]
    if not words or os.path.basename(words[0]) not in _SHARED_NPM_CONFIG:
        return ()
    program = os.path.basename(words[0])
    args = [word for word in words[1:] if not word.startswith("-")]
    if program == "yarn" and (
        args[:2] in (["set", "version"], ["policies", "set-version"])
        or (args[:2] == ["config", "set"] and any(map(_SCRIPT_SETTING_RE.search, args[2:])))
    ):
        return ("yarn",)
    if program == "yarn":
        return ()
    # npm and pnpm write the user-level file the other managers read too.
    if args[:2] in (["config", "edit"], ["c", "edit"]):
        return _SHARED_NPM_CONFIG
    keys = args[2:] if args[:2] in (["config", "set"], ["c", "set"]) else []
    if args[:1] == ["set"]:
        keys = args[1:]
    return _SHARED_NPM_CONFIG if any(map(_SCRIPT_SETTING_RE.search, keys)) else ()


# Git subcommands that name a file without changing what it holds. `checkout` and `restore` can
# change it, and any subcommand not listed fails closed.
_GIT_READS_OR_STAGES = frozenset(
    {"add", "commit", "status", "diff", "log", "show", "rm", "blame", "grep", "ls-files"}
)
_COPIERS = frozenset({"cp", "mv", "install", "rsync", "ln"})


def _part_sets_config_file(part: _Part, name: str) -> bool:
    """Whether one segment could change what the config file `name` holds: a redirect into it, a
    copy or link with it as the destination, or any other segment that names it and is not a read.
    Staging, committing, reading, copying it elsewhere and removing it do not."""
    if name in {os.path.basename(target) for target in _file_targets(part.redirects)}:
        return True
    words = part.words
    if not words or not any(_names_word(w, name) for w in (*words[1:], *part.raw)):
        return False
    program = os.path.basename(words[0])
    if program == "rm":
        return False
    # Spelled with a space so the runtime still has one module naming the program quoted.
    if f"{program} ".startswith("git "):
        subcommand = next((w for w in words[1:] if not w.startswith("-")), "")
        return subcommand not in _GIT_READS_OR_STAGES
    if program in _COPIERS:
        operands = [w for w in words[1:] if not w.startswith("-")]
        return bool(operands) and os.path.basename(operands[-1]) == name
    return _part_names_a_write(part, name, frozenset())


def _shell_script_shell_managers(command: str) -> set[str]:
    """The managers whose script shell a shell command sets: by `config set`, or by writing a
    config file they read, whatever it holds, since the text may come from another file."""
    files = project_scripts.SCRIPT_SETTING_FILES
    mentioned = {name for name in files if name in command}
    try:
        parts = _call_parts_once(command)
    except Exception:  # noqa: BLE001 - a command that will not parse is failed closed
        managers = {m for name in mentioned for m in files[name]}
        return {*managers, *_SHARED_NPM_CONFIG} if _SCRIPT_SETTING_RE.search(command) else managers
    written = {
        name
        for part in parts
        for name in mentioned
        if part.hides_change or _part_sets_config_file(part, name)
    }
    managers = {m for name in written for m in files[name]}
    for part in parts:
        managers.update(_config_command_managers(part.words))
    return managers


def _tool_script_shell_managers(path: str, tool_input: dict[str, Any]) -> tuple[str, ...]:
    """The managers a file tool's write of a config file steers: by the setting the text it
    carries names, or by the file alone where the tool carries no text (a Codex patch)."""
    managers = project_scripts.SCRIPT_SETTING_FILES.get(os.path.basename(path), ())
    texts = [tool_input[key] for key in _WRITTEN_TEXT_KEYS if key in tool_input]
    edits = tool_input.get("edits")
    for edit in edits if isinstance(edits, list) else ():
        texts += [edit[key] for key in _WRITTEN_TEXT_KEYS if isinstance(edit, dict) and key in edit]
    if not texts and not isinstance(edits, list):
        return managers
    return (
        managers if any(isinstance(t, str) and _SCRIPT_SETTING_RE.search(t) for t in texts) else ()
    )


def _written_declaring_files(
    parent: list[dict[str, Any]],
    children: Sequence[list[dict[str, Any]]],
    *,
    also: frozenset[str] = frozenset(),
    listed: frozenset[tuple[str, ...]] = frozenset(),
    calls: Iterable[tuple[float, str, str, str, dict[str, Any], str]] | None = None,
) -> frozenset[str]:
    """The declaring-file names, the reader's listing and each name in `also` that the session
    wrote, in any folder. `calls` is another harness's own call stream, in the tally's shape
    (`codex_calls`), read in place of the Claude Code records.

    By file name alone, so a write anywhere withdraws that kind: a session that wrote a
    `package.json` is not trusted to have left another one alone. A write tool names its file. A
    shell command that mentions the listing or a listed script counts as writing it unless it only
    reads it (`cat`, `grep`, `head`, `wc`) or runs the script (`_shell_names`): a redirect, a `cp`,
    a `tee`, a `sed -i` or an interpreter's own code all do. What it does not see is a script or a
    variable that builds the path. A shell write of a declaring file is decided by the work
    tree's contents, compared with the base commit's (`project_scripts`). Read through
    `_claude_tool_uses`, the one place a tool call's input is read.
    """
    watched = frozenset(
        (
            *project_scripts.DECLARING_FILES,
            *project_scripts.STEERING_FILES,
            reader_checks.FILENAME,
            *also,
        )
    )
    found: set[str] = set()
    streams: list[Iterable[tuple[float, str, str, str, dict[str, Any], str]]] = (
        [calls]
        if calls is not None
        else [_claude_tool_uses(parent), *(_claude_tool_uses(c, sidechain=True) for c in children)]
    )
    for stream in streams:
        for _at, _cwd, _call_id, name, tool_input, _worker in stream:
            path = tool_input.get("file_path") or tool_input.get("notebook_path")
            if name in (*_WRITE_TOOLS, CODEX_PATCH_TOOL) and isinstance(path, str):
                found |= _script_shell_tokens(_tool_script_shell_managers(path, tool_input))
                if os.path.basename(path) in watched:
                    found.add(os.path.basename(path))
                continue
            command = tool_input.get("command")
            if name == "Bash" and isinstance(command, str):
                # Fails closed like the listing: a command that names a package-manager config
                # file may have written it, and which script a runner starts follows from it.
                found.update(n for n in project_scripts.STEERING_FILES if n in command)
                found |= _script_shell_tokens(_shell_script_shell_managers(command))
                found |= _shell_names(command, also | {reader_checks.FILENAME}, listed)
    return frozenset(found)


def _steered_writes(written: frozenset[str]) -> frozenset[str]:
    return frozenset(w for w in written if w.startswith(project_scripts.SCRIPT_SHELL_PREFIX))


def _only_steered(steered: frozenset[str]) -> project_scripts.Declarations | None:
    """Declarations that hold no script, only the managers a session changed the shell of."""
    if not steered:
        return None
    return dataclasses.replace(
        project_scripts.Declarations("", "", {}, {}, {}), listing_writes=steered
    )


def _declared_scripts(  # noqa: PLR0913 - existing inputs plus an opt-in outline metadata sink
    config: RuntimeConfig,
    transcript_path: str,
    began_in: str,
    parent: list[dict[str, Any]],
    children: Sequence[list[dict[str, Any]]],
    *,
    prior_writes: frozenset[str] = frozenset(),
    calls: Sequence[tuple[float, str, str, str, dict[str, Any], str]] | None = None,
    known_start: tuple[float | None] | None = None,
    observed_writes: set[str] | None = None,
) -> project_scripts.Declarations | None:
    """What counts as a check beyond the closed list for the session, or None where nothing can.

    The project's own scripts: the base commit is the one HEAD was on at the transcript's first
    stamped record, since Compass does not record the commit a session began on; a clipped read
    falls back to its oldest record, which is later, and the work tree comparison still refuses
    a changed declaration (one script at a time for a `package.json`; for a Makefile or justfile,
    any change outside the recipes withdraws the file). And the commands the reader listed for the
    project, which no git read is needed for. A page of the paged reader holds only its own rows,
    so the names an earlier page saw written ride in as `prior_writes`, since no work tree
    comparison covers them.

    `known_start` is supplied by a reader that already admitted the head under its own budget.
    Its single value may be None: an unknown head time must not fall back to this page's time.
    `observed_writes` optionally collects the full canonical withdrawal identities for bounded
    outline reconciliation; it changes neither returned declarations nor ordinary pagination.
    """
    if not began_in:
        written = _written_declaring_files(parent, children, calls=calls) | prior_writes
        if observed_writes is not None:
            observed_writes.update(written)
        steered = _steered_writes(written)
        return _only_steered(steered)
    loaded: project_scripts.Declarations | None = None
    # `--no-git` means no git command runs in any repository, and this reader runs git reads of
    # its own (`git_status.read_committed`).
    if config.git_probe_enabled:
        start = (
            known_start[0]
            if known_start is not None
            else claude_data.head_start(config, transcript_path) or _oldest_at(parent)
        )
        loaded = project_scripts.load(began_in, start) if start is not None else None
        if loaded is not None and not loaded.files:
            loaded = None
    return _declared_from_inputs(
        began_in,
        parent,
        children,
        loaded,
        reader_checks.for_project(config, began_in, listed_entry_refusal),
        prior_writes=prior_writes,
        calls=calls,
        observed_writes=observed_writes,
    )


def _declared_from_inputs(
    began_in: str,
    parent: list[dict[str, Any]],
    children: Sequence[list[dict[str, Any]]],
    loaded: project_scripts.Declarations | None,
    entries: Sequence[str],
    *,
    prior_writes: frozenset[str] = frozenset(),
    calls: Sequence[tuple[float, str, str, str, dict[str, Any], str]] | None = None,
    observed_writes: set[str] | None = None,
) -> project_scripts.Declarations | None:
    """Apply whole-corpus withdrawals to acquired metadata, without source/git reads.

    Checkout-root resolution is bounded filesystem metadata; acquisition of the
    declaration bodies and reader listing belongs to the caller.
    """
    if loaded is not None and not loaded.files:
        loaded = None
    listed = frozenset(words for entry in entries if (words := _listed_words(entry)))
    scripts = frozenset(os.path.basename(w[0]) for w in listed if "/" in w[0])
    written = (
        _written_declaring_files(parent, children, also=scripts, listed=listed, calls=calls)
        | prior_writes
    )
    if observed_writes is not None:
        observed_writes.update(written)
    # A listing the reader never made is not withdrawn, and the page does not say it was.
    wrote_listing = reader_checks.FILENAME in written and bool(listed)
    steered = _steered_writes(written)
    if loaded is None and not listed and not steered:
        return None
    if loaded is None:
        loaded = project_scripts.Declarations("", "", {}, {}, {})
    if listed:
        root = runtime_sessions.checkout_root(began_in)
        loaded = dataclasses.replace(
            loaded,
            listed=listed,
            listed_root=os.path.realpath(root) if root else "",
            listing_writes=written & (scripts | {reader_checks.FILENAME}) | steered,
            memo={},
        )
    elif steered:
        loaded = dataclasses.replace(loaded, listing_writes=steered, memo={})
    return loaded.without(written, withdraw_listing=wrote_listing)


def _live_check_scan(
    config: RuntimeConfig,
    transcript_path: str,
    *,
    max_bytes: int | None = None,
    child_paths: Sequence[str] | None = None,
    goal_texts: Iterable[str] = (),
    remotes: git_status.StampCache | None = None,
) -> _CheckScan:
    """Parent-first actual bytes; metadata sorts children without spending B."""
    budget = _scan_budget(config, max_bytes)
    parent_read = runtime_io.scan_reverse_lines(config, transcript_path, budget)
    parent = _scan_records(parent_read)
    horizon = None if parent_read.complete else _oldest_at(parent) or _mtime(transcript_path)
    read_from = horizon
    session_dir = transcript_path[: -len(".jsonl")]
    paths = _admitted_subagent_paths(transcript_path, child_paths)
    paths.sort(key=lambda path: (-(_mtime(path) or 0), os.path.relpath(path, session_dir)))
    children: list[list[dict[str, Any]]] = []
    child_ids: list[str] = []
    source_reads: list[tuple[str, runtime_io.TranscriptRead | None]] = [
        (transcript_path, parent_read)
    ]
    unread_ids: set[str] = set()
    read_ids: set[str] = set()
    complete_ids: set[str] = set()
    unread = 0
    running_unread = False
    for path in paths:
        mtime = _mtime(path)
        read = (
            runtime_io.scan_reverse_lines(config, path, budget, follow_links=False)
            if budget.remaining
            else None
        )
        source_reads.append((path, read))
        got = _scan_records(read) if read is not None else []
        if got:
            children.append(got)
            child_ids.append(_child_id(path))
            read_ids.add(_child_id(path))
            if read is not None and read.complete:
                complete_ids.add(_child_id(path))
            if read is not None and not read.complete:
                horizon = _later(horizon, _oldest_at(got) or mtime)
        else:
            unread += 1
            unread_ids.add(_child_id(path))
            horizon = _later(horizon, mtime)
            # Its last write bounds what it wrote, not a call it left running, and it may hold a
            # failure no row lists: one whose last write falls inside the part of the parent read
            # withholds every pass, as a named one does. An older one only moves the horizon.
            running_unread = running_unread or (
                read_from is None or mtime is None or mtime >= read_from
            )
    named, orphan = _agent_result_ids(parent)
    missing = named - read_ids
    unread += len(missing - unread_ids)
    # A clipped parent may keep a result but lose its earlier Agent call. It
    # cannot prove a named missing child, yet neither can its pass prove that
    # unread delegated work did not change files.
    orphan_unread = not parent_read.complete and bool(orphan - complete_ids)
    began_in = _session_directory(config, transcript_path, parent)
    return _CheckScan(
        parent,
        children,
        unread,
        horizon,
        bool(missing) or running_unread,
        parent_read.failed,
        orphan_unread,
        budget,
        tuple(source_reads),
        began_in,
        _declared_scripts(config, transcript_path, began_in, parent, children),
        _CiBinding(config, transcript_path, goal_texts, remotes),
        tuple(child_ids),
    )


# Whole imperatives only. A shared file name says nothing about the activity,
# and a second clause could qualify or negate it. Preserve path case.
_HELPER_ACTIVITY = re.compile(
    r"(?i:(?:please )?(review|edit)) (?:\./)?((?:[\w-]+/)*[\w-]+(?:\.[\w-]+)+)\.?", re.ASCII
)


def _activity(text: Any) -> tuple[str, str] | None:
    if not isinstance(text, str) or len(text) > 800:
        return None
    match = _HELPER_ACTIVITY.fullmatch(text.strip())
    return (match[1].lower(), match[2]) if match else None


class _HelperRun(dict[str, Any]):
    # Never a mapping key. Only the generic row enters the listing or its cache.
    activity: tuple[str, str] | None = None


def _finished_helper(
    source: str,
    identity: tuple[str, ...],
    at: float,
    returned: float,
    activity: tuple[str, str] | None = None,
) -> _HelperRun:
    # Anchor the new number at arrival. Inserting it back at launch would renumber work
    # already cited while the helper was running.
    key = _semantic_id("helper", source, json.dumps(identity))
    run = _HelperRun(
        {
            "kind": "helper_finished",
            "subject": "helper",
            "at": at,
            "result_at": returned,
            "record_id": key,
            "title": "The helper ran. Its report and the outcome are unverified.",
            "source": source,
            "worker_kind": SUBAGENT_WORKER,
            "rank": 4,
            "_key": key,
            "_first_at": returned,
        }
    )
    run.activity = activity
    return run


def helper_matches(
    tally: _ToolReportTally, sid: str, lines: Sequence[str], facts: Iterable[Any]
) -> dict[str, str]:
    """Rejoin a verified launch to a listed fact, counting ambiguity before the display cap."""
    targets = [_activity(line) for line in lines]
    runs = [run for run in tally.helpers if isinstance(run, _HelperRun) and run.activity]
    counts = Counter(run.activity for run in runs)
    shown = Counter(
        (f["fact_id"], f.get("at"), f.get("result_at"))
        for f in facts
        if isinstance(f, dict)
        and f.get("subject") == "helper"
        and f.get("type") == "tool_report"
        and f.get("source_session") == {"harness": tally.edges.harness, "sid": sid}
        and isinstance(f.get("fact_id"), str)
        and isinstance(f.get("at"), (float, int))
        and isinstance(f.get("result_at"), (float, int))
    )
    matches = {}
    for run in runs:
        if counts[run.activity] != 1 or targets.count(run.activity) != 1:
            continue
        event = {**run, "harness": tally.edges.harness, "sid": sid}
        key = _semantic_fact_from_event(event, "helper_finished", "tool_report", "")["fact_id"]
        if shown[key, run["at"], run["result_at"]] == 1:
            matches[key] = f"line_{targets.index(run.activity) + 1}"
    return matches


def local_helpers(
    config: RuntimeConfig,
    state: RuntimeState,
    row: Mapping[str, Any],
    facts: Sequence[Any],
    lines: Sequence[str],
    *,
    path: str | None = None,
    scan_bytes: int | None = None,
) -> dict[str, str]:
    harness, sid = str(row.get("harness")), str(row.get("sid"))
    if (
        harness not in ("claude", "codex")
        or not any(map(_activity, lines))
        or not any(isinstance(f, dict) and f.get("subject") == "helper" for f in facts)
    ):
        return {}
    path = path or observer.resolve_transcript(config, state, harness, sid)
    if not path:
        return {}
    if scan_bytes:
        config = dataclasses.replace(config, turn_scan_max_bytes=scan_bytes)
    goals = goal_texts_of(row)
    tally = (
        _claude_tally(config, path, goal_texts=goals, remotes=state.ci_remotes)
        if harness == "claude"
        else _codex_tally(
            config,
            path,
            goal_texts=goals,
            remotes=state.ci_remotes,
            child_paths=observer.codex_child_rollouts(config, state, path),
        )
    )
    return helper_matches(tally, sid, lines, facts) if tally else {}


def _helper_notice(record: dict[str, Any]) -> tuple[str, str, str] | None:
    # Attention can use a pasted notification to stop a clock. Evidence needs the
    # harness envelope, and only its header, before any helper-authored output.
    attachment = records.as_dict(record.get("attachment"))
    origin = records.as_dict(attachment.get("origin"))
    text = attachment.get("prompt")
    if (
        record.get("type") != "attachment"
        or attachment.get("commandMode") != "task-notification"
        or origin.get("kind") != "task-notification"
        or origin.get("producer") != "session-task"
        or not isinstance(text, str)
        or text.count("<task-notification>") != 1
        or text.count("</task-notification>") != 1
        or not text.strip().endswith("</task-notification>")
    ):
        return None
    header = re.split(r"<(?:result|summary)>", text.strip(), maxsplit=1)[0]
    header = header.removesuffix("</task-notification>")
    # Only complete, flat header fields are admissible. An attributed or nested
    # report opener must never leave its contents looking like header fields.
    if not re.fullmatch(r"<task-notification>(?:\s*<([a-z-]+)>[^<>]*</\1>)*\s*", header) or any(
        header.count(f"<{name}>") != 1 for name in ("task-id", "tool-use-id", "status")
    ):
        return None
    return (
        _notification_field(header, "tool-use-id"),
        _notification_field(header, "task-id"),
        _notification_field(header, "status"),
    )


def _helper_blocks(record: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    content = records.message_dict(record).get("content")
    if not isinstance(content, list):
        return
    for block in content:
        if not isinstance(block, dict):
            continue
        if record.get("type") == "assistant" and block.get("type") == "tool_use":
            key = block.get("id")
        elif record.get("type") == "user" and block.get("type") == "tool_result":
            key = block.get("tool_use_id")
        else:
            continue
        if isinstance(key, str) and key:
            yield key, block


@dataclasses.dataclass
class _HelperStream:
    # Keep these joins separate from Attention. A failure stops its clock, but
    # cannot establish that a helper finished the assigned work.
    directory: str = ""
    redirects: dict[str, list[float]] = dataclasses.field(default_factory=dict)
    names: dict[str, str] = dataclasses.field(default_factory=dict)
    activities: dict[str, tuple[str, str] | None] = dataclasses.field(default_factory=dict)
    calls: dict[str, float] = dataclasses.field(default_factory=dict)
    polls: dict[str, tuple[str, float]] = dataclasses.field(default_factory=dict)
    results: dict[str, tuple[float, str, str]] = dataclasses.field(default_factory=dict)
    notices: dict[tuple[str, str], tuple[float, str]] = dataclasses.field(default_factory=dict)
    outputs: dict[str, tuple[float, str]] = dataclasses.field(default_factory=dict)
    ambiguous: set[str] = dataclasses.field(default_factory=set)
    acknowledged: dict[str, str] = dataclasses.field(default_factory=dict)
    # An older dispatch can return last on the same tick. Preserve the
    # transcript order of terminal records independently of launch order.
    arrivals: dict[str, None] = dataclasses.field(default_factory=dict)

    def add(self, record: dict[str, Any], at: float) -> None:
        if notice := _helper_notice(record):
            call, task, status = notice
            if call in self.results and self.results[call][1] == task:
                self.arrivals[call] = None
            first = self.notices.setdefault((call, task), (at, status))
            if first[1] != status:
                self.ambiguous.add(call)
        blocks = list(_helper_blocks(record))
        for call, block in blocks:
            if block["type"] == "tool_use":
                self.launch(call, block, at, record.get("cwd"))
            elif len(blocks) != 1 or block.get("is_error", False) is not False:
                self.ambiguous.add(call)
            else:
                self.result(call, records.as_dict(record.get("toolUseResult")), at)

    def launch(self, call: str, block: dict[str, Any], at: float, cwd: Any) -> None:
        if call in self.calls or call in self.polls:
            self.ambiguous.add(call)
        args = block.get("input")
        if not isinstance(args, dict):
            self.ambiguous.add(call)
        elif block.get("name") in ("Agent", "Task"):
            self.calls[call] = at
            if isinstance(args.get("name"), str):
                self.names[call] = args["name"]
            self.activities[call] = (
                _activity(args.get("prompt"))
                if self.directory
                and cwd == self.directory
                and not args.get("isolation")
                and args.get("cwd", cwd) == cwd
                else None
            )
        elif block.get("name") == "SendMessage":
            target = args.get("to") or args.get("recipient")
            if isinstance(target, str):
                self.redirects.setdefault(target, []).append(at)
        elif block.get("name") == "TaskOutput" and isinstance(args.get("task_id"), str):
            task = args["task_id"]
            if task not in self.acknowledged:
                self.ambiguous.add(call)
            self.polls[call] = (task, at)
        else:
            self.ambiguous.add(call)

    def result(self, call: str, meta: dict[str, Any], at: float) -> None:
        if call in self.polls:
            task, started = self.polls[call]
            output = records.as_dict(meta.get("task"))
            state = output.get("status")
            if (
                output.get("task_id") == task
                and started <= at
                and state in ("completed", "failed", "killed")
            ):
                if output.get("task_type", "local_agent") != "local_agent":
                    state = "conflict"
                if task in self.acknowledged:
                    self.arrivals[self.acknowledged[task]] = None
                first = self.outputs.setdefault(call, (at, state))
                if first[1] != state:
                    self.ambiguous.add(call)
            return
        agent = _result_agent_id(meta)
        status = meta.get("status")
        if (
            not agent
            or status not in ("completed", "async_launched")
            or call not in self.calls
            or (call in self.results and self.results[call][1:] != (agent, status))
        ):
            self.ambiguous.add(call)
            return
        self.results.setdefault(call, (at, agent, status))
        self.acknowledged[agent] = call
        if status == "completed":
            self.arrivals[call] = None

    def finished(self, session: str, stream: str) -> Iterator[dict[str, Any]]:
        # A TaskOutput result names the task alone. It cannot disambiguate two
        # calls with the same agent id, even when the calls have different names.
        counts = Counter(agent for _, agent, _ in self.results.values())
        polled: dict[str, tuple[float, str]] = {}
        for poll, answer in self.outputs.items():
            task, started = self.polls[poll]
            owner = self.acknowledged.get(task)
            if owner is None or started < self.results[owner][0]:
                continue
            first = polled.setdefault(task, answer)
            if poll in self.ambiguous or first[1] != answer[1]:
                polled[task] = (answer[0], "conflict")
        for call in self.arrivals:
            ack, agent, status = self.results[call]
            if call in self.ambiguous or ack < self.calls[call]:
                continue
            ends = [
                self.notices.get((call, agent)),
                polled.get(agent) if counts[agent] == 1 else None,
            ]
            if status == "completed":
                ends.append((ack, status))
            valid = [end for end in ends if end and end[0] >= ack]
            if not valid or any(state != "completed" for _, state in valid):
                continue
            returned = min(valid)[0]
            yield _finished_helper(
                "Claude helper launch and return",
                (session, stream, call),
                self.calls[call],
                returned,
                None
                if any(
                    self.calls[call] <= at <= returned
                    for name in (agent, self.names.get(call, ""), "*")
                    for at in self.redirects.get(name, ())
                )
                else self.activities.get(call),
            )


def _helper_stream(
    rows: list[dict[str, Any]], session: str, directory: str, child: str = ""
) -> _HelperStream:
    pairs = _HelperStream(directory=directory)
    for record in rows:
        if (
            record.get("sessionId") != session
            or record.get("session_id", session) != session
            or record.get("isSidechain") is not bool(child)
            or record.get("agentId", "") != child
        ):
            continue
        at = _record_timestamp(record)
        if at and at > 0:
            pairs.add(record, at)
    return pairs


def _claude_helpers(scan: _CheckScan) -> Iterator[dict[str, Any]]:
    if scan.parent_failed:
        return
    session = os.path.basename(scan.source_reads[0][0]).removesuffix(".jsonl")
    yield from _helper_stream(scan.parent, session, scan.session_dir).finished(session, "parent")
    # Workflow and flat layouts can hold copies. Compare the joins before
    # publishing any of them, including failures that produced no return.
    streams: dict[str, _HelperStream] = {}
    conflicts: set[str] = set()
    for child, rows in zip(scan.child_ids, scan.children, strict=True):
        pairs = _helper_stream(rows, session, scan.session_dir, child)
        if streams.setdefault(child, pairs) != pairs:
            conflicts.add(child)
    for child, pairs in streams.items():
        if child not in conflicts:
            yield from pairs.finished(session, child)


def _tally_of(  # noqa: PLR0913 - the scan's own facts ride beside what it reads
    parent: list[dict[str, Any]],
    subagents: list[list[dict[str, Any]]],
    unread: int,
    reads_from: float | None = None,
    *,
    session_dir: str,
    named_unread: bool = False,
    parent_failed: bool = False,
    orphan_unread: bool = False,
    declared: project_scripts.Declarations | None = None,
    ci_binding: _CiBinding | None = None,
    compass_calls: frozenset[str] = frozenset(),
    helpers: Iterable[dict[str, Any]] = (),
) -> _ToolReportTally:
    """One tally over a parent's calls and its subagents', in call time order.

    Each transcript keeps its own order and the streams are merged by call
    time, the parent's first at a tie, so a session with no subagent reads
    exactly as it did. Call time, not result time, orders them, because every
    change comparison is by call time (the 2026-09-27 amendment's item 4); the
    result time still picks a check's latest run, across both.

    `reads_from` is the latest of where a cut read begins and the newest time
    an unread child can hold. A pass before it is incomplete rather than
    dropped, since dropping calls would drop an older failure too. A named
    unavailable child makes every held pass incomplete without inventing a
    timestamp. A measured failure remains a failure.
    """
    tally = _ToolReportTally(
        _merged_check_results(parent, subagents), session_dir, declared, ci_binding
    )
    tally.compass_calls = compass_calls
    tally.reads_from = reads_from
    tally.scan["last_user_at"] = _last_person_at(parent)
    tally.named_unread = named_unread
    tally.parent_failed = parent_failed
    tally.orphan_unread = orphan_unread
    tally.helpers.extend(helpers)
    tally.completed_launch_calls = _stream_completed_background_calls(parent, subagents)
    for call in _merged_check_calls(parent, subagents):
        tally.add(*call)
    tally.last_turn_floor = _delegated_last_turn_floor(parent)
    _pair_background_launches(tally, parent, subagents)
    tally.scan["background_unpaired"] = sum(
        row["count"] for row in tally.launches.values() if row["completed_at"] is None
    )
    tally.scan.update(subagent_transcripts=len(subagents), subagent_transcripts_unread=unread)
    if reads_from is not None:
        tally.scan["reads_from"] = reads_from
    return tally


def _merged_check_results(
    parent: list[dict[str, Any]], subagents: list[list[dict[str, Any]]]
) -> dict[str, _Result]:
    """Keep check collisions parent-first; launch result aliases stay stream-owned."""
    results = _CheckResults()
    results.index_stream(parent, "")
    results.update(_tool_result_blocks(parent))
    results.update(
        {_launch_record_id(key, "parent"): found for key, found in list(results.items())}
    )
    for index, records_ in enumerate(subagents):
        results.index_stream(records_, f"{SUBAGENT_WORKER}:{index}")
        for call_id, found in _tool_result_blocks(records_, sidechain=True).items():
            results.setdefault(call_id, found)
            results[_launch_record_id(call_id, f"{SUBAGENT_WORKER}:{index}")] = found
    return results


def _child_check_calls(
    child: list[dict[str, Any]], stream: str
) -> Iterator[tuple[float, str, str, str, dict[str, Any], str]]:
    for call in _claude_tool_uses(child, sidechain=True):
        yield (*call[:-1], stream)


def _merged_check_calls(
    parent: list[dict[str, Any]], subagents: list[list[dict[str, Any]]]
) -> Iterator[tuple[float, str, str, str, dict[str, Any], str]]:
    """Parent first at equal call times, matching the published work record."""
    streams = [
        _claude_tool_uses(parent),
        *(
            _child_check_calls(child, f"{SUBAGENT_WORKER}:{index}")
            for index, child in enumerate(subagents)
        ),
    ]
    return heapq.merge(*streams, key=lambda row: row[0])


# The tallies one press has built, keyed by what built them. A press lists its checks through
# `collect` and reads their output tails through `press_checks`, and each built the whole tally: on
# an 18-hour session whose 282 subagents a press reads, that was 34 seconds each (2026-10-28).
_PRESS_TALLIES: contextvars.ContextVar[dict[tuple[object, ...], _ToolReportTally] | None] = (
    contextvars.ContextVar("press_tallies", default=None)
)


@contextlib.contextmanager
def shared_tallies() -> Iterator[None]:
    """Within the block, one tally per session and bounds, built once and read by every caller."""
    token = _PRESS_TALLIES.set({})
    try:
        yield
    finally:
        _PRESS_TALLIES.reset(token)


def _claude_tally(
    config: RuntimeConfig,
    transcript_path: str,
    *,
    max_bytes: int | None = None,
    child_paths: Sequence[str] | None = None,
    goal_texts: Iterable[str] = (),
    remotes: git_status.StampCache | None = None,
) -> _ToolReportTally:
    shared = _PRESS_TALLIES.get()
    goal_texts = tuple(goal_texts)
    key = (
        transcript_path,
        config.turn_scan_max_bytes,
        max_bytes,
        None if child_paths is None else tuple(child_paths),
        goal_texts,
        id(remotes),
    )
    if shared is not None and key in shared:
        return shared[key]
    tally = _built_tally(
        config,
        transcript_path,
        max_bytes=max_bytes,
        child_paths=child_paths,
        goal_texts=goal_texts,
        remotes=remotes,
    )
    if shared is not None:
        shared[key] = tally
    return tally


def _built_tally(
    config: RuntimeConfig,
    transcript_path: str,
    *,
    max_bytes: int | None = None,
    child_paths: Sequence[str] | None = None,
    goal_texts: Iterable[str] = (),
    remotes: git_status.StampCache | None = None,
) -> _ToolReportTally:
    scan = _live_check_scan(
        config,
        transcript_path,
        max_bytes=max_bytes,
        child_paths=child_paths,
        goal_texts=goal_texts,
        remotes=remotes,
    )
    return _tally_from_scan(scan)


def _compass_launcher_calls(scan: _CheckScan) -> frozenset[str]:
    # The turn detector imports the reading producer, which imports this module.
    from . import compass_turns  # noqa: PLC0415

    return compass_turns.launcher_calls(scan.source_reads[0][0], _claude_tool_uses(scan.parent))


def _tally_from_scan(scan: _CheckScan) -> _ToolReportTally:
    return _tally_of(
        scan.parent,
        scan.children,
        scan.unread,
        scan.horizon,
        named_unread=scan.named_unread,
        parent_failed=scan.parent_failed,
        orphan_unread=scan.orphan_unread,
        session_dir=scan.session_dir,
        declared=scan.declared,
        ci_binding=scan.ci_binding,
        compass_calls=_compass_launcher_calls(scan),
        helpers=_claude_helpers(scan),
    )


def _mtime(path: str) -> float | None:
    try:
        return os.stat(path).st_mtime
    except OSError:
        return None


class _WindowNotRequested:
    __slots__ = ()


_WINDOW_NOT_REQUESTED = _WindowNotRequested()


# The first codex-cli whose rollout records a command's exit status as a field: every 0.149+
# rollout that ran a command carries a `CommandExecution` item and none before it does (1,086
# rollouts, `docs/captures/codex/tool-calls-0.149-0.164-macos.jsonl`).
CODEX_FIRST_STRUCTURED = (0, 149)
# How Codex runs a command: `[<shell>, -c | -lc, <script>]` on all 70,012 recorded items, the shell
# always `/bin/bash`. Any other shape is a call whose effect is not read.
_CODEX_SHELLS = frozenset({"bash", "sh", "zsh"})
_CODEX_SHELL_FLAGS = frozenset({"-c", "-lc"})
# The calls that ran a shell before 0.149 wrote a command item, by their names.
_CODEX_SHELL_CALLS = frozenset(
    {"shell", "shell_command", "exec_command", "exec", "local_shell_call"}
)
# Delegation: a child thread writes its commands into its own rollout (`_codex_children`). Where no
# caller looked for the children, each call that names a child marks the pass incomplete, so a read
# clipped past the spawn still sees one a later call waits on, messages or closes (local counts
# 1,549 `wait_agent`, 753 `send_message`).
_CODEX_SUBAGENT_CALLS = frozenset(
    {"spawn_agent", "wait_agent", "send_message", "followup_task", "interrupt_agent", "close_agent"}
)
# Input to a process an earlier call left running. What it ran is not read, so it ages a pass;
# an empty `chars` is a poll for output and changes nothing.
_CODEX_STDIN_CALL = "write_stdin"
_CODEX_SUBAGENT_ITEMS = frozenset({"SubAgentActivity", "CollabAgentToolCall"})
# A `spawn_agent` that failed, by the whole of its output: the four forms all 27 local text outputs
# take (19, 5, 2 and 1). A JSON object answers the other 588. Any other answer, text included, keeps
# the spawn counted, so a form this does not know can only hold a pass incomplete, never complete.
# A match is anchored and linear, and nothing is parsed.
_CODEX_SPAWN_FAILED_RE = re.compile(
    r"collab spawn failed: [^\n]*"
    r"|Full-history forked agents inherit the parent agent type[^\n]*"
    r"|agent path `[^`\n]*` already exists"
    r"|Provide either message or items, but not both"
)
# A command's output may reach about 1 MiB. Redaction runs over the window read, and only the last
# lines are ever read as a result, so the window is the output's end (p99 measured 65 KB).
CODEX_OUTPUT_READ_CHARS = 64 * 1024


def _codex_version(text: object) -> tuple[int, int] | None:
    found = re.match(r"(\d+)\.(\d+)", text) if isinstance(text, str) else None
    return (int(found[1]), int(found[2])) if found else None


def _codex_ms(value: object) -> float | None:
    """Milliseconds since the epoch, read only as a positive count below 2**53: an `Infinity` or
    `NaN` would otherwise be published, and a browser's `JSON.parse` refuses both."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not (math.isfinite(value) and 0 < value < 2**53):
        return None
    return float(value) / 1000


def _codex_cwd(raw: object) -> str:
    """The folder a command ran in, from Codex's `file://` URI, or "" where it is not plainly one.

    All 70,012 recorded items carry `file://` with an empty host and no percent-encoding. Anything
    else is not decoded and the folder is unknown, as for a `cd` Compass cannot follow: a host,
    another scheme, an encoding, a query or a relative form would otherwise publish a path that is
    not where the command ran.
    """
    if not isinstance(raw, str) or not raw.startswith("file:///"):
        return ""
    path = raw[len("file://") :]
    if any(mark in path for mark in "%?#\0"):
        return ""
    return path if os.path.isabs(path) else ""


@dataclasses.dataclass
class _CodexRead:
    assignments: dict[str, tuple[float, Any, str]] = dataclasses.field(default_factory=dict)
    redirects: dict[str, list[float]] = dataclasses.field(default_factory=dict)
    directory: str = ""
    calls: list[tuple[float, str, str, str, dict[str, Any], str]] = dataclasses.field(
        default_factory=list
    )
    results: dict[str, _Result] = dataclasses.field(default_factory=dict)
    # When each call ended, by call id (`_ToolReportTally._changed_at`).
    ends: dict[str, float] = dataclasses.field(default_factory=dict)
    # Child threads the read names by their own ids ("" where an item names none), and how many
    # `spawn_agent` calls it holds; `_codex_children` compares both with the rollouts it found.
    launches: dict[str, list[tuple[str, float, str]]] = dataclasses.field(default_factory=dict)
    activities: dict[str, tuple[str, str] | None] = dataclasses.field(default_factory=dict)
    invalid_launches: set[str] = dataclasses.field(default_factory=set)
    launch_threads: dict[str, str] = dataclasses.field(default_factory=dict)
    threads: set[str] = dataclasses.field(default_factory=set)
    spawns: int = 0
    # The `spawn_agent` calls whose output says the spawn failed, by call id: no child follows them.
    spawn_failures: set[str] = dataclasses.field(default_factory=set)
    # Any other call that names a child: a wait, a message, a follow-up, an interrupt or a close.
    delegated: bool = False
    shell_calls: bool = False
    command_items: bool = False
    # The newest time any record read holds: the earliest an unreturned script can have ended.
    newest: float | None = None
    # `exec` scripts that sent input and never returned, by call id: `_codex_tally` dates each at
    # the newest record across the root and every child read, since a child can outlast its root.
    unreturned: list[str] = dataclasses.field(default_factory=list)
    # The latest "Process running" header Codex wrote for each session id: (time, call id).
    yields: dict[str, tuple[float, str]] = dataclasses.field(default_factory=dict)
    # The ids of the call items read, so a second item under one gets its own (`_codex_item`).
    item_ids: set[str] = dataclasses.field(default_factory=set)


def _codex_command(
    item: dict[str, Any], item_id: str, at: float, ended: float | None, found: _CodexRead
) -> None:
    """One `CommandExecution`: its script, folder, exit code and the end of its output.

    The script is read as Claude Code's `Bash` command is, through the same parser and lists. A
    nonzero exit is a failure. A negative one, a process Codex killed or timed out, and a missing or
    non-integer one record no result whatever the output's last line says: an unknown status is
    never success (item 1 of the ruling `codex_tool_reports` cites).
    """
    command = item.get("command")
    if not (
        isinstance(command, list)
        and len(command) == 3  # the measured shape: shell, flag, script
        and all(isinstance(word, str) for word in command)
        and os.path.basename(command[0]) in _CODEX_SHELLS
        and command[1] in _CODEX_SHELL_FLAGS
    ):
        found.calls.append((at, "", item_id, CODEX_UNREAD_TOOL, {}, ""))
        return
    found.calls.append(
        (at, _codex_cwd(item.get("cwd")), item_id, "Bash", {"command": command[2]}, "")
    )
    output = item.get("aggregated_output")
    block: dict[str, Any] = {
        "content": output[-CODEX_OUTPUT_READ_CHARS:] if isinstance(output, str) else ""
    }
    code = item.get("exit_code")
    exit_code = code if isinstance(code, int) and not isinstance(code, bool) else None
    known = exit_code is not None and exit_code >= 0
    if known:
        block["is_error"] = exit_code != 0
    found.results[item_id] = _Result(
        block, ended if ended is not None else at, None, exit_code, status_unknown=not known
    )


def _codex_patch(item: dict[str, Any], item_id: str, at: float, found: _CodexRead) -> None:
    """One `FileChange`: each changed path and its kind, never the patch's `content` or diff.

    A deleted path and the old path of a move are removals, which age a pass and are never shown
    as written; the new path of a move is a write.
    """
    changes = item.get("changes")
    found.results[item_id] = _Result({"is_error": item.get("status") != "completed"}, at)
    for path, change in changes.items() if isinstance(changes, dict) else ():
        kind = change.get("type") if isinstance(change, dict) else None
        moved_to = change.get("move_path") if isinstance(change, dict) else None
        if kind == "delete":
            found.calls.append(
                (at, "", item_id, CODEX_PATCH_TOOL, {"file_path": path, "removed": "deleted"}, "")
            )
        elif kind == "update" and isinstance(moved_to, str) and moved_to:
            found.calls.append(
                (at, "", item_id, CODEX_PATCH_TOOL, {"file_path": path, "removed": "moved"}, "")
            )
            found.calls.append((at, "", item_id, CODEX_PATCH_TOOL, {"file_path": moved_to}, ""))
        elif kind in ("add", "update"):
            found.calls.append((at, "", item_id, CODEX_PATCH_TOOL, {"file_path": path}, ""))
        else:
            found.calls.append((at, "", item_id, CODEX_UNREAD_TOOL, {}, ""))


def _codex_stdin(record: dict[str, Any], payload: dict[str, Any], found: _CodexRead) -> None:
    """A `write_stdin` call that sent input, as a call whose effect is not read, at its record's
    time. Arguments that do not parse are read as input: a guess that they only polled is what
    would leave a pass current."""
    try:
        arguments = json.loads(payload.get("arguments") or "")
    except (TypeError, ValueError):
        arguments = None
    chars = arguments.get("chars", "") if isinstance(arguments, dict) else None
    at = _record_timestamp(record)
    if (chars in ("", None) and isinstance(arguments, dict)) or at is None:
        return
    call_id = payload.get("call_id")
    found.calls.append(
        (
            at,
            "",
            call_id if isinstance(call_id, str) and call_id else f"stdin:{len(found.calls)}",
            CODEX_UNREAD_TOOL,
            {},
            "",
        )
    )


def _codex_own_id(item_id: str, at: float, taken: set[str]) -> str:
    """`item_id`, or where it is taken an id of its own from it and its start, which a later
    read of the same rollout gives it again."""
    if item_id not in taken:
        return item_id
    own = f"{item_id}@{round(at * 1000)}"
    while own in taken:
        own += "+"
    return own


_CODEX_CALL_ITEMS = frozenset({"CommandExecution", "FileChange", "McpToolCall"})


def _codex_item(
    record: dict[str, Any],
    payload: dict[str, Any],
    item: dict[str, Any],
    item_id: str,
    found: _CodexRead,
) -> None:
    """One completed item that is a call: its start is the call's time, and its end is kept.

    A second call item under an id already read is read under an id of its own, its id and start:
    under the first's, its result would replace the first's and its output travel as the first's
    tail, and refusing it outright turned a later failure into silence. No local rollout repeats
    one (0 of 87,106 call items; the 2,678 repeated ids are all `Reasoning` items).
    """
    started = _codex_ms(payload.get("started_at_ms"))
    ended = _codex_ms(payload.get("completed_at_ms"))
    at = started or ended or _record_timestamp(record)
    item_type = item.get("type")
    if at is None or item_type not in _CODEX_CALL_ITEMS:
        return
    item_id = _codex_own_id(item_id, at, found.item_ids)
    found.item_ids.add(item_id)
    if ended is not None:
        found.ends[item_id] = ended
    if item_type == "CommandExecution":
        found.command_items = True
        _codex_command(item, item_id, at, ended, found)
    elif item_type == "FileChange":
        _codex_patch(item, item_id, at, found)
    elif item.get("tool") == "js" or item.get("readOnlyHint") is not True:
        found.calls.append((at, "", item_id, CODEX_UNREAD_TOOL, {}, ""))


# Codex's own line for a command it left running, in the header of an `exec_command` or
# `write_stdin` output: 569 local outputs carry it (257 and 312), every one before the header's
# "Output:" line. What follows that line is the command's own printing, which can copy it.
_CODEX_RUNNING_RE = re.compile(r"^Process running with session ID (\d+)\s*$", re.MULTILINE)
_CODEX_OUTPUT_MARK = "\nOutput:\n"
_CODEX_YIELDING_CALLS = frozenset({"exec_command", _CODEX_STDIN_CALL})
# A `write_stdin` an `exec` script makes, and the object literal it is given. 6,710 of 58,345
# local scripts make one. It is read as a poll only where every mention of the tool is a direct call
# whose one argument is an object literal of plain keys and plain values, with exactly one `chars`,
# a literal empty string. Anything else is input: an alias, a subscript or a destructured name
# (where the call went is not read), a computed, escaped or unread key (in a literal the later key
# wins), and a tool picked from `tools` by a subscript whose key is not a literal (a string literal
# naming another tool, or an index into a local array of that name, picks nothing that sends input).
# Against the first reading, this moved two of the 6,750 local scripts that call `write_stdin` to
# input (a poll with a conditional value, a malformed literal) and 38 that never name it, each with
# a computed key on `tools`, which could name it; none of them mentions `stdin`.
_CODEX_SCRIPT_TOOL_RE = re.compile(r"\bwrite_stdin\b")
_CODEX_SCRIPT_PICK_RE = re.compile(
    r"""\btools\s*(?:\?\.\s*)?\[\s*(?:(["'`])[^"'`\\\n$]*\1\s*\]|\d[\d_]*\s*\])?"""
)
_CODEX_SCRIPT_CALL_RE = re.compile(r"\s*\(")
_JS_NAME = r"[A-Za-z_$][\w$]*"
_CODEX_SCRIPT_KEY_RE = re.compile(rf"""\s*(?:({_JS_NAME})|"({_JS_NAME})"|'({_JS_NAME})')\s*(:)?""")
_CODEX_SCRIPT_VALUE_RE = re.compile(
    rf"""\s*(?:(""|''|``)|"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|`[^`\\$]*`"""
    rf"""|-?\d[\d_]*(?:\.[\d_]+)?|{_JS_NAME}(?:\s*\.\s*{_JS_NAME})*)"""
)
_CODEX_SCRIPT_MARK_RE = re.compile(r"\s*([{},)])")


def _codex_script_polls(script: str, pos: int) -> bool:
    """Whether the call whose arguments begin at `pos` is `({...})` with one empty `chars`."""
    mark = _CODEX_SCRIPT_MARK_RE.match(script, pos)
    if mark is None or mark[1] != "{":
        return False
    pos, chars, empty = mark.end(), 0, False
    closed = _CODEX_SCRIPT_MARK_RE.match(script, pos)
    while closed is None or closed[1] != "}":
        key = _CODEX_SCRIPT_KEY_RE.match(script, pos)
        if key is None or not (key[4] or key[1]):
            return False
        value = _CODEX_SCRIPT_VALUE_RE.match(script, key.end()) if key[4] else None
        if key[4] and value is None:
            return False
        if (key[1] or key[2] or key[3]) == "chars":
            chars, empty = chars + 1, value is not None and value[1] is not None
        after = _CODEX_SCRIPT_MARK_RE.match(script, value.end() if value else key.end())
        if after is None or after[1] not in ",}":
            return False
        pos = after.end()
        closed = after if after[1] == "}" else _CODEX_SCRIPT_MARK_RE.match(script, pos)
    end = _CODEX_SCRIPT_MARK_RE.match(script, closed.end())
    return end is not None and end[1] == ")" and chars == 1 and empty


def _codex_script_sends_input(script: str) -> bool:
    """Whether an `exec` script may send `write_stdin` anything but an empty poll."""
    # A literal key that names `write_stdin` is a mention of it, which the loop below reads.
    if any(pick[0].rstrip()[-1] != "]" for pick in _CODEX_SCRIPT_PICK_RE.finditer(script)):
        return True
    for tool in _CODEX_SCRIPT_TOOL_RE.finditer(script):
        call = _CODEX_SCRIPT_CALL_RE.match(script, tool.end())
        if call is None or not _codex_script_polls(script, call.end()):
            return True
    return False


def _codex_output(
    record: dict[str, Any],
    payload: dict[str, Any],
    names: Mapping[str, str],
    scripts: dict[str, float | None],
    found: _CodexRead,
) -> None:
    """A call's output: when an `exec` script that sent input returned, and Codex's own line for a
    command it left running, read once and only from the header before "Output:". Nothing else of
    the output is read or kept."""
    call_id = payload.get("call_id")
    at = _record_timestamp(record)
    if not isinstance(call_id, str) or at is None:
        return
    if call_id in scripts:
        scripts[call_id] = at
    output = payload.get("output")
    if (
        names.get(call_id) == "spawn_agent"
        and call_id not in found.spawn_failures
        and isinstance(output, str)
        and _CODEX_SPAWN_FAILED_RE.fullmatch(output.strip())
    ):
        found.spawn_failures.add(call_id)
        found.spawns -= 1
    if names.get(call_id) not in _CODEX_YIELDING_CALLS or not isinstance(output, str):
        return
    header, mark, _printed = output.partition(_CODEX_OUTPUT_MARK)
    running = _CODEX_RUNNING_RE.search(header) if mark else None
    if running and at >= found.yields.get(running[1], (at, ""))[0]:
        found.yields[running[1]] = (at, call_id)


def _codex_running(found: _CodexRead) -> None:
    """Each session Codex reported a command still running in, as one call whose effect is not
    read, dated and ended at that session's latest header: Claude Code's background launch, dated
    where the record last says it ran. It ages a pass that began at or before then and none after.
    No item is matched to it: a command whose item was written began at or before the header and
    ended at or after it, so the item already ages every pass the header would.
    [amendment](docs/design-reading-a-session.md#amended-2026-10-30-owner-dec-23-applied-to-codex)
    """
    for session, (at, call_id) in found.yields.items():
        running = f"running:{call_id}:{session}"
        found.calls.append((at, "", running, CODEX_UNREAD_TOOL, {}, ""))
        found.ends[running] = at


def _unique_arguments(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def _codex_assignment(
    found: _CodexRead, payload: dict[str, Any], call_id: str, repeated: bool, at: float | None
) -> None:
    if repeated or call_id in found.launch_threads:
        found.activities[call_id] = None
        return
    name = payload.get("name")
    if payload.get("type") != "function_call" or name not in (
        "spawn_agent",
        "followup_task",
        "send_message",
    ):
        return
    raw = payload.get("arguments")
    try:
        args = (
            records.as_dict(json.loads(raw, object_pairs_hook=_unique_arguments))
            if isinstance(raw, str)
            else {}
        )
    except (ValueError, RecursionError):
        return
    target = args.get("target")
    if name == "send_message":
        if isinstance(target, str):
            found.redirects.setdefault(target, []).append(at or 0)
        return
    if not at or ("items" in args or (name == "followup_task" and not target)):
        return
    found.assignments[call_id] = (at, target, payload.get("turn_id", ""))
    found.activities[call_id] = _activity(args.get("message"))


def codex_calls(rollout: list[dict[str, Any]]) -> _CodexRead:  # noqa: C901 - one branch per row kind
    """A Codex rollout's calls in the tally's `(at, cwd, call id, tool, input, worker)` shape.

    Read from `event_msg` rows of type `item_completed`: a command and a patch as the tally reads
    Claude Code's `Bash` and write calls, and a tool whose effect on files is not read as a call
    that ages every earlier pass (the `js` tool whatever its hint says, since it can write through
    Node, and any connector call not marked `readOnlyHint: true`), as is a `write_stdin` that sent
    input, top-level or inside an `exec` script, and a session Codex reported a command still
    running in (`_codex_running`). Codex writes an item only when the call ends, so the call's time
    is its `started_at_ms` and its `completed_at_ms` is kept as `ends`, the time a change is dated
    by. A script that never returned has no end here; `_codex_tally` gives it one.
    """
    found = _CodexRead()
    names: dict[str, str] = {}
    # `exec` scripts that sent input, by call id, and when each returned (None until it has).
    scripts: dict[str, float | None] = {}
    for record in rollout:
        payload = record.get("payload")
        if not isinstance(payload, dict):
            continue
        found.newest = _later(found.newest, _record_timestamp(record))
        kind = payload.get("type")
        if record.get("type") == "response_item" and kind in (
            "function_call",
            "custom_tool_call",
            "local_shell_call",
        ):
            name = "local_shell_call" if kind == "local_shell_call" else payload.get("name")
            call_id = payload.get("call_id")
            if isinstance(call_id, str) and isinstance(name, str):
                _codex_assignment(
                    found, payload, call_id, call_id in names, _record_timestamp(record)
                )
                names[call_id] = name
            found.spawns += name == "spawn_agent"
            # A spawn is counted rather than flagged, so one that failed names no child.
            found.delegated = found.delegated or (
                name in _CODEX_SUBAGENT_CALLS and name != "spawn_agent"
            )
            found.shell_calls = found.shell_calls or name in _CODEX_SHELL_CALLS
            if name == _CODEX_STDIN_CALL and kind == "function_call":
                _codex_stdin(record, payload, found)
            elif name == "exec" and kind == "custom_tool_call":
                _codex_script(record, payload, scripts, found)
            continue
        if record.get("type") == "response_item" and kind in (
            "function_call_output",
            "custom_tool_call_output",
        ):
            _codex_output(record, payload, names, scripts, found)
            continue
        item = payload.get("item")
        if (
            record.get("type") != "event_msg"
            or kind != "item_completed"
            or not isinstance(item, dict)
        ):
            continue
        item_type, item_id = item.get("type"), item.get("id")
        if item_type in _CODEX_SUBAGENT_ITEMS:
            thread = item.get("agent_thread_id")
            if item_type == "SubAgentActivity" and item.get("kind") == "started":
                _record_dispatch(
                    found, records.as_dict(rollout[0].get("payload")).get("id"), payload, item
                )
            found.threads.add(thread if isinstance(thread, str) and thread else "")
            continue
        if isinstance(item_id, str) and item_id:
            _codex_item(record, payload, item, item_id, found)
    found.unreturned = [call_id for call_id, returned in scripts.items() if returned is None]
    found.ends.update({call_id: at for call_id, at in scripts.items() if at is not None})
    _codex_running(found)
    found.calls.sort(key=lambda call: call[0])
    return found


def _codex_script(
    record: dict[str, Any],
    payload: dict[str, Any],
    scripts: dict[str, float | None],
    found: _CodexRead,
) -> None:
    """An `exec` script that sends input to a running command, as a call whose effect is not read,
    from the script's start to its return: where in the script the input went is not recorded."""
    script = payload.get("input")
    at = _record_timestamp(record)
    call_id = payload.get("call_id")
    if not isinstance(script, str) or at is None or not _codex_script_sends_input(script):
        return
    call_id = call_id if isinstance(call_id, str) and call_id else f"script:{len(found.calls)}"
    scripts[call_id] = None
    found.calls.append((at, "", call_id, CODEX_UNREAD_TOOL, {}, ""))


class _CodexScan(NamedTuple):
    rollout: list[dict[str, Any]]
    read: runtime_io.TranscriptRead
    session_dir: str
    unreadable: bool
    found: _CodexRead
    # The thread that spawned this rollout, "" for a root or where its head says nothing.
    parent: str = ""
    session: str = ""


def _codex_parent(head: dict[str, Any], _path: str = "") -> str:
    meta = records.as_dict(head.get("payload")) if head.get("type") == "session_meta" else {}
    return transcripts.codex_parent(meta) or ""


def _codex_parent_of(config: RuntimeConfig, path: str) -> str:
    """`_codex_parent` for a rollout the budget did not reach. A link is not followed, as its body
    is not read."""
    if os.path.islink(path):
        return ""
    return _codex_parent(runtime_io.read_first_json(config, path))


def _codex_scan(
    config: RuntimeConfig,
    rollout_path: str,
    budget: runtime_io.ReadBudget,
    *,
    follow_links: bool = False,
) -> _CodexScan:
    """The rollout's newest records under the check scan's byte budget, and its own head."""
    read = runtime_io.scan_reverse_lines(config, rollout_path, budget, follow_links=follow_links)
    rollout = _scan_records(read)
    head = runtime_io.read_first_json(config, rollout_path)
    meta = head.get("payload") if head.get("type") == "session_meta" else None
    meta = meta if isinstance(meta, dict) else {}
    version = _codex_version(meta.get("cli_version"))
    cwd = meta.get("cwd")
    found = codex_calls(rollout)
    found.directory = cwd if isinstance(cwd, str) and os.path.isabs(cwd) else ""
    # A rollout with no structured exit status is not read at all: zero commands counted on a
    # record whose commands are unreadable is the schema, not the session. Where the head names no
    # version, shell calls with no command item say the same.
    unreadable = (version is not None and version < CODEX_FIRST_STRUCTURED) or (
        version is None and found.shell_calls and not found.command_items
    )
    return _CodexScan(
        rollout,
        read,
        cwd if isinstance(cwd, str) and os.path.isabs(cwd) else "",
        unreadable,
        found,
        _codex_parent(head),
        meta.get("session_id", ""),
    )


def _codex_thread_of(path: str) -> str:
    """A rollout's thread id, from its file name: every local rollout's name ends with the id its
    head carries (1,087 of 1,087), so a child is known without reading it."""
    stem = os.path.basename(path)[: -len(".jsonl")]
    return stem[-36:]


class _CodexChildren(NamedTuple):
    calls: list[tuple[float, str, str, str, dict[str, Any], str]]
    results: dict[str, _Result]
    ends: dict[str, float]
    read: int
    unread: int
    horizon: float | None
    # Children a read names, or spawned, that no rollout was found for.
    missing: int = 0
    # Whether every pass is incomplete whatever its time: a missing child, or an unread one inside
    # the part of the root read.
    withheld: bool = False
    # The newest record any child read holds, and its scripts that never returned, by prefixed id.
    newest: float | None = None
    unreturned: tuple[str, ...] = ()
    helpers: tuple[dict[str, Any], ...] = ()
    ambiguous_parent: bool = False


def _codex_child_calls(
    child: _CodexRead, prefix: str, worker: str, taken: set[str], found: _CodexChildren
) -> list[str]:
    """One child's calls, results and ends under its prefix, and its unreturned scripts' ids.

    An id already taken, by the root or an earlier child, keeps the first; the later one's calls,
    result and end are read under an id of their own (`_codex_own_id`), so neither a forged root id
    nor a second rollout can put its result in place of another's, and no failure becomes silence.
    """
    started = {call[2]: call[0] for call in reversed(child.calls)}
    ids = started.keys() | child.results.keys() | child.ends.keys()
    own: dict[str, str] = {}
    for key in sorted(ids):
        named = prefix + key
        if named in taken:
            named = _codex_own_id(named, started.get(key, child.ends.get(key, 0.0)), taken)
        taken.add(named)
        own[key] = named
    found.calls.extend(
        (at, cwd, own[call_id], tool, tool_input, worker)
        for at, cwd, call_id, tool, tool_input, _worker in child.calls
    )
    found.results.update({own[key]: result for key, result in child.results.items()})
    found.ends.update({own[key]: at for key, at in child.ends.items()})
    return [own[key] for key in child.unreturned]


def _agrees(fields: dict[str, Any], **expected: str) -> bool:
    return all(fields.get(key, value) == value for key, value in expected.items())


def _record_dispatch(
    found: _CodexRead, root: Any, payload: dict[str, Any], item: dict[str, Any]
) -> None:
    thread = item.get("agent_thread_id")
    call = item.get("id")
    turn = payload.get("turn_id")
    started = _codex_ms(payload.get("started_at_ms"))
    if not isinstance(thread, str) or not thread:
        found.invalid_launches.add("")
        return
    if (
        not isinstance(call, str)
        or not call
        or not isinstance(turn, str)
        or not turn
        or not started
        or payload.get("thread_id") != root
        or not _agrees(payload, session_id=root, call_id=call, root_turn_id=turn)
        or not _agrees(item, call_id=call, turn_id=turn, session_id=root)
        or not _agrees(
            records.as_dict(payload.get("turn_attribution")), turn_id=turn, root_turn_id=turn
        )
    ):
        found.invalid_launches.add(thread)
        return
    if call in found.launch_threads:
        found.invalid_launches.update((thread, found.launch_threads[call]))
    if call in found.assignments:
        at, target, source_turn = found.assignments[call]
        if at > started or target not in (None, thread) or source_turn not in ("", turn):
            found.activities[call] = None
    found.launch_threads[call] = thread
    found.launches.setdefault(thread, []).append((call, started, turn))


def _turn_matches(
    payload: dict[str, Any], root: str, thread: str, turn: str, dispatch: tuple[str, float, str]
) -> bool:
    call, _, parent_turn = dispatch
    attribution = payload.get("turn_attribution", {})
    return isinstance(attribution, dict) and all(
        _agrees(
            fields,
            session_id=root,
            root_thread_id=root,
            parent_thread_id=root,
            thread_id=thread,
            turn_id=turn,
            parent_turn_id=parent_turn,
            root_turn_id=parent_turn,
            call_id=call,
            parent_call_id=call,
        )
        for fields in (payload, attribution)
    )


def _codex_helpers(
    root: str,
    parent: str,
    thread: str,
    launches: list[tuple[str, float, str]],
    rows: list[dict[str, Any]],
    activities: Mapping[str, tuple[str, str] | None] | None = None,
    redirects: Sequence[float] = (),
) -> Iterator[dict[str, Any]]:
    # Validate the entire sequence before yielding. Skipping one bad interval
    # would let its neighbour inherit a completion in the same thread.
    if not launches or not rows or parent != root or thread == root:
        return
    meta = records.as_dict(rows[0].get("payload"))
    spawn = records.as_dict(
        records.as_dict(records.as_dict(meta.get("source")).get("subagent")).get("thread_spawn")
    )
    call, _, turn = launches[0]
    if (
        rows[0].get("type") != "session_meta"
        or meta.get("id") != thread
        or not _agrees(meta, session_id=root, thread_id=thread)
        or not all(
            _agrees(
                fields,
                parent_thread_id=root,
                root_thread_id=root,
                parent_call_id=call,
                call_id=call,
                parent_turn_id=turn,
                root_turn_id=turn,
            )
            for fields in (meta, spawn)
        )
    ):
        return
    yield from _paired_turns(root, thread, launches, rows[1:], activities, redirects)


def _paired_turns(  # noqa: C901, PLR0912 - refuse the sequence at its first ambiguous endpoint
    root: str,
    thread: str,
    launches: list[tuple[str, float, str]],
    rows: list[dict[str, Any]],
    activities: Mapping[str, tuple[str, str] | None] | None = None,
    redirects: Sequence[float] = (),
) -> Iterator[dict[str, Any]]:
    turns: dict[str, tuple[str, float, str]] = {}
    ends: dict[str, float] = {}
    failed: set[str] = set()
    current = ""
    previous = 0.0
    for row in rows:
        if row.get("type") == "session_meta":
            return
        payload = records.as_dict(row.get("payload"))
        kind = payload.get("type")
        if row.get("type") != "event_msg" or kind not in (
            "task_started",
            "task_complete",
            "turn_aborted",
        ):
            continue
        turn = payload.get("turn_id")
        at = _record_timestamp(row)
        if not isinstance(turn, str) or not turn or not at or at < previous:
            return
        if kind == "task_started":
            if turn in turns or len(turns) >= len(launches) or (current and current not in ends):
                return
            dispatch = launches[len(turns)]
            if not previous < dispatch[1] <= at:
                return
            turns[turn] = dispatch
            current = turn
        if turn != current or not _turn_matches(payload, root, thread, turn, turns[turn]):
            return
        if kind != "task_started":
            ends.setdefault(turn, at)
            if (
                kind == "turn_aborted"
                or payload.get("error")
                or payload.get("status", "completed") != "completed"
            ):
                failed.add(turn)
        previous = at
    if len(turns) != len(launches):
        return
    for turn, (call, started, _) in turns.items():
        if turn in ends and turn not in failed:
            yield _finished_helper(
                "Codex helper launch and return",
                (root, thread, call, turn),
                started,
                ends[turn],
                None
                if any(not at or started <= at <= ends[turn] for at in redirects)
                else (activities or {}).get(call),
            )


def _reaches_root(
    config: RuntimeConfig,
    root: str,
    parent: str,
    paths: dict[str, str],
    verified: dict[str, bool],
) -> bool:
    """Validate each intermediate head once, including ancestors outside the body budget."""
    seen = set()
    while parent not in verified:
        path = paths.get(parent)
        if not path or parent in seen or os.path.islink(path):
            break
        seen.add(parent)
        head = runtime_io.read_first_json(config, path)
        meta = records.as_dict(head.get("payload"))
        if meta.get("id") != parent or meta.get("session_id", root) != root:
            break
        parent = _codex_parent(head)
    reaches = verified.get(parent, False)
    verified.update(dict.fromkeys(seen, reaches))
    return reaches


def _codex_children(
    config: RuntimeConfig,
    root: _CodexRead,
    root_thread: str,
    child_paths: Sequence[str],
    budget: runtime_io.ReadBudget,
    horizon: float | None,
) -> _CodexChildren:
    """Each child rollout the root's session holds, read through the same adapter as the root.

    The bytes come from the root's own budget, newest child first, so reading the children never
    reads more than the root alone could; this is the Claude Code subagent read
    (`_live_check_scan`) on Codex's files. A child not read in it, one that failed, one whose
    version records no exit status, and a second rollout of a thread already read are unread, and
    a pass before its last write is incomplete, every pass where a read names it or its last write
    falls inside the part of the root read; a clipped one moves that line to the oldest record
    read. Every call id is prefixed with the child's thread, an id already taken gets one of its own
    (`_codex_child_calls`), and each call carries its child as its worker, which labels it subagent
    work.
    [amendment](docs/design-reading-a-session.md#amended-2026-10-30-owner-dec-23-applied-to-codex)
    """
    read_from = horizon
    paths = sorted(child_paths, key=lambda path: (-(_mtime(path) or 0), path))
    found = _CodexChildren([], {}, {}, 0, 0, horizon)
    helpers: list[dict[str, Any]] = []
    counts = Counter(_codex_thread_of(path) for path in paths)
    unique = {_codex_thread_of(p): p for p in paths if counts[_codex_thread_of(p)] == 1}
    verified = {root_thread: True} if root_thread else {}
    named = {root_thread: {thread for thread in root.threads if thread}}
    anonymous = "" in root.threads or root.delegated
    spawns = {root_thread: root.spawns}
    parents: dict[str, str] = {}
    taken = {call[2] for call in root.calls} | root.results.keys() | root.ends.keys()
    threads_read: set[str] = set()
    newest: float | None = None
    unreturned: list[str] = []
    unread: list[tuple[str, float | None]] = []
    for index, path in enumerate(paths):
        mtime = _mtime(path)
        thread = _codex_thread_of(path)
        scan = (
            _codex_scan(config, path, budget, follow_links=False)
            if budget.remaining and thread not in threads_read
            else None
        )
        if scan is not None and (
            scan.session not in ("", root_thread)
            or not _reaches_root(config, root_thread, scan.parent, unique, verified)
        ):
            parents[path] = ""
            found = found._replace(ambiguous_parent=True)
            scan = None
        if scan is None or scan.unreadable or scan.read.failed or not scan.rollout:
            found = found._replace(unread=found.unread + 1, horizon=_later(found.horizon, mtime))
            unread.append((path, mtime))
            continue
        if not scan.read.complete:
            found = found._replace(horizon=_later(found.horizon, _oldest_at(scan.rollout) or mtime))
        parents[path] = scan.parent
        if (
            counts[thread] == 1
            and scan.read.complete
            and not root.invalid_launches.intersection(("", thread))
        ):
            helpers.extend(
                _codex_helpers(
                    root_thread,
                    scan.parent,
                    thread,
                    root.launches.get(thread, []),
                    scan.rollout,
                    root.activities
                    if root.directory and scan.session_dir == root.directory
                    else None,
                    root.redirects.get(thread, ()),
                )
            )
        child = scan.found
        threads_read.add(thread)
        named[thread] = named.get(thread, set()) | {name for name in child.threads if name}
        anonymous = anonymous or "" in child.threads or child.delegated
        spawns[thread] = spawns.get(thread, 0) + child.spawns
        newest = _later(newest, child.newest)
        worker = f"{SUBAGENT_WORKER}:{index}"
        unreturned += _codex_child_calls(child, f"{thread}/", worker, taken, found)
        found = found._replace(read=found.read + 1)
    missing = _codex_missing(config, paths, parents, named, spawns)
    if not missing and anonymous and not paths:
        missing = 1
    # An unread child the read names, or whose last write falls inside the part of the root read,
    # withholds every pass, as an unread Claude Code subagent the parent names does: its last write
    # bounds what it wrote, not a command it left running, and it may hold a failure no row lists.
    # An older one, unnamed, only moves the horizon.
    names = set().union(*named.values())
    within = any(
        _codex_thread_of(path) in names or read_from is None or mtime is None or mtime >= read_from
        for path, mtime in unread
    )
    return found._replace(
        unread=found.unread + missing,
        missing=missing,
        withheld=found.ambiguous_parent or bool(missing) or within,
        newest=newest,
        unreturned=tuple(unreturned),
        helpers=tuple(helpers),
    )


def _codex_missing(
    config: RuntimeConfig,
    paths: Sequence[str],
    parents: dict[str, str],
    named: dict[str, set[str]],
    spawns: dict[str, int],
) -> int:
    """Children a read names that the store does not hold, and each read rollout's spawns beyond
    the children whose heads name it as their parent. Counted per parent, so a child's child, found
    while its own parent went unread, never stands in for a sibling of that parent with no rollout.
    """
    found = {_codex_thread_of(path) for path in paths}
    absent = {thread: names - found for thread, names in named.items()}
    born: dict[str, int] = {}
    if any(spawns.values()):
        for path in paths:
            parent = parents[path] if path in parents else _codex_parent_of(config, path)
            born[parent] = born.get(parent, 0) + 1
    missing = len(set().union(*absent.values()))
    for thread, count in spawns.items():
        missing += max(0, count - born.get(thread, 0) - len(absent.get(thread, ())))
    return missing


def _codex_tally(
    config: RuntimeConfig,
    rollout_path: str,
    *,
    max_bytes: int | None = None,
    goal_texts: Iterable[str] = (),
    remotes: git_status.StampCache | None = None,
    child_paths: Sequence[str] | None = None,
) -> _ToolReportTally | None:
    """The tally of a Codex rollout's own calls and its subagents', or None where its commands
    cannot be read.

    `child_paths` are the session's child rollouts (`observer.codex_child_rollouts`), every
    descendant the store holds for it, wherever in the session it was spawned. None is a caller
    that did not look, and then every pass in a session whose read names a subagent is incomplete,
    as an unread Claude Code subagent's is: a child's write after a pass could otherwise leave the
    pass current.
    """
    shared = _PRESS_TALLIES.get()
    goal_texts = tuple(goal_texts)
    children_key = None if child_paths is None else tuple(child_paths)
    key = (
        "codex",
        rollout_path,
        config.turn_scan_max_bytes,
        max_bytes,
        children_key,
        goal_texts,
        id(remotes),
    )
    if shared is not None and key in shared:
        return shared[key]
    budget = _scan_budget(config, max_bytes)
    scan = _codex_scan(config, rollout_path, budget)
    if scan.unreadable:
        return None
    horizon = None if scan.read.complete else _oldest_at(scan.rollout) or _mtime(rollout_path)
    children = _codex_children(
        config, scan.found, _codex_thread_of(rollout_path), child_paths or (), budget, horizon
    )
    calls = sorted([*scan.found.calls, *children.calls], key=lambda call: call[0])
    tally = _ToolReportTally(
        {**scan.found.results, **children.results},
        scan.session_dir,
        _declared_scripts(config, rollout_path, scan.session_dir, scan.rollout, [], calls=calls),
        _CiBinding(config, rollout_path, goal_texts, remotes, claude_records=False),
        _CODEX_EDGES,
    )
    root = _codex_thread_of(rollout_path)
    head = scan.rollout[0] if scan.rollout else {}
    meta = records.as_dict(head.get("payload"))
    if (
        scan.read.complete
        and not scan.read.failed
        and head.get("type") == "session_meta"
        and meta.get("id") == root
        and meta.get("session_id", root) == root
        and meta.get("thread_id", root) == root
        and not any(row.get("type") == "session_meta" for row in scan.rollout[1:])
    ):
        tally.helpers.extend(children.helpers)
    tally.reads_from = children.horizon
    tally.change_ends = {**scan.found.ends, **children.ends}
    # A script that sent input and never returned may still be writing at the newest record read
    # anywhere in the session: a child's can outlast the root's last record, and the root's a
    # child's.
    newest = _later(scan.found.newest, children.newest) or 0.0
    for call_id in (*scan.found.unreturned, *children.unreturned):
        tally.change_ends[call_id] = newest
    tally.scan["last_user_at"] = _last_person_at(scan.rollout, "codex")
    tally.named_unread = children.withheld
    tally.parent_failed = scan.read.failed
    for call in calls:
        tally.add(*call)
    tally.scan.update(
        background_unpaired=0,
        subagent_transcripts=children.read,
        subagent_transcripts_unread=children.unread,
        unread_calls=tally.scan.get("unread_calls", 0),
    )
    if children.ambiguous_parent:
        tally.scan["ambiguous_parent"] = True
    if children.horizon is not None:
        tally.scan["reads_from"] = children.horizon
    if shared is not None:
        shared[key] = tally
    return tally


class _CodexReport(NamedTuple):
    """A Codex check read as a cache holds it: no tally, so no records, only what a page takes."""

    listing: _Listing
    scan: dict[str, Any]
    write_ats: tuple[float, ...]


def _codex_stamp(rollout_path: str, child_paths: Sequence[str] | None) -> tuple[Any, ...]:
    stamps: list[tuple[str, int, int]] = []
    for path in [rollout_path, *(child_paths or ())]:
        try:
            result = os.stat(path)
            stamps.append((path, result.st_size, result.st_mtime_ns))
        except OSError:
            stamps.append((path, -1, -1))
    return (child_paths is None, *stamps)


def _codex_cached[CachedT](
    cache: runtime_state.ExpiringCache | None,
    key: tuple[Any, ...],
    rollout_path: str,
    child_paths: Sequence[str] | None,
    read: Callable[[], CachedT],
) -> CachedT:
    """`read`'s result, held while the root's and every child's size and mtime stand and for
    `CODEX_CHECK_CACHE_SEC`. The key is the rollout and each bound the read depends on; the stamp
    carries the children, so one gained, lost or appended to is a different read.

    Without a cache, a caller that holds no state, it reads every time.
    """
    if cache is None:
        return read()
    key = (rollout_path, *key)
    stamp = _codex_stamp(rollout_path, child_paths)
    now = time.monotonic()
    hit, held = cache.get(key, stamp, now)
    if hit:
        return cast("CachedT", held)
    value = read()
    cache.put(key, stamp, value, now)
    return value


def codex_tool_reports(  # noqa: PLR0913 - each is one keyword its caller names
    config: RuntimeConfig,
    rollout_path: str,
    sid: str,
    *,
    max_bytes: int | None = None,
    window_start: float | _WindowNotRequested | None = _WINDOW_NOT_REQUESTED,
    index_provider: Callable[[], Any] | None = None,
    goal_texts: Iterable[str] = (),
    remotes: git_status.StampCache | None = None,
    listed_cap: int = TOOL_REPORT_MAX_ENTRIES,
    child_paths: Sequence[str] | None = None,
    cache: runtime_state.ExpiringCache | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """`claude_tool_reports` for a Codex session's rollout and its children's, codex-cli 0.149 and
    later.

    Reads each finished command's script, exit code, folder and output end, and each applied
    patch's paths and kinds, never its content, a subagent's included and labelled. A rollout with
    no structured exit status publishes no entry and only `commands_unreadable`, never a count.
    Published into the observed record only:
    [amendment](docs/design-reading-a-session.md#amended-2026-10-30-owner-dec-23-applied-to-codex)
    """

    def read() -> _CodexReport | None:
        tally = _codex_tally(
            config,
            rollout_path,
            max_bytes=max_bytes,
            goal_texts=goal_texts,
            remotes=remotes,
            child_paths=child_paths,
        )
        if tally is None:
            return None
        listing = tally.listing(listed_cap)
        return _CodexReport(
            listing, tally.report_scan(), tuple(w["at"] for w in tally.writes.values())
        )

    report = _codex_cached(
        cache,
        (
            "reports",
            config.turn_scan_max_bytes,
            config.git_probe_enabled,
            max_bytes,
            tuple(goal_texts),
            remotes is None,
            listed_cap,
        ),
        rollout_path,
        child_paths,
        read,
    )
    if report is None:
        return [], {"commands_unreadable": True}
    entries = _assemble_entries(
        "codex", sid, index_provider() if index_provider is not None else None, report.listing
    )
    scan = dict(report.scan)
    if not isinstance(window_start, _WindowNotRequested):
        scan["window_start"] = window_start
        scan["window_written_paths"] = sum(
            at > 0 and (window_start is None or at >= window_start) for at in report.write_ats
        )
    return entries, scan


def codex_check_press(
    config: RuntimeConfig,
    rollout_path: str,
    *,
    max_bytes: int | None = None,
    goal_texts: Iterable[str] = (),
    remotes: git_status.StampCache | None = None,
    child_paths: Sequence[str] | None = None,
    cache: runtime_state.ExpiringCache | None = None,
) -> PressChecks:
    """`claude_check_press` for a Codex rollout: the same scan and bounds as `codex_tool_reports`.

    Nothing is synthesized into a tail: Codex's own exit code is a field, never words Compass
    writes into what the command printed.
    """

    def read() -> PressChecks:
        tally = _codex_tally(
            config,
            rollout_path,
            max_bytes=max_bytes,
            goal_texts=goal_texts,
            remotes=remotes,
            child_paths=child_paths,
        )
        return PressChecks({}, frozenset()) if tally is None else _press(tally)

    return _codex_cached(
        cache,
        (
            "press",
            config.turn_scan_max_bytes,
            config.git_probe_enabled,
            max_bytes,
            tuple(goal_texts),
            remotes is None,
        ),
        rollout_path,
        child_paths,
        read,
    )


def _last_person_at(parent: list[dict[str, Any]], harness: str = "claude") -> float | None:
    """Parent-only human boundary, excluding tool results and injected messages."""
    times = []
    for record in parent:
        if observer.message_record_role(record) != "user":
            continue
        message = observer.parse_message_record(record)
        if message is not None and message.get("role") == "user":
            text = str(message.get("text") or "")
            if text and not records.injected_prompt(text, harness):
                at = _record_timestamp(record)
                if at is not None:
                    times.append(at)
    return max(times, default=None)


def _delegated_last_turn_floor(parent: list[dict[str, Any]]) -> float:
    stops = []
    conversation: str | None = None
    directions = []
    for record in parent:
        if claude_data.is_turn_stop_record(record, conversation):
            stops.append(_record_timestamp(record) or 0)
        if record.get("type") in ("user", "assistant"):
            conversation = record["type"]
        if claude_data.is_human_prompt_record(record):
            directions.append(_record_timestamp(record) or 0)
    stops.sort()
    return max([*directions, stops[-2] if len(stops) > 1 else 0])


def _notification_field(text: str, field: str) -> str:
    found = re.search(rf"<{field}>([^<>]*)</{field}>", text)
    return found.group(1).strip() if found else ""


def _result_metadata(
    parent: list[dict[str, Any]], *, sidechain: bool = False
) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for record in parent:
        if record.get("type") != "user" or (record.get("isSidechain") is True) is not sidechain:
            continue
        metadata = record.get("toolUseResult")
        content = records.message_dict(record).get("content")
        if not isinstance(metadata, dict) or not isinstance(content, list):
            continue
        for block in content:
            call_id = block.get("tool_use_id") if isinstance(block, dict) else None
            if isinstance(call_id, str):
                found[call_id] = metadata
    return found


def _launch_task_calls(
    metadata: dict[str, dict[str, Any]],
) -> dict[str, str]:
    found: dict[str, str] = {}
    for call_id, result in metadata.items():
        task_id = result.get("backgroundTaskId") or result.get("agentId")
        if isinstance(task_id, str):
            found[task_id] = call_id
    return found


def _task_output_completions(
    parent: list[dict[str, Any]],
    task_calls: dict[str, str],
    metadata: dict[str, dict[str, Any]],
    *,
    sidechain: bool = False,
) -> dict[str, float]:
    found: dict[str, float] = {}
    results = _tool_result_blocks(parent, sidechain=sidechain)
    for at, _cwd, call_id, name, tool_input, _worker in _claude_tool_uses(
        parent, sidechain=sidechain
    ):
        if name != "TaskOutput":
            continue
        result = results.get(call_id)
        task_id = tool_input.get("task_id")
        task = metadata.get(call_id, {}).get("task")
        paired = task_calls.get(task_id) if isinstance(task_id, str) else None
        if (
            paired
            and result is not None
            and result.block.get("is_error") is not True
            and isinstance(task, dict)
            and task.get("status") in {"completed", "failed", "killed"}
        ):
            found[paired] = result.at or at
    return found


def _notification_completions(
    parent: list[dict[str, Any]],
    task_calls: dict[str, str],
    *,
    sidechain: bool = False,
) -> dict[str, float]:
    found: dict[str, float] = {}
    call_tasks = {call_id: task_id for task_id, call_id in task_calls.items()}
    for record in parent:
        if (record.get("isSidechain") is True) is not sidechain:
            continue
        at = _record_timestamp(record)
        attachment = record.get("attachment")
        if (
            record.get("type") == "attachment"
            and isinstance(attachment, dict)
            and attachment.get("commandMode") == "task-notification"
        ):
            text = attachment.get("prompt")
        elif record.get("type") == "user":
            text = _tool_result_text(records.message_dict(record))
        else:
            continue
        if (
            at is None
            or not isinstance(text, str)
            or not text.lstrip().startswith("<task-notification>")
        ):
            continue
        for match in re.finditer(r"<task-notification>(.*?)</task-notification>", text, re.DOTALL):
            block = match.group(1)
            tool_id = _notification_field(block, "tool-use-id")
            task_id = _notification_field(block, "task-id")
            expected_task = call_tasks.get(tool_id)
            if task_id and expected_task is not None and task_id != expected_task:
                continue
            call_id = tool_id or task_calls.get(task_id, "")
            status = _notification_field(block, "status")
            terminal = status in {"completed", "failed", "killed"} or (
                not status and "<result>" in block and "</result>" in block
            )
            if call_id and terminal:
                found[call_id] = at
    return found


def _completed_background_calls(
    parent: list[dict[str, Any]], *, sidechain: bool = False
) -> dict[str, float]:
    metadata = _result_metadata(parent, sidechain=sidechain)
    task_calls = _launch_task_calls(metadata)
    return {
        **_task_output_completions(parent, task_calls, metadata, sidechain=sidechain),
        **_notification_completions(parent, task_calls, sidechain=sidechain),
    }


def _launch_record_id(call_id: str, stream: str) -> str:
    """A private launch key: identical raw tool ids in children cannot collide."""
    return f"{stream}/{call_id}" if stream else call_id


def _stream_completed_background_calls(
    parent: list[dict[str, Any]],
    subagents: list[list[dict[str, Any]]],
) -> dict[str, float]:
    found = _completed_background_calls(parent)
    for index, child in enumerate(subagents):
        found.update(
            {
                _launch_record_id(call_id, f"{SUBAGENT_WORKER}:{index}"): at
                for call_id, at in _completed_background_calls(child, sidechain=True).items()
            }
        )
    return found


def _pair_child_activity(
    tally: _ToolReportTally,
    subagents: list[list[dict[str, Any]]],
    task_calls: dict[str, str],
) -> None:
    for child in subagents:
        task_ids = {row.get("agentId") for row in child if isinstance(row.get("agentId"), str)}
        activity = max((_record_timestamp(row) or 0 for row in child), default=0)
        for task_id in task_ids:
            call_id = task_calls.get(str(task_id))
            if call_id in tally.launches and activity >= tally.launches[call_id]["at"]:
                tally.launches[call_id]["last_activity_at"] = activity
                tally.launches[call_id]["activity_seen"] = True


def _pair_background_launches(
    tally: _ToolReportTally,
    parent: list[dict[str, Any]],
    subagents: list[list[dict[str, Any]]],
) -> None:
    metadata = _result_metadata(parent)
    task_calls = _launch_task_calls(metadata)
    _pair_child_activity(tally, subagents, task_calls)
    for launch in tally.launches.values():
        if launch["completed_at"] is not None:
            launch["last_activity_at"] = max(launch["last_activity_at"], launch["completed_at"])


def _delegated_tally(
    config: RuntimeConfig, transcript_path: str, paths: Sequence[str]
) -> _ToolReportTally:
    scan = _live_check_scan(config, transcript_path, child_paths=paths)
    session_id = os.path.basename(transcript_path).removesuffix(".jsonl")
    # Calls, acknowledgements, completion pairing and turn boundaries must all
    # share the parent's native identity before they can earn a Stop exception.
    parent = [
        row
        for row in scan.parent
        if row.get("sessionId") == session_id and row.get("isSidechain") is not True
    ]
    return _tally_from_scan(scan._replace(parent=parent))


def delegated_work_status(
    config: RuntimeConfig,
    transcript_path: str | None,
    *,
    own_activity: float,
    now: float,
    state: RuntimeState | None = None,
    child_paths: Sequence[str] | None = None,
) -> tuple[dict[str, Any], float | None, int]:
    """Published counts and times, plus current-turn background task evidence.

    The collector's activity cap must start at that launch, not at a newer
    completed launch or a child's most recent write. Reuse this cached pairing
    so state and delegated counts cannot disagree about a completion.

    [DEC-23](docs/design-reading-a-session.md#amended-2026-10-04-owner-delegated-launches)
    """
    launches: list[dict[str, Any]] = []
    partial = False
    last_turn_floor = 0.0
    if transcript_path:
        stamps: list[tuple[str, int, int]] = []
        paths = _admitted_subagent_paths(transcript_path, child_paths)
        for path in [transcript_path, *paths]:
            try:
                stat_result = os.stat(path)
                stamps.append((path, stat_result.st_size, stat_result.st_mtime_ns))
            except OSError:
                stamps.append((path, -1, -1))
        stamp = tuple(stamps)
        hit = None
        if state is not None:
            with state.cache_lock:
                hit = state.delegated_work_cache.get(transcript_path)
        if hit is not None and hit[0] == stamp:
            launches, partial, last_turn_floor = hit[1:]
        else:
            tally = _delegated_tally(config, transcript_path, paths)
            launches = []
            for call_id, launch in tally.launches.items():
                result = tally.results.get(_launch_record_id(call_id, "parent"))
                launches.append(
                    {
                        **launch,
                        "explicit_background": call_id in tally.explicit_background_calls,
                        "acknowledged": result is not None
                        and result.block.get("is_error") is not True,
                    }
                )
            partial = tally.reads_from is not None or tally.parent_failed
            last_turn_floor = tally.last_turn_floor
            if state is not None:
                with state.cache_lock:
                    runtime_state.bounded_put(
                        state.delegated_work_cache,
                        transcript_path,
                        (stamp, launches, partial, last_turn_floor),
                        limit=config.max_cache_entries,
                    )
    unpaired = [
        row for row in launches if row["completed_at"] is None and not row.get("worker_kind")
    ]
    latest = max((row["at"] for row in launches), default=None)
    activity = max((row["last_activity_at"] for row in unpaired), default=None)
    last_turn_launch = any(row["at"] >= last_turn_floor for row in unpaired)
    quiet = max(activity, own_activity) if activity is not None and last_turn_launch else None
    published = {
        "delegated_launches": sum(row["count"] for row in launches)
        if transcript_path and (launches or not partial)
        else None,
        "delegated_unpaired": sum(row["count"] for row in unpaired)
        if transcript_path and (launches or not partial)
        else None,
        "delegated_latest_launch_at": latest,
        "delegated_last_activity_at": activity,
        "delegated_quiet_since": quiet if quiet is not None and now - quiet >= 30 * 60 else None,
        "delegated_visibility": (
            "not-recorded"
            if transcript_path is None
            else "partial"
            if partial
            else "unattributed"
            if any(not row["activity_seen"] for row in unpaired)
            else "linked"
            if unpaired
            else "recorded"
        ),
    }

    # Explicit Bash background tasks share the measured notification completion join.
    # Shell `&` lists and auto-backgrounded calls do not earn the parent Stop exception.
    waiting = [
        row
        for row in unpaired
        if row["at"] >= last_turn_floor
        and row["acknowledged"]
        and (
            row["source"] in {"Claude Agent call", "Claude Task call"}
            or (row["source"] == "Claude Bash call" and row.get("explicit_background") is True)
        )
        and runtime_sessions.is_fresh(config, now, row["at"], config.claude_tool_in_flight_max_sec)
    ]
    return (
        published,
        max((row["at"] for row in waiting), default=None),
        sum(row["count"] for row in waiting),
    )


def delegated_work_published(
    config: RuntimeConfig,
    transcript_path: str | None,
    *,
    own_activity: float,
    now: float,
    state: RuntimeState | None = None,
    child_paths: Sequence[str] | None = None,
) -> dict[str, Any]:
    published, _newest_unpaired, _waiting_count = delegated_work_status(
        config,
        transcript_path,
        own_activity=own_activity,
        now=now,
        state=state,
        child_paths=child_paths,
    )
    return published


def claude_tool_reports(  # noqa: PLR0913 - each is one keyword its caller names
    config: RuntimeConfig,
    transcript_path: str,
    sid: str,
    *,
    max_bytes: int | None = None,
    window_start: float | _WindowNotRequested | None = _WINDOW_NOT_REQUESTED,
    index_provider: Callable[[], Any] | None = None,
    goal_texts: Iterable[str] = (),
    remotes: git_status.StampCache | None = None,
    listed_cap: int = TOOL_REPORT_MAX_ENTRIES,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The listed checks and written paths, and the full-scan counts behind them,
    a subagent's included and labelled.

    Claude Code only, and published into the observed record only:
    [DEC-23](docs/design-reading-a-session.md#dec-23-a-claude-code-sessions-record-of-its-checks-may-show-the-work)
    """
    tally = _claude_tally(
        config, transcript_path, max_bytes=max_bytes, goal_texts=goal_texts, remotes=remotes
    )
    # Asked for after the tally has read. A message written meanwhile is later than every entry the
    # tally read, so it cannot belong to the position of one of them.
    entries = tally.entries(
        sid, index_provider() if index_provider is not None else None, cap=listed_cap
    )
    if not isinstance(window_start, _WindowNotRequested):
        tally.scan["window_start"] = window_start
        tally.scan["window_written_paths"] = sum(
            write["at"] > 0 and (window_start is None or write["at"] >= window_start)
            for write in tally.writes.values()
        )
    return entries, tally.report_scan()


def claude_open_call_at(config: RuntimeConfig, transcript_path: str) -> float | None:
    """When the newest tool call the transcript's tail has no result for was made, or None.

    Nothing records a call in flight until its result arrives, so a running turn's next step is
    invisible to the checks and writes the observed record lists. This reads it from the transcript
    itself, for the running-turn guard
    (`docs/design-reading-a-session.md#amended-2026-10-21-a-running-turn-is-unfinished`).
    A question put to the reader is not work going on, and a message the reader sent after a call
    closes it: an interrupted call is never answered, and nothing is running then. Read at press
    time and never stored.
    """
    open_calls: dict[str, float] = {}
    for line in runtime_io.read_tail(config, transcript_path):
        if not line.startswith("{"):
            continue
        record = _json_dict(line.encode("utf-8", "replace"))
        if record is None or record.get("isSidechain") is True:
            continue
        kind = record.get("type")
        blocks = records.as_list(records.message_dict(record).get("content"))
        if kind == "assistant":
            at = _record_timestamp(record)
            for block in blocks:
                if (
                    at is not None
                    and isinstance(block, dict)
                    and block.get("type") == "tool_use"
                    and block.get("name") not in claude_data.INPUT_TOOLS
                ):
                    open_calls[str(block.get("id"))] = at
        elif kind == "user":
            answered = [
                block.get("tool_use_id")
                for block in blocks
                if isinstance(block, dict) and block.get("type") == "tool_result"
            ]
            for call_id in answered:
                open_calls.pop(str(call_id), None)
            if len(answered) < len(blocks) or isinstance(
                records.message_dict(record).get("content"), str
            ):
                open_calls.clear()
    return max(open_calls.values(), default=None)


def _json_dict(raw: bytes) -> dict[str, Any] | None:
    try:
        record = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    return record if isinstance(record, dict) else None


class FrozenCheckCutoffUnreachableError(RuntimeError):
    """The parent's first future stamp or EOF is outside the check budget."""


def _frozen_check_scan(config: RuntimeConfig, transcript_path: str, until: float) -> _CheckScan:
    """One bounded forward pass finds each moment's cutoff and its evidence."""
    budget = _scan_budget(config)

    def future(raw: bytes) -> bool:
        record = _json_dict(raw)
        return record is not None and (at := _record_timestamp(record)) is not None and at > until

    parent_read = runtime_io.scan_stood_lines(transcript_path, budget, future)
    if not parent_read.cutoff_reached:
        raise FrozenCheckCutoffUnreachableError(
            "parent check cutoff unreachable within byte budget"
        )
    parent = _scan_records(parent_read)
    session_dir = transcript_path[: -len(".jsonl")]
    paths = sorted(
        _subagent_transcripts(transcript_path),
        key=lambda path: os.path.relpath(path, session_dir),
    )
    children: list[list[dict[str, Any]]] = []
    child_ids: list[str] = []
    source_reads: list[tuple[str, runtime_io.TranscriptRead | None]] = [
        (transcript_path, parent_read)
    ]
    read_ids: set[str] = set()
    unread_ids: set[str] = set()
    unread = 0
    horizon: float | None = None
    for path in paths:
        read = (
            runtime_io.scan_stood_lines(path, budget, future, follow_links=False)
            if budget.remaining
            else None
        )
        source_reads.append((path, read))
        if read is not None and read.cutoff_reached:
            got = _scan_records(read)
            if got:
                children.append(got)
                child_ids.append(_child_id(path))
                read_ids.add(_child_id(path))
                continue
            if read.byte_end and not read.lines:
                # Its first stamped record is later than the frozen moment.
                continue
        unread += 1
        unread_ids.add(_child_id(path))
        mtime = _mtime(path)
        horizon = _later(horizon, until if mtime is None else min(mtime, until))
    missing = _named_agent_ids(parent) - read_ids
    unread += len(missing - unread_ids)
    began_in = _session_directory(config, transcript_path, parent)
    return _CheckScan(
        parent,
        children,
        unread,
        horizon,
        # The parent is read from its start, so every unread child's work lies inside it.
        bool(missing or unread_ids),
        parent_read.failed,
        False,
        budget,
        tuple(source_reads),
        began_in,
        _declared_scripts(config, transcript_path, began_in, parent, children),
        _CiBinding(config, transcript_path),
        tuple(child_ids),
    )


def codex_source_prefix(config: RuntimeConfig, path: str, until: float) -> bytes:
    """A stable, bounded native prefix, ending before the first future record.

    Untimed records belong to the prefix in file order. They are never assigned a
    fabricated timestamp; the lifecycle parser decides whether they retire a stop.
    """
    before = transcript_stamp(path)
    if before is None:
        raise FrozenCheckCutoffUnreachableError("codex source unavailable")
    chunks: list[bytes] = []
    used = 0
    with os.fdopen(runtime_io.open_harness(path), "rb") as handle:
        while raw := handle.readline(config.turn_scan_max_bytes - used + 1):
            used += len(raw)
            if used > config.turn_scan_max_bytes:
                raise FrozenCheckCutoffUnreachableError("codex cutoff exceeds byte budget")
            record = _json_dict(raw)
            if record is None or not raw.endswith(b"\n"):
                raise FrozenCheckCutoffUnreachableError("codex source incomplete")
            at = _record_timestamp(record)
            if at is not None and at > until:
                break
            chunks.append(raw)
    if transcript_stamp(path) != before:
        raise FrozenCheckCutoffUnreachableError("codex source moved")
    return b"".join(chunks)


_CUT_PREFIX = "compass-codex-cut-"


@contextlib.contextmanager
def _cut_directory(name: str, parent: int | None = None, *, lease: bool = False) -> Iterator[int]:
    fd = os.open(name, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY, dir_fd=parent)
    try:
        if lease:
            runtime_io._try_lock(fd)  # noqa: SLF001 - nonblocking flock without creating a lock file
        yield fd
    finally:
        os.close(fd)


def _old_private(info: os.stat_result, before: float) -> bool:
    return info.st_uid == os.geteuid() and not info.st_mode & 0o077 and info.st_mtime < before


def _cut_entries(parent: int, limit: int) -> list[str]:
    names: list[str] = []
    with os.scandir(parent) as entries:
        for entry in entries:
            if len(names) >= limit:
                raise ValueError
            names.append(entry.name)
    return names


def _cut_leaf(child: int, before: float) -> tuple[str, os.stat_result] | None:
    entries = _cut_entries(child, 1)
    if not entries:
        return None
    leaf = entries[0]
    info = os.stat(leaf, dir_fd=child, follow_symlinks=False)
    if (
        not re.fullmatch(r"rollout-[\w.-]+\.jsonl", leaf)
        or not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or not _old_private(info, before)
    ):
        raise ValueError
    return leaf, info


def _remove_old_cut(root: int, name: str, before: float) -> None:
    # Pre-lease versions left no marker. Require the entire private native
    # layout, including the numbering, before removing even the first leaf.
    with _cut_directory(name, root, lease=True) as folder, contextlib.ExitStack() as stack:
        if not _old_private(os.fstat(folder), before):
            return
        names = _cut_entries(folder, 256)
        if set(names) != {str(i) for i in range(len(names))}:
            return
        children = {}
        leaves = {}
        for index in names:
            child = stack.enter_context(_cut_directory(index, folder))
            if not _old_private(os.fstat(child), before):
                return
            children[index] = child
            if leaf_info := _cut_leaf(child, before):
                leaves[child] = leaf_info
        _unlink_cut(root, name, folder, children, leaves)


def _unlink_cut(
    root: int,
    name: str,
    folder: int,
    children: dict[str, int],
    leaves: dict[int, tuple[str, os.stat_result]],
) -> None:
    if not os.path.samestat(os.fstat(folder), os.stat(name, dir_fd=root, follow_symlinks=False)):
        return
    for index, child in children.items():
        if not os.path.samestat(
            os.fstat(child), os.stat(index, dir_fd=folder, follow_symlinks=False)
        ):
            return
        if child in leaves:
            leaf, info = leaves[child]
            if not os.path.samestat(info, os.stat(leaf, dir_fd=child, follow_symlinks=False)):
                return
            os.unlink(leaf, dir_fd=child)
        os.rmdir(index, dir_fd=folder)
    if os.path.samestat(os.fstat(folder), os.stat(name, dir_fd=root, follow_symlinks=False)):
        os.rmdir(name, dir_fd=root)


def sweep_codex_cuts(config: RuntimeConfig) -> None:
    """Skip platforms without verifiable ownership and directory leases."""
    if os.name != "posix":
        return
    before = time.time() - config.reading_scratch_stale_sec
    with (
        contextlib.suppress(OSError),
        _cut_directory(os.path.realpath(tempfile.gettempdir())) as root,
        os.scandir(root) as entries,
    ):
        candidates = 0
        for index, entry in enumerate(entries):
            if index >= 16384 or candidates >= 128:
                break
            if re.fullmatch(_CUT_PREFIX + r"[a-z0-9_]{8}", entry.name):
                candidates += 1
                with contextlib.suppress(OSError, ValueError):
                    _remove_old_cut(root, entry.name, before)


@contextlib.contextmanager
def frozen_codex_sources(
    config: RuntimeConfig, transcript_path: str, *, until: float, child_paths: Sequence[str] = ()
) -> Iterator[tuple[str, tuple[str, ...]]]:
    """Private transient native cuts; every derivation sees only these bytes."""
    with (
        tempfile.TemporaryDirectory(prefix=_CUT_PREFIX) as folder,
        _cut_directory(folder, lease=True) if os.name == "posix" else contextlib.nullcontext(),
    ):
        paths: list[str] = []
        remaining = config.turn_scan_max_bytes
        for index, source in enumerate((transcript_path, *child_paths)):
            prefix = codex_source_prefix(config, source, until)
            remaining -= len(prefix)
            if remaining < 0:
                raise FrozenCheckCutoffUnreachableError("codex bundle exceeds byte budget")
            # Preserve the native filename: the check parser derives worker IDs from it.
            directory = os.path.join(folder, str(index))
            os.mkdir(directory, 0o700)
            path = os.path.join(directory, os.path.basename(source))
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(prefix)
            paths.append(path)
        yield paths[0], tuple(paths[1:])


def frozen_codex_checks(
    config: RuntimeConfig,
    transcript_path: str,
    sid: str,
    *,
    until: float,
    child_paths: Sequence[str] = (),
    listed_cap: int = TOOL_REPORT_MAX_ENTRIES,
) -> tuple[list[dict[str, Any]], PressChecks]:
    """Derive latest checks and changed-after only after freezing every rollout.

    Uses the production Codex tally, including missing children and unread calls.
    No current-file fact is filtered into a historical pass.
    """
    with frozen_codex_sources(config, transcript_path, until=until, child_paths=child_paths) as (
        path,
        children,
    ):
        tally = _codex_tally(config, path, child_paths=children)
        if tally is None:
            raise FrozenCheckCutoffUnreachableError("codex commands unreadable")
        if (
            tally.named_unread
            or tally.parent_failed
            or tally.scan.get("subagent_transcripts_unread")
            or tally.scan.get("unread_calls")
        ):
            raise FrozenCheckCutoffUnreachableError("codex checks incomplete")
        facts = [
            _semantic_fact_from_event(row, str(row["kind"]), _SEMANTIC_FACT_TYPES[row["kind"]], "")
            for row in tally.entries(sid, cap=listed_cap)
        ]
        return facts, _press(tally)


def codex_person_record(record: dict[str, Any]) -> bool:
    """Native provenance, when present, must name the person for every content item.

    Older rollouts have no provenance. Offline admission accepts only a single
    plain text item, then applies the reader parser's existing refusals.
    """
    payload = records.as_dict(record.get("payload"))
    metadata = payload.get("internal_chat_message_metadata_passthrough")
    if metadata is None:
        content = payload.get("content")
        if not isinstance(content, list) or len(content) != 1:
            return False
        body = records.as_dict(content[0]).get("text")
        if not isinstance(body, str):
            return False
        body = body.lstrip("\ufeff \t\r\n")
        if re.match(r"^</?[A-Za-z][A-Za-z0-9_:-]*[\s>/]", body):
            return False
        if body.startswith("Another language model started to solve this problem"):
            return False
        return observer.parse_reader_record(record, cap=len(json.dumps(record))) is not None
    items = records.as_dict(metadata).get("content_item_metadata")
    content = payload.get("content")
    return (
        isinstance(items, list)
        and isinstance(content, list)
        and len(items) == len(content)
        and bool(items)
        and all(
            records.as_dict(records.as_dict(item).get("provenance")).get("type") == "user"
            for item in items
        )
    )


def _codex_message_facts(
    config: RuntimeConfig,
    lines: Iterable[str],
    sid: str,
) -> list[dict[str, Any]]:
    facts: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in lines:
        record = _json_dict(raw.encode())
        if record is None or record.get("type") != "response_item":
            continue
        payload = records.as_dict(record.get("payload"))
        if payload.get("type") != "message" or payload.get("role") != "user":
            continue
        event = (
            _instruction_event(config, record, "codex", sid)
            if codex_person_record(record)
            else None
        )
        if event is None:
            continue
        fact = _semantic_fact_from_event(event, "steer", _SEMANTIC_FACT_TYPES["steer"], "")
        key = str(fact["fact_id"])
        if key not in seen:
            facts.append(fact)
            seen.add(key)
    return facts


def frozen_codex_user_messages(
    config: RuntimeConfig,
    transcript_path: str,
    sid: str,
    *,
    until: float,
    size: int | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """All and bounded-tail attributable person messages in a historical Codex cut."""
    with frozen_codex_sources(config, transcript_path, until=until) as (path, _children):
        if size is not None and os.path.getsize(path) != size:
            raise FrozenCheckCutoffUnreachableError("codex message prefix differs")
        with open(path, encoding="utf-8") as handle:
            whole = _codex_message_facts(config, handle, sid)
        tail = _codex_message_facts(config, runtime_io.read_tail(config, path), sid)
        return whole, tail


def codex_activity_between(transcript_path: str, after: float, until: float) -> bool:
    """Use the collector's measured closed-turn rules, including late command results.

    A new turn, unknown untimed record or abort retires the stop. Settings and
    same-turn late results do not. Unknown shapes are work, never evidence of rest.
    """
    closed: set[str] = set()
    with os.fdopen(runtime_io.open_harness(transcript_path), "rb") as handle:
        for raw in handle:
            record = _json_dict(raw)
            if record is None:
                return True
            at = _record_timestamp(record)
            if at is not None and at > until:
                break
            payload = records.as_dict(record.get("payload"))
            if (at is None or at > after) and not transcripts._codex_non_turn_record(  # noqa: SLF001 - same measured lifecycle rule as collector
                record.get("type"), payload, closed
            ):
                return True
            if record.get("type") == "event_msg" and payload.get("type") in {
                "task_complete",
                "turn_aborted",
            }:
                turn = payload.get("turn_id")
                if isinstance(turn, str):
                    closed.add(turn)
    return False


def frozen_claude_checks(
    config: RuntimeConfig, transcript_path: str, sid: str, *, until: float
) -> tuple[list[dict[str, Any]], PressChecks]:
    """The check facts and press reads as the transcript stood at `until`.

    For the abstention packet (DRC-4666). The latest run, `earlier_failed` and
    `before_last_change` are computed over the whole transcript, so filtering
    today's facts to those dated at or before `until` would keep a pass a later
    run overturned. The transcript is append-only, so its prefix up to the
    first record stamped after `until` is what a press at that moment read.
    The bounded forward lookup spends from the same check budget as its
    children; an unreachable parent cutoff refuses the frozen read.
    """
    scan = _frozen_check_scan(config, transcript_path, until)
    tally = _tally_of(
        scan.parent,
        scan.children,
        scan.unread,
        scan.horizon,
        named_unread=scan.named_unread,
        parent_failed=scan.parent_failed,
        session_dir=scan.session_dir,
        declared=scan.declared,
        ci_binding=scan.ci_binding,
        compass_calls=_compass_launcher_calls(scan),
        helpers=_claude_helpers(scan),
    )
    facts = [
        _semantic_fact_from_event(row, str(row["kind"]), _SEMANTIC_FACT_TYPES[row["kind"]], "")
        for row in tally.entries(sid)
    ]
    return facts, _press(tally)


def _user_message_facts(
    config: RuntimeConfig, lines: Iterable[str], sid: str, until: float
) -> list[dict[str, Any]]:
    """`instruction_events` over these lines, cut at `until`, as `collect` publishes them."""
    facts: list[dict[str, Any]] = []
    seen: set[tuple[object, ...]] = set()
    for raw in lines:
        if not raw or not raw.lstrip().startswith("{"):
            continue
        try:
            record = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        event = _instruction_event(config, record, "claude", sid)
        if event is None or float(event["at"]) > until:
            continue
        key = _message_key(event)
        if key in seen:
            continue
        seen.add(key)
        facts.append(_semantic_fact_from_event(event, "steer", _SEMANTIC_FACT_TYPES["steer"], ""))
    return facts


TRANSCRIPT_USER_CACHE_ENTRIES = 8
TRANSCRIPT_USER_FACTS_MAX = 4096


def transcript_stamp(path: str) -> tuple[int, int, int, int] | None:
    """Identity of the regular file whose facts a press is about to collect."""
    try:
        value = os.stat(path)
    except OSError:
        return None
    return (
        (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns)
        if stat.S_ISREG(value.st_mode)
        else None
    )


def transcript_tail_coverage(
    config: RuntimeConfig, path: str, *, expected_stamp: tuple[int, int, int, int] | None = None
) -> dict[str, Any]:
    """Press-only size and time measurements, with unknowns when the file moves."""
    unknown = {"tail_truncated": None, "tail_start": None}
    try:
        before = os.stat(path)
        if not stat.S_ISREG(before.st_mode):
            return unknown
        if expected_stamp is not None and expected_stamp != (
            before.st_dev,
            before.st_ino,
            before.st_size,
            before.st_mtime_ns,
        ):
            return unknown
        lines = runtime_io.read_tail(config, path)
        times = [
            at
            for line in lines
            if (record := _json_dict(line.encode("utf-8"))) is not None
            and (at := _record_timestamp(record)) is not None
        ]
        after = os.stat(path)
        if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
            after.st_dev,
            after.st_ino,
            after.st_size,
            after.st_mtime_ns,
        ):
            return unknown
    except OSError:
        return unknown
    return {
        "tail_truncated": before.st_size > config.tail_bytes,
        "tail_start": min(times) if times else None,
    }


def _masked_window_words(config: RuntimeConfig, text: str, harness: str) -> str:
    """Mask raw person words without letting a cue consume native closing tags."""
    command = transcripts.command_direction(config, text) if harness == "claude" else None
    if command is None:
        return prose.mask_prose(text)
    # Keep raw line breaks for split credentials: rendering first would fold
    # them before masking. Whitespace separates the original field delimiters
    # from their values; it adds no closing tag to a genuinely cut record.
    framed = prose.mask_prose(text.replace("</command-", " </command-"))
    return transcripts.command_direction(config, framed) or ""


def transcript_window_words(
    config: RuntimeConfig,
    path: str,
    harness: str,
    sid: str,
    wanted: Sequence[Mapping[str, Any]],
    *,
    expected_stamp: tuple[int, int, int, int] | None = None,
) -> list[dict[str, Any]]:
    """Verify already-listed in-window person sources under the backfill byte bound.

    The producer passes its filtered ledger, so this never widens the citable
    list or sends words from before its window or after its stop. Recent source
    records are scanned without caching or publishing raw words. Conflicting
    raw sources invalidate an identity even when masking would make them equal.
    """
    if harness not in {"claude", "codex"}:
        return []
    identities = {
        (entry.get("id"), entry.get("at"))
        for entry in wanted
        if entry.get("type") == "user_message" and entry.get("author") == "person"
    }
    before = transcript_stamp(path)
    if (
        not identities
        or before is None
        or (expected_stamp is not None and before != expected_stamp)
    ):
        return []
    found: dict[tuple[Any, Any], tuple[str, dict[str, Any]]] = {}
    ambiguous: set[tuple[Any, Any]] = set()
    try:
        for raw in runtime_io.reverse_lines(
            config, path, end_pos=before[2], max_bytes=SEMANTIC_BACKFILL_MAX_BYTES
        ):
            record = _json_dict(raw)
            event = _instruction_event(config, record, harness, sid)
            if event is None:
                continue
            fact = _semantic_fact_from_event(event, "steer", "user_message", "")
            key = (fact["fact_id"], fact["at"])
            if key not in identities:
                continue
            message = observer.parse_reader_record(record, cap=len(raw))
            if message is None:
                continue
            text = message["text"]
            # The eligibility parser has already redacted values. Compare a
            # bounded raw-content fingerprint before accepting this identity;
            # equal redacted words cannot vouch for equal source records.
            content = (
                records.as_dict(record.get("payload")).get("content")
                if record is not None and record.get("type") == "response_item"
                else observer.reader_source_content(record)
                or records.message_dict(record).get("content")
            )
            signature = hashlib.sha256(
                json.dumps(content, sort_keys=True, ensure_ascii=False).encode("utf-8", "replace")
            ).hexdigest()
            masked = _masked_window_words(config, text, harness)
            previous = found.get(key)
            if previous is not None and previous[0] != signature:
                ambiguous.add(key)
            fact[READER_WORDS_FIELD] = redaction_rows.safe_text(
                " ".join(masked.split()), READER_WORDS_CAP_CHARS
            )
            found[key] = (signature, fact)
    except OSError:
        return []
    if transcript_stamp(path) != before:
        return []
    return [fact for key, (_, fact) in found.items() if key not in ambiguous]


def _ordinary_word_fact(
    config: RuntimeConfig, record: dict[str, Any], harness: str, sid: str
) -> dict[str, Any] | None:
    """The existing ordinary lookup's canonical identity, after raw-text admission."""
    event = _instruction_event(config, record, harness, sid)
    kind, fact_type = "steer", "user_message"
    if event is None:
        event = _agent_message_event(config, record, harness, sid)
        kind, fact_type = "agent_say", "agent_message"
    return _semantic_fact_from_event(event, kind, fact_type, "") if event is not None else None


def _ordinary_word_signature(record: dict[str, Any]) -> str:
    """Compare complete raw records, never their possibly equal masked text."""
    return hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()


def transcript_message_words(  # noqa: C901, PLR0912 - source identity and retention guards
    config: RuntimeConfig,
    path: str,
    harness: str,
    sid: str,
    wanted: Sequence[Mapping[str, Any]],
    *,
    max_bytes: int,
    expected_stamp: tuple[int, int, int, int] | None,
) -> list[dict[str, Any]]:
    """Request-private selected message text. No cache, published field or new fact identity.

    Complete bounded records are masked before any byte cut. Retention is at most the caller's
    allowance; reader messages take precedence, newest first within each authorship class.
    A raw-content conflict removes a candidate even if its masked words happen to agree.
    """
    if harness not in {"claude", "codex"} or expected_stamp is None or max_bytes <= 0:
        return []
    before = transcript_stamp(path)
    if before != expected_stamp:
        return []
    ordered = sorted(
        (row for row in wanted if row.get("type") in {"user_message", "agent_message"}),
        key=lambda row: (row.get("type") != "user_message", -float(row.get("at") or 0)),
    )
    priorities = {(row.get("id"), row.get("at")): n for n, row in enumerate(ordered)}
    found: dict[tuple[Any, Any], dict[str, Any]] = {}
    signatures: dict[tuple[Any, Any], str] = {}
    ambiguous: set[tuple[Any, Any]] = set()
    deadline = time.monotonic() + config.direction_scan_max_seconds
    try:
        for raw in runtime_io.reverse_lines(
            config, path, end_pos=before[2], max_bytes=SEMANTIC_BACKFILL_MAX_BYTES
        ):
            if time.monotonic() >= deadline:
                break
            record = _json_dict(raw)
            if record is None:
                continue
            shape = {"message": record.get("payload")} if harness == "codex" else record
            if _message_text_chars(shape) > PRESS_TEXT_MAX_CHARS:
                # Its identity cannot be recovered under the admission bound. Do not let an
                # older duplicate at this instant stand as proof of the complete message.
                at = records.parse_ts(_reader_stamp(record) or record.get("timestamp") or "")
                for key in priorities:
                    if key[1] == at:
                        ambiguous.add(key)
                        found.pop(key, None)
                continue
            fact = _ordinary_word_fact(config, record, harness, sid)
            if fact is None:
                continue
            key = (fact["fact_id"], fact["at"])
            if key not in priorities or key in ambiguous:
                continue
            signature = _ordinary_word_signature(record)
            if key in signatures:
                if signatures[key] != signature:
                    ambiguous.add(key)
                    found.pop(key, None)
                continue
            signatures[key] = signature
            words = whole_message_words(config, record, harness, len(raw))
            total = len(words)
            words = words.encode("utf-8")[:max_bytes].decode("utf-8", "ignore")
            found[key] = {"id": key[0], "at": key[1], "words": words, "total": total}
            _bound_message_words(found, priorities, max_bytes)
    except OSError:
        return []
    if transcript_stamp(path) != before:
        return []
    return [found[key] for key in sorted(found, key=priorities.__getitem__) if found[key]["words"]]


def _bound_message_words(
    found: dict[tuple[Any, Any], dict[str, Any]],
    priorities: dict[tuple[Any, Any], int],
    max_bytes: int,
) -> None:
    """A newly found reader message can displace retained lower-priority prose."""
    left = max_bytes
    for key in sorted(found, key=priorities.__getitem__):
        encoded = found[key]["words"].encode("utf-8")
        if len(encoded) > left:
            found[key]["words"] = encoded[:left].decode("utf-8", "ignore")
        left -= len(found[key]["words"].encode("utf-8"))


def _final_signature(record: dict[str, Any]) -> bytes:
    """A pre-mask fingerprint of every field that decides whether a reply is final.

    Stop reason, model, time, session and the child markers ride with the content, so two
    records sharing a UUID but differing in any of them conflict, and equal masked words
    cannot hide it. Sixteen bytes of the digest, because one is held per assistant UUID.
    """
    message = records.message_dict(record)
    shape = {
        "type": record.get("type"),
        "role": message.get("role"),
        "content": message.get("content"),
        "stop": message.get("stop_reason"),
        "model": message.get("model"),
        "at": record.get("timestamp"),
        "sid": record.get("sessionId"),
        "side": record.get("isSidechain"),
        "meta": record.get("isMeta"),
        "child": record.get("agentId"),
    }
    return hashlib.sha256(
        json.dumps(shape, sort_keys=True, ensure_ascii=False, default=str).encode(
            "utf-8", "replace"
        )
    ).digest()[:16]


def _agent_whole_words(record: dict[str, Any], size: int) -> str | None:
    """A reply's text whole, as `_agent_message_event` reads it: one line, masked, unclipped.

    The same masking and spacing as the 1,000-character excerpt, so the excerpt is the
    start of these words. `size` is the record's own byte length, a bound its text cannot
    pass. None where the words are longer than `FINAL_WORDS_MAX_CHARS`, which no prompt
    could carry, so a reply that long is never copied.
    """
    full = observer.parse_message_record(record, cap=size)
    if full is None or len(full["text"]) > FINAL_WORDS_MAX_CHARS:
        return None
    words = redaction_rows.safe_text(
        " ".join(prose.mask_prose(full["text"]).split()), FINAL_WORDS_MAX_CHARS + 1
    )
    return words if len(words) <= FINAL_WORDS_MAX_CHARS else None


def _final_status(record: dict[str, Any], sid: str, uuid: Any) -> str:
    """`final` for a recorded end of turn, `nonfinal` for another recorded stop, else `refused`.

    Only the record's own `message.stop_reason` says a turn ended: text with no tool block, a
    quiet session and a newer timestamp are each how a mid-turn message looks.
    """
    if (
        not isinstance(uuid, str)
        or not uuid
        or record.get("sessionId") != sid
        or record.get("isSidechain")
        or record.get("isMeta")
        or record.get("agentId")
    ):
        return "refused"
    stop = records.message_dict(record).get("stop_reason")
    if stop == FINAL_WORDS_STOP_REASON:
        return "final"
    return "nonfinal" if isinstance(stop, str) and stop else "refused"


def _final_source_sid(path: str, harness: str, sid: str) -> str:
    """Bind a shortened Claude key to its complete native transcript identity."""
    stem = os.path.basename(path).removesuffix(".jsonl")
    if (
        harness == "claude"
        and path.endswith(".jsonl")
        and re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", stem)
        and events.normalize_session_id(harness, stem) == sid
    ):
        return stem
    return sid


@dataclasses.dataclass
class _FinalWordRead:
    """Request-private strict-proof scratch, shared by live and retained readers."""

    rows: dict[tuple[str, Any], Mapping[str, Any]]
    harness: str
    sid: str
    source_sid: str
    found: dict[tuple[str, Any], tuple[str, str, str | None]] = dataclasses.field(
        default_factory=dict
    )
    signatures: dict[str, bytes] = dataclasses.field(default_factory=dict)
    conflicted: set[str] = dataclasses.field(default_factory=set)
    scanned_bytes: int = 0
    failure: str = ""


def _final_word_rows(
    wanted: Sequence[Mapping[str, Any]],
) -> dict[tuple[str, Any], Mapping[str, Any]]:
    return {
        (str(entry.get("id")), entry.get("at")): entry
        for entry in wanted
        if entry.get("type") == "agent_message" and entry.get("author") == "agent"
    }


def _read_final_word_proof(  # noqa: C901, PLR0912 - preserve the strict raw-record admission guards
    config: RuntimeConfig, proof: _FinalWordRead, lines: Iterable[bytes]
) -> _FinalWordRead:
    rows, found = proof.rows, proof.found
    signatures, conflicted = proof.signatures, proof.conflicted
    harness, sid, source_sid = proof.harness, proof.sid, proof.source_sid
    for raw in lines:
        # Every complete line contributes its bytes plus one separator; the final
        # unterminated (or empty trailing) line contributes the extra one. The walker
        # can stop silently on a short read or I/O error, so exhaustiveness is checked.
        proof.scanned_bytes += len(raw) + 1
        # JSON escapes can encode the assistant type or its key. Parse those
        # candidates within the same record bound; literal-only tool artifacts
        # still skip decoding. Representation cannot hide a parent or duplicate.
        escaped = b"\\u" in raw
        if b'"assistant"' not in raw and not escaped:
            continue
        if len(raw) > FINAL_WORDS_RECORD_MAX_BYTES:
            # An escaped oversized shape may be an assistant record, but proving
            # that would exceed the bound. Refuse it without decoding any words.
            if escaped or _ASSISTANT_TYPE_RE.search(raw):
                return dataclasses.replace(proof, failure="oversized")
            continue
        record = _json_dict(raw)
        if record is None or record.get("type") != "assistant":
            continue
        # Normalization cannot merge distinct native parents sharing a display key.
        # A complete scan must agree with the file identity, including unselected replies.
        if (
            source_sid != sid
            and not record.get("isSidechain")
            and not record.get("isMeta")
            and not record.get("agentId")
            and record.get("sessionId") != source_sid
        ):
            return dataclasses.replace(proof, failure="unproven")
        uuid = record.get("uuid")
        signature = _final_signature(record)
        if isinstance(uuid, str) and uuid:
            previous = signatures.get(uuid)
            if previous is not None:
                if previous != signature:
                    conflicted.add(uuid)
                # Compare every duplicate for source conflicts, but recover its
                # identity and words only once during this memory-only scan.
                continue
            signatures[uuid] = signature
            if len(signatures) > FINAL_WORDS_UUIDS_MAX:
                return dataclasses.replace(proof, failure="scan-limit")
        # Identity needs only the existing bounded title/time/UUID; full words
        # are measured separately and rejected before their expensive prose mask.
        event = _agent_message_event(config, record, harness, sid)
        if event is None:
            continue
        fact = _semantic_fact_from_event(event, _AGENT_SAY, "agent_message", "")
        key = (str(fact["fact_id"]), fact["at"])
        if key not in rows:
            continue
        status = _final_status(record, source_sid, uuid)
        if key in found and found[key][0] != status:
            status = "refused"
        found[key] = (
            status,
            str(uuid or ""),
            _agent_whole_words(record, len(raw)) if status == "final" else "",
        )
    return proof


def _final_word_outcome(  # noqa: PLR0911 - preserve the existing closed strict-proof outcomes
    proof: _FinalWordRead,
) -> dict[str, Any]:
    rows, found, conflicted = proof.rows, proof.found, proof.conflicted
    finals = {
        key: found[key]
        for key in rows
        if key in found and found[key][0] == "final" and found[key][1] not in conflicted
    }
    if not finals:
        if any(
            key not in found or found[key][0] == "refused" or found[key][1] in conflicted
            for key in rows
        ):
            return {"outcome": "unproven"}
        return {"outcome": "not-final"}
    top = max(float(at) for _, at in finals)
    newest = [key for key in finals if float(key[1]) == top]
    if len(newest) != 1:
        return {"outcome": "ambiguous"}
    for key, row in rows.items():
        proven = found.get(key)
        if (
            (proven is None or proven[0] == "refused" or proven[1] in conflicted)
            and isinstance(row.get("at"), int | float)
            and float(row["at"]) >= top
        ):
            return {"outcome": "unproven"}
    fact_id, at = newest[0]
    words = finals[newest[0]][2]
    if words is None:
        return {"outcome": "too-long", "fact_id": fact_id, "at": at}
    if not words:
        return {"outcome": "not-final"}
    return {"outcome": "whole", "fact_id": fact_id, "at": at, "words": words}


def transcript_newest_final_words(  # noqa: PLR0911 - one bounded scan and its source guards
    config: RuntimeConfig,
    path: str,
    harness: str,
    sid: str,
    wanted: Sequence[Mapping[str, Any]],
    *,
    expected_stamp: tuple[int, int, int, int] | None = None,
) -> dict[str, Any]:
    """The newest selected recorded final reply, whole, as private press-only words.

    `wanted` is the selection the model is about to receive, so a record outside it is never
    restored. A reply qualifies only on its own recorded `end_turn`, and only when it is the
    unique newest such reply among the selected rows with no newer selected row the source
    cannot prove non-final. The expected stamp is the source version the press read its facts
    from; the file must match it before the scan and still after. The scan is memory-only,
    newest first, and only a complete file within `FINAL_WORDS_SCAN_MAX_BYTES` qualifies;
    nothing is cached or kept. A tail cannot prove an earlier duplicate is absent.

    The result names no path, session or source fingerprint: only an outcome token, the
    row's own identity and, on success, the words. Why whole words and why only this one:
    docs/design-reading-a-session.md#amended-2026-10-05-owner-the-newest-recorded-final-reply-is-read-whole
    """
    rows = _final_word_rows(wanted)
    if harness not in AGENT_MESSAGE_HARNESSES or not rows:
        return {"outcome": "none"}
    before = transcript_stamp(path)
    if before is None or expected_stamp is None or before != expected_stamp:
        return {"outcome": "source-moved"}
    if before[2] > FINAL_WORDS_SCAN_MAX_BYTES:
        return {"outcome": "scan-limit"}
    proof = _FinalWordRead(rows, harness, sid, _final_source_sid(path, harness, sid))
    try:
        proof = _read_final_word_proof(
            config,
            proof,
            runtime_io.reverse_lines(
                config, path, end_pos=before[2], max_bytes=FINAL_WORDS_SCAN_MAX_BYTES
            ),
        )
    except OSError:
        return {"outcome": "source-moved"}
    if proof.failure:
        return {"outcome": proof.failure}
    if transcript_stamp(path) != before:
        return {"outcome": "source-moved"}
    if proof.scanned_bytes != before[2] + 1:
        return {"outcome": "unproven"}
    return _final_word_outcome(proof)


def transcript_user_facts(
    config: RuntimeConfig,
    state: RuntimeState,
    path: str,
    harness: str,
    sid: str,
    *,
    goal_choices: bool = False,
    coverage: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Press-only user words from bounded newest and opening reads, never the ledger.

    The opening read restores adopted prompts that left the tail; the newest
    read restores recent choices and line sources. They share one clock, skip
    incomplete boundary records and report any unread gap through `coverage`.
    Cache only redacted, capped words and give each caller
    its own copy.
    The uncached goal-menu arm additionally masks named forms before folding raw
    separators; it never changes the default Analyze words or their cache.
    """
    if coverage is not None:
        coverage.update(state="unavailable", bound=None)
    source_version = transcript_stamp(path) if harness in {"claude", "codex"} else None
    if source_version is None:
        return []
    key = (path, harness, sid)
    try:
        with state.cache_lock:
            cached = state.transcript_user_cache.get(key)
            if (
                not goal_choices
                and coverage is None
                and cached is not None
                and cached[0] == source_version
            ):
                return copy.deepcopy(cached[1])
        facts = _read_user_sources(
            config, path, harness, sid, source_version, goal_choices, coverage
        )
        if facts is None:
            return []
        after = os.stat(path)
        if (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) != source_version:
            return _failed_user_read(coverage)
        for fact in facts:
            fact["request_source_stamp"] = source_version
    except OSError:
        return _failed_user_read(coverage)
    if not goal_choices:
        with state.cache_lock:
            runtime_state.bounded_put(
                state.transcript_user_cache,
                key,
                (source_version, facts),
                limit=TRANSCRIPT_USER_CACHE_ENTRIES,
            )
    return copy.deepcopy(facts)


def first_prompt_words(
    config: RuntimeConfig, state: RuntimeState, path: str, harness: str, sid: str
) -> tuple[dict[str, Any], str, bool] | None:
    """The first prompt's whole words, masked, folded and bounded as the goal menu bounds them,
    whether they were cut, and what `transcripts.first_prompt` published for the same record,
    or None.

    The words come from the record the opening scan found, whichever shape carries it: a Codex
    mirror line, a verified Claude Code peer's body, or an ordinary message. Nothing bounds the
    text before it is masked and folded except that record's own line, so whitespace cannot
    hide a clip (#1474). Kept per file stamp, words and published fields only and never the
    record, so a panel polling unchanged bytes reads the opening once.
    """
    try:
        info = os.stat(path)
    except OSError:
        return None
    key = f"first-prompt-words:{harness}:{sid}:{path}"
    stamp = (info.st_ino, info.st_mtime_ns, info.st_size)
    with state.cache_lock:
        cached = state.metadata_cache.get(key)
    if cached is not None and cached.get("stamp") == stamp:
        found = cached["result"]
        return (dict(found[0]), found[1], found[2]) if found else None
    result = _read_first_prompt_words(config, state, path, harness, sid)
    with state.cache_lock:
        runtime_state.bounded_put(
            state.metadata_cache,
            key,
            {"stamp": stamp, "result": result},
            limit=config.max_cache_entries,
        )
    return (dict(result[0]), result[1], result[2]) if result else None


def _read_first_prompt_words(
    config: RuntimeConfig, state: RuntimeState, path: str, harness: str, sid: str
) -> tuple[dict[str, Any], str, bool] | None:
    found = transcripts.first_prompt_record(config, state, path, harness, sid=sid)
    if found is None:
        return None
    published, record, bound = found
    if harness == "codex":
        kind, text, _ = transcripts._codex_scan_record(record, cap=bound)  # noqa: SLF001
        if kind != "prompt":
            return None
        cut = False
    else:
        peer = records.peer_prompt(record)
        message = None if peer is not None else observer.parse_reader_record(record, cap=bound)
        text = peer[0] if peer is not None else str((message or {}).get("text") or "")
        command = transcripts.command_direction(config, text) if peer is None else None
        cut = transcripts.command_cut(text) if command else False
        text = command or text
    words, clipped = _goal_words(text)
    if not words:
        return None
    fields = {
        name: published.get(name)
        for name in ("first_prompt", "first_prompt_at", "native_first_prompt")
    }
    return fields, words, cut or clipped


def _goal_words(text: str) -> tuple[str, bool]:
    folded = " ".join(prose.mask_prose(text).split())
    offered = redaction_rows.safe_text(folded, READER_WORDS_CAP_CHARS)
    # Turning bidi controls into spaces can expose another value to mask.
    # A completed marker can cross the cap without losing a single word.
    clipped = len(offered) >= READER_WORDS_CAP_CHARS and offered != redaction_rows.safe_text(
        folded, len(folded) * len(patterns.SECRET_MARKER) + 1
    )
    return offered, clipped


def _failed_user_read(coverage: dict[str, Any] | None) -> list[dict[str, Any]]:
    if coverage is not None:
        coverage.update(state="unavailable", bound=None)
    return []


def _scan_user_ranges(
    config: RuntimeConfig,
    path: str,
    source_version: tuple[int, int, int, int],
    visit: Callable[[bytes], None],
) -> list[record_pages.SourceScan]:
    """Share one clock across newest and opening coverage; never scan overlapping records."""
    from . import record_pages  # noqa: PLC0415 - shared reader imports the fact builders

    deadline = time.monotonic() + config.direction_scan_max_seconds
    scans: list[record_pages.SourceScan] = []

    tail = record_pages.scan_source(
        config,
        path,
        visit,
        max_bytes=config.direction_scan_max_bytes,
        deadline=deadline,
        expected_stamp=source_version,
    )
    scans.append(tail)
    if tail.state == "ok" and not tail.reached_start:
        scans.append(
            record_pages.scan_source(
                config,
                path,
                visit,
                max_bytes=SEMANTIC_BACKFILL_MAX_BYTES,
                deadline=deadline,
                end=min(SEMANTIC_BACKFILL_MAX_BYTES - 1, tail.start),
                expected_stamp=source_version,
            )
        )

    return scans


def _read_user_sources(
    config: RuntimeConfig,
    path: str,
    harness: str,
    sid: str,
    source_version: tuple[int, int, int, int],
    goal_choices: bool,
    coverage: dict[str, Any] | None,
) -> list[dict[str, Any]] | None:
    scans: list[record_pages.SourceScan] = []

    def read(visit: Callable[[bytes], None]) -> None:
        scans.extend(_scan_user_ranges(config, path, source_version, visit))

    facts = _transcript_user_scan(config, b"", harness, sid, goal_choices=goal_choices, read=read)
    if any(scan.state != "ok" for scan in scans):
        if coverage is not None:
            coverage.update(state="unavailable", bound=None)
        return None
    complete = scans[0].reached_start or (
        len(scans) == 2 and scans[1].reached_start and scans[0].start < SEMANTIC_BACKFILL_MAX_BYTES
    )
    if coverage is not None:
        coverage.update(
            state="ok",
            bound=None
            if complete and not any(scan.skipped for scan in scans)
            else "time"
            if any(scan.bound == "time" for scan in scans)
            else "bytes",
            scanned_bytes=sum(scan.scanned_bytes for scan in scans),
        )
    return facts


def _instruction_facts(
    config: RuntimeConfig, raw: bytes, harness: str, sid: str
) -> Iterable[tuple[dict[str, Any], dict[str, Any], bytes, dict[str, Any]]]:
    """The same bounded records used by the words and their private source proof."""
    for line in raw.splitlines():
        if not _could_be_instruction(line, harness):
            continue
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            continue
        event = _instruction_event(config, record, harness, sid)
        if event is not None:
            yield record, _semantic_fact_from_event(event, "steer", "user_message", ""), line, event


def _remember_request(
    fact: dict[str, Any],
    *,
    full: bool,
    seen: set[str],
    times: dict[str, set[str]],
    ambiguous: set[str],
) -> bool:
    """Check ambiguity after the fact cap while keeping proof memory bounded."""
    fact_id, at = str(fact["fact_id"]), str(fact.get("at"))
    previous = times.get(at, set())
    ambiguous.update(previous)
    if full and fact_id not in seen:
        return False
    if previous or fact_id in seen:
        ambiguous.add(fact_id)
    seen.add(fact_id)
    times.setdefault(at, set()).add(fact_id)
    return True


def _complete_request_digest(source: DirectionText) -> str:
    """Only a complete, redacted request can prove these exact words were asked."""
    if source.cut or not source.text.strip():
        return ""
    masked = prose.mask_prose(source.text)
    normalised = redaction_rows.safe_text(masked, len(masked) * len(patterns.SECRET_MARKER) + 1)
    return hashlib.sha256(
        json.dumps(normalised, ensure_ascii=True, separators=(",", ":")).encode()
    ).hexdigest()


def _user_source_slot(facts: list[dict[str, Any]], fact: dict[str, Any]) -> dict[str, Any] | None:
    """Reserve the oldest source as well as the newest facts when the fact allowance fills."""
    ordered = sorted([*facts, fact], key=lambda item: float(item["at"]))
    retained = ordered[:1] + (
        ordered[-(TRANSCRIPT_USER_FACTS_MAX - 1) :] if TRANSCRIPT_USER_FACTS_MAX > 1 else []
    )
    if fact not in retained:
        return None
    evicted = next(item for item in facts if item not in retained)
    facts.remove(evicted)
    return evicted


def _forget_user_source(
    evicted: dict[str, Any],
    request_seen: set[str],
    request_ambiguous: set[str],
    goal_sources: dict[str, tuple[DirectionText, bytes]],
    seen: set[tuple[str, str]],
    request_times: dict[str, set[str]],
) -> None:
    old_id = str(evicted["fact_id"])
    request_seen.discard(old_id)
    request_ambiguous.discard(old_id)
    goal_sources.pop(old_id, None)
    seen.difference_update({key for key in seen if key[0] == old_id})
    old_time = str(evicted.get("at"))
    request_times.get(old_time, set()).discard(old_id)
    if not request_times.get(old_time):
        request_times.pop(old_time, None)


def _admit_user_source(
    facts: list[dict[str, Any]],
    fact: dict[str, Any],
    request_seen: set[str],
    request_ambiguous: set[str],
    goal_sources: dict[str, tuple[DirectionText, bytes]],
    seen: set[tuple[str, str]],
    request_times: dict[str, set[str]],
) -> bool:
    fact_id = str(fact["fact_id"])
    previous = request_times.get(str(fact.get("at")), set())
    collision = bool(previous)
    # A same-time record can disprove a retained request even when it earns no
    # returned slot. Record that before eviction removes the earlier identity.
    request_ambiguous.update(previous)
    if fact_id not in request_seen and len(facts) >= TRANSCRIPT_USER_FACTS_MAX:
        evicted = _user_source_slot(facts, fact)
        if evicted is None:
            return False
        _forget_user_source(
            evicted, request_seen, request_ambiguous, goal_sources, seen, request_times
        )
    if collision:
        request_ambiguous.add(fact_id)
    return True


def _transcript_user_scan(
    config: RuntimeConfig,
    raw: bytes,
    harness: str,
    sid: str,
    *,
    goal_choices: bool = False,
    read: Callable[[Callable[[bytes], None]], None] | None = None,
) -> list[dict[str, Any]]:
    facts: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    goal_sources: dict[str, tuple[DirectionText, bytes]] = {}
    ambiguous: set[str] = set()
    request_seen: set[str] = set()
    request_times: dict[str, set[str]] = {}
    request_ambiguous: set[str] = set()

    def consume(line: bytes) -> None:
        item = next(iter(_instruction_facts(config, line, harness, sid)), None)
        if item is None:
            return
        record, fact, line, _ = item
        fact_id = str(fact["fact_id"])
        if not _admit_user_source(
            facts, fact, request_seen, request_ambiguous, goal_sources, seen, request_times
        ):
            return
        if not _remember_request(
            fact,
            full=len(facts) >= TRANSCRIPT_USER_FACTS_MAX,
            seen=request_seen,
            times=request_times,
            ambiguous=request_ambiguous,
        ):
            return
        fact["request_source_digest"] = hashlib.sha256(line).hexdigest()
        source_words = _direction_words(config, record, harness)
        fact["request_words_digest"] = _complete_request_digest(source_words)
        if goal_choices:
            fact_id = str(fact["fact_id"])
            # The returned list stays bounded, but a later conflicting source
            # inside the byte budget must still invalidate an offered identity.
            previous = goal_sources.get(fact_id)
            source = (source_words, _direction_signature(record, harness))
            if previous is not None and previous != source:
                ambiguous.add(fact_id)
            goal_sources[fact_id] = source
            # This uncached menu-only arm sees raw separators before masking;
            # the default Analyze words and its cache remain unchanged.
            offered, clipped = _goal_words(source_words.text)
            fact[READER_WORDS_FIELD] = offered
            fact[records.GOAL_SOURCE_CUT_FIELD] = source_words.cut or clipped
        key = (str(fact["fact_id"]), str(fact.get(READER_WORDS_FIELD) or ""))
        if key in seen:
            return
        seen.add(key)
        if len(facts) < TRANSCRIPT_USER_FACTS_MAX:
            facts.append(fact)

    _feed_user_scan(raw, consume, read)
    return _checked_user_facts(facts, goal_choices, request_ambiguous, ambiguous)


def _feed_user_scan(
    raw: bytes,
    consume: Callable[[bytes], None],
    read: Callable[[Callable[[bytes], None]], None] | None,
) -> None:
    if read is None:
        for line in raw.splitlines():
            consume(line)
    else:
        read(consume)


def _checked_user_facts(
    facts: list[dict[str, Any]],
    goal_choices: bool,
    request_ambiguous: set[str],
    ambiguous: set[str],
) -> list[dict[str, Any]]:
    if goal_choices:
        facts.sort(key=lambda fact: -float(fact["at"]))
    else:
        facts.sort(key=lambda fact: float(fact["at"]))
    # Keep an empty, verified source match for an ambiguous identity, so a
    # menu caller cannot fall back to its already-folded published words.
    for fact in facts:
        if str(fact["fact_id"]) in request_ambiguous:
            fact["request_source_digest"] = ""
    return [
        {**fact, READER_WORDS_FIELD: ""} if str(fact["fact_id"]) in ambiguous else fact
        for fact in facts
    ]


def frozen_claude_user_messages(
    config: RuntimeConfig, transcript_path: str, sid: str, *, until: float, size: int | None = None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The user-message facts a Claude Code transcript held at `until`: all, and the board's tail.

    For the abstention scorer's score-time check (DRC-4711), beside
    `frozen_claude_checks`. Measured 2026-09-27 on a scratch board over three
    recorded sessions: a user message is the only non-check fact such a case
    carries, and this reproduced the board's ledger rows for it. The first
    list reads the whole file; the second reads the bounded tail `collect`
    reads (`io.read_tail`), ending at `size`, the file's length when the case
    was frozen. The board read a file no larger than that, so its tail reached
    at least as far back; ending at today's length instead lets a session that
    ran on past `tail_bytes` leave that tail holding no message (review N3).
    """
    with runtime_io.open_harness_text(transcript_path, errors="replace") as handle:
        whole = _user_message_facts(config, handle, sid, until)
    lines = runtime_io.read_tail(config, transcript_path, end=size)
    tail = _user_message_facts(config, lines, sid, until)
    return whole, tail


def frozen_claude_agent_messages(
    config: RuntimeConfig, transcript_path: str, sid: str, *, until: float, size: int | None = None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The agent-message facts a Claude Code transcript held at `until`: all, and the board's tail.

    `frozen_claude_user_messages`' twin, so an offline replay builds the ledger the board
    builds now that the agent's messages are evidence (owner ruling, 2026-10-03). The same
    two reads, each cut at `until`; the tail ends at `size` for the same reason.
    """

    def facts(lines: Iterable[str]) -> list[dict[str, Any]]:
        return [
            _semantic_fact_from_event(event, _AGENT_SAY, _SEMANTIC_FACT_TYPES[_AGENT_SAY], "")
            for event in _agent_message_lines(config, lines, "claude", sid)
            if float(event["at"]) <= until
        ]

    with runtime_io.open_harness_text(transcript_path, errors="replace") as handle:
        whole = facts(handle)
    return whole, facts(runtime_io.read_tail(config, transcript_path, end=size))


def claude_activity_between(transcript_path: str, after: float, until: float) -> bool:
    """Whether a user/assistant message was recorded after `after` and through `until`.

    Administrative records such as trailing turn_duration do not resume work.
    Tool results remain messages (Claude serializes them in user records).
    """
    with os.fdopen(runtime_io.open_harness(transcript_path), "rb") as handle:
        for raw in handle:
            try:
                record = json.loads(raw)
            except (ValueError, RecursionError):
                continue
            if not isinstance(record, dict) or record.get("type") not in {"user", "assistant"}:
                continue
            at = _record_timestamp(record)
            if at is not None and after < at <= until:
                return True
    return False


def _window_start(value: Any) -> float | None:
    return (
        float(value)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
        else None
    )


def _assessment_window_start(session: Mapping[str, Any]) -> float | None:
    """The stored reading's cutoff, not the newest intent revision's cutoff."""
    assessment = session.get("annotation_assessment")
    if not isinstance(assessment, dict):
        return None
    opened = _window_start(assessment.get("window_start"))
    if opened is not None:
        return opened
    fallback = (
        assessment.get("goal_source_at")
        if assessment.get("goal_source") in records.PROMPT_SOURCES
        else assessment.get("revision_read_at")
    )
    return _window_start(fallback)


def _index_provider(
    config: RuntimeConfig, state: RuntimeState, transcript_path: str, harness: str, sid: str
) -> Callable[[], entry_numbers.MessageIndex | None]:
    """The session's message index, asked for when its entries are counted rather than when read."""

    def provide() -> entry_numbers.MessageIndex | None:
        return entry_numbers.message_index(config, state, transcript_path, harness, sid)

    return provide


def goal_texts_of(session: Mapping[str, Any]) -> tuple[str, ...]:
    """The reader's own words for the goal, as the press binds a pull request from them."""
    goal = session.get("session_goal")
    return (
        str(goal.get("text") or "") if isinstance(goal, dict) else "",
        str(session.get("annotation_goal") or ""),
    )


def _session_work_evidence(  # noqa: PLR0913 - each is one keyword its caller names
    config: RuntimeConfig,
    transcript_path: str,
    session: Mapping[str, Any],
    events: list[dict[str, Any]],
    tool_report_scans: list[dict[str, Any]],
    index_provider: Callable[[], Any] | None = None,
    remotes: git_status.StampCache | None = None,
    listed_cap: int = TOOL_REPORT_MAX_ENTRIES,
    *,
    child_paths: Sequence[str] | None = None,
    codex_cache: runtime_state.ExpiringCache | None = None,
) -> dict[str, int]:
    """Pi's demonstrated results and Claude Code's and Codex's checks, appended for `collect`.
    `child_paths` are a Codex session's child rollouts (`observer.codex_child_rollouts`).

    Not for the history source: `_semantic_history_source_events` calls
    `_work_evidence` alone, which is what keeps the checks out of the store.
    """
    harness, sid = str(session.get("harness") or ""), str(session.get("sid") or "")
    identity = {"harness": harness, "sid": sid}
    rows, support = _work_evidence(config, transcript_path, harness, sid)
    events.extend(rows)
    readers: dict[str, Callable[..., tuple[list[dict[str, Any]], dict[str, Any]]]] = {
        "claude": claude_tool_reports,
        "codex": functools.partial(codex_tool_reports, child_paths=child_paths, cache=codex_cache),
    }
    reader = readers.get(harness)
    if reader is not None:
        report_rows, scan = reader(
            config,
            transcript_path,
            sid,
            window_start=_assessment_window_start(session),
            index_provider=index_provider,
            goal_texts=goal_texts_of(session),
            remotes=remotes,
            listed_cap=listed_cap,
        )
        events.extend(report_rows)
        tool_report_scans.append({**identity, **scan})
    return support


def instruction_events(
    config: RuntimeConfig,
    transcript_path: str,
    harness: str,
    sid: str,
    *,
    max_bytes: int | None = None,
    since: float | None = None,
) -> list[dict[str, Any]]:
    """Timestamped non-meta user-role messages from the bounded transcript tail."""
    events: list[dict[str, Any]] = []
    seen: set[tuple[object, ...]] = set()
    # Antigravity admits a native brain layout before this read. A later leaf
    # substitution must not redirect it, while generic parent links remain usable.
    follow = harness != "antigravity"
    source = (
        [
            line.decode("utf-8", "replace")
            for line in reversed(
                list(
                    runtime_io.reverse_lines(
                        config, transcript_path, max_bytes=max_bytes, follow_links=follow
                    )
                )
            )
        ]
        if max_bytes is not None
        else runtime_io.read_tail(config, transcript_path, follow_links=follow)
    )
    for raw in source:
        if not raw or not raw.lstrip().startswith("{"):
            continue
        try:
            record = json.loads(raw)
        except (ValueError, json.JSONDecodeError, RecursionError):
            continue
        event = _instruction_event(config, record, harness, sid)
        if event is None:
            continue
        if since is not None and float(event.get("at") or 0) < since:
            continue
        key = _message_key(event)
        if key in seen:
            continue
        seen.add(key)
        events.append(event)
    return events


# Whole scans a direction lookup tries before it answers `changed`. Three is two retries after the
# first, which at the measured 0.2 to 1.4 s a scan keeps the worst case near the 2 s per-scan clock
# times three.
DIRECTION_SCAN_ATTEMPTS = 3


class DirectionText(NamedTuple):
    """A direction's text for review, and whether the record reader cut it short.

    `cut` covers what the text's own length cannot show: a slash command whose
    arguments lost their closing tag renders shorter than the cap it was cut at.
    """

    text: str
    cut: bool = False


class DirectionLookup(NamedTuple):
    """Private source coverage; only the refusal token and reviewed words leave it."""

    words: DirectionText
    reason: str = "not_found"
    scanned_bytes: int = 0
    at: float | None = None
    fact: dict[str, Any] | None = None


def _could_be_instruction(raw: bytes, harness: str) -> bool:
    if b"\\u" in raw:
        return True
    if harness == "claude":
        return (
            bool(re.search(rb'"type"\s*:\s*"user"', raw))
            and (b'"tool_result"' not in raw or b'"text"' in raw or b'"answers"' in raw)
        ) or (b'"queued_command"' in raw and b'"human"' in raw)
    if harness == "codex":
        return bool(re.search(rb'"role"\s*:\s*"user"', raw))
    return True


def direction_text(
    config: RuntimeConfig, state: RuntimeState, harness: str, sid: str, fact_id: str
) -> DirectionText:
    """The source words of one direction, verified by its published fact id."""
    return direction_lookup(config, state, harness, sid, fact_id).words


def direction_lookup(
    config: RuntimeConfig, state: RuntimeState, harness: str, sid: str, fact_id: str
) -> DirectionLookup:
    """Open one fact through the same stateless scan as a batch."""
    return direction_lookups(config, state, harness, sid, [fact_id])[0]


def _direction_result(
    match: tuple[bytes, DirectionText, dict[str, Any]] | None,
    ambiguous: bool,
    stable: bool,
    bounded: bool,
    scanned: int,
    *,
    changed: bool = False,
) -> DirectionLookup:
    if changed:
        return DirectionLookup(DirectionText(""), "changed", scanned)
    if not stable or ambiguous:
        return DirectionLookup(DirectionText(""), "not_found", scanned)
    if match is not None:
        _, words, fact = match
        return DirectionLookup(words, "", scanned, float(fact["at"]), fact)
    return DirectionLookup(DirectionText(""), "out_of_reach" if bounded else "not_found", scanned)


def _direction_scan_once(
    config: RuntimeConfig,
    path: str,
    harness: str,
    stamp: tuple[int, int, int, int],
    visit: Callable[[bytes], None],
) -> tuple[int, bool, bool, bool] | None:
    """One whole scan: bytes scanned, whether coverage is bounded, stable, and moved.

    `moved` is true only when the file changed under the scan, the one outcome a retry can fix.
    None is a source that could not be read at all.
    """
    from . import record_pages  # noqa: PLC0415 - shared reader imports the fact builders

    if harness in record_pages.HARNESSES:
        scan = record_pages.scan_source(
            config,
            path,
            visit,
            max_bytes=config.direction_scan_max_bytes,
            deadline=time.monotonic() + config.direction_scan_max_seconds,
            expected_stamp=stamp,
        )
        return (
            scan.scanned_bytes,
            not scan.reached_start or scan.skipped,
            scan.state == "ok",
            scan.state == "stale",
        )
    try:
        for line in runtime_io.read_tail(config, path, follow_links=True):
            visit(line.encode())
    except OSError:
        return None
    return 0, False, True, False


@dataclasses.dataclass
class _DirectionMatches:
    wanted: set[str]
    matches: dict[str, tuple[bytes, DirectionText, dict[str, Any]]] = dataclasses.field(
        default_factory=dict
    )
    ambiguous: set[str] = dataclasses.field(default_factory=set)
    legacy: set[str] = dataclasses.field(default_factory=set)
    native: set[str] = dataclasses.field(default_factory=set)

    def visit(
        self, config: RuntimeConfig, harness: str, sid: str, raw: bytes, *, words: bool
    ) -> None:
        for record, fact, _, event in _instruction_facts(config, raw, harness, sid):
            current = str(fact["fact_id"])
            keys = {current} if words else set()
            if current in self.wanted and event.get("record_id"):
                self.native.add(current)
            # Before UUID admission, an explicit id already participated in the hash.
            # An id-less row can occupy the old key itself, so group it before lookup.
            if harness == "claude" and "turn_id" not in event:
                old = _fact_identity(event, "steer", None)
                if old in self.wanted:
                    self.legacy.add(old)
                    keys.add(old)
            for key in keys & self.wanted:
                signature = (
                    records.record_fingerprint(record)
                    if key in self.legacy
                    else _direction_signature(record, harness)
                )
                previous = self.matches.get(key)
                if previous is None:
                    text = _direction_words(config, record, harness) if words else DirectionText("")
                    self.matches[key] = signature, text, fact
                elif previous[0] != signature:
                    self.ambiguous.add(key)


def legacy_directions(
    config: RuntimeConfig, path: str, sid: str, wanted: set[str]
) -> dict[str, dict[str, Any] | None]:
    """Only old Claude identities, grouped before any tail, page or timeline reduction.

    None refuses even a direct match under that key. Never retain the source words for
    saved references or retry a background scan against a moving session.
    """
    if not wanted:
        return {}
    stamp = transcript_stamp(path)
    if stamp is None:
        return dict.fromkeys(wanted)
    group = _DirectionMatches(wanted)
    visit = functools.partial(group.visit, config, "claude", sid, words=False)
    scans = _scan_user_ranges(config, path, stamp, visit)
    if any(scan.state != "ok" for scan in scans) or transcript_stamp(path) != stamp:
        return dict.fromkeys(wanted)
    # An opening range can confirm a native copy. It cannot prove uniqueness
    # for a legacy reference beyond the allowance of a direction lookup.
    if not scans[0].reached_start or any(scan.skipped for scan in scans):
        return dict.fromkeys(wanted - group.native)
    return {key: None if key in group.ambiguous else group.matches[key][2] for key in group.legacy}


def direction_lookups(
    config: RuntimeConfig, state: RuntimeState, harness: str, sid: str, fact_ids: list[str]
) -> list[DirectionLookup]:
    """Verify every requested identity in one scan, retaining request order.

    docs/design-reading-a-session.md#long-session-direction-and-prompt-reads
    owns the bounded ambiguity guarantee and the unsearched-source limit.
    """
    path = observer.resolve_transcript(config, state, harness, sid) or observer.resolve_directions(
        config, state, harness, sid
    )
    wanted = set(fact_ids)
    # A working session appends to its record every few seconds, and a press that lands while
    # the agent writes would otherwise be refused at random. Each attempt is a whole scan of an
    # unchanged file, so the ruling that an append refuses the read holds; only the number of
    # tries is new. Measured 2026-10-14: the page's Keep failed five times in five on a live
    # session because the tool result was written 0.5 s into a 1.4 s scan.
    for _ in range(DIRECTION_SCAN_ATTEMPTS):
        stamp = transcript_stamp(path) if path else None
        if not path or stamp is None:
            return [DirectionLookup(DirectionText("")) for _ in fact_ids]
        group = _DirectionMatches(wanted)
        visit = functools.partial(group.visit, config, harness, sid, words=True)
        outcome = _direction_scan_once(config, path, harness, stamp, visit)
        if outcome is None:
            return [DirectionLookup(DirectionText("")) for _ in fact_ids]
        scanned, bounded, stable, moved = outcome
        if stable and transcript_stamp(path) != stamp:
            stable, moved = False, True
        if not moved:
            break
    return [
        _direction_result(
            group.matches.get(fact_id) if not bounded or fact_id not in group.legacy else None,
            fact_id in group.ambiguous,
            stable,
            bounded,
            scanned,
            changed=moved,
        )
        for fact_id in fact_ids
    ]


def _direction_signature(record: Any, harness: str) -> bytes:
    if harness in {"claude", "codex"}:
        message = records.as_dict(
            records.as_dict(record).get("payload" if harness == "codex" else "message")
        )
        source = observer.reader_source_content(record) if harness == "claude" else None
        return records.record_fingerprint(source if source is not None else message.get("content"))
    return records.record_fingerprint(record)


def _direction_words(config: RuntimeConfig, record: Any, harness: str) -> DirectionText:
    if harness in observer.DIRECTION_HARNESSES:
        direction = transcripts.antigravity_direction(record)
        return DirectionText(direction.text if direction and not direction.truncated else "")
    extraction = observer.Extraction()
    message = observer.parse_reader_record(record, extraction=extraction)
    if not message:
        return DirectionText("")
    text = str(message["text"])
    command = transcripts.command_direction(config, text) if harness == "claude" else None
    return (
        DirectionText(command, extraction.cut or transcripts.command_cut(text))
        if command
        else DirectionText(text, extraction.cut or len(text) >= records.EXTRACT_TEXT_CAP_CHARS)
    )


def _codex_dispatch_artifact(task_name: str) -> tuple[str, str, str, str] | None:
    match = _CODEX_ENSIGN_TASK_RE.fullmatch(task_name)
    if match is None:
        return None
    artifact = next(
        (
            candidate
            for candidate in spacedock.dispatch_candidates(task_name)
            if _read_dispatch_artifact(candidate)
        ),
        "",
    )
    identity = spacedock.dispatch_artifact_identity(artifact)
    if identity is None or not os.path.isfile(artifact):
        return None
    entity, stage = identity
    assignment = _dispatch_file_assignment(artifact)
    workflow = ""
    for raw in _read_dispatch_artifact(artifact).splitlines()[:80]:
        if "--workflow-dir" not in raw:
            continue
        try:
            parts = shlex.split(raw.strip())
        except ValueError:
            continue
        if "--workflow-dir" in parts:
            index = parts.index("--workflow-dir") + 1
            if index < len(parts):
                workflow = parts[index]
                break
    if not assignment or not workflow:
        return None
    return artifact, workflow, entity, stage


def codex_dispatch_events(
    config: RuntimeConfig,
    transcript_path: str,
    harness: str,
    sid: str,
    *,
    since: float,
    max_bytes: int = SEMANTIC_BACKFILL_MAX_BYTES,
) -> list[dict[str, Any]]:
    """Exact Codex spawn calls bound to readable Spacedock dispatch artifacts."""
    if harness != "codex":
        return []
    events: list[dict[str, Any]] = []
    bounded = list(runtime_io.reverse_lines(config, transcript_path, max_bytes=max_bytes))
    for raw_bytes in reversed(bounded):
        try:
            record = records.as_dict(json.loads(raw_bytes.decode("utf-8", "replace")))
        except (ValueError, json.JSONDecodeError, RecursionError):
            continue
        at = _record_timestamp(record)
        payload = records.as_dict(record.get("payload"))
        if (
            at is None
            or at < since
            or record.get("type") != "response_item"
            or payload.get("type") != "function_call"
            or payload.get("name") != "spawn_agent"
        ):
            continue
        arguments = payload.get("arguments")
        try:
            args = records.as_dict(json.loads(arguments)) if isinstance(arguments, str) else {}
        except (ValueError, json.JSONDecodeError, RecursionError):
            continue
        task_name = args.get("task_name")
        metadata = _codex_dispatch_artifact(task_name) if isinstance(task_name, str) else None
        if metadata is None:
            continue
        artifact, workflow, entity, stage = metadata
        event = {
            "at": at,
            "kind": "prepared_dispatch",
            "phase": "Spacedock dispatch",
            "title": _dispatch_file_assignment(artifact),
            "source": "Codex spawn_agent call and structured Spacedock dispatch artifact",
            "harness": harness,
            "sid": sid,
            "entity": entity,
            "workflow_binding": workflow,
            "stage": stage,
            "dispatch_artifact": artifact,
        }
        call_id = payload.get("call_id") or payload.get("id")
        if isinstance(call_id, str) and call_id:
            event["record_id"] = call_id
        metadata_passthrough = records.as_dict(
            payload.get("internal_chat_message_metadata_passthrough")
        )
        turn_id = metadata_passthrough.get("turn_id")
        if isinstance(turn_id, str) and turn_id:
            event["turn_id"] = turn_id
            event["branch_id"] = turn_id
        events.append(event)
    return events


def _semantic_history_source_events(
    config: RuntimeConfig,
    transcript_path: str,
    harness: str,
    sid: str,
    *,
    since: float,
    max_bytes: int,
) -> list[dict[str, Any]]:
    events = instruction_events(
        config,
        transcript_path,
        harness,
        sid,
        max_bytes=max_bytes,
        since=since,
    )
    work_rows, _support = _work_evidence(
        config,
        transcript_path,
        harness,
        sid,
        max_bytes=max_bytes,
        since=since,
    )
    events.extend(work_rows)
    events.extend(
        codex_dispatch_events(
            config,
            transcript_path,
            harness,
            sid,
            since=since,
            max_bytes=max_bytes,
        )
    )
    return events


def _incremental_history_events(
    config: RuntimeConfig,
    state: RuntimeState,
    project: str,
    transcript_path: str,
    harness: str,
    sid: str,
    *,
    now: float,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    signature = _transcript_signature(transcript_path)
    if signature is None:
        return [], None
    source_identity = f"{harness}:{sid}"
    scan_bytes, prior_coverage = semantic_history.backfill_plan(
        config,
        state,
        project,
        source_identity,
        signature,
        full_max_bytes=SEMANTIC_BACKFILL_MAX_BYTES,
    )
    if not scan_bytes:
        return [], None
    source_events = _semantic_history_source_events(
        config,
        transcript_path,
        harness,
        sid,
        since=now - SEMANTIC_HISTORY_HORIZON_SEC,
        max_bytes=scan_bytes,
    )
    # An empty forgiving reader is not proof that a scan ran. Keep the prior
    # marker, if any, rather than minting empty coverage after a failed read.
    if not source_events or _transcript_signature(transcript_path) != signature:
        return source_events, None
    return source_events, {**signature, "prior_coverage": prior_coverage}


def _dedupe_project_events(
    events: list[dict[str, Any]], *, limit: int | None = None
) -> list[dict[str, Any]]:
    deduped: dict[tuple[object, ...], dict[str, Any]] = {}
    for event in events:
        key = (
            event.get("kind"),
            event.get("at"),
            event.get("title"),
            event.get("workflow_binding") or event.get("workflow"),
            event.get("entity"),
            event.get("lineage"),
            event.get("work_item_binding"),
            event.get("record_id"),
        )
        deduped.setdefault(key, event)
    ordered = sorted(deduped.values(), key=lambda event: float(event["at"]), reverse=True)
    return ordered[:limit] if limit is not None else ordered


def _project_timeline(
    events: list[dict[str, Any]],
    focus: tuple[str, str] | None,
    anchored: frozenset[tuple[object, ...]] = frozenset(),
    cap: int = MAX_PROJECT_EVENTS,
) -> list[dict[str, Any]]:
    # The agent's messages are reserved last in each scope. A long session says far more than
    # its reader types or its checks record, and a cap filled newest first would let that
    # evict the checks and the reader's messages a reading rests on.
    said = [event for event in events if event.get("kind") == _AGENT_SAY]
    rest = [event for event in events if event.get("kind") != _AGENT_SAY]
    own_anchor: list[dict[str, Any]] = []
    if focus is None:
        groups: tuple[list[dict[str, Any]], ...] = (rest, said)
    else:
        own_checks: list[dict[str, Any]] = []
        own_other: list[dict[str, Any]] = []
        surrounding: list[dict[str, Any]] = []
        for event in rest:
            if (event.get("harness"), event.get("sid")) != focus:
                surrounding.append(event)
            elif event.get("subject") == "check":
                own_checks.append(event)
            else:
                own_other.append(event)
        own_said = [event for event in said if (event.get("harness"), event.get("sid")) == focus]
        their_said = [event for event in said if (event.get("harness"), event.get("sid")) != focus]
        # A press's turn-closing messages come after the reader's own and before the rest of the
        # agent's, oldest first: they are what the newest-first cap would drop for a long session.
        own_anchor = sorted(
            (event for event in own_said if _message_key(event) in anchored),
            key=lambda event: float(event["at"]),
        )
        held = {id(event) for event in own_anchor}
        own_said = [event for event in own_said if id(event) not in held]
        # A later semantic focus filter cannot restore a check removed by the
        # project cap. Reserve its own evidence before the busy neighbours' rows.
        groups = (own_checks, own_other, own_anchor, own_said, surrounding, their_said)
    selected: list[dict[str, Any]] = []
    for group in groups:
        room = cap - len(selected)
        if group is own_anchor:
            group = group[:room]  # noqa: PLW2901 - the earliest turns are the ones short of evidence
        selected.extend(_dedupe_project_events(group, limit=room))
        if len(selected) == cap:
            break
    return sorted(selected, key=lambda event: float(event["at"]), reverse=True)


def _merge_support_counts(target: dict[str, int], incoming: Mapping[str, int]) -> None:
    for key in target:
        target[key] += incoming[key]


def _timeline_counts(timeline: list[dict[str, Any]]) -> tuple[int, int, int]:
    return (
        sum(1 for event in timeline if event["kind"] == "gate"),
        sum(1 for event in timeline if event["kind"] == "steer"),
        sum(
            1
            for event in timeline
            if event["kind"]
            in {"prepared_dispatch", "task_started", "task_result", "outcome", *_TOOL_REPORT_KINDS}
        ),
    )


def _in_context(session: Mapping[str, Any]) -> bool:
    """Whether a row is inside the window the project context reads.

    `active` is the collector's window reading, but a hook's idle overlay
    overwrites it with False to mean "no turn running" (`events.reduce_overlays`),
    and the page's pulse and notify logic depend on that. A row the hooks stopped
    is still in the window: it is exactly the row a reader opens to see what the
    turn did, and reading it as out of the window dropped every check and file
    about three seconds after the stop (DRC-4705).
    """
    return session.get("active") is True or (
        session.get("acquisition") == "event" and session.get("state") == "idle"
    )


def _context_sessions(
    sessions: Sequence[Mapping[str, Any]], project: str, focus: tuple[str, str] | None
) -> tuple[list[Mapping[str, Any]], list[Mapping[str, Any]], str, int]:
    def is_focus(session: Mapping[str, Any]) -> bool:
        return (str(session.get("harness") or ""), str(session.get("sid") or "")) == focus

    selected = [
        session
        for session in sessions
        if (
            str(session.get("project_key") or session.get("project") or "") == project
            or str(session.get("project") or "") == project
        )
        # Settling an ended session clears active, but its own press still needs its transcript.
        and (_in_context(session) or is_focus(session))
    ]
    selected.sort(key=lambda item: float(item.get("last_activity") or 0), reverse=True)
    if focus is None:
        return (
            selected[:MAX_PROJECT_OBSERVERS],
            selected[MAX_PROJECT_OBSERVERS:],
            "selected project",
            0,
        )
    analysis = [session for session in selected if is_focus(session)]
    return analysis, [], "focused session", len(selected) - len(analysis)


def masked_focus(focus: tuple[str, str]) -> tuple[str, str]:
    """An unmatched selector is request text, even in an unavailable answer."""
    harness, sid = focus
    shown = (
        redaction_rows.redact_project_label(harness, selector=("", ":" + sid)),
        redaction_rows.redact_project_label(sid, selector=(harness + ":", "")),
    )
    # The selector colon can itself introduce a value. A joined mask may
    # consume that boundary, so never split the filtered string back apart.
    # The clipped rule can hide that evidence, so ask with it and without it.
    selector = ":".join(focus)
    for clipped in (True, False):
        joined = redaction_rows.redact_project_label(selector, clipped=clipped)
        parts = (redaction_rows.redact_project_label(part, clipped=clipped) for part in focus)
        if joined != selector and joined != ":".join(parts):
            return shown[0], patterns.SECRET_MARKER
    return shown


def _published_focus(
    focus: tuple[str, str] | None,
    sessions: Sequence[Mapping[str, Any]],
    observers: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    if focus is None:
        return None
    known = any((row.get("harness"), row.get("sid")) == focus for row in sessions)
    harness, sid = focus if known else masked_focus(focus)
    return {
        "harness": harness,
        "sid": sid,
        "observed": any((row.get("harness"), row.get("sid")) == focus for row in observers),
    }


def _masked_selection(
    sessions: Sequence[Mapping[str, Any]], project: str, focus: tuple[str, str] | None
) -> str | None:
    """Disambiguate a shared masked label only from the requested session."""
    if patterns.SECRET_MARKER not in project:
        return project
    matching = [row for row in sessions if row.get("project") == project]
    if len({row.get("project_key") or project for row in matching}) < 2:
        return project
    keys = {
        str(row.get("project_key") or project)
        for row in matching
        if (row.get("harness"), row.get("sid")) == focus
    }
    return keys.pop() if len(keys) == 1 and project not in keys else None


def _history_identity(
    sessions: Sequence[Mapping[str, Any]], project: str
) -> tuple[str, tuple[str, ...]]:
    matching = [
        row
        for row in sessions
        if project
        in {str(row.get("project_key") or row.get("project") or ""), str(row.get("project") or "")}
    ]
    keys = {str(row.get("project_key") or row.get("project") or "") for row in matching}
    if len(keys) != 1:
        return project, ()
    key = keys.pop()
    labels = {str(row.get("project") or "") for row in matching} - {key, ""}
    # A reused display label cannot join distinct repositories' evidence.
    aliases = tuple(
        sorted(
            label
            for label in labels
            if all(
                str(row.get("project_key") or row.get("project") or "") == key
                for row in sessions
                if row.get("project") == label
            )
        )
    )
    return key, aliases


def _analysis_context_sessions(
    sessions: Sequence[Mapping[str, Any]], project: str, focus: tuple[str, str] | None
) -> tuple[list[Mapping[str, Any]], list[Mapping[str, Any]], str, int]:
    analysis, omitted, _, _ = _context_sessions(sessions, project, None)
    focused, _, scope, surrounding_active = _context_sessions(sessions, project, focus)
    if focus is None:
        return analysis, omitted, scope, surrounding_active
    known = {
        (str(session.get("harness") or ""), str(session.get("sid") or "")) for session in analysis
    }
    return (
        [
            *analysis,
            *(
                session
                for session in focused
                if (str(session.get("harness") or ""), str(session.get("sid") or "")) not in known
            ),
        ],
        [],
        scope,
        surrounding_active,
    )


def _attention_context_sessions(
    sessions: Sequence[Mapping[str, Any]], project: str
) -> tuple[list[Mapping[str, Any]], dict[str, Any]]:
    selected = [
        session
        for session in sessions
        if (
            str(session.get("project_key") or session.get("project") or "") == project
            or str(session.get("project") or "") == project
        )
        and _in_context(session)
    ]
    selected.sort(key=lambda item: float(item.get("last_activity") or 0), reverse=True)
    scanned = selected[:MAX_PROJECT_ATTENTION_SESSIONS]
    omitted = max(0, len(selected) - len(scanned))
    return scanned, {
        "state": "incomplete" if omitted else "complete",
        "scanned": len(scanned),
        "total": len(selected),
        "omitted": omitted,
        "source": "bounded active-session final-output scan",
    }


def _gate_event(
    config: RuntimeConfig,
    current: dict[str, str],
    slug: str,
    entity_id: str,
    entity_title: str,
    workflow: str,
    workflow_binding: str,
    _harness: str,
    _sid: str,
) -> dict[str, Any] | None:
    current = {
        key: redaction_rows.safe_text(value, config.observer_block_cap_chars)
        for key, value in current.items()
    }
    at = records.parse_ts(current.get("at", ""))
    decision = current.get("decision", "")
    if at is None or not decision:
        return None
    stage = current.get("stage", "unknown stage")
    application_state = current.get("application_state", "")
    phase = "gate decision" + (f" · application {application_state}" if application_state else "")
    reason = redaction_rows.safe_text(current.get("reason", ""), config.observer_block_cap_chars)
    detail = workflow
    if reason:
        detail += f" · {reason}"
    workflow_entity = redaction_rows.safe_text(entity_id, 128)[:10] if entity_id else slug
    return {
        "at": at,
        "kind": "gate",
        "phase": phase,
        "title": f"{slug} · {stage} · {decision}",
        "detail": detail,
        "source": "Spacedock entity gate frontmatter",
        "scope": "project",
        "workflow": workflow,
        "workflow_binding": workflow_binding,
        "entity": workflow_entity,
        "entity_slug": slug,
        "entity_title": redaction_rows.safe_text(entity_title, config.observer_block_cap_chars),
        "stage": stage,
        "decision": decision,
        "by": current.get("by", ""),
        "application_state": application_state,
        "target_stage": current.get("target_stage", ""),
    }


def _gate_field(body: str, block: str, current: dict[str, str], gate_stage: str) -> str:
    if body.startswith("stage:") and block == "gate":
        gate_stage = body[len("stage:") :].strip().strip("\"'")
        current["stage"] = gate_stage
    elif block == "resolution":
        for key in ("at", "decision", "by", "reason"):
            if body.startswith(key + ":"):
                current[key] = body[len(key) + 1 :].strip().strip("\"'")
                break
    elif block == "application" and body.startswith("state:"):
        current["application_state"] = body[len("state:") :].strip().strip("\"'")
    elif block == "application" and body.startswith("target-stage:"):
        current["target_stage"] = body[len("target-stage:") :].strip().strip("\"'")
    return gate_stage


def gate_events(
    config: RuntimeConfig,
    lines: list[str],
    slug: str,
    workflow: str,
    harness: str,
    sid: str,
    *,
    workflow_binding: str | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """All timestamped gate decisions and the untimestamped briefing count."""
    events: list[dict[str, Any]] = []
    current: dict[str, str] = {}
    block = ""
    gate_stage = ""
    briefings = 0
    entity_id = next(
        (raw[len("id:") :].strip().strip("\"'") for raw in lines if raw.startswith("id:")),
        "",
    )
    entity_title = next(
        (raw[len("title:") :].strip().strip("\"'") for raw in lines if raw.startswith("title:")),
        "",
    )

    def flush() -> None:
        event = _gate_event(
            config,
            current,
            slug,
            entity_id,
            entity_title,
            workflow,
            workflow_binding or workflow,
            harness,
            sid,
        )
        if event is not None:
            events.append(event)

    for raw in lines:
        body = raw.strip()
        if body.startswith("- id: gate:"):
            flush()
            current = {}
            gate_stage = ""
            block = "gate"
        elif body.startswith("- id: gate-attempt:"):
            flush()
            current = {"stage": gate_stage} if gate_stage else {}
            block = "attempt"
        elif body == "briefing:":
            briefings += 1
            block = "briefing"
        elif body == "resolution:":
            block = "resolution"
        elif body == "application:":
            block = "application"
        else:
            gate_stage = _gate_field(body, block, current, gate_stage)
    flush()
    return events, briefings


def _gate_context(
    config: RuntimeConfig,
    state: RuntimeState,
    transcript_path: str,
    harness: str,
    sid: str,
) -> tuple[list[dict[str, Any]], int]:
    events: list[dict[str, Any]] = []
    briefings = 0
    boot = spacedock.transcript_boot(config, state, transcript_path)
    for workflow_dir in spacedock.workflow_dirs(config, boot):
        workflow = spacedock.read_workflow(config, state, workflow_dir)
        entity_dir = spacedock.boot_entity_dir(boot, workflow_dir)
        if workflow is None or not entity_dir:
            continue
        for slug, path, info in spacedock.entity_files(config, entity_dir):
            try:
                lines = spacedock.read_frontmatter(
                    config, path, config.spacedock_entity_bytes, info
                )
            except spacedock.SdMismatchError:
                continue
            found, prepared = gate_events(
                config,
                lines,
                slug,
                str(workflow["name"]),
                harness,
                sid,
                workflow_binding=str(workflow_dir),
            )
            events.extend(found)
            briefings += prepared
    return events, briefings


def _project_peer_gate_context(
    config: RuntimeConfig,
    state: RuntimeState,
    sessions: Sequence[Mapping[str, Any]],
    project: str,
    focus: tuple[str, str] | None,
) -> tuple[list[dict[str, Any]], int]:
    """Read only project state from peers; their transcript facts stay excluded."""
    if focus is None:
        return [], 0
    events: list[dict[str, Any]] = []
    briefings = 0
    for session in sessions:
        harness = str(session.get("harness") or "")
        sid = str(session.get("sid") or "")
        session_project = str(session.get("project_key") or session.get("project") or "")
        if not _in_context(session) or session_project != project or (harness, sid) == focus:
            continue
        transcript_path = observer.resolve_transcript(config, state, harness, sid)
        if transcript_path is None:
            continue
        found, prepared = _gate_context(config, state, transcript_path, harness, sid)
        events.extend(found)
        briefings += prepared
    return events, briefings


def _prepared_dispatches(events: list[dict[str, Any]]) -> list[tuple[str, str, str, str, str]]:
    prepared: list[tuple[str, str, str, str, str]] = []
    for event in events:
        if event.get("kind") != "prepared_dispatch":
            continue
        artifact = str(event.get("dispatch_artifact") or "")
        prefix = str(event.get("dispatch_artifact_prefix") or "")
        workflow = str(event.get("workflow_binding") or "")
        entity = str(event.get("entity") or "")
        stage = str(event.get("stage") or "")
        if workflow and entity:
            artifacts = {artifact, *event.get("dispatch_artifacts", [])} - {""}
            prefixes = {prefix, *event.get("dispatch_artifact_prefixes", [])} - {""}
            prepared.extend((path, "", workflow, entity, stage) for path in artifacts)
            prepared.extend(("", path, workflow, entity, stage) for path in prefixes)
    return prepared


def _artifact_bindings(
    artifact: str, prepared: list[tuple[str, str, str, str, str]]
) -> set[tuple[str, str, str]]:
    bindings: set[tuple[str, str, str]] = set()
    for exact, prefix, workflow, entity, prepared_stage in prepared:
        if exact and artifact == exact:
            bindings.add((workflow, entity, prepared_stage))
            continue
        if not prefix or not artifact.startswith(prefix) or not artifact.endswith(".md"):
            continue
        stage = artifact[len(prefix) : -len(".md")].removesuffix("-advance")
        if stage and spacedock.SD_STAGE_RE.fullmatch(stage):
            bindings.add((workflow, entity, stage))
    return bindings


def _exact_gate_aliases(
    events: list[dict[str, Any]],
) -> tuple[dict[tuple[str, str], tuple[str, str]], dict[str, set[tuple[str, str]]]]:
    by_workflow: dict[tuple[str, str], tuple[str, str]] = {}
    by_entity: dict[str, set[tuple[str, str]]] = {}
    for event in events:
        if event.get("kind") != "gate":
            continue
        workflow = str(event.get("workflow_binding") or "")
        entity = str(event.get("entity") or "")
        if not workflow or not entity:
            continue
        canonical = (workflow, entity)
        for alias in {entity, str(event.get("entity_slug") or "")} - {""}:
            by_workflow[(workflow, alias)] = canonical
            by_entity.setdefault(alias, set()).add(canonical)
    return by_workflow, by_entity


def _bind_exact_gate_alias(
    event: dict[str, Any],
    by_workflow: dict[tuple[str, str], tuple[str, str]],
    by_entity: dict[str, set[tuple[str, str]]],
) -> None:
    if event.get("kind") == "gate":
        return
    workflow = str(event.get("workflow_binding") or "")
    entity = str(event.get("entity") or "")
    canonical = by_workflow.get((workflow, entity)) if workflow and entity else None
    if canonical is None and not workflow and entity:
        candidates = by_entity.get(entity, set())
        canonical = next(iter(candidates)) if len(candidates) == 1 else None
    if canonical is None:
        return
    event["workflow_binding"], event["entity"] = canonical
    event["source"] = str(event.get("source") or "") + " and exact gate entity alias"


def _bind_dispatch_artifacts(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Bind a consumed dispatch file only to its exact prepared artifact."""
    prepared = _prepared_dispatches(events)
    gate_aliases, gate_entities = _exact_gate_aliases(events)

    normalized: list[dict[str, Any]] = []
    for source_event in events:
        event = dict(source_event)
        artifact = str(event.get("dispatch_artifact") or "")
        identity = spacedock.dispatch_artifact_identity(artifact)
        if event.get("kind") in {"task_started", "task_result"} and identity is not None:
            entity, stage = identity
            event.update(
                {
                    "entity": entity,
                    "stage": stage,
                    "title": (
                        f"{entity} · {stage} result returned"
                        if event.get("kind") == "task_result"
                        else f"{entity} · {stage} dispatched"
                    ),
                    "source": str(event.get("source") or "")
                    + " and structured dispatch artifact path",
                }
            )
        bindings = _artifact_bindings(artifact, prepared)
        if event.get("kind") in {"task_started", "task_result"} and len(bindings) == 1:
            workflow, entity, stage = next(iter(bindings))
            event.update(
                {
                    "workflow_binding": workflow,
                    "entity": entity,
                    "stage": stage,
                    "title": (
                        f"{entity} · {stage} result returned"
                        if event.get("kind") == "task_result"
                        else f"{entity} · {stage} dispatched"
                    ),
                    "source": str(event.get("source") or "") + " and exact prepared-dispatch match",
                }
            )
        _bind_exact_gate_alias(event, gate_aliases, gate_entities)
        normalized.append(event)
    return normalized


def _focused_persisted_facts(
    history: Mapping[str, Any], focus: tuple[str, str]
) -> list[dict[str, Any]]:
    wanted = {"harness": focus[0], "sid": focus[1]}
    facts: list[dict[str, Any]] = []
    for row in history.get("events", []):
        if not isinstance(row, Mapping):
            continue
        fact = row.get("fact")
        if not isinstance(fact, dict):
            continue
        if fact.get("source_session") == wanted or fact.get("parent_session") == wanted:
            facts.append(fact)
    return facts


def _allow_exact_gate_evidence(
    allowed: set[str],
    evidence: Mapping[str, Any],
    gate_aliases: dict[tuple[str, str], tuple[str, str]],
    gate_entities: dict[str, set[tuple[str, str]]],
) -> None:
    work_item_id = str(evidence.get("work_item_id") or "")
    if work_item_id:
        allowed.add(work_item_id)
    workflow = str(evidence.get("workflow_binding") or "")
    entity = str(evidence.get("workflow_entity") or evidence.get("entity") or "")
    if not entity:
        return
    alias_event = {"kind": "task_started", "workflow_binding": workflow, "entity": entity}
    _bind_exact_gate_alias(alias_event, gate_aliases, gate_entities)
    canonical_work_item, _kind, _label, _binding = _semantic_work_identity(
        alias_event, "task_started"
    )
    if canonical_work_item:
        allowed.add(canonical_work_item)


def _focused_gate_events(
    evidence_events: list[dict[str, Any]],
    gate_events: list[dict[str, Any]],
    child_assignments: list[dict[str, Any]],
    persisted_history: Mapping[str, Any],
    focus: tuple[str, str],
) -> tuple[list[dict[str, Any]], set[str]]:
    normalized = _bind_dispatch_artifacts([*evidence_events, *gate_events])
    gate_aliases, gate_entities = _exact_gate_aliases(normalized)
    allowed = {
        work_item_id
        for event in normalized
        if event.get("kind") != "gate"
        for work_item_id, _kind, _label, _binding in [
            _semantic_work_identity(event, str(event.get("kind") or ""))
        ]
        if work_item_id
    }
    for evidence in child_assignments:
        _allow_exact_gate_evidence(allowed, evidence, gate_aliases, gate_entities)
    for evidence in _focused_persisted_facts(persisted_history, focus):
        _allow_exact_gate_evidence(allowed, evidence, gate_aliases, gate_entities)
    kept: list[dict[str, Any]] = []
    for event in normalized:
        if event.get("kind") != "gate":
            continue
        work_item_id, _kind, _label, _binding = _semantic_work_identity(event, "gate")
        if work_item_id in allowed:
            kept.append(event)
    return kept, allowed


def _scope_gate_events(
    events: list[dict[str, Any]],
    history_events: list[dict[str, Any]],
    gate_events: list[dict[str, Any]],
    focus: tuple[str, str] | None,
    child_assignments: list[dict[str, Any]],
    persisted_history: Mapping[str, Any],
) -> set[str]:
    allowed: set[str] = set()
    if focus is not None:
        gate_events, allowed = _focused_gate_events(
            [*events, *history_events],
            gate_events,
            child_assignments,
            persisted_history,
            focus,
        )
    events.extend(gate_events)
    history_events.extend(gate_events)
    return allowed


def _semantic_work_identity(
    source_event: dict[str, Any], raw_kind: str
) -> tuple[str, str, str, str]:
    binding = str(source_event.get("work_item_binding") or "")
    if raw_kind in {"task_started", "task_result"} and source_event.get("entity"):
        workflow_binding = str(source_event.get("workflow_binding") or "")
        artifact = str(source_event.get("dispatch_artifact") or "")
        work_item_id = (
            semantic_history.workflow_work_item_id(workflow_binding, str(source_event["entity"]))
            if workflow_binding
            else _semantic_id("workflow-item-artifact", artifact)
        )
        label = str(source_event["entity"])
        if source_event.get("stage"):
            label += f" · {source_event['stage']}"
        return work_item_id, "workflow_item", label, binding
    if raw_kind in {"prepared_dispatch", "gate"} and source_event.get("entity"):
        workflow_binding = str(source_event.get("workflow_binding") or "unbound-workflow")
        return (
            semantic_history.workflow_work_item_id(workflow_binding, str(source_event["entity"])),
            "workflow_item",
            str(
                source_event.get("entity_title")
                or source_event.get("entity_slug")
                or source_event["entity"]
            ),
            binding,
        )
    if raw_kind not in {"task_started", "task_result"} or not source_event.get("lineage"):
        return "", "unknown", "", binding
    work_item_id = (
        _semantic_id("work-item", "bound", binding)
        if binding
        else _semantic_id("work-item", "one-off", source_event["lineage"])
    )
    return (
        work_item_id,
        "unknown" if binding else "one_off",
        str(source_event.get("title") or "one-off work"),
        binding,
    )


_STEER_ACTOR_CLAIMS = {
    observer.MID_TURN_SOURCE: "queued-command attachment with a human origin",
    observer.ANSWER_SOURCE: "question tool result holding the reader's answers",
}


def _semantic_actor_claim(source_event: dict[str, Any], raw_kind: str) -> str:
    if raw_kind == "steer":
        # Said by source: the two records that carry the reader's words with no user turn are not
        # the "user-role record" the ordinary claim names, and a reader of the fact should not
        # have to infer which shape stands behind it.
        return _STEER_ACTOR_CLAIMS.get(
            str(source_event.get("source") or ""), "timestamped non-meta user-role record"
        )
    if raw_kind == _AGENT_SAY:
        return "timestamped top-level assistant text record"
    if raw_kind in {"prepared_dispatch", "task_started", "task_result", "outcome"}:
        return "session assistant/tool exchange"
    if raw_kind == "gate":
        return str(source_event.get("by") or "decision author unavailable")
    return ""


def _fact_identity(source_event: Mapping[str, Any], raw_kind: str, record_id: Any) -> str:
    # `record_id` joined the hash on 2026-09-12 (DRC-4544 item 2), and only
    # when present. `_dedupe_project_events` already keys on it, so two events
    # differing in nothing else both survive as facts, and without it here
    # they shared one `fact_id`: the reading ledger then emitted two rows under
    # one citation handle and the page's `Map` kept whichever came last.
    # Appended conditionally so a fact with no record behind it keeps the id
    # it had. The ids of record-bearing facts moved once: a citation stored
    # before this to such a fact no longer resolves and the page demotes it to
    # UNCITED, and `semantic_history` dedupes on the id so those events are
    # recorded a second time. Accepted rather than migrated, per decisions.md;
    # no schema bump.
    #
    # The same one-time move, accepted the same way, on 2026-10-03: the title is
    # hashed as `safe_text` left it, and the `cued` redaction shape added that
    # day masks values it did not before, so a fact whose title held one (a
    # `DB_PASSWORD=…` in a prompt) gets a new id. The hash input is unchanged.
    #
    # Not moved by DRC-4920's paste-wrapper strip: a paste whose tag shares a line with typed
    # words had a title that carried the tag, the strip took it off, and every reading stored
    # before it cited an id that no longer existed (DRC-4935). `ID_TITLE_FIELD` holds the title
    # as it was hashed, so those ids stay what they were while the published title is clean.
    return _semantic_id(
        "fact",
        raw_kind,
        source_event.get("harness"),
        source_event.get("sid"),
        source_event.get("at"),
        source_event.get("workflow_binding"),
        source_event.get("entity"),
        source_event.get("lineage"),
        source_event.get(ID_TITLE_FIELD) or source_event.get("title"),
        *((record_id,) if record_id not in (None, "") else ()),
    )


def _semantic_fact_from_event(
    source_event: dict[str, Any], raw_kind: str, fact_type: str, work_item_id: str
) -> dict[str, Any]:
    fact_id = _fact_identity(source_event, raw_kind, source_event.get("record_id"))
    fact: dict[str, Any] = {
        "fact_id": fact_id,
        "at": source_event.get("at"),
        "type": fact_type,
        "source_kind": raw_kind,
        # The preview marker is display punctuation; the citation above keeps its old title.
        "summary": (
            str(source_event.get("title") or "") + "…"
            if source_event.get("title_truncated") is True
            else source_event.get("title")
        ),
        "scope": "project" if raw_kind == "gate" else "session",
        "actor_claim": _semantic_actor_claim(source_event, raw_kind),
        "work_item_id": work_item_id or None,
        "evidence": {"source": source_event.get("source"), "confidence": "exact"},
    }
    for key in (
        "stage",
        "decision",
        "by",
        "application_state",
        "target_stage",
        "assignment",
        "worker_kind",
        "subject",
        "check_id",
        "listed_by_reader",
        "tier",
        "cannot_fail",
        "output_redirected",
        "multiline_sed_write",
        "result",
        "result_source",
        "result_reason",
        "runs",
        "earlier_failed",
        "earlier_unrecorded_ats",
        "before_last_change",
        "written_after",
        "created_artifact",
        "creation_reversal",
        "changed_after",
        "read_incomplete",
        "result_at",
        "pr_repository",
        "pr_number",
        "pr_url",
        "count",
        "completed_at",
        "last_activity_at",
        "ordinal",
        "ordinal_sub",
        READER_WORDS_FIELD,
        AGENT_WORDS_FIELD,
        AGENT_WORDS_TOTAL_FIELD,
    ):
        if source_event.get(key) not in (None, ""):
            fact[key] = source_event[key]
    if raw_kind == "steer":
        fact["intent_promoted"] = source_event.get("intent_promotable") is True
    if raw_kind == "gate" and source_event.get("entity"):
        fact["workflow_entity"] = source_event["entity"]
    harness = redaction_rows.safe_text(source_event.get("harness"), 32)
    sid = redaction_rows.safe_text(source_event.get("sid"), 128)
    if raw_kind != "gate" and harness and sid:
        fact["source_session"] = {"harness": harness, "sid": sid}
    branch = {
        key: source_event[key]
        for key in ("record_id", "parent_id", "turn_id", "branch_id")
        if source_event.get(key) not in (None, "")
    }
    if branch:
        fact["branch"] = {
            "harness": source_event.get("harness"),
            "sid": source_event.get("sid"),
            **branch,
        }
    lineage = str(source_event.get("lineage") or "")
    if lineage:
        call_key = lineage.rsplit(":", 1)[0]
        fact["batch_id"] = _semantic_id(
            "batch", source_event.get("harness"), source_event.get("sid"), call_key
        )
    return fact


def _semantic_intent(fact: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    projection_id = _semantic_id("intent", fact["fact_id"])
    projection = {
        "projection_id": projection_id,
        "at": fact["at"],
        "kind": "operator_intent",
        "summary": fact["summary"],
        "derived_from": fact["fact_id"],
        "confidence": "derived-deterministic",
    }
    relation = {
        "from": projection_id,
        "to": fact["fact_id"],
        "type": "derived_from",
        "confidence": "exact",
        "provenance": "bounded semantic-line extraction",
    }
    return projection, relation


def _append_semantic_intent(
    fact: dict[str, Any],
    intent_summaries: set[str],
    intent_projections: list[dict[str, Any]],
    relations: list[dict[str, Any]],
) -> None:
    projection, relation = _semantic_intent(fact)
    summary_key = str(projection["summary"]).casefold().strip()
    if summary_key in intent_summaries:
        return
    intent_summaries.add(summary_key)
    intent_projections.append(projection)
    relations.append(relation)


def _semantic_source_binding(
    source_event: dict[str, Any], work_item_kind: str, binding: str
) -> dict[str, str]:
    if binding:
        return {"source": "explicit task binding", "value": binding}
    if source_event.get("dispatch_artifact"):
        return {
            "source": "structured Spacedock dispatch artifact",
            "value": str(source_event["dispatch_artifact"]),
        }
    if work_item_kind != "workflow_item":
        return {"source": "Pi subagent call", "value": str(source_event.get("lineage") or "")}
    value = (
        str(source_event.get("workflow_binding") or "unbound-workflow")
        + ":"
        + str(source_event.get("entity") or "")
    )
    return {"source": "Spacedock entity slug", "value": value}


def _semantic_work_label(
    work_item: dict[str, Any],
    source_event: dict[str, Any],
    raw_kind: str,
    work_item_label: str,
    has_entity_title: bool,
) -> bool:
    if raw_kind == "gate" and source_event.get("entity_title"):
        work_item["label"] = work_item_label
        return True
    if (
        raw_kind in {"task_started", "task_result"}
        and source_event.get("dispatch_artifact")
        and not has_entity_title
    ):
        work_item["label"] = work_item_label
    return has_entity_title


def _semantic_work_item(
    work_items: dict[str, dict[str, Any]],
    titled_work_items: set[str],
    work_item_id: str,
    work_item_kind: str,
    work_item_label: str,
    source_event: dict[str, Any],
    raw_kind: str,
) -> dict[str, Any]:
    work_item = work_items.setdefault(
        work_item_id,
        {
            "work_item_id": work_item_id,
            "label": work_item_label,
            "kind": work_item_kind,
            "source_bindings": [],
            "contributor_refs": [],
        },
    )
    if _semantic_work_label(
        work_item,
        source_event,
        raw_kind,
        work_item_label,
        work_item_id in titled_work_items,
    ):
        titled_work_items.add(work_item_id)
    return work_item


def _semantic_work_relation(
    source_event: dict[str, Any], raw_kind: str, fact_id: str, work_item_id: str
) -> dict[str, Any] | None:
    relation_type = {
        "prepared_dispatch": "binds_to",
        "task_started": "binds_to",
        "task_result": "progresses",
        "gate": "decides",
    }.get(raw_kind)
    if relation_type is None:
        return None
    return {
        "from": fact_id,
        "to": work_item_id,
        "type": relation_type,
        "confidence": "structural" if raw_kind in {"prepared_dispatch", "gate"} else "exact",
        "provenance": source_event.get("source"),
    }


def _semantic_topology_relations(
    source_event: dict[str, Any], raw_kind: str, fact_id: str, work_item_id: str
) -> list[dict[str, Any]]:
    """Return graph topology only when the source records the endpoint relation."""
    harness = str(source_event.get("harness") or "")
    sid = str(source_event.get("sid") or "")
    if not harness or not sid:
        return []
    fo_id = f"fo:{harness}:{sid}"
    task_id = f"task:{work_item_id}"
    if raw_kind == "prepared_dispatch":
        relation_type, source_id, target_id = "dispatches_to", fo_id, task_id
    elif raw_kind == "task_result":
        relation_type, source_id, target_id = "returns_to", task_id, fo_id
    else:
        return []
    return [
        {
            "from": source_id,
            "to": target_id,
            "type": relation_type,
            "confidence": "structural" if raw_kind == "prepared_dispatch" else "exact",
            "provenance": source_event.get("source"),
            "evidence_ref": fact_id,
        }
    ]


# What an observer snapshot may claim about its own authorship. Read from the
# row's `goal_source` rather than assumed: the deterministic arm is the default
# and stamping every snapshot model-derived put a false claim in a durable store
# (DRC-4533). "unknown" is a sidecar written before the field existed, and it
# claims neither rather than defaulting to the one that is wrong more often.
_OBSERVER_ACTOR_CLAIMS = {
    "model": "model-derived observer snapshot",
    "deterministic": "deterministically derived observer snapshot",
}
_OBSERVER_ACTOR_CLAIM_UNKNOWN = "observer snapshot, derivation not recorded"


def _observer_actor_claim(goal_source: object) -> str:
    """What this snapshot may say about who derived it."""
    if isinstance(goal_source, str):
        return _OBSERVER_ACTOR_CLAIMS.get(goal_source, _OBSERVER_ACTOR_CLAIM_UNKNOWN)
    return _OBSERVER_ACTOR_CLAIM_UNKNOWN


def _semantic_observer_facts(observers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    facts: list[dict[str, Any]] = []
    for observer_row in observers:
        observed_at = observer_row.get("observed_at")
        goal = observer_row.get("goal")
        if not isinstance(observed_at, (int, float)) or not isinstance(goal, str):
            continue
        fact: dict[str, Any] = {
            "fact_id": _semantic_id(
                "observer",
                observer_row.get("harness"),
                observer_row.get("sid"),
                observed_at,
                goal,
            ),
            "at": observed_at,
            "type": "observer_snapshot",
            "summary": goal,
            "scope": "session",
            "actor_claim": _observer_actor_claim(observer_row.get("goal_source")),
            "work_item_id": None,
            "evidence": {
                "source": observer_row.get("source"),
                "confidence": "derived",
                "snapshot_status": observer_row.get("snapshot_status"),
            },
        }
        harness = redaction_rows.safe_text(observer_row.get("harness"), 32)
        sid = redaction_rows.safe_text(observer_row.get("sid"), 128)
        if harness and sid:
            fact["source_session"] = {"harness": harness, "sid": sid}
        facts.append(fact)
    return facts


def _semantic_trail_heads(
    fact_by_work_item: dict[str, list[dict[str, Any]]], facts: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    heads: list[dict[str, Any]] = []
    for work_item_id, item_facts in fact_by_work_item.items():
        newest = max(item_facts, key=lambda fact: float(fact.get("at") or 0))
        state_facts = [
            fact
            for fact in item_facts
            if fact.get("type") in {"stage_transition", "prepared_dispatch"} and fact.get("stage")
        ]
        state_fact = (
            max(state_facts, key=lambda fact: float(fact.get("at") or 0)) if state_facts else None
        )
        dispatches = [
            fact
            for fact in item_facts
            if fact.get("type") == "prepared_dispatch"
            and fact.get("source_kind") == "prepared_dispatch"
        ]
        status = {
            "prepared_dispatch": "prepared",
            "work_birth": "requested",
            "work_result": "outcome",
            "result": "returned",
            "gate_decision": "decision",
        }.get(str(newest.get("type")), "latest")
        head = {
            "work_item_id": work_item_id,
            "status": status,
            "latest_meaningful_event": newest["fact_id"],
            "dispatch_count": len(dispatches),
        }
        if state_fact is not None:
            head["stage"] = state_fact["stage"]
            head["state_fact"] = state_fact["fact_id"]
            if state_fact.get("type") == "stage_transition" and float(
                state_fact.get("at") or 0
            ) >= float(newest.get("at") or 0):
                head["status"] = "current stage"
        heads.append(head)
    at_by_id = {fact["fact_id"]: float(fact.get("at") or 0) for fact in facts}
    return sorted(
        heads,
        key=lambda head: at_by_id.get(str(head["latest_meaningful_event"]), 0),
        reverse=True,
    )


def _semantic_assignments(
    fact_by_work_item: dict[str, list[dict[str, Any]]],
    work_items: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    assignments: list[dict[str, Any]] = []
    for work_item_id, item_facts in fact_by_work_item.items():
        births = [fact for fact in item_facts if fact.get("type") == "work_birth"]
        if not births:
            continue
        birth = max(births, key=lambda fact: float(fact.get("at") or 0))
        latest = max(item_facts, key=lambda fact: float(fact.get("at") or 0))
        completed = latest.get("type") == "work_result"
        work_item = work_items[work_item_id]
        assignments.append(
            {
                "projection_id": _semantic_id("assignment", work_item_id, birth["fact_id"]),
                "work_item_id": work_item_id,
                "assignment_fact": birth["fact_id"],
                "state_fact": latest["fact_id"],
                "at": latest.get("at"),
                "state": "completed" if completed else "awaiting_result",
                "worker_kind": birth.get("worker_kind") or "subagent",
                "assignment": birth.get("assignment") or work_item.get("label"),
                "contributor_refs": list(work_item.get("contributor_refs") or []),
            }
        )
    return sorted(assignments, key=lambda row: float(row.get("at") or 0), reverse=True)


def _activity_nodes(representatives: list[dict[str, Any]]) -> list[dict[str, Any]]:
    clusters: list[list[dict[str, Any]]] = []
    for representative in sorted(representatives, key=lambda row: float(row.get("at") or 0)):
        if not clusters:
            clusters.append([representative])
            continue
        cluster = clusters[-1]
        first = cluster[0]
        same_batch = bool(representative.get("batch_id")) and representative.get(
            "batch_id"
        ) == first.get("batch_id")
        near = (
            float(representative.get("at") or 0) - float(first.get("at") or 0)
            <= SEMANTIC_BURST_EPSILON_SEC
        )
        if not (same_batch or near):
            cluster = []
            clusters.append(cluster)
        cluster.append(representative)

    nodes: list[dict[str, Any]] = []
    for cluster in clusters:
        cluster.sort(key=lambda row: float(row.get("at") or 0), reverse=True)
        work_item_ids = [
            work_item_id for member in cluster for work_item_id in member["work_item_ids"]
        ]
        if len(cluster) == 1:
            node = dict(cluster[0])
            node["kind"] = "work"
        else:
            node = {
                "kind": "burst",
                "at": cluster[0].get("at"),
                "count": len(cluster),
                "work_item_ids": work_item_ids,
                "latest_event": cluster[0].get("latest_event"),
                "retry_count": sum(int(member.get("retry_count") or 0) for member in cluster),
            }
        nodes.append(node)
    return sorted(nodes, key=lambda row: float(row.get("at") or 0), reverse=True)[
        :MAX_PRIMARY_ACTIVITY_NODES
    ]


def _semantic_activity_projection(
    work_items: dict[str, dict[str, Any]],
    trail_heads: list[dict[str, Any]],
    facts: list[dict[str, Any]],
    *,
    now: float | None = None,
) -> dict[str, Any]:
    """Bound the primary graph without turning old requests into current state."""
    if not facts:
        return {"nodes": [], "historical_unresolved": 0}
    fact_by_id = {str(fact["fact_id"]): fact for fact in facts}
    reference_at = (
        float(now)
        if isinstance(now, (int, float))
        else max((float(fact.get("at") or 0) for fact in facts), default=0)
    )
    current_after = reference_at - SEMANTIC_CURRENT_HORIZON_SEC

    def label_key(work_item_id: str) -> str:
        label = str(work_items.get(work_item_id, {}).get("label") or "")
        return re.sub(r"[^a-z0-9]+", " ", label.casefold()).strip()

    current: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for head in trail_heads:
        latest = fact_by_id.get(str(head.get("latest_meaningful_event")))
        if latest is None or float(latest.get("at") or 0) < current_after:
            continue
        if head.get("status") not in {"prepared", "requested", "outcome", "decision"}:
            continue
        current.append((head, latest))

    # An exact repeated assignment is one work lane with retry history, not a
    # new primary node each time the orchestrator redispatches it.
    grouped: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = {}
    for head, latest in current:
        key = label_key(str(head["work_item_id"])) or str(head["work_item_id"])
        grouped.setdefault(key, []).append((head, latest))
    representatives: list[dict[str, Any]] = []
    for members in grouped.values():
        members.sort(key=lambda pair: float(pair[1].get("at") or 0), reverse=True)
        head, latest = members[0]
        representatives.append(
            {
                "at": latest.get("at"),
                "batch_id": latest.get("batch_id"),
                "status": head.get("status"),
                "work_item_ids": [str(pair[0]["work_item_id"]) for pair in members],
                "latest_event": latest["fact_id"],
                "retry_count": len(members) - 1,
            }
        )
    nodes = _activity_nodes(representatives)

    represented_keys = {
        label_key(work_item_id) for node in nodes for work_item_id in node.get("work_item_ids", [])
    }
    historical_keys = {
        label_key(str(head["work_item_id"]))
        for head in trail_heads
        if head.get("status") == "requested"
        and label_key(str(head["work_item_id"])) not in represented_keys
    }
    represented_ids = {
        work_item_id for node in nodes for work_item_id in node.get("work_item_ids", [])
    }
    historical_dispatches = sum(
        head.get("status") == "requested" and str(head["work_item_id"]) not in represented_ids
        for head in trail_heads
    )
    return {
        "nodes": nodes,
        "historical_unresolved": len(historical_keys),
        "historical_dispatches": historical_dispatches,
        "current_after": current_after,
    }


def _recent_steering_nodes(
    intents: list[dict[str, Any]], paired_intent_ids: set[str] | None = None
) -> list[dict[str, Any]]:
    low_signal = re.compile(
        r"^(?:how far are we\b|is this a raw subagent\b|oh\b.*\b(?:i see|got it)\b|"
        r"ok(?:ay)?\b|thanks?\b)",
        flags=re.IGNORECASE,
    )
    directive = re.compile(
        r"^(?:also\b|before\b|do not\b|don't\b|let's\b|no,?\s+that\b|redispatch\b|"
        r"use\b|we\b.*\b(?:orient|resume|continue)\b)|"
        r"\b(?:must|should|do|keep|make|redispatch|remove|replace|revise|show|update)\b",
        flags=re.IGNORECASE,
    )
    paired = paired_intent_ids or set()
    candidates = [
        intent
        for intent in intents
        if (
            str(intent.get("projection_id") or "") in paired
            or (
                not str(intent.get("summary") or "").strip().endswith("?")
                and not low_signal.match(str(intent.get("summary") or "").strip())
                and directive.search(str(intent.get("summary") or "").strip())
            )
        )
    ]
    selected: list[dict[str, Any]] = []
    selected_tokens: list[tuple[float, list[str]]] = []
    for candidate in sorted(candidates, key=lambda row: float(row.get("at") or 0), reverse=True):
        summary = str(candidate.get("summary") or "").casefold().strip()
        at = float(candidate.get("at") or 0)
        tokens = [
            token
            for token in re.findall(r"[a-z0-9]+", summary)
            if token
            not in {
                "a",
                "again",
                "an",
                "can",
                "could",
                "let",
                "please",
                "the",
                "this",
                "us",
                "would",
                "you",
            }
        ]
        duplicate = any(
            prior_at - at <= SEMANTIC_CURRENT_HORIZON_SEC
            and tokens
            and prior_tokens
            and tokens[0] == prior_tokens[0]
            and (
                len(set(tokens) & set(prior_tokens)) / min(len(set(tokens)), len(set(prior_tokens)))
            )
            >= 0.8
            for prior_at, prior_tokens in selected_tokens
        )
        if duplicate:
            continue
        selected_tokens.append((at, tokens))
        selected.append(candidate)
    return selected[:MAX_PRIMARY_STEERING_NODES]


def _structural_steering_episodes(
    intents: list[dict[str, Any]],
    facts: list[dict[str, Any]],
    relations: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    facts_by_id = {str(fact["fact_id"]): fact for fact in facts}
    reaction_types = {"work_birth", "work_result", "gate_decision", "result", "decision"}
    reactions = [fact for fact in facts if fact.get("type") in reaction_types]
    episodes: list[dict[str, Any]] = []
    for intent in intents:
        source_fact = facts_by_id.get(str(intent.get("derived_from") or ""))
        source_branch = source_fact.get("branch") if source_fact else None
        if not isinstance(source_branch, dict):
            continue
        source_record = source_branch.get("record_id")
        source_harness = source_branch.get("harness")
        source_sid = source_branch.get("sid")
        if not source_record or not source_harness or not source_sid:
            continue
        candidates = []
        for reaction in reactions:
            reaction_branch = reaction.get("branch")
            if not isinstance(reaction_branch, dict):
                continue
            if (
                reaction_branch.get("turn_id") == source_record
                and reaction_branch.get("harness") == source_harness
                and reaction_branch.get("sid") == source_sid
                and reaction_branch.get("branch_id")
            ):
                candidates.append(reaction)
        if not candidates:
            continue
        reaction = min(
            candidates,
            key=lambda fact: (float(fact.get("at") or 0), str(fact.get("fact_id") or "")),
        )
        episode_id = _semantic_id(
            "episode", intent["projection_id"], reaction["fact_id"], "structural"
        )
        episodes.append(
            {
                "episode_id": episode_id,
                "intent_id": intent["projection_id"],
                "adaptation_fact": reaction["fact_id"],
                "confidence": "structural",
                "provenance": "assistant branch descends from the user turn",
            }
        )
        relations.append(
            {
                "from": intent["projection_id"],
                "to": reaction["fact_id"],
                "type": "elicits",
                "confidence": "structural",
                "provenance": "assistant branch descends from the user turn",
            }
        )
    return sorted(
        episodes,
        key=lambda episode: float(facts_by_id[str(episode["adaptation_fact"])].get("at") or 0),
        reverse=True,
    )


def _semantic_model(
    events: list[dict[str, Any]],
    observers: list[dict[str, Any]],
    *,
    now: float | None = None,
) -> dict[str, Any]:
    """Immutable source facts, explicit relations, and replaceable projections."""
    ordered = sorted(
        _bind_dispatch_artifacts(events), key=lambda event: float(event.get("at") or 0)
    )
    facts: list[dict[str, Any]] = []
    work_items: dict[str, dict[str, Any]] = {}
    titled_work_items: set[str] = set()
    contributors: dict[str, dict[str, Any]] = {}
    relations: list[dict[str, Any]] = []
    intent_projections: list[dict[str, Any]] = []
    intent_summaries: set[str] = set()
    fact_by_work_item: dict[str, list[dict[str, Any]]] = {}
    for source_event in ordered:
        raw_kind = str(source_event.get("kind") or "")
        fact_type = _SEMANTIC_FACT_TYPES.get(raw_kind)
        if fact_type is None:
            continue
        work_item_id, work_item_kind, work_item_label, binding = _semantic_work_identity(
            source_event, raw_kind
        )
        fact = _semantic_fact_from_event(source_event, raw_kind, fact_type, work_item_id)
        fact_id = str(fact["fact_id"])
        facts.append(fact)
        if raw_kind == "steer" and fact.get("intent_promoted") is True:
            _append_semantic_intent(fact, intent_summaries, intent_projections, relations)
        if not work_item_id:
            continue
        work_item = _semantic_work_item(
            work_items,
            titled_work_items,
            work_item_id,
            work_item_kind,
            work_item_label,
            source_event,
            raw_kind,
        )
        source_binding = _semantic_source_binding(source_event, work_item_kind, binding)
        if source_binding not in work_item["source_bindings"]:
            work_item["source_bindings"].append(source_binding)
        fact_by_work_item.setdefault(work_item_id, []).append(fact)
        work_relation = _semantic_work_relation(source_event, raw_kind, fact_id, work_item_id)
        if work_relation is not None:
            relations.append(work_relation)
        relations.extend(
            _semantic_topology_relations(source_event, raw_kind, fact_id, work_item_id)
        )
        contributor_ref = str(source_event.get("contributor_ref") or "")
        if contributor_ref:
            contributor_id = _semantic_id("contributor", contributor_ref)
            contributors.setdefault(
                contributor_id,
                {
                    "contributor_id": contributor_id,
                    "source_label": contributor_ref,
                    "identity_status": "unverified source label",
                },
            )
            if contributor_id not in work_item["contributor_refs"]:
                work_item["contributor_refs"].append(contributor_id)
            relations.append(
                {
                    "from": contributor_id,
                    "to": work_item_id,
                    "type": "contributes_to",
                    "confidence": "source-labeled",
                    "provenance": source_event.get("source"),
                }
            )

    facts.extend(_semantic_observer_facts(observers))
    facts.sort(key=lambda fact: float(fact.get("at") or 0), reverse=True)
    trail_heads = _semantic_trail_heads(fact_by_work_item, facts)
    assignments = _semantic_assignments(fact_by_work_item, work_items)
    steering_episodes = _structural_steering_episodes(intent_projections, facts, relations)
    paired_intent_ids = {str(episode["intent_id"]) for episode in steering_episodes}
    activity = _semantic_activity_projection(work_items, trail_heads, facts, now=now)
    activity["steering"] = _recent_steering_nodes(intent_projections, paired_intent_ids)
    return {
        "facts": facts,
        "work_items": list(work_items.values()),
        "contributors": list(contributors.values()),
        "relations": relations,
        "projections": {
            "operator_intents": intent_projections,
            "trail_heads": trail_heads,
            "assignments": assignments,
            "activity": activity,
            "steering_episodes": steering_episodes,
            "candidate_goal_shifts": [],
        },
    }


def _history_directions(
    config: RuntimeConfig,
    paths: Mapping[tuple[str, str], str],
    history: Mapping[str, Any],
    source: Iterable[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """Replace old history buckets with source facts, never copy a review to a contender."""
    pending: dict[str, dict[str, float]] = {}
    for row in history.get("events", []):
        fact = records.as_dict(row.get("fact")) if isinstance(row, dict) else {}
        harness, sid = _fact_session_identity(fact, "source_session")
        if (
            harness == "claude"
            and (harness, sid) in paths
            and fact.get("type") == "user_message"
            and not records.as_dict(fact.get("branch")).get("record_id")
        ):
            pending.setdefault(sid, {})[str(fact.get("fact_id"))] = fact.get("at", 0)
    replacements: dict[str, list[dict[str, Any]]] = {}
    for sid, times in pending.items():
        resolved = legacy_directions(config, paths["claude", sid], sid, set(times))
        for key, verified in resolved.items():
            if verified and verified["at"] == times[key]:
                if verified["fact_id"] != key:
                    replacements[key] = [verified]
                del times[key]
    # When uniqueness is unproven, retire the overlapping history row as a group.
    # Only records independently admitted by the tail or backfill can take its place.
    for event in source:
        if event.get("kind") != "steer" or event.get("harness") != "claude" or event.get("turn_id"):
            continue
        stamps = pending.get(str(event.get("sid")))
        if stamps and stamps.get(key := _fact_identity(event, "steer", None)) == event["at"]:
            replacements.setdefault(key, []).append(
                _semantic_fact_from_event(event, "steer", "user_message", "")
            )
    return replacements


def _history_sources(
    semantic: dict[str, Any], history: dict[str, Any]
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    facts = list(semantic.get("facts") or [])
    work_items = list(semantic.get("work_items") or [])
    facts_by_id = {str(fact.get("fact_id")): fact for fact in facts}
    work_by_id = {
        str(item.get("work_item_id")): item for item in work_items if item.get("work_item_id")
    }
    for event in history.get("events", []):
        if not isinstance(event, dict):
            continue
        fact = event.get("fact")
        item = event.get("work_item")
        if isinstance(fact, dict) and fact.get("fact_id"):
            facts_by_id.setdefault(str(fact["fact_id"]), fact)
        if isinstance(item, dict) and item.get("work_item_id"):
            work_by_id.setdefault(str(item["work_item_id"]), item)
    return facts_by_id, work_by_id


def _history_intents(
    history: dict[str, Any],
    facts_by_id: dict[str, dict[str, Any]],
    projections: dict[str, Any],
    relations: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    intents = list(projections.get("operator_intents") or [])
    intent_ids = {str(intent.get("derived_from")) for intent in intents}
    for event in history.get("events", []):
        if not isinstance(event, dict):
            continue
        fact = facts_by_id.get(str(event.get("source_ref") or ""))
        if (
            fact is None
            or fact.get("intent_promoted") is not True
            or str(fact.get("fact_id")) in intent_ids
        ):
            continue
        intent, relation = _semantic_intent(fact)
        intents.append(intent)
        relations.append(relation)
        intent_ids.add(str(fact["fact_id"]))
    return intents


def _history_activity_nodes(
    history: dict[str, Any], current_event_ids: set[str]
) -> list[dict[str, Any]]:
    consequential = {
        "assignment",
        "checkpoint",
        "gate_decision",
        "result",
        "final_output",
        "stage_transition",
    }
    nodes: list[dict[str, Any]] = []
    for event in history.get("events", []):
        if not isinstance(event, dict):
            continue
        if (
            event.get("event_type") not in consequential
            or not event.get("work_binding")
            or str(event.get("source_ref") or "") in current_event_ids
        ):
            continue
        nodes.append(
            {
                "kind": "work",
                "at": event.get("at"),
                "status": (
                    "prepared"
                    if event.get("event_type") == "assignment"
                    else "decision"
                    if event.get("event_type") == "gate_decision"
                    else "outcome"
                ),
                "work_item_ids": [event["work_binding"]],
                "latest_event": event.get("source_ref"),
                "history_event_type": event.get("event_type"),
            }
        )
    return nodes[:MAX_PRIMARY_ACTIVITY_NODES]


def _materialize_history_topology(
    facts: list[dict[str, Any]],
    relations: list[dict[str, Any]],
    relation_keys: set[tuple[Any, ...]],
) -> None:
    for fact in facts:
        work_item_id = str(fact.get("work_item_id") or "")
        source_kind = str(fact.get("source_kind") or "")
        branch = fact.get("branch")
        if not work_item_id or not isinstance(branch, dict):
            continue
        evidence = fact.get("evidence")
        source_event = {
            "harness": branch.get("harness"),
            "sid": branch.get("sid"),
            "source": evidence.get("source") if isinstance(evidence, dict) else None,
        }
        topology = _semantic_topology_relations(
            source_event, source_kind, str(fact.get("fact_id") or ""), work_item_id
        )
        for relation in topology:
            key = _semantic_relation_key(relation)
            if key not in relation_keys:
                relations.append(relation)
                relation_keys.add(key)


def _semantic_relation_key(relation: Mapping[str, Any]) -> tuple[Any, ...]:
    key: tuple[Any, ...] = (
        relation.get("from"),
        relation.get("to"),
        relation.get("type"),
    )
    if relation.get("type") in {"dispatches_to", "returns_to"}:
        return (*key, relation.get("evidence_ref"))
    return key


def _merge_semantic_history(
    semantic: dict[str, Any], history: dict[str, Any], *, now: float
) -> dict[str, Any]:
    """Let persisted meaning outlive the bounded source tail without becoming authority."""
    facts_by_id, work_by_id = _history_sources(semantic, history)
    facts = sorted(facts_by_id.values(), key=lambda fact: float(fact.get("at") or 0), reverse=True)
    projections = semantic.get("projections")
    if not isinstance(projections, dict):
        projections = {}
        semantic["projections"] = projections
    relations = list(semantic.get("relations") or [])
    relation_keys = {_semantic_relation_key(row) for row in relations if isinstance(row, dict)}
    _materialize_history_topology(facts, relations, relation_keys)
    for event in history.get("events", []):
        if not isinstance(event, dict):
            continue
        for relation in event.get("relations", []):
            if not isinstance(relation, dict):
                continue
            key = _semantic_relation_key(relation)
            if key in relation_keys:
                continue
            relations.append(relation)
            relation_keys.add(key)
    intents = _history_intents(history, facts_by_id, projections, relations)
    fact_by_work_item: dict[str, list[dict[str, Any]]] = {}
    for fact in facts:
        work_item_id = str(fact.get("work_item_id") or "")
        if work_item_id:
            fact_by_work_item.setdefault(work_item_id, []).append(fact)
    trails = _semantic_trail_heads(fact_by_work_item, facts)
    assignments = _semantic_assignments(fact_by_work_item, work_by_id)
    episodes = _structural_steering_episodes(intents, facts, relations)
    paired = {str(episode["intent_id"]) for episode in episodes}
    activity = _semantic_activity_projection(work_by_id, trails, facts, now=now)
    current_event_ids = {str(node.get("latest_event") or "") for node in activity.get("nodes", [])}
    activity["history_nodes"] = _history_activity_nodes(history, current_event_ids)
    activity["steering"] = _recent_steering_nodes(intents, paired)
    semantic["facts"] = facts
    semantic["work_items"] = list(work_by_id.values())
    semantic["relations"] = relations
    projections["operator_intents"] = sorted(
        intents, key=lambda intent: float(intent.get("at") or 0), reverse=True
    )
    projections["trail_heads"] = trails
    projections["assignments"] = assignments
    projections["activity"] = activity
    projections["steering_episodes"] = episodes
    semantic["history"] = {
        "event_count": len(history.get("events", [])),
        "window_sec": history.get("window_sec", semantic_history.HISTORY_WINDOW_SEC),
        "cursors": history.get("cursors", {}),
        "persisted": history.get("persisted") is True,
        # The bucket's lineage and generation after this request's own update, present only when
        # the write landed: what a stored check's record is compared against (`reading_evidence`).
        **({"mark": dict(history["mark"])} if isinstance(history.get("mark"), dict) else {}),
        "events": [
            {
                key: event.get(key)
                for key in (
                    "event_id",
                    "event_type",
                    "at",
                    "source_identity",
                    "source_ref",
                    "work_binding",
                    "summary",
                )
            }
            for event in history.get("events", [])
            if isinstance(event, dict)
        ],
    }
    return semantic


def _focused_semantic_history(
    history: dict[str, Any],
    focus: tuple[str, str],
    allowed_gate_work_items: set[str],
) -> dict[str, Any]:
    """Project facts cross session boundaries; transcript facts do not."""
    focused_events: list[dict[str, Any]] = []
    wanted = {"harness": focus[0], "sid": focus[1]}
    for event in history.get("events", []):
        if not isinstance(event, dict):
            continue
        fact = event.get("fact")
        if not isinstance(fact, dict):
            continue
        if (
            fact.get("type") == "gate_decision"
            and fact.get("work_item_id") not in allowed_gate_work_items
        ):
            continue
        if fact.get("scope") in {"project", "workflow"}:
            focused_events.append(event)
            continue
        if fact.get("source_session") == wanted or fact.get("parent_session") == wanted:
            focused_events.append(event)
    return {**history, "events": focused_events}


def _focused_graph_scope(
    focus: tuple[str, str], child_assignments: list[dict[str, Any]]
) -> tuple[set[tuple[str, str]], set[str]]:
    wanted = {"harness": focus[0], "sid": focus[1]}
    allowed_sessions = {(focus[0], focus[1])}
    allowed_work_items: set[str] = set()
    for assignment in child_assignments:
        if not isinstance(assignment, dict) or assignment.get("parent_session") != wanted:
            continue
        observer_sid = redaction_rows.safe_text(assignment.get("observer_sid"), 128)
        if observer_sid:
            allowed_sessions.add((focus[0], observer_sid))
        work_item_id = redaction_rows.safe_text(assignment.get("work_item_id"), 256)
        if work_item_id:
            allowed_work_items.add(work_item_id)
    return allowed_sessions, allowed_work_items


def _fact_session_identity(fact: Mapping[str, Any], key: str) -> tuple[str, str]:
    value = fact.get(key)
    if not isinstance(value, dict):
        return "", ""
    return str(value.get("harness") or ""), str(value.get("sid") or "")


def _focused_graph_facts(
    semantic: Mapping[str, Any],
    allowed_sessions: set[tuple[str, str]],
    allowed_work_items: set[str],
) -> list[dict[str, Any]]:
    session_facts: list[dict[str, Any]] = []
    for fact in semantic.get("facts", []):
        if not isinstance(fact, dict):
            continue
        if (
            _fact_session_identity(fact, "source_session") not in allowed_sessions
            and _fact_session_identity(fact, "parent_session") not in allowed_sessions
        ):
            continue
        session_facts.append(copy.deepcopy(fact))
        work_item_id = str(fact.get("work_item_id") or "")
        if work_item_id:
            allowed_work_items.add(work_item_id)
    project_facts = [
        copy.deepcopy(fact)
        for fact in semantic.get("facts", [])
        if isinstance(fact, dict)
        and fact.get("scope") in {"project", "workflow"}
        and str(fact.get("work_item_id") or "") in allowed_work_items
    ]
    facts_by_id = {
        str(fact["fact_id"]): fact
        for fact in [*session_facts, *project_facts]
        if fact.get("fact_id")
    }
    return sorted(facts_by_id.values(), key=lambda fact: float(fact.get("at") or 0), reverse=True)


def _focused_semantic_graph(
    semantic: dict[str, Any],
    focus: tuple[str, str],
    child_assignments: list[dict[str, Any]],
    *,
    now: float,
) -> dict[str, Any]:
    """Filter the project graph by exact provenance instead of rebuilding it."""
    allowed_sessions, allowed_work_items = _focused_graph_scope(focus, child_assignments)
    facts = _focused_graph_facts(semantic, allowed_sessions, allowed_work_items)
    facts_by_id = {str(fact["fact_id"]): fact for fact in facts}
    work_items = {
        str(item["work_item_id"]): copy.deepcopy(item)
        for item in semantic.get("work_items", [])
        if isinstance(item, dict) and str(item.get("work_item_id") or "") in allowed_work_items
    }
    contributor_ids = {
        str(contributor_id)
        for item in work_items.values()
        for contributor_id in item.get("contributor_refs", [])
        if contributor_id
    }
    contributors = [
        copy.deepcopy(contributor)
        for contributor in semantic.get("contributors", [])
        if isinstance(contributor, dict)
        and str(contributor.get("contributor_id") or "") in contributor_ids
    ]
    original_projections = semantic.get("projections")
    if not isinstance(original_projections, dict):
        original_projections = {}
    intents = [
        copy.deepcopy(intent)
        for intent in original_projections.get("operator_intents", [])
        if isinstance(intent, dict) and str(intent.get("derived_from") or "") in facts_by_id
    ]
    projection_ids = {
        str(intent.get("projection_id") or "") for intent in intents if intent.get("projection_id")
    }
    node_ids = set(facts_by_id) | set(work_items) | contributor_ids | projection_ids
    relations = [
        copy.deepcopy(relation)
        for relation in semantic.get("relations", [])
        if isinstance(relation, dict)
        and (
            str(relation.get("evidence_ref") or "") in facts_by_id
            or (
                str(relation.get("from") or "") in node_ids
                and str(relation.get("to") or "") in node_ids
            )
        )
    ]
    fact_by_work_item: dict[str, list[dict[str, Any]]] = {}
    for fact in facts:
        work_item_id = str(fact.get("work_item_id") or "")
        if work_item_id and work_item_id in work_items:
            fact_by_work_item.setdefault(work_item_id, []).append(fact)
    trails = _semantic_trail_heads(fact_by_work_item, facts)
    assignments = _semantic_assignments(fact_by_work_item, work_items)
    episodes = _structural_steering_episodes(intents, facts, relations)
    paired = {str(episode["intent_id"]) for episode in episodes}
    activity = _semantic_activity_projection(work_items, trails, facts, now=now)
    activity["steering"] = _recent_steering_nodes(intents, paired)
    history = semantic.get("history")
    if not isinstance(history, dict):
        history = {}
    history_events = [
        copy.deepcopy(event)
        for event in history.get("events", [])
        if isinstance(event, dict) and str(event.get("source_ref") or "") in facts_by_id
    ]
    return {
        **copy.deepcopy(semantic),
        "facts": facts,
        "work_items": list(work_items.values()),
        "contributors": contributors,
        "relations": relations,
        "projections": {
            **copy.deepcopy(original_projections),
            "operator_intents": intents,
            "trail_heads": trails,
            "assignments": assignments,
            "activity": activity,
            "steering_episodes": episodes,
        },
        "history": {**copy.deepcopy(history), "events": history_events},
    }


def _semantic_for_focus(
    semantic: dict[str, Any],
    focus: tuple[str, str] | None,
    child_assignments: list[dict[str, Any]],
    *,
    now: float,
) -> dict[str, Any]:
    if focus is None:
        return semantic
    return _focused_semantic_graph(semantic, focus, child_assignments, now=now)


def _authorization_resolved(request: Mapping[str, Any], facts: list[dict[str, Any]]) -> bool:
    source = request.get("source_session")
    request_at = float(request.get("at") or 0)
    for fact in facts:
        if float(fact.get("at") or 0) <= request_at or fact.get("source_session") != source:
            continue
        evidence = fact.get("evidence")
        if not isinstance(evidence, dict) or evidence.get("confidence") != "exact":
            continue
        text = str(fact.get("detail") or fact.get("summary") or "")
        if fact.get("type") == "user_message" and _AUTHORIZATION_ANSWER_RE.search(text):
            return True
        if fact.get("type") == "result" and _AUTHORIZATION_RESULT_RE.search(text):
            return True
    return False


def _command_attention_projection(semantic: Mapping[str, Any]) -> list[dict[str, Any]]:
    facts = [fact for fact in semantic.get("facts", []) if isinstance(fact, dict)]
    labels = {
        str(item.get("work_item_id") or ""): str(item.get("label") or "")
        for item in semantic.get("work_items", [])
        if isinstance(item, dict)
    }
    projected: list[dict[str, Any]] = []
    for fact in facts:
        request = fact.get("authorization_request")
        if not isinstance(request, dict) or request.get("status") != "open":
            continue
        if _authorization_resolved(fact, facts):
            continue
        work_item_id = str(fact.get("work_item_id") or "")
        label = labels.get(work_item_id) or "Codex session result"
        projected.append(
            {
                "projection_id": _semantic_id("command-attention", fact.get("fact_id")),
                "at": fact.get("at"),
                "owner": "CAPTAIN",
                "kind": str(request.get("kind") or "authorization"),
                "label": label,
                "question": str(request.get("question") or ""),
                "work_item_id": work_item_id or None,
                "source_fact": fact.get("fact_id"),
                "evidence": copy.deepcopy(fact.get("evidence") or {}),
            }
        )
    return sorted(projected, key=lambda item: float(item.get("at") or 0), reverse=True)


def _with_command_attention(
    semantic: dict[str, Any], coverage: Mapping[str, Any]
) -> dict[str, Any]:
    projections = semantic.get("projections")
    if not isinstance(projections, dict):
        projections = {}
        semantic["projections"] = projections
    projections["command_attention"] = _command_attention_projection(semantic)
    projections["command_attention_coverage"] = dict(coverage)
    return semantic


def _child_workflow(child: Mapping[str, Any]) -> dict[str, Any]:
    workflow_entity = child.get("workflow_entity")
    workflow_stage = child.get("workflow_stage")
    workflow_binding = child.get("workflow_binding")
    if not isinstance(workflow_entity, str) or not isinstance(workflow_stage, str):
        return {}
    bound = isinstance(workflow_binding, str) and bool(workflow_binding)
    return {
        "workflow_entity": workflow_entity,
        "workflow_stage": workflow_stage,
        **({"workflow_binding": workflow_binding} if bound else {}),
        **(
            {
                "work_item_id": semantic_history.workflow_work_item_id(
                    str(workflow_binding), workflow_entity
                )
            }
            if bound
            else {}
        ),
    }


def _active_child_assignments(
    config: RuntimeConfig,
    state: RuntimeState,
    session: Mapping[str, Any],
    *,
    now: float,
    refresh: bool,
    model_consent: bool = False,
    goal_call: reading_policy.GoalCall | None = None,
    notices: list[Any] | None = None,
) -> list[dict[str, Any]]:
    """The focused session's active children and what each is doing.

    A child's goal call records the goal notice before the parent's call can,
    so every notice a child records is appended to `notices` whatever its
    assignment came to: dropped here, the parent finds none due and the reader
    is never told what left the machine.
    """
    hierarchy = session.get("subagent_hierarchy")
    if not isinstance(hierarchy, list):
        return []
    assignments: list[dict[str, Any]] = []
    parent_harness = redaction_rows.safe_text(session.get("harness"), 32)
    parent_sid = redaction_rows.safe_text(session.get("sid"), 128)
    parent_session = (
        {"harness": parent_harness, "sid": parent_sid} if parent_harness and parent_sid else None
    )
    for raw_child in hierarchy[:MAX_ACTIVE_CHILD_OBSERVERS]:
        if not isinstance(raw_child, dict):
            continue
        child = records.as_dict(raw_child)
        row: dict[str, Any] = {
            "name": redaction_rows.safe_text(child.get("name") or "subagent", 70),
            "depth": child.get("depth"),
            "parent_name": child.get("parent_name"),
            "observer_sid": child.get("observer_sid"),
            **({"parent_session": parent_session} if parent_session else {}),
        }
        row.update(_child_workflow(child))
        exact = child.get("assignment")
        if isinstance(exact, str) and exact:
            assignments.append(
                {
                    **row,
                    "assignment": exact,
                    "confidence": "exact",
                    "source": child.get("assignment_status") or "exact parent dispatch",
                }
            )
            continue
        child_sid = child.get("observer_sid")
        if not isinstance(child_sid, str) or not child_sid:
            assignments.append({**row, "assignment": None, "confidence": "unavailable"})
            continue
        transcript_path = observer.resolve_transcript(config, state, "codex", child_sid)
        if transcript_path is None:
            assignments.append({**row, "assignment": None, "confidence": "unavailable"})
            continue
        observed = _observe_session(
            config,
            state,
            transcript_path,
            ("codex", child_sid),
            now=now,
            refresh=refresh,
            child_activity_fallback=True,
            model_consent=model_consent,
            goal_call=goal_call,
        )
        if observed is None:
            assignments.append({**row, "assignment": None, "confidence": "unavailable"})
            continue
        if notices is not None and observed.get("notice") is not None:
            notices.append(observed["notice"])
        goal = observed.get("goal")
        if not isinstance(goal, str) or not goal or goal == observer.NO_GOAL:
            assignments.append({**row, "assignment": None, "confidence": "unavailable"})
            continue
        assignments.append(
            {
                **row,
                "assignment": goal,
                "confidence": "derived",
                "source": (
                    "bounded child observer snapshot"
                    if observed.get("snapshot_status") == "refreshed"
                    else "cached child observer snapshot"
                ),
                "observed_at": observed.get("observed_at"),
                "snapshot_status": observed.get("snapshot_status"),
            }
        )
    return assignments


def _collect_without_transcript(
    config: RuntimeConfig,
    state: RuntimeState,
    project: str,
    identity: dict[str, str],
    *,
    now: float,
    persist: bool,
    sinks: tuple[
        list[dict[str, Any]],
        list[dict[str, Any]],
        dict[str, dict[str, Any]],
        list[dict[str, Any]],
    ],
) -> None:
    """A session `resolve_transcript` does not hand a whole transcript for.

    A directions-only harness contributes its directions and their history and
    nothing else its transcript holds: no observer snapshot, no work, no gate
    or boot scan, since each of those reads work or tool output. Any other
    session is named unavailable, with whether its harness has a reader at all.
    """
    events, history_events, history_source_scans, unavailable = sinks
    harness, sid = identity["harness"], identity["sid"]
    path = observer.resolve_directions(config, state, harness, sid)
    if path is None:
        known = harness in (*observer.TRANSCRIPT_HARNESSES, *observer.DIRECTION_HARNESSES)
        reason = observer.TRANSCRIPT_NOT_FOUND if known else observer.READER_UNAVAILABLE
        unavailable.append({**identity, "reason": reason})
        return
    events.extend(instruction_events(config, path, harness, sid))
    if not persist:
        return
    rows, signature = _incremental_history_events(
        config, state, project, path, harness, sid, now=now
    )
    history_events.extend(rows)
    if signature is not None:
        history_source_scans[f"{harness}:{sid}"] = signature


def _usable_reach(window: PressWindow | None, now: float) -> bool:
    """A window start a press may read back to: finite, after zero, and not in the future."""
    return window is not None and math.isfinite(window.start) and 0 < window.start <= now


def _session_messages(
    config: RuntimeConfig,
    events: list[dict[str, Any]],
    transcript_path: str,
    identity: tuple[str, str],
    window: PressWindow | None,
    now: float,
) -> PressMessages | None:
    """Append one session's person and agent messages, from the press's read where it has one.

    Returns that read, or None when the tail reads supplied them: ordinary collection, a harness
    without agent messages, no usable window, or a file the read could not hold still.
    """
    harness, sid = identity
    pressed = (
        press_message_events(config, transcript_path, harness, sid, window)
        if window is not None and _usable_reach(window, now)
        else None
    )
    if pressed is None:
        events.extend(instruction_events(config, transcript_path, harness, sid))
        events.extend(agent_message_events(config, transcript_path, harness, sid))
        return None
    events.extend(pressed.events)
    return pressed


_MESSAGE_KINDS = frozenset({"steer", _AGENT_SAY})


def _message_key(event: Mapping[str, Any]) -> tuple[object, ...]:
    return (event.get("kind"), event.get("at"), event.get("title"), event.get("record_id"))


def _message_reach_source(
    reached: PressMessages | None, timeline: list[dict[str, Any]], focus: tuple[str, str] | None
) -> dict[str, Any]:
    kept = _kept_message_reach(reached, timeline, focus)
    return {} if kept is None else {"message_reach": kept}


def _kept_message_reach(
    reached: PressMessages | None, timeline: list[dict[str, Any]], focus: tuple[str, str] | None
) -> dict[str, Any] | None:
    """What a press's message read amounts to once the project cap has been applied.

    The scan alone would say the window was covered while `MAX_PROJECT_EVENTS` dropped its oldest
    messages, so this reads the timeline. Same keys as `transcript_tail_coverage`: a figure that
    read what was scanned rather than what was kept would be a fact about the read, not the record.
    """
    if reached is None or focus is None:
        return None
    kept = [
        event
        for event in timeline
        if (event.get("harness"), event.get("sid")) == focus and event.get("kind") in _MESSAGE_KINDS
    ]
    kept_keys = {_message_key(event) for event in kept}
    dropped = [
        event
        for event in reached.events
        if event.get("kind") in _MESSAGE_KINDS and _message_key(event) not in kept_keys
    ]
    lost_at = [float(event["at"]) for event in dropped]
    if reached.reach.lost is not None:
        lost_at.append(reached.reach.lost)
    if lost_at:
        # The record is whole only after the newest message the read or the cap lost. The cap keeps
        # a session's own reader messages ahead of the agent's, so the oldest message kept is
        # usually the Goal's own prompt at the window start, and reporting that would call a
        # partial record complete. Kept turn-closing messages older than this are extra evidence,
        # not a contiguous record, so they never move the start.
        lost = max(lost_at)
        later = (float(event["at"]) for event in kept if float(event["at"]) > lost)
        start = min(later, default=lost)
        if not reached.reach.reached and reached.reach.earliest is not None:
            # A byte or clock stop, or a region the scan could not read, puts the whole record's
            # start where the contiguous read began if that is later than what the cap left.
            start = max(start, reached.reach.earliest)
        return {"tail_truncated": True, "tail_start": start, "snapshot_through": lost}
    return {"tail_truncated": not reached.reach.reached, "tail_start": reached.reach.earliest}


def observer_disclosure() -> str:
    return (
        "A focused refresh sends redacted transcript excerpts and workflow stage through "
        f"Codex to {reading_route.destination('codex') or 'an unnamed destination'} "
        "for a goal summary. Each prompt is capped "
        f"at {records.size_in_kb(observer.OBSERVER_MODEL_MAX_PROMPT_BYTES)}, with a 60-second "
        "timeout "
        "and one call in flight per session. A focused refresh can include up to three "
        "active child sessions. Pause all AI use or --no-observer-model stops these calls."
    )


def _stage_history(
    config: RuntimeConfig,
    state: RuntimeState,
    project: str,
    sources: set[tuple[str, str]],
    aliases: tuple[str, ...],
    merge_history: Callable[[], object],
    goal_call: reading_policy.GoalCall | None,
) -> None:
    if goal_call is None:
        return

    # Re-merge at publication so another tab's intervening observations survive.
    def record_history() -> None:
        semantic_history.reconcile_project(config, state, project, aliases, sources=sources)
        merge_history()

    goal_call.on_publish.append(
        functools.partial(observer.publish_family, config, goal_call.sidecars, record_history)
    )


def collect(  # noqa: PLR0913, PLR0915 - the press's window rides beside the focus it belongs to
    config: RuntimeConfig,
    state: RuntimeState,
    sessions: Sequence[Mapping[str, Any]],
    project: str,
    *,
    now: float,
    refresh: bool = False,
    focus: tuple[str, str] | None = None,
    model_consent: bool = False,
    goal_call: reading_policy.GoalCall | None = None,
    message_reach: PressWindow | None = None,
    update_history: bool = True,
) -> dict[str, Any]:
    """Observer results and a real project event log for exact-label sessions.

    `message_reach` is a reader's Analyze press only: the focused Claude session's messages are
    read back to its window start instead of from the 400,000-byte tail, and the result's
    `sources.message_reach` says how far that got once the project cap has been applied.
    """
    sessions = [declared_sessions.model_row(row) for row in sessions]
    requested = project
    selected = _masked_selection(sessions, project, focus)
    sessions = sessions if selected is not None else []
    project = selected or requested
    analysis_sessions, omitted, scope, surrounding_active = _analysis_context_sessions(
        sessions, project, focus
    )
    attention_sessions, attention_coverage = _attention_context_sessions(sessions, project)
    history_project, aliases = _history_identity(sessions, project)
    # A stale selector can also appear in the history mark. Match exactly
    # before masking and leave unsafe requests read-only, even on deferred saves.
    # A label the board shows now came from a folder, so nothing cut it short.
    known = any(requested in (row.get("project"), row.get("project_key")) for row in sessions)
    published = redaction_rows.redact_project_label(requested, clipped=not known)
    safe_identity = (
        selected is not None
        and published == requested
        and (
            history_project == requested
            or redaction_rows.redact_project_label(history_project, clipped=False)
            == history_project
        )
    )
    sources = {
        (str(row["harness"]), str(row["sid"]))
        for row in sessions
        if row.get("project_key") == history_project and row.get("harness") and row.get("sid")
    }
    if safe_identity and update_history:
        semantic_history.reconcile_project(config, state, history_project, aliases, sources=sources)
    workflow_discovery = _project_workflow_discovery(
        config,
        state,
        analysis_sessions,
        project,
        now=now,
        refresh=refresh,
        focus=focus,
    )
    observers: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    history_events: list[dict[str, Any]] = []
    gate_events: list[dict[str, Any]] = []
    history_source_scans: dict[str, dict[str, Any]] = {}
    transcript_paths: dict[tuple[str, str], str] = {}
    tool_report_scans: list[dict[str, Any]] = []
    unavailable: list[dict[str, str]] = []
    briefings = 0
    child_assignments: list[dict[str, Any]] = []
    child_notices: list[Any] = []
    support_totals = {
        "tool_calls": 0,
        "dispatch_builds": 0,
        "subagent_calls": 0,
        "pending_subagents": 0,
        "suppressed_tool_calls": 0,
        "collapsed_contributors": 0,
    }
    reached: PressMessages | None = None
    omitted_rows = [
        {
            "harness": str(session.get("harness") or ""),
            "sid": str(session.get("sid") or ""),
            "reason": f"bounded to {MAX_PROJECT_OBSERVERS} newest active sessions",
        }
        for session in omitted
    ]
    for session in analysis_sessions:
        harness, sid = str(session.get("harness") or ""), str(session.get("sid") or "")
        identity = {"harness": harness, "sid": sid}
        is_focused = focus is not None and (harness, sid) == focus
        if is_focused and harness == "codex":
            child_assignments = _active_child_assignments(
                config,
                state,
                session,
                now=now,
                refresh=refresh,
                model_consent=model_consent,
                goal_call=goal_call,
                notices=child_notices,
            )
        if (
            harness in observer.DIRECTION_HARNESSES
            or (
                transcript_path := focused_transcript(config, state, session)
                if is_focused
                else observer.resolve_transcript(config, state, harness, sid)
            )
            is None
        ):
            _collect_without_transcript(
                config,
                state,
                history_project,
                identity,
                now=now,
                persist=_in_context(session),
                sinks=(events, history_events, history_source_scans, unavailable),
            )
            continue
        transcript_paths[harness, sid] = transcript_path
        result = _observe_session(
            config,
            state,
            transcript_path,
            (harness, sid),
            now=now,
            refresh=refresh and is_focused,
            model_consent=model_consent,
            goal_call=goal_call,
        )
        if result is not None:
            observers.append(
                {
                    **identity,
                    **result,
                    "source": "cached observer snapshot"
                    if str(result.get("snapshot_status", "")).startswith("cached")
                    else "bounded transcript and entity state",
                }
            )
        reached = (
            _session_messages(
                config,
                events,
                transcript_path,
                (harness, sid),
                message_reach if is_focused else None,
                now,
            )
            or reached
        )
        # Fixed positions are published for the focused session only: its message index is one pass
        # over its whole transcript, and no other session's page asks for it.
        work_support = _session_work_evidence(
            (
                dataclasses.replace(config, turn_scan_max_bytes=message_reach.scan_bytes)
                if is_focused and message_reach is not None and message_reach.scan_bytes
                else config
            ),
            transcript_path,
            session,
            events,
            tool_report_scans,
            _index_provider(config, state, transcript_path, harness, sid) if is_focused else None,
            state.ci_remotes,
            listed_cap=(
                message_reach.listed
                if is_focused and message_reach is not None and message_reach.listed
                else TOOL_REPORT_MAX_ENTRIES
            ),
            child_paths=(
                observer.codex_child_rollouts(config, state, transcript_path)
                if harness == "codex"
                else None
            ),
            codex_cache=state.codex_check_cache,
        )
        # Opening an excluded session grants this view its transcript, not the project.
        if _in_context(session):
            backfill_rows, signature = _incremental_history_events(
                config, state, history_project, transcript_path, harness, sid, now=now
            )
            history_events.extend(backfill_rows)
            source_identity = f"{harness}:{sid}"
            if signature is not None:
                history_source_scans[source_identity] = signature
        _merge_support_counts(support_totals, work_support)
        gate_rows, prepared = _gate_context(config, state, transcript_path, harness, sid)
        gate_events.extend(gate_rows)
        briefings += prepared

    project_gate_rows, prepared = _project_peer_gate_context(config, state, sessions, project, None)
    gate_events.extend(project_gate_rows)
    briefings += prepared
    history = semantic_history.read(config, state, history_project) if safe_identity else {}
    replacements = _history_directions(
        config, transcript_paths, records.as_dict(history), [*events, *history_events]
    )
    _scope_gate_events(events, history_events, gate_events, None, child_assignments, history)

    timeline = _project_timeline(
        events,
        focus,
        reached.anchors if reached else frozenset(),
        cap=message_reach.cap if message_reach is not None else MAX_PROJECT_EVENTS,
    )
    gate_count, steer_count, work_count = _timeline_counts(timeline)
    semantic = _semantic_model(timeline, observers, now=now)
    if safe_identity and (update_history or goal_call is not None):
        history_timeline = _dedupe_project_events(history_events)
        history_semantic = _semantic_model(history_timeline, observers, now=now)
        history_semantic["direction_replacements"] = replacements
        merge_history = functools.partial(
            semantic_history.update,
            config,
            state,
            history_project,
            history_semantic,
            attention_sessions,
            child_assignments,
            now=now,
            source_scans=history_source_scans,
        )
        history = merge_history(persist=update_history)
        _stage_history(config, state, history_project, sources, aliases, merge_history, goal_call)
    elif replacements:
        history["events"] = semantic_history.reconcile_directions(history["events"], replacements)
    semantic = _with_command_attention(
        _semantic_for_focus(
            _merge_semantic_history(semantic, history, now=now),
            focus,
            child_assignments,
            now=now,
        ),
        attention_coverage,
    )
    return {
        "observer_model": {
            "enabled": config.observer_model_enabled and not config.model_calls_disabled,
            # Children are observed before the parent, so a child's call is the
            # one that records the notice when both are due.
            **next(
                (
                    {"notice": notice}
                    for notice in (
                        *child_notices,
                        *(row["notice"] for row in observers if "notice" in row),
                    )
                ),
                {},
            ),
            "max_prompt_bytes": observer.OBSERVER_MODEL_MAX_PROMPT_BYTES,
            "disclosure": observer_disclosure(),
        },
        "project": published,
        "focus": _published_focus(focus, sessions, observers),
        "observers": observers,
        "events": timeline,
        "semantic": semantic,
        "workflow_discovery": workflow_discovery,
        "child_assignments": child_assignments,
        "sources": {
            "scope": scope,
            "surrounding_active": surrounding_active,
            "observer": {
                "live": len(observers),
                "unavailable": unavailable,
                "omitted": omitted_rows,
            },
            "gate": {
                "live": gate_count,
                "untimestamped_prepare": briefings,
                "status_history": "unavailable",
            },
            "steer": {
                "live": steer_count,
                "unavailable": unavailable,
                "omitted": omitted_rows,
            },
            "work": {
                "live": work_count,
                "support": support_totals,
                # Per session, never on a row: every sentence the page writes
                # about checks reads these full-scan counts, as item 4 of the
                # ruling `claude_tool_reports` cites requires.
                "tool_reports": tool_report_scans,
                "unavailable": unavailable,
                "omitted": omitted_rows,
            },
            # Only a press that read back carries it, so no page payload gains a key.
            **_message_reach_source(reached, timeline, focus),
        },
    }
