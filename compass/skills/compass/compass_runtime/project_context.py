"""Read-only observer, gate, and captain-instruction context for one project."""

from __future__ import annotations

import copy
import dataclasses
import functools
import math
import os
import re
import subprocess
from typing import TYPE_CHECKING, Any

from . import (
    claude_data,
    codex_transcripts,
    declared_sessions,
    frozen_facts,
    message_events,
    model_runners,
    observer,
    project_gates,
    project_timeline,
    reading_policy,
    reading_route,
    record_text,
    records,
    rooted_path,
    semantic_graph,
    semantic_history,
    spacedock,
    tool_entries,
    transcript_lookup,
    transcripts,
)
from . import sessions as runtime_sessions
from . import state as runtime_state
from .redaction import patterns
from .redaction import rows as redaction_rows

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from .config import RuntimeConfig
    from .state import RuntimeState

MAX_PROJECT_OBSERVERS = 3
MAX_PROJECT_ATTENTION_SESSIONS = 64
MAX_ACTIVE_CHILD_OBSERVERS = 3
WORKFLOW_DISCOVERY_TIMEOUT_SEC = 2.0
WORKFLOW_DISCOVERY_CACHE_SEC = 30.0
WORKFLOW_DISCOVERY_MAX_BYTES = 64 * 1024
WORKFLOW_DISCOVERY_MAX_DIRS = 64
WORKFLOW_DISCOVERY_SOURCE = "spacedock status --discover"
_AUTHORIZATION_ANSWER_RE = re.compile(
    r"\b(?:approve|authorize)(?:d)?\b[^.\n]*\bpush(?:ing)?\b[^.\n]*\bPR\b",
    re.IGNORECASE,
)
_AUTHORIZATION_RESULT_RE = re.compile(
    r"\bpush(?:ed|ing)\b[^.\n]*\b(?:created|opened|published)\b[^.\n]*\bPR\b",
    re.IGNORECASE,
)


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
        return str(codex_transcripts.codex_meta(config, state, transcript_path).get("cwd") or "")
    if harness == "pi":
        return str(transcripts.pi_meta(config, state, transcript_path).get("cwd") or "")
    if harness == "omp":
        return str(transcripts.omp_meta(config, state, transcript_path).get("cwd") or "")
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
    path = transcript_lookup.resolve_transcript(config, state, harness, sid)
    if path and harness == "claude":
        native = row.get("resume_id")
        if not native or os.path.basename(path) != f"{native}.jsonl":
            return None
    if path and harness in {"pi", "omp"}:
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
            else transcript_lookup.resolve_transcript(config, state, harness, sid)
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
    signature = message_events._transcript_signature(transcript_path)  # noqa: SLF001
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
        and (project_gates._in_context(session) or is_focus(session))  # noqa: SLF001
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
    cover = redaction_rows.HEADERS.cover_label
    harness, sid = map(cover, _base_focus(focus))
    joined = f"{harness}:{sid}"
    return (harness, sid) if cover(joined) == joined else (harness, patterns.SECRET_MARKER)


def _base_focus(focus: tuple[str, str]) -> tuple[str, str]:
    label = redaction_rows._base_label  # noqa: SLF001
    harness, sid = focus
    shown = (
        label(harness, selector=("", ":" + sid)),
        label(sid, selector=(harness + ":", "")),
    )
    # The selector colon can itself introduce a value. A joined mask may
    # consume that boundary, so never split the filtered string back apart.
    # The clipped rule can hide that evidence, so ask with it and without it.
    selector = ":".join(focus)
    for clipped in (True, False):
        joined = label(selector, clipped=clipped)
        parts = (label(part, clipped=clipped) for part in focus)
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
        and project_gates._in_context(session)  # noqa: SLF001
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
        transcript_path = transcript_lookup.resolve_transcript(config, state, "codex", child_sid)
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
    path = transcript_lookup.resolve_directions(config, state, harness, sid)
    if path is None:
        known = harness in (
            *transcript_lookup.TRANSCRIPT_HARNESSES,
            *transcript_lookup.DIRECTION_HARNESSES,
        )
        reason = (
            transcript_lookup.TRANSCRIPT_NOT_FOUND
            if known
            else transcript_lookup.READER_UNAVAILABLE
        )
        unavailable.append({**identity, "reason": reason})
        return
    events.extend(message_events.instruction_events(config, path, harness, sid))
    if not persist:
        return
    rows, signature = project_timeline._incremental_history_events(  # noqa: SLF001
        config, state, project, path, harness, sid, now=now
    )
    history_events.extend(rows)
    if signature is not None:
        history_source_scans[f"{harness}:{sid}"] = signature


def _usable_reach(window: message_events.PressWindow | None, now: float) -> bool:
    """A window start a press may read back to: finite, after zero, and not in the future."""
    return window is not None and math.isfinite(window.start) and 0 < window.start <= now


def _session_messages(
    config: RuntimeConfig,
    events: list[dict[str, Any]],
    transcript_path: str,
    identity: tuple[str, str],
    window: message_events.PressWindow | None,
    now: float,
) -> message_events.PressMessages | None:
    """Append one session's person and agent messages, from the press's read where it has one.

    Returns that read, or None when the tail reads supplied them: ordinary collection, a harness
    without agent messages, no usable window, or a file the read could not hold still.
    """
    harness, sid = identity
    pressed = (
        message_events.press_message_events(config, transcript_path, harness, sid, window)
        if window is not None and _usable_reach(window, now)
        else None
    )
    if pressed is None:
        events.extend(message_events.instruction_events(config, transcript_path, harness, sid))
        events.extend(message_events.agent_message_events(config, transcript_path, harness, sid))
        return None
    events.extend(pressed.events)
    return pressed


_MESSAGE_KINDS = frozenset({"steer", record_text._AGENT_SAY})  # noqa: SLF001


def _message_reach_source(
    reached: message_events.PressMessages | None,
    timeline: list[dict[str, Any]],
    focus: tuple[str, str] | None,
) -> dict[str, Any]:
    kept = _kept_message_reach(reached, timeline, focus)
    return {} if kept is None else {"message_reach": kept}


def _kept_message_reach(
    reached: message_events.PressMessages | None,
    timeline: list[dict[str, Any]],
    focus: tuple[str, str] | None,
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
        f"at {records.size_in_kb(model_runners.OBSERVER_MODEL_MAX_PROMPT_BYTES)}, with a 60-second "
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
    message_reach: message_events.PressWindow | None = None,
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
    reached: message_events.PressMessages | None = None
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
            harness in transcript_lookup.DIRECTION_HARNESSES
            or (
                transcript_path := focused_transcript(config, state, session)
                if is_focused
                else transcript_lookup.resolve_transcript(config, state, harness, sid)
            )
            is None
        ):
            _collect_without_transcript(
                config,
                state,
                history_project,
                identity,
                now=now,
                persist=project_gates._in_context(session),  # noqa: SLF001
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
        work_support = project_timeline._session_work_evidence(  # noqa: SLF001
            (
                dataclasses.replace(config, turn_scan_max_bytes=message_reach.scan_bytes)
                if is_focused and message_reach is not None and message_reach.scan_bytes
                else config
            ),
            transcript_path,
            session,
            events,
            tool_report_scans,
            frozen_facts._index_provider(config, state, transcript_path, harness, sid)  # noqa: SLF001
            if is_focused
            else None,
            state.ci_remotes,
            listed_cap=(
                message_reach.listed
                if is_focused and message_reach is not None and message_reach.listed
                else tool_entries.TOOL_REPORT_MAX_ENTRIES
            ),
            child_paths=(
                transcript_lookup.codex_child_rollouts(config, state, transcript_path)
                if harness == "codex"
                else None
            ),
            codex_cache=state.codex_check_cache,
        )
        # Opening an excluded session grants this view its transcript, not the project.
        if project_gates._in_context(session):  # noqa: SLF001
            backfill_rows, signature = project_timeline._incremental_history_events(  # noqa: SLF001
                config, state, history_project, transcript_path, harness, sid, now=now
            )
            history_events.extend(backfill_rows)
            source_identity = f"{harness}:{sid}"
            if signature is not None:
                history_source_scans[source_identity] = signature
        project_timeline._merge_support_counts(support_totals, work_support)  # noqa: SLF001
        gate_rows, prepared = project_gates._gate_context(  # noqa: SLF001
            config, state, transcript_path, harness, sid
        )
        gate_events.extend(gate_rows)
        briefings += prepared

    project_gate_rows, prepared = project_gates._project_peer_gate_context(  # noqa: SLF001
        config, state, sessions, project, None
    )
    gate_events.extend(project_gate_rows)
    briefings += prepared
    history = semantic_history.read(config, state, history_project) if safe_identity else {}
    replacements = semantic_graph._history_directions(  # noqa: SLF001
        config, transcript_paths, records.as_dict(history), [*events, *history_events]
    )
    project_gates._scope_gate_events(  # noqa: SLF001
        events, history_events, gate_events, None, child_assignments, history
    )

    timeline = project_timeline._project_timeline(  # noqa: SLF001
        events,
        focus,
        reached.anchors if reached else frozenset(),
        cap=message_reach.cap if message_reach is not None else message_events.MAX_PROJECT_EVENTS,
    )
    gate_count, steer_count, work_count = project_timeline._timeline_counts(timeline)  # noqa: SLF001
    semantic = semantic_graph._semantic_model(timeline, observers, now=now)  # noqa: SLF001
    if safe_identity and (update_history or goal_call is not None):
        history_timeline = project_timeline._dedupe_project_events(history_events)  # noqa: SLF001
        history_semantic = semantic_graph._semantic_model(history_timeline, observers, now=now)  # noqa: SLF001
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
        semantic_graph._semantic_for_focus(  # noqa: SLF001
            semantic_graph._merge_semantic_history(semantic, history, now=now),  # noqa: SLF001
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
            "max_prompt_bytes": model_runners.OBSERVER_MODEL_MAX_PROMPT_BYTES,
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
