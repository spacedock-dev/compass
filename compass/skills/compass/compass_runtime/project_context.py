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
import time
from collections import Counter, deque
from collections.abc import Callable, Iterable, Iterator, Mapping
from typing import TYPE_CHECKING, Any, NamedTuple, cast

from . import (
    check_results,
    claude_data,
    declared_sessions,
    entry_numbers,
    events,
    observer,
    project_scripts,
    reader_checks,
    reading_policy,
    reading_route,
    record_text,
    records,
    rooted_path,
    semantic_history,
    shell_calls,
    shell_checks,
    shell_lexer,
    spacedock,
    tool_entries,
    tool_tally,
    transcripts,
)
from . import io as runtime_io
from . import sessions as runtime_sessions
from . import state as runtime_state
from .redaction import patterns, prose
from .redaction import rows as redaction_rows

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

    from . import git_status, record_pages
    from .config import RuntimeConfig
    from .state import RuntimeState

MAX_PROJECT_EVENTS = 100
MAX_PROJECT_OBSERVERS = 3
MAX_PROJECT_ATTENTION_SESSIONS = 64
MAX_ACTIVE_CHILD_OBSERVERS = 3
# The agent's own messages, read whole by a reading as evidence of what it said, claimed and
# reported (owner ruling, 2026-10-03). The reader's bound, in a field of its own so the ledger
# keeps the two apart and `for_page` strips both:
# docs/design-reading-a-session.md#amended-2026-10-03-owner-the-agents-own-words-are-evidence
AGENT_WORDS_CAP_CHARS = 1_000
# Every server-side-only words field, which no page route may publish.
_SERVER_ONLY_FIELDS = frozenset(
    {
        record_text.READER_WORDS_FIELD,
        record_text.ID_TITLE_FIELD,
        record_text.AGENT_WORDS_FIELD,
        record_text.AGENT_WORDS_TOTAL_FIELD,
        records.GOAL_SOURCE_CUT_FIELD,
        "request_source_digest",
        "request_source_stamp",
        "request_words_digest",
    }
)
# The harnesses whose top-level assistant text this module reads as the agent's messages.
# Claude Code only for now; Codex's final answers are a follow-up.
AGENT_MESSAGE_HARNESSES = ("claude",)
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
    record_text._AGENT_SAY: "agent_message",  # noqa: SLF001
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
    at = records.parse_ts(record_text._reader_stamp(record) or record.get("timestamp") or "")  # noqa: SLF001
    # Parse against the original record before applying the extraction bound. A sentinel
    # character is insufficient: the parser strips trailing whitespace, including that sentinel.
    text_clipped = len(message["text"]) > records.EXTRACT_TEXT_CAP_CHARS
    text = message["text"][: records.EXTRACT_TEXT_CAP_CHARS].strip()
    if at is None or not text:
        return None
    title = record_text._message_title(config, text, harness)  # noqa: SLF001
    if not title:
        return None
    hashed = record_text._unstripped_title(config, record, harness, title)  # noqa: SLF001
    event: dict[str, Any] = {
        "at": at,
        "kind": "steer",
        "phase": "user-role instruction",
        "title": title,
        "title_truncated": text_clipped
        or len(record_text._message_title(config, text, harness, limit=len(title) + 1))  # noqa: SLF001
        > len(title),
        **({record_text.ID_TITLE_FIELD: hashed} if hashed else {}),
        record_text.READER_WORDS_FIELD: record_text._message_words(config, text, harness),  # noqa: SLF001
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
    title = record_text._semantic_line(  # noqa: SLF001
        text, min(record_text.MAX_SEMANTIC_LINE, config.observer_goal_cap_chars)
    )
    if not title:
        return None
    full = observer.parse_message_record(record, cap=text_cap)
    words = redaction_rows.safe_text(
        " ".join(prose.mask_prose(full["text"] if full else text).split()), text_cap
    )
    event: dict[str, Any] = {
        "at": at,
        "kind": record_text._AGENT_SAY,  # noqa: SLF001
        "phase": "assistant message",
        "title": title,
        record_text.AGENT_WORDS_FIELD: words[:AGENT_WORDS_CAP_CHARS],
        "source": "timestamped top-level assistant text record",
        "harness": harness,
        "sid": sid,
    }
    if full is not None and len(full["text"]) < text_cap:
        event[record_text.AGENT_WORDS_TOTAL_FIELD] = len(words)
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
        at = record_text._record_timestamp(record) if isinstance(record, dict) else None  # noqa: SLF001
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
            self.anchored.discard(record_text._message_key(gone))  # noqa: SLF001
            for lost in (gone, gone_boundary):
                if lost is not None:
                    self._lose(lost)
                    self.keys.discard(_scan_key(lost))
        self.keys.add(key)
        if boundary is not None:
            self.keys.add(_scan_key(boundary))
        self.anchors.append((event, boundary))
        self.anchored.add(record_text._message_key(event))  # noqa: SLF001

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
        frozenset(read.anchored & {record_text._message_key(event) for event in events}),  # noqa: SLF001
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
    title = record_text._semantic_line(  # noqa: SLF001
        text, min(record_text.MAX_SEMANTIC_LINE, config.observer_goal_cap_chars)
    )
    if not title:
        return None
    event: dict[str, Any] = {
        "at": direction.at,
        "kind": "steer",
        "phase": "user-role instruction",
        "title": title,
        "title_truncated": len(record_text._semantic_line(text, len(title) + 1)) > len(title),  # noqa: SLF001
        record_text.READER_WORDS_FIELD: record_text._message_words(config, text, harness),  # noqa: SLF001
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
        return record_text._semantic_line(chosen, record_text.MAX_SEMANTIC_LINE)  # noqa: SLF001
    return record_text._semantic_line(text, record_text.MAX_SEMANTIC_LINE)  # noqa: SLF001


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
            return redaction_rows.safe_text(
                line[len(prefix) :].strip(), record_text.MAX_SEMANTIC_LINE
            )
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
                "at": record_text._record_timestamp(record),  # noqa: SLF001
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
    return {
        "status": status,
        "tail": redaction_rows.redact_secrets(body)[-check_results.TOOL_REPORT_TAIL_CHARS :],
    }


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
    call: shell_calls._ShellCall,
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
    flag_result = check_results._flag_result(  # noqa: SLF001
        flag,
        last=index == len(call.parts) - 1,
        all_and=all_and,
        alone=len(call.meaningful) == 1,
    )
    outcome, source = tool_tally._ToolReportTally._outcome(  # noqa: SLF001 - one rule, both harnesses
        tail,
        rtk=rtk,
        attributable=attributable,
        flag_result=flag_result,
        summary=shell_calls._summary_for(  # noqa: SLF001
            call, index, call.words[index][0], attributable, tail=tail
        ),
        flag_failed=flag is True,
    )
    reason = tool_tally._withheld_reason(  # noqa: SLF001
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
) -> list[tuple[str, dict[str, Any], shell_calls._ShellCall]]:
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
    call = shell_calls._ShellCall(at, "", {"command": command})  # noqa: SLF001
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
        runs.append((check_results._check_identity(call.directories[index], words), run, call))  # noqa: SLF001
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
    return (
        isinstance(command, str) and shell_calls._ShellCall(0.0, "", {"command": command}).changes()  # noqa: SLF001
    )


def _latest_pi_checks(
    runs: list[tuple[str, dict[str, Any], shell_calls._ShellCall, int]], changing: list[bool]
) -> list[dict[str, Any]]:
    """The latest run of each check, as Claude Code's record lists them, with
    whether a failure came earlier and whether a change followed.

    One run per check rather than every run: the levels read the latest run of
    a check, and an earlier failure the same check since passed is not a
    failing check.
    """
    by_check: dict[str, list[tuple[dict[str, Any], shell_calls._ShellCall, int]]] = {}
    for identity, run, call, seq in runs:
        by_check.setdefault(identity, []).append((run, call, seq))
    latest: list[dict[str, Any]] = []
    for history in by_check.values():
        order = max(
            range(len(history)),
            key=lambda i: (check_results._evidence_at(history[i][0]), i),  # noqa: SLF001
        )
        run, call, seq = history[order]
        index = run.pop("index")
        in_call = any(i > index for i in (*call.fixers, *call.changing_others, *call.substituted))
        edited_later = any(changing[s] for s in range(seq + 1, len(changing)))
        run["earlier_failed"] = any(
            other["result"] == "failed" for i, (other, _c, _s) in enumerate(history) if i != order
        )
        unrecorded = tool_entries._earlier_unrecorded_ats(  # noqa: SLF001
            [entry for entry, _c, _s in history], order
        )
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
        title = assignment or record_text._semantic_line(task, record_text.MAX_SEMANTIC_LINE)  # noqa: SLF001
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
        at = record_text._record_timestamp(record)  # noqa: SLF001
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
    check_runs: list[tuple[str, dict[str, Any], shell_calls._ShellCall, int]] = []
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
) -> list[tuple[str, dict[str, Any], shell_calls._ShellCall]]:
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


def claude_check_press(
    config: RuntimeConfig,
    transcript_path: str,
    *,
    max_bytes: int | None = None,
    goal_texts: Iterable[str] = (),
    remotes: git_status.StampCache | None = None,
) -> tool_entries.PressChecks:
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
    return tool_tally._press(tally)  # noqa: SLF001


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
) -> tool_entries.PressChecks:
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
        return tool_entries.PressChecks({}, frozenset())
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


def _later(a: float | None, b: float | None) -> float | None:
    return b if a is None else a if b is None else max(a, b)


def _scan_budget(config: RuntimeConfig, max_bytes: int | None = None) -> runtime_io.ReadBudget:
    limit = config.turn_scan_max_bytes
    return runtime_io.ReadBudget(limit if max_bytes is None else min(limit, max(0, max_bytes)))


def _scan_records(read: runtime_io.TranscriptRead) -> list[dict[str, Any]]:
    return [record for raw in read.lines if (record := record_text._json_dict(raw)) is not None]  # noqa: SLF001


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
        for _at, _cwd, call_id, name, _tool_input, _worker in check_results._claude_tool_uses(  # noqa: SLF001
            parent
        )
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
    ci_binding: shell_calls._CiBinding | None = None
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


def _part_names_a_write(
    part: shell_checks._Part, name: str, listed: frozenset[tuple[str, ...]]
) -> bool:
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
            (shell_lexer._reads_only(part.redirects, words) and not shell_checks._is_check(words))  # noqa: SLF001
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


def _views_only(redirects: list[shell_lexer._Redirect], words: list[str]) -> bool:
    """A pure viewer, or an editor-shaped one that was not asked to edit in place."""
    if shell_lexer._writes_a_file(redirects):  # noqa: SLF001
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
    parts: Sequence[shell_checks._Part], name: str, listed: frozenset[tuple[str, ...]], command: str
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
            shell_lexer._reads_only(part.redirects, words) or _views_only(part.redirects, words)  # noqa: SLF001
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
        parts = shell_checks._call_parts_once(command)  # noqa: SLF001
    except Exception:  # noqa: BLE001 - a command that will not parse is failed closed
        return mentioned
    found: set[str] = set()
    for part in parts:
        if part.hides_change:
            found |= mentioned
        named = {os.path.basename(t) for t in shell_lexer._file_targets(part.redirects)}  # noqa: SLF001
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


def _part_sets_config_file(part: shell_checks._Part, name: str) -> bool:
    """Whether one segment could change what the config file `name` holds: a redirect into it, a
    copy or link with it as the destination, or any other segment that names it and is not a read.
    Staging, committing, reading, copying it elsewhere and removing it do not."""
    if name in {os.path.basename(target) for target in shell_lexer._file_targets(part.redirects)}:  # noqa: SLF001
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
        parts = shell_checks._call_parts_once(command)  # noqa: SLF001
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
        else [
            check_results._claude_tool_uses(parent),  # noqa: SLF001
            *(check_results._claude_tool_uses(c, sidechain=True) for c in children),  # noqa: SLF001
        ]
    )
    for stream in streams:
        for _at, _cwd, _call_id, name, tool_input, _worker in stream:
            path = tool_input.get("file_path") or tool_input.get("notebook_path")
            if name in (*tool_entries._WRITE_TOOLS, tool_entries.CODEX_PATCH_TOOL) and isinstance(  # noqa: SLF001
                path, str
            ):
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
            else claude_data.head_start(config, transcript_path) or record_text._oldest_at(parent)  # noqa: SLF001
        )
        loaded = project_scripts.load(began_in, start) if start is not None else None
        if loaded is not None and not loaded.files:
            loaded = None
    return _declared_from_inputs(
        began_in,
        parent,
        children,
        loaded,
        reader_checks.for_project(config, began_in, shell_checks.listed_entry_refusal),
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
    listed = frozenset(words for entry in entries if (words := shell_checks._listed_words(entry)))  # noqa: SLF001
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
    horizon = (
        None
        if parent_read.complete
        else record_text._oldest_at(parent) or record_text._mtime(transcript_path)  # noqa: SLF001
    )
    read_from = horizon
    session_dir = transcript_path[: -len(".jsonl")]
    paths = _admitted_subagent_paths(transcript_path, child_paths)
    paths.sort(
        key=lambda path: (-(record_text._mtime(path) or 0), os.path.relpath(path, session_dir))  # noqa: SLF001
    )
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
        mtime = record_text._mtime(path)  # noqa: SLF001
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
                horizon = _later(horizon, record_text._oldest_at(got) or mtime)  # noqa: SLF001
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
        shell_calls._CiBinding(config, transcript_path, goal_texts, remotes),  # noqa: SLF001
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
    key = record_text._semantic_id("helper", source, json.dumps(identity))  # noqa: SLF001
    run = _HelperRun(
        {
            "kind": "helper_finished",
            "subject": "helper",
            "at": at,
            "result_at": returned,
            "record_id": key,
            "title": "The helper ran. Its report and the outcome are unverified.",
            "source": source,
            "worker_kind": check_results.SUBAGENT_WORKER,
            "rank": 4,
            "_key": key,
            "_first_at": returned,
        }
    )
    run.activity = activity
    return run


def helper_matches(
    tally: tool_tally._ToolReportTally, sid: str, lines: Sequence[str], facts: Iterable[Any]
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
        at = record_text._record_timestamp(record)  # noqa: SLF001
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
    ci_binding: shell_calls._CiBinding | None = None,
    compass_calls: frozenset[str] = frozenset(),
    helpers: Iterable[dict[str, Any]] = (),
) -> tool_tally._ToolReportTally:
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
    tally = tool_tally._ToolReportTally(  # noqa: SLF001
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
) -> dict[str, check_results._Result]:
    """Keep check collisions parent-first; launch result aliases stay stream-owned."""
    results = check_results._CheckResults()  # noqa: SLF001
    results.index_stream(parent, "")
    results.update(check_results._tool_result_blocks(parent))  # noqa: SLF001
    results.update(
        {
            tool_entries._launch_record_id(key, "parent"): found  # noqa: SLF001
            for key, found in list(results.items())
        }
    )
    for index, records_ in enumerate(subagents):
        results.index_stream(records_, f"{check_results.SUBAGENT_WORKER}:{index}")
        for call_id, found in check_results._tool_result_blocks(records_, sidechain=True).items():  # noqa: SLF001
            results.setdefault(call_id, found)
            results[
                tool_entries._launch_record_id(call_id, f"{check_results.SUBAGENT_WORKER}:{index}")  # noqa: SLF001
            ] = found
    return results


def _child_check_calls(
    child: list[dict[str, Any]], stream: str
) -> Iterator[tuple[float, str, str, str, dict[str, Any], str]]:
    for call in check_results._claude_tool_uses(child, sidechain=True):  # noqa: SLF001
        yield (*call[:-1], stream)


def _merged_check_calls(
    parent: list[dict[str, Any]], subagents: list[list[dict[str, Any]]]
) -> Iterator[tuple[float, str, str, str, dict[str, Any], str]]:
    """Parent first at equal call times, matching the published work record."""
    streams = [
        check_results._claude_tool_uses(parent),  # noqa: SLF001
        *(
            _child_check_calls(child, f"{check_results.SUBAGENT_WORKER}:{index}")
            for index, child in enumerate(subagents)
        ),
    ]
    return heapq.merge(*streams, key=lambda row: row[0])


# The tallies one press has built, keyed by what built them. A press lists its checks through
# `collect` and reads their output tails through `press_checks`, and each built the whole tally: on
# an 18-hour session whose 282 subagents a press reads, that was 34 seconds each (2026-10-28).
_PRESS_TALLIES: contextvars.ContextVar[
    dict[tuple[object, ...], tool_tally._ToolReportTally] | None
] = contextvars.ContextVar("press_tallies", default=None)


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
) -> tool_tally._ToolReportTally:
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
) -> tool_tally._ToolReportTally:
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

    return compass_turns.launcher_calls(
        scan.source_reads[0][0],
        check_results._claude_tool_uses(scan.parent),  # noqa: SLF001
    )


def _tally_from_scan(scan: _CheckScan) -> tool_tally._ToolReportTally:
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
    results: dict[str, check_results._Result] = dataclasses.field(default_factory=dict)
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
        found.calls.append((at, "", item_id, tool_entries.CODEX_UNREAD_TOOL, {}, ""))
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
    found.results[item_id] = check_results._Result(  # noqa: SLF001
        block, ended if ended is not None else at, None, exit_code, status_unknown=not known
    )


def _codex_patch(item: dict[str, Any], item_id: str, at: float, found: _CodexRead) -> None:
    """One `FileChange`: each changed path and its kind, never the patch's `content` or diff.

    A deleted path and the old path of a move are removals, which age a pass and are never shown
    as written; the new path of a move is a write.
    """
    changes = item.get("changes")
    found.results[item_id] = check_results._Result(  # noqa: SLF001
        {"is_error": item.get("status") != "completed"}, at
    )
    for path, change in changes.items() if isinstance(changes, dict) else ():
        kind = change.get("type") if isinstance(change, dict) else None
        moved_to = change.get("move_path") if isinstance(change, dict) else None
        if kind == "delete":
            found.calls.append(
                (
                    at,
                    "",
                    item_id,
                    tool_entries.CODEX_PATCH_TOOL,
                    {"file_path": path, "removed": "deleted"},
                    "",
                )
            )
        elif kind == "update" and isinstance(moved_to, str) and moved_to:
            found.calls.append(
                (
                    at,
                    "",
                    item_id,
                    tool_entries.CODEX_PATCH_TOOL,
                    {"file_path": path, "removed": "moved"},
                    "",
                )
            )
            found.calls.append(
                (at, "", item_id, tool_entries.CODEX_PATCH_TOOL, {"file_path": moved_to}, "")
            )
        elif kind in ("add", "update"):
            found.calls.append(
                (at, "", item_id, tool_entries.CODEX_PATCH_TOOL, {"file_path": path}, "")
            )
        else:
            found.calls.append((at, "", item_id, tool_entries.CODEX_UNREAD_TOOL, {}, ""))


def _codex_stdin(record: dict[str, Any], payload: dict[str, Any], found: _CodexRead) -> None:
    """A `write_stdin` call that sent input, as a call whose effect is not read, at its record's
    time. Arguments that do not parse are read as input: a guess that they only polled is what
    would leave a pass current."""
    try:
        arguments = json.loads(payload.get("arguments") or "")
    except (TypeError, ValueError):
        arguments = None
    chars = arguments.get("chars", "") if isinstance(arguments, dict) else None
    at = record_text._record_timestamp(record)  # noqa: SLF001
    if (chars in ("", None) and isinstance(arguments, dict)) or at is None:
        return
    call_id = payload.get("call_id")
    found.calls.append(
        (
            at,
            "",
            call_id if isinstance(call_id, str) and call_id else f"stdin:{len(found.calls)}",
            tool_entries.CODEX_UNREAD_TOOL,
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
    at = started or ended or record_text._record_timestamp(record)  # noqa: SLF001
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
        found.calls.append((at, "", item_id, tool_entries.CODEX_UNREAD_TOOL, {}, ""))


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
    at = record_text._record_timestamp(record)  # noqa: SLF001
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
        found.calls.append((at, "", running, tool_entries.CODEX_UNREAD_TOOL, {}, ""))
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
        found.newest = _later(found.newest, record_text._record_timestamp(record))  # noqa: SLF001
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
                    found,
                    payload,
                    call_id,
                    call_id in names,
                    record_text._record_timestamp(record),  # noqa: SLF001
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
    at = record_text._record_timestamp(record)  # noqa: SLF001
    call_id = payload.get("call_id")
    if not isinstance(script, str) or at is None or not _codex_script_sends_input(script):
        return
    call_id = call_id if isinstance(call_id, str) and call_id else f"script:{len(found.calls)}"
    scripts[call_id] = None
    found.calls.append((at, "", call_id, tool_entries.CODEX_UNREAD_TOOL, {}, ""))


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
    results: dict[str, check_results._Result]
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
        at = record_text._record_timestamp(row)  # noqa: SLF001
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
    paths = sorted(child_paths, key=lambda path: (-(record_text._mtime(path) or 0), path))  # noqa: SLF001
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
        mtime = record_text._mtime(path)  # noqa: SLF001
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
            found = found._replace(
                horizon=_later(found.horizon, record_text._oldest_at(scan.rollout) or mtime)  # noqa: SLF001
            )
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
        worker = f"{check_results.SUBAGENT_WORKER}:{index}"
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
) -> tool_tally._ToolReportTally | None:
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
    horizon = (
        None
        if scan.read.complete
        else record_text._oldest_at(scan.rollout) or record_text._mtime(rollout_path)  # noqa: SLF001
    )
    children = _codex_children(
        config, scan.found, _codex_thread_of(rollout_path), child_paths or (), budget, horizon
    )
    calls = sorted([*scan.found.calls, *children.calls], key=lambda call: call[0])
    tally = tool_tally._ToolReportTally(  # noqa: SLF001
        {**scan.found.results, **children.results},
        scan.session_dir,
        _declared_scripts(config, rollout_path, scan.session_dir, scan.rollout, [], calls=calls),
        shell_calls._CiBinding(config, rollout_path, goal_texts, remotes, claude_records=False),  # noqa: SLF001
        tool_entries._CODEX_EDGES,  # noqa: SLF001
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

    listing: tool_entries._Listing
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
    listed_cap: int = tool_entries.TOOL_REPORT_MAX_ENTRIES,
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
    entries = tool_entries._assemble_entries(  # noqa: SLF001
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
) -> tool_entries.PressChecks:
    """`claude_check_press` for a Codex rollout: the same scan and bounds as `codex_tool_reports`.

    Nothing is synthesized into a tail: Codex's own exit code is a field, never words Compass
    writes into what the command printed.
    """

    def read() -> tool_entries.PressChecks:
        tally = _codex_tally(
            config,
            rollout_path,
            max_bytes=max_bytes,
            goal_texts=goal_texts,
            remotes=remotes,
            child_paths=child_paths,
        )
        return (
            tool_entries.PressChecks({}, frozenset()) if tally is None else tool_tally._press(tally)  # noqa: SLF001
        )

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
                at = record_text._record_timestamp(record)  # noqa: SLF001
                if at is not None:
                    times.append(at)
    return max(times, default=None)


def _delegated_last_turn_floor(parent: list[dict[str, Any]]) -> float:
    stops = []
    conversation: str | None = None
    directions = []
    for record in parent:
        if claude_data.is_turn_stop_record(record, conversation):
            stops.append(record_text._record_timestamp(record) or 0)  # noqa: SLF001
        if record.get("type") in ("user", "assistant"):
            conversation = record["type"]
        if claude_data.is_human_prompt_record(record):
            directions.append(record_text._record_timestamp(record) or 0)  # noqa: SLF001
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
    results = check_results._tool_result_blocks(parent, sidechain=sidechain)  # noqa: SLF001
    for at, _cwd, call_id, name, tool_input, _worker in check_results._claude_tool_uses(  # noqa: SLF001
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
        at = record_text._record_timestamp(record)  # noqa: SLF001
        attachment = record.get("attachment")
        if (
            record.get("type") == "attachment"
            and isinstance(attachment, dict)
            and attachment.get("commandMode") == "task-notification"
        ):
            text = attachment.get("prompt")
        elif record.get("type") == "user":
            text = check_results._tool_result_text(records.message_dict(record))  # noqa: SLF001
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


def _stream_completed_background_calls(
    parent: list[dict[str, Any]],
    subagents: list[list[dict[str, Any]]],
) -> dict[str, float]:
    found = _completed_background_calls(parent)
    for index, child in enumerate(subagents):
        found.update(
            {
                tool_entries._launch_record_id(  # noqa: SLF001
                    call_id, f"{check_results.SUBAGENT_WORKER}:{index}"
                ): at
                for call_id, at in _completed_background_calls(child, sidechain=True).items()
            }
        )
    return found


def _pair_child_activity(
    tally: tool_tally._ToolReportTally,
    subagents: list[list[dict[str, Any]]],
    task_calls: dict[str, str],
) -> None:
    for child in subagents:
        task_ids = {row.get("agentId") for row in child if isinstance(row.get("agentId"), str)}
        activity = max((record_text._record_timestamp(row) or 0 for row in child), default=0)  # noqa: SLF001
        for task_id in task_ids:
            call_id = task_calls.get(str(task_id))
            if call_id in tally.launches and activity >= tally.launches[call_id]["at"]:
                tally.launches[call_id]["last_activity_at"] = activity
                tally.launches[call_id]["activity_seen"] = True


def _pair_background_launches(
    tally: tool_tally._ToolReportTally,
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
) -> tool_tally._ToolReportTally:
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
                result = tally.results.get(tool_entries._launch_record_id(call_id, "parent"))  # noqa: SLF001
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
    listed_cap: int = tool_entries.TOOL_REPORT_MAX_ENTRIES,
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
        record = record_text._json_dict(line.encode("utf-8", "replace"))  # noqa: SLF001
        if record is None or record.get("isSidechain") is True:
            continue
        kind = record.get("type")
        blocks = records.as_list(records.message_dict(record).get("content"))
        if kind == "assistant":
            at = record_text._record_timestamp(record)  # noqa: SLF001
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


class FrozenCheckCutoffUnreachableError(RuntimeError):
    """The parent's first future stamp or EOF is outside the check budget."""


def _frozen_check_scan(config: RuntimeConfig, transcript_path: str, until: float) -> _CheckScan:
    """One bounded forward pass finds each moment's cutoff and its evidence."""
    budget = _scan_budget(config)

    def future(raw: bytes) -> bool:
        record = record_text._json_dict(raw)  # noqa: SLF001
        return (
            record is not None
            and (at := record_text._record_timestamp(record)) is not None  # noqa: SLF001
            and at > until
        )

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
        mtime = record_text._mtime(path)  # noqa: SLF001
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
        shell_calls._CiBinding(config, transcript_path),  # noqa: SLF001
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
            record = record_text._json_dict(raw)  # noqa: SLF001
            if record is None or not raw.endswith(b"\n"):
                raise FrozenCheckCutoffUnreachableError("codex source incomplete")
            at = record_text._record_timestamp(record)  # noqa: SLF001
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
    listed_cap: int = tool_entries.TOOL_REPORT_MAX_ENTRIES,
) -> tuple[list[dict[str, Any]], tool_entries.PressChecks]:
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
        return facts, tool_tally._press(tally)  # noqa: SLF001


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
        record = record_text._json_dict(raw.encode())  # noqa: SLF001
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
            record = record_text._json_dict(raw)  # noqa: SLF001
            if record is None:
                return True
            at = record_text._record_timestamp(record)  # noqa: SLF001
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
) -> tuple[list[dict[str, Any]], tool_entries.PressChecks]:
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
    return facts, tool_tally._press(tally)  # noqa: SLF001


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
        key = record_text._message_key(event)  # noqa: SLF001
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
            if (record := record_text._json_dict(line.encode("utf-8"))) is not None  # noqa: SLF001
            and (at := record_text._record_timestamp(record)) is not None  # noqa: SLF001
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
            record = record_text._json_dict(raw)  # noqa: SLF001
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
            fact[record_text.READER_WORDS_FIELD] = redaction_rows.safe_text(
                " ".join(masked.split()), record_text.READER_WORDS_CAP_CHARS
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
            record = record_text._json_dict(raw)  # noqa: SLF001
            if record is None:
                continue
            shape = {"message": record.get("payload")} if harness == "codex" else record
            if _message_text_chars(shape) > PRESS_TEXT_MAX_CHARS:
                # Its identity cannot be recovered under the admission bound. Do not let an
                # older duplicate at this instant stand as proof of the complete message.
                at = records.parse_ts(
                    record_text._reader_stamp(record) or record.get("timestamp") or ""  # noqa: SLF001
                )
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
        record = record_text._json_dict(raw)  # noqa: SLF001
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
        fact = _semantic_fact_from_event(event, record_text._AGENT_SAY, "agent_message", "")  # noqa: SLF001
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
    offered = redaction_rows.safe_text(folded, record_text.READER_WORDS_CAP_CHARS)
    # Turning bidi controls into spaces can expose another value to mask.
    # A completed marker can cross the cap without losing a single word.
    clipped = len(
        offered
    ) >= record_text.READER_WORDS_CAP_CHARS and offered != redaction_rows.safe_text(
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
            fact[record_text.READER_WORDS_FIELD] = offered
            fact[records.GOAL_SOURCE_CUT_FIELD] = source_words.cut or clipped
        key = (str(fact["fact_id"]), str(fact.get(record_text.READER_WORDS_FIELD) or ""))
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
        {**fact, record_text.READER_WORDS_FIELD: ""} if str(fact["fact_id"]) in ambiguous else fact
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
            _semantic_fact_from_event(
                event,
                record_text._AGENT_SAY,  # noqa: SLF001
                _SEMANTIC_FACT_TYPES[record_text._AGENT_SAY],  # noqa: SLF001
                "",
            )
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
            at = record_text._record_timestamp(record)  # noqa: SLF001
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
    listed_cap: int = tool_entries.TOOL_REPORT_MAX_ENTRIES,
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
        key = record_text._message_key(event)  # noqa: SLF001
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
        at = record_text._record_timestamp(record)  # noqa: SLF001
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
    said = [event for event in events if event.get("kind") == record_text._AGENT_SAY]  # noqa: SLF001
    rest = [event for event in events if event.get("kind") != record_text._AGENT_SAY]  # noqa: SLF001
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
            (event for event in own_said if record_text._message_key(event) in anchored),  # noqa: SLF001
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
            in {
                "prepared_dispatch",
                "task_started",
                "task_result",
                "outcome",
                *tool_entries._TOOL_REPORT_KINDS,  # noqa: SLF001
            }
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
            else record_text._semantic_id("workflow-item-artifact", artifact)  # noqa: SLF001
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
        record_text._semantic_id("work-item", "bound", binding)  # noqa: SLF001
        if binding
        else record_text._semantic_id("work-item", "one-off", source_event["lineage"])  # noqa: SLF001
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
    if raw_kind == record_text._AGENT_SAY:  # noqa: SLF001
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
    return record_text._semantic_id(  # noqa: SLF001
        "fact",
        raw_kind,
        source_event.get("harness"),
        source_event.get("sid"),
        source_event.get("at"),
        source_event.get("workflow_binding"),
        source_event.get("entity"),
        source_event.get("lineage"),
        source_event.get(record_text.ID_TITLE_FIELD) or source_event.get("title"),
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
        record_text.READER_WORDS_FIELD,
        record_text.AGENT_WORDS_FIELD,
        record_text.AGENT_WORDS_TOTAL_FIELD,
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
        fact["batch_id"] = record_text._semantic_id(  # noqa: SLF001
            "batch", source_event.get("harness"), source_event.get("sid"), call_key
        )
    return fact


def _semantic_intent(fact: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    projection_id = record_text._semantic_id("intent", fact["fact_id"])  # noqa: SLF001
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
            "fact_id": record_text._semantic_id(  # noqa: SLF001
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
                "projection_id": record_text._semantic_id(  # noqa: SLF001
                    "assignment", work_item_id, birth["fact_id"]
                ),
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
        episode_id = record_text._semantic_id(  # noqa: SLF001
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
            contributor_id = record_text._semantic_id("contributor", contributor_ref)  # noqa: SLF001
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
                "projection_id": record_text._semantic_id("command-attention", fact.get("fact_id")),  # noqa: SLF001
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


_MESSAGE_KINDS = frozenset({"steer", record_text._AGENT_SAY})  # noqa: SLF001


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
    kept_keys = {record_text._message_key(event) for event in kept}  # noqa: SLF001
    dropped = [
        event
        for event in reached.events
        if event.get("kind") in _MESSAGE_KINDS and record_text._message_key(event) not in kept_keys  # noqa: SLF001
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
                else tool_entries.TOOL_REPORT_MAX_ENTRIES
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
