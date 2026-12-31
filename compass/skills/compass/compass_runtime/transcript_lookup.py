"""Finding a named session's transcript file, and the child rollouts a Codex session started."""

from __future__ import annotations

import os
import re
import time
from typing import TYPE_CHECKING

from . import codex_transcripts, transcripts
from . import config as runtime_config
from . import io as runtime_io
from .collectors import omp, pi

if TYPE_CHECKING:
    from .config import RuntimeConfig
    from .state import RuntimeState


# A session id in a sidecar filename. Deliberately narrower than anything a
# harness actually emits: the value reaches `os.path.join`, and `safe_text`
# strips control characters without touching a separator or a `..`.
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def _mtime(path: str) -> float:
    """One file's mtime, or 0 when it went away between the glob and the stat."""
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


def codex_path_present(path: str) -> bool:
    # A vanished target permits a panel without file totals. A failed check
    # on a still-present rollout cannot authorize that same fallback.
    try:
        os.stat(path)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return True


def _resolve_codex_transcript(
    config: RuntimeConfig,
    state: RuntimeState,
    sid: str,
) -> str | None:
    roots: list[str] = []
    children: list[str] = []
    for path in runtime_io.glob_stores(
        config,
        "codex.sessions",
        "*",
        "*",
        "*",
        "rollout-*.jsonl",
    ):
        meta = codex_transcripts.codex_meta(config, state, path)
        if meta.get("subagent"):
            if meta.get("parent_session_id") and meta.get("thread_id") == sid:
                children.append(path)
            continue
        if meta.get("owner") and meta.get("session_id") == sid:
            roots.append(path)
    if roots:
        return max(roots, key=_mtime)
    return max(children, key=_mtime) if children else None


def codex_child_rollouts(
    config: RuntimeConfig, state: RuntimeState, rollout_path: str
) -> list[str]:
    """Every child thread's rollout a Codex root session holds, a child's own children included.

    A child's head names the root's id as its `session_id` (589 of 589 local child rollouts, 15 of
    them a child's child, 132 in another day's folder than their root's), so this finds a child
    spawned anywhere in the session, before the part of the root a bounded read reaches too. A
    child rollout has none of its own: its descendants belong to the root's row.
    These are candidates. Keep contradictory heads here so the scan can report unread work.
    """
    root = codex_transcripts.codex_meta(config, state, rollout_path)
    session = root.get("session_id")
    if not session or root.get("subagent"):
        return []
    return [
        path for path in _codex_child_index(config, state).get(session, ()) if path != rollout_path
    ]


# How long a day folder must have stood still, and an empty rollout, before the child index is
# kept over it. A rollout empty for longer is a crashed one, and not retried on every collect.
CODEX_FOLDER_SETTLE_SEC = 2.0
CODEX_EMPTY_HEAD_SETTLE_SEC = 60.0


def _codex_store_stamp(config: RuntimeConfig) -> tuple[tuple[str, int], ...]:
    """The mtime of every directory a rollout can sit in (`<root>/<year>/<month>/<day>`).

    A rollout is created once and appended to after, and creating one moves its day folder's mtime
    and nothing else's, so this is cheap to restate (a few hundred stats at 9,000 rollouts, against
    the glob's 0.7 s) and changes exactly when a child could have appeared or gone. A rollout's
    own head is written at creation, so a head never changes behind an unmoved stamp.
    """
    stamp: list[tuple[str, int]] = []

    def walk(directory: str, depth: int) -> None:
        try:
            stamp.append((directory, os.stat(directory).st_mtime_ns))
            if depth == 3:
                return
            with os.scandir(directory) as entries:
                children = sorted(entry.path for entry in entries if entry.is_dir())
        except OSError:
            return
        for child in children:
            walk(child, depth + 1)

    for root in config.store_roots.get("codex.sessions", ()):
        walk(root, 0)
    return tuple(stamp)


def _codex_child_index(config: RuntimeConfig, state: RuntimeState) -> dict[str, list[str]]:
    """Every subagent rollout in the store, by the root session id its head names.

    One glob and one head read per rollout when the store's directories change, and none otherwise,
    where `codex_child_rollouts` used to glob the whole store for every session on every collect.
    """
    stamp = _codex_store_stamp(config)
    with state.cache_lock:
        held = state.codex_child_index
    if held is not None and held[0] == stamp:
        return held[1]
    index: dict[str, list[str]] = {}
    with state.cache_lock:
        known = dict(state.codex_child_owners)
    owners: dict[str, str] = {}
    now = time.time()
    # A rollout whose head is not there yet is created empty and written without moving its day
    # folder's mtime, so an index built over it would miss the child until another folder moved.
    # Such an index is returned and not kept; and one built while a folder is still within a
    # timestamp tick of now is not kept either, since a coarse-mtime filesystem can hide the next
    # file's creation behind the stamp this one recorded.
    keep = all(mtime / 1e9 < now - CODEX_FOLDER_SETTLE_SEC for _directory, mtime in stamp)
    for path in runtime_io.glob_stores(config, "codex.sessions", "*", "*", "*", "rollout-*.jsonl"):
        if path in known:
            owner = owners[path] = known[path]
        else:
            # A head past the first-line cap is read for its fixed-format opening alone.
            meta = codex_transcripts.codex_meta(
                config, state, path
            ) or codex_transcripts.codex_child_head(path)
            if not meta and _mtime(path) > now - CODEX_EMPTY_HEAD_SETTLE_SEC:
                keep = False
            owner = str(meta.get("session_id") or "") if meta.get("subagent") else ""
            if meta:
                owners[path] = owner
        if owner:
            index.setdefault(owner, []).append(path)
    with state.cache_lock:
        state.codex_child_owners = owners
        if keep:
            state.codex_child_index = (stamp, index)
    return index


# The harnesses whose whole transcript `resolve_transcript` finds, and the one
# whose directions alone `resolve_directions` finds. Every other harness has no
# record reader, which a press says in its own sentence rather than calling the
# record empty (DRC-4689).
TRANSCRIPT_HARNESSES = ("claude", "codex", "pi", "omp")
DIRECTION_HARNESSES = ("antigravity",)
READER_UNAVAILABLE = "transcript reader unavailable"
TRANSCRIPT_NOT_FOUND = "transcript not found"


def resolve_directions(
    config: RuntimeConfig,
    state: RuntimeState,  # noqa: ARG001 - the resolver signature every caller holds
    harness: str,
    sid: str,
) -> str | None:
    """The transcript a directions-only harness writes, or None.

    Separate from `resolve_transcript` on purpose: every caller of that one
    reads work or tool output from the file (the observer, the gate and
    workflow scans, the cwd read, the Spacedock boot scan), and Antigravity's
    work is never read (owner, 2026-09-27). This path reaches only
    `transcripts.antigravity_direction`.
    """
    # `_SAFE_ID_RE` admits `..`, which would climb out of `brain/`.
    if harness not in DIRECTION_HARNESSES or not _SAFE_ID_RE.match(sid) or sid.startswith("."):
        return None
    return transcripts.antigravity_transcript(
        runtime_config.primary_store(config, "antigravity.root"), sid
    )


def resolve_transcript(
    config: RuntimeConfig,
    state: RuntimeState,
    harness: str,
    sid: str,
) -> str | None:
    """Find the transcript file path for one session, or None.

    A bounded glob over the harness's store roots, matching the session id
    against the first-line metadata the collectors already use. Read-only;
    no file is opened for writing.
    """
    if not _SAFE_ID_RE.match(harness) or not _SAFE_ID_RE.match(sid):
        return None
    if harness == "claude":
        # `projects/<encoded-cwd>/<session-id>.jsonl`: the transcripts are one
        # directory deeper than the store root, which `collectors/claude.py`
        # globs as ("*", "*.jsonl"). A flat glob here matched nothing, so
        # `?harness=claude` was a 404 on every machine.
        #
        # Matched on the stem and not with `sid in basename`, because a
        # substring match hands back whichever session happens to contain the
        # characters — `sid=a` observed an arbitrary transcript. The dashboard
        # shortens an id for display, so a prefix is accepted, and only when it
        # is unambiguous: two matches is no answer, not the first one.
        found = [
            path
            for path in runtime_io.glob_stores(config, "claude.projects", "*", "*.jsonl")
            if os.path.basename(path).removesuffix(".jsonl").startswith(sid)
        ]
        return found[0] if len(found) == 1 else None
    if harness == "codex":
        return _resolve_codex_transcript(config, state, sid)
    if harness == "pi":
        copy = pi.session_copies(config, state).get(sid)
    elif harness == "omp":
        copy = omp.session_copies(config, state).get(sid)
    else:
        return None
    return copy[1] if copy else None
