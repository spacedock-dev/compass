"""Read a Codex transcript: metadata, instructions, activity and the plan."""

from __future__ import annotations

import dataclasses
import json
import os
import re
from typing import TYPE_CHECKING, Any, Final

from . import (
    harness_prompts,
    prompt_words,
    records,
    sessions,
    store_coverage,
)
from . import io as runtime_io
from . import state as runtime_state
from .redaction import prose, rows

if TYPE_CHECKING:
    from .config import RuntimeConfig
    from .state import CodexHeads, RuntimeState


def codex_parent(meta: dict[str, Any]) -> str | None:
    """Only a complete head can rule out a second, conflicting parent."""
    spawn = records.as_dict(
        records.as_dict(records.as_dict(meta.get("source")).get("subagent")).get("thread_spawn")
    )
    key = "parent_thread_id"
    parent = meta.get(key, spawn.get(key))
    if isinstance(parent, str) and parent.strip() and spawn.get(key, parent) == parent:
        return parent
    return None


def _codex_stamp(path: str) -> runtime_state.CodexStamp:
    return runtime_state.codex_stamp(os.stat(path))


@dataclasses.dataclass
class CodexNoteCheck:
    keys: frozenset[str]
    paths: frozenset[str]
    unreadable: set[str] = dataclasses.field(default_factory=set)

    def needs_read(self, path: str, meta: dict[str, Any]) -> bool:
        # Windows creation time and coarse change times can stand still
        # across a rewrite. Include displaced paths so a restore works too.
        sid = meta.get("session_id")
        return path in self.paths or (
            not meta.get("subagent") and isinstance(sid, str) and sid.strip() in self.keys
        )


def codex_meta(
    config: RuntimeConfig,
    state: RuntimeState,
    path: str,
    *,
    inventory: CodexHeads | None = None,
    check: CodexNoteCheck | None = None,
) -> dict[str, Any]:
    """Codex session_meta: identity, cwd, entrypoint and subagent thread lineage."""

    def parse(d: dict[str, Any]) -> dict[str, Any]:
        # Every field is untyped JSON from disk — one malformed rollout must
        # not AttributeError the whole Codex collector.
        p = d.get("payload")
        if not isinstance(p, dict):
            p = {}
        spawn = records.as_dict(
            records.as_dict(records.as_dict(p.get("source")).get("subagent")).get("thread_spawn")
        )
        nickname = p.get("agent_nickname")
        agent_path = p.get("agent_path") or spawn.get("agent_path")
        label = (
            nickname
            if isinstance(nickname, str) and nickname
            # basename(), not rsplit("/"): on Windows the recorded path is
            # backslash-separated, and a hardcoded "/" would keep the whole
            # path as the agent's label.
            else (
                os.path.basename(agent_path) if isinstance(agent_path, str) and agent_path else None
            )
        )
        return {
            "session_id": p.get("session_id") or p.get("id"),
            # The thread fallback is not a claim about the root on older heads.
            "declared_root": p.get("session_id"),
            # Current Codex subagent metadata carries two identities: session_id
            # is the top-level root and id is this rollout thread. Collection
            # groups on the former; nested-parent traversal needs the latter.
            "thread_id": p.get("id") or p.get("session_id"),
            "parent_session_id": codex_parent(p),
            "cwd": p.get("cwd"),
            # Only the measured source literals classify an entrypoint. IDE and child-source
            # objects say nothing about an interactive terminal; originator is not a fallback.
            "headless": (
                True if p.get("source") == "exec" else False if p.get("source") == "cli" else None
            ),
            "subagent": p.get("thread_source") == "subagent",
            "agent_label": label or None,
            "agent_path": agent_path if isinstance(agent_path, str) and agent_path else None,
        }

    with state.cache_lock:
        cached = state.codex_heads.get(path)
    try:
        for _ in range(3):
            stamp = _codex_stamp(path)
            if (
                cached is not None
                and cached[0] == stamp
                and not (check and check.needs_read(path, cached[1]))
            ):
                meta = cached[1]
                break
            head = runtime_io.read_first_json(config, path)
            if runtime_state.codex_stamp(head.descriptor()) != stamp:
                continue
            child = codex_child_head(path) if not head and inventory is not None else {}
            if _codex_stamp(path) != stamp:
                continue
            if not head:
                if cached:
                    state.snapshot.clear()
                return child
            meta = parse(head)
            if head.get("type") == "session_meta" and all(
                isinstance(meta[key], str) and meta[key].strip()
                for key in ("session_id", "thread_id")
            ):
                meta["owner"] = (
                    *stamp[:2],
                    meta["session_id"],
                    meta["thread_id"],
                    meta["subagent"],
                )
            if cached and (not meta.get("owner") or cached[1].get("owner") != meta["owner"]):
                state.snapshot.clear()
            break
        else:
            store_coverage.mark_unread()
            if cached:
                state.snapshot.clear()
            return {}
    except OSError:
        if check is None:
            store_coverage.mark_unread()
        else:
            check.unreadable.add(path)
        if cached:
            state.snapshot.clear()
        return {}
    if inventory is not None:
        inventory[path] = (stamp, meta)
    else:
        with state.cache_lock:
            runtime_state.bounded_put(
                state.codex_heads, path, (stamp, meta), limit=config.max_cache_entries
            )
    return meta


# A child rollout's head opens with fixed-format fields before any free text: the root's id, its
# own, and the thread that spawned it (589 of 589 local child heads, and none of 498 roots, carry
# `parent_thread_id` there; the largest field, `base_instructions`, comes later in 1,077 of 1,087).
# Only that opening is read here, for a head too long to parse whole, so text a field holds can
# never be read as one of these.
_CODEX_UUID = rb'"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"'
_CODEX_PLAIN = rb'"[^"\\]*"'
_CODEX_CHILD_HEAD_RE = re.compile(
    rb'\A\{\s*"timestamp"\s*:\s*' + _CODEX_PLAIN + rb'\s*,\s*(?:"ordinal"\s*:\s*\d+\s*,\s*)?'
    rb'"type"\s*:\s*"session_meta"\s*,\s*"payload"\s*:\s*\{\s*'
    rb'(?:"creator_user_id"\s*:\s*'
    + _CODEX_PLAIN
    + rb'\s*,\s*"creator_account_id"\s*:\s*'
    + _CODEX_PLAIN
    + rb"\s*,\s*)?"
    rb'"session_id"\s*:\s*' + _CODEX_UUID + rb'\s*,\s*"id"\s*:\s*' + _CODEX_UUID + rb"\s*,\s*"
    rb'(?:"forked_from_id"\s*:\s*"[0-9a-f-]{36}"\s*,\s*)?'
    rb'"parent_thread_id"\s*:\s*' + _CODEX_UUID
)
CODEX_HEAD_PREFIX_BYTES = 4096


def codex_child_head(path: str) -> dict[str, Any]:
    """A child rollout's root and thread from the opening of its head alone, or {}.

    For a head `codex_meta` cannot parse, such as one past the first-line cap: a child whose head is
    too long would otherwise be neither found nor counted.
    """
    try:
        opening = runtime_io.read_prefix_bytes(
            path, max_bytes=CODEX_HEAD_PREFIX_BYTES, harness=True
        )
    except OSError:
        return {}
    found = _CODEX_CHILD_HEAD_RE.match(opening)
    if found is None:
        return {}
    return {
        "session_id": found[1].decode(),
        "thread_id": found[2].decode(),
        "parent_session_id": None,
        "subagent": True,
    }


# Byte prefilters, checked before any JSON parse. The reverse reader's own
# `contains` argument is a per-CHUNK filter and cannot express this set: the
# scan needs five unrelated record shapes, and the one substring common to them
# is short enough to match most of the file. So the walk takes no chunk filter
# and pays a `bytes.__contains__` per line instead, which is C-speed and skips
# the parse for better than nine records in ten.
_CODEX_SCAN_MARKERS: Final = (
    b'"user',  # `"user_message"`, and `"role":"user"`
    b"UserMessage",  # CLI 0.149's item_completed user shape
    b"agent_message",  # the pre-0.149 preamble
    b"AgentMessage",  # the 0.149 preamble
    b"task_started",  # the turn floor
    b"ompact",  # `compacted`, `context_compacted`, `ContextCompaction`
)


def _codex_scan_record(
    record: dict[str, Any], *, cap: int = records.EXTRACT_TEXT_CAP_CHARS
) -> tuple[str, str, float]:
    """Classify one Codex rollout record for the instruction scan.

    BOTH shapes of each thing are read, and that is not belt-and-braces. The
    turn-start preamble moved at CLI 0.149: verified across all 458 local
    rollouts, `event_msg`/`agent_message` with `phase == "commentary"` covers 294
    of the 305 release builds on 0.142.5-0.146.1 (96.4%) and none of the 89 on
    0.149.x, while
    `event_msg`/`item_completed` with an `AgentMessage` item reaches 87 of those
    89 and none of the older ones. A single-shape reader finds nothing on the
    build the operator is actually running.

    The narrowing below costs some of that reach and is kept anyway: requiring
    `phase == "commentary"` on the item takes it from 87 files to 79, because an
    unphased `AgentMessage` is the final answer rather than a statement of
    intent, and publishing one under an "agent" label would quote finished work
    as current.

    Both denominators above count RELEASE builds, and the distinction is load
    bearing rather than pedantic: fold the 0.145.0-alpha prereleases back in and
    the older figure falls to 296 of 357 (82.9%), because `phase == "commentary"`
    reached 1 of 51 alpha files. A prerelease is the one population where the
    shape was mid-move, so a single denominator spanning both would describe
    neither build a person runs.

    The user record split the same way — `event_msg`/`user_message` is gone by
    0.149.1 and `response_item`/message/user is in all but one rollout — and
    0.149 adds a third, `item_completed` with a `UserMessage` item. That third is
    read for the shape rather than for its reach: it appears on 26 files and is
    the ONLY path carrying the prompt on **0** of them, so it changes no reading
    today and exists so a build that drops the other two still has one.
    """
    payload = records.as_dict(record.get("payload"))
    at = records.parse_ts(record.get("timestamp") or "") or 0.0
    kind = payload.get("type")
    outer = record.get("type")
    found: tuple[str, Any] = ("", None)
    if outer == "response_item":
        if kind == "message" and payload.get("role") == "user":
            found = ("prompt", payload.get("content"))
    elif outer == "event_msg":
        if kind == "task_started":
            found = ("floor", None)
        elif kind == "user_message":
            found = ("prompt", payload.get("message"))
        elif kind in ("compacted", "context_compacted"):
            found = ("compaction", None)
        elif kind == "agent_message":
            # `phase` is absent on 6,562 of the older records and present as
            # "commentary" on 7,598. Absent is not commentary: the unphased shape
            # is the final answer under another name, and reading it as intent
            # would put a summary of finished work under an "agent" label.
            if payload.get("phase") == "commentary":
                found = ("commentary", payload.get("message"))
        elif kind == "item_completed":
            item = records.as_dict(payload.get("item"))
            item_type = item.get("type")
            # The text is at `item.content[].text`, a list of blocks, and never
            # at `item.text`. The block `type` is spelled "Text" on an
            # AgentMessage and "text" on a UserMessage; `extract_text` walks both.
            if item_type == "AgentMessage" and item.get("phase") == "commentary":
                found = ("commentary", item.get("content"))
            elif item_type == "UserMessage":
                found = ("prompt", item.get("content"))
            elif item_type == "ContextCompaction":
                found = ("compaction", None)
    # The same whole-message rule the observed-record parser uses, before the excerpt is cut.
    # Apply it to both captured Codex user shapes, never to agent commentary or other output.
    if found[0] == "prompt" and harness_prompts.codex_compass_command(found[1]):
        return ("", "", at)
    return (found[0], records.extract_text(found[1], cap=cap), at)


_CodexCandidates = tuple[
    "tuple[str, float] | None",
    "tuple[str, float] | None",
    "tuple[str, float] | None",
    "dict[str, Any] | None",
]


def _codex_walk(config: RuntimeConfig, path: str) -> _CodexCandidates:
    """Walk one rollout backward for its prompt, its preamble and an older prompt.

    The turn floor is explicit. `io.reverse_lines` carries no notion of a turn,
    so an unbounded walk crosses silently into the previous one whenever this
    turn has no commentary — and 26-43% of turns have none. A preamble survives
    only when the walk actually reached this turn's `task_started`; otherwise the
    ladder falls through to a labelled older prompt rather than presenting a
    previous turn's intent as this one's.

    `reached_floor` alone does not carry that guarantee, and reading it as though
    it did was the bug: it proves only that SOME turn opened behind the walk, not
    that it was this one. A turn that has not written `task_started` yet lets the
    walk run past the newest prompt, overwrite the preamble with the PREVIOUS
    turn's commentary, and then set the floor on that turn — publishing a
    statement of intent the operator's newest instruction has already superseded.

    So the preamble is bounded structurally instead: it is only ever assigned
    while no prompt has been seen, which makes it strictly newer than the newest
    genuine prompt and therefore this turn's by construction. Gating the RETURN
    on a "this turn wrote no floor" flag was tried first and is worse — the two
    differ only when a turn has commentary but no floor of its own, and there the
    flag suppresses a preamble that is genuinely current.
    """
    prompt: tuple[str, float] | None = None
    preamble: tuple[str, float] | None = None
    older: tuple[str, float] | None = None
    prompt_record: dict[str, Any] | None = None
    reached_floor = False
    compacted = False
    for raw in runtime_io.reverse_lines(config, path):
        if not raw.startswith(b"{") or not any(m in raw for m in _CODEX_SCAN_MARKERS):
            continue
        try:
            record = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        kind, text, at = _codex_scan_record(record)
        if kind == "commentary":
            # `prompt is None` is the load-bearing clause, not `reached_floor`:
            # commentary reached after the newest prompt belongs to an earlier
            # turn whatever the floor says.
            if not reached_floor and prompt is None and text.strip():
                preamble = (text, at)
        elif kind == "floor":
            reached_floor = True
        elif kind == "compaction":
            if prompt is None:
                continue
            # A compaction boundary older than the newest prompt puts everything
            # behind it in a context this turn no longer holds, so it may not be
            # quoted as what the session is doing. Codex crosses one in 28.2% of
            # mid-flight cases. Nothing further back can help, so stop.
            compacted = True
            if reached_floor:
                break
        elif kind == "prompt":
            body = text.strip()
            if not body or harness_prompts.injected_prompt(body, "codex"):
                continue
            if prompt is None:
                prompt = (body, at)
                prompt_record = record
                if prompt_words.states_work(config, body):
                    break
            elif not compacted and prompt_words.states_work(config, body):
                older = (body, at)
                break
    return (prompt, preamble if reached_floor else None, older, prompt_record)


def _codex_prompt_ref(
    config: RuntimeConfig,
    state: RuntimeState,
    path: str,
    record: dict[str, Any] | None,
    sid: str,
) -> dict[str, Any] | None:
    from . import codex_holds, transcript_words  # noqa: PLC0415 - the parser reads transcripts

    if record is None:
        return None
    if record.get("type") == "response_item":
        fact = transcript_words._ordinary_word_fact(config, record, "codex", sid)  # noqa: SLF001
    else:
        fact = _codex_mirror_source(config, state, path, record, sid)
    reference = codex_holds.fact_reference(fact, sid)
    return dict(reference) if reference is not None else None


def _codex_mirror_source(
    config: RuntimeConfig, state: RuntimeState, path: str, record: dict[str, Any], sid: str
) -> dict[str, Any] | None:
    from . import record_text, transcript_words  # noqa: PLC0415 - the parser reads transcripts

    _, text, displayed_at = _codex_scan_record(record)
    if not displayed_at or not 0 < len(text) < records.EXTRACT_TEXT_CAP_CHARS:
        return None
    coverage: dict[str, Any] = {}
    sources = transcript_words.transcript_user_facts(
        config, state, path, "codex", sid, goal_choices=True, coverage=coverage
    )
    if coverage.get("state") != "ok" or coverage.get("bound") is not None:
        return None
    # An unlinked mirror can only corroborate a unique, complete native
    # message at its own instant. Subsequent eligibility uses that fact's time.
    candidates = [fact for fact in sources if fact.get("at") == displayed_at]
    if len(candidates) != 1:
        return None
    (fact,) = candidates
    words = " ".join(prose.mask_prose(text).split())
    return (
        fact
        if fact.get("request_source_digest")
        and fact.get(records.GOAL_SOURCE_CUT_FIELD) is not True
        and rows.safe_text(words, len(words) + 1) == fact.get(record_text.READER_WORDS_FIELD)
        else None
    )


def codex_instruction(
    config: RuntimeConfig, state: RuntimeState, path: str, *, sid: str = ""
) -> dict[str, Any]:
    """Codex's session title, newest prompt and instruction line, or nothing.

    Read backward from EOF rather than out of the bounded tail, the mechanism
    `claude_data.session_title` already uses and for the same reason: of the 276
    local rollouts holding a genuine prompt, 171 (62.0%) have the newest one
    outside `tail_bytes`, because `reasoning` records carry encrypted blobs that
    flood the tail. Reverse against forward on the eight largest rollouts
    benchmarks 50 ms against 880 ms; the walk measures 2.5 ms median, 12 ms at
    the 95th percentile and 84 ms worst case across all 458 local rollouts.
    """
    try:
        stat = os.stat(path)
    except OSError:
        return {
            "title": None,
            "title_prompt": None,
            "last_prompt": "",
            "instruction": None,
            "prompt_states_work": False,
            "prompt_at": None,
        }
    cache_key = state.codex_key(path, stat)
    cache_slot = f"{sid}\0{path}" if sid else path
    with state.cache_lock:
        cached = state.codex_instruction_cache.get(cache_slot)
    if cached is not None and cached[0] == cache_key:
        return cached[1]

    prompt, preamble, older, prompt_record = _codex_walk(config, path)

    # Rendered first and scrubbed second, never the other way round: `safe_text`
    # turns a newline into a space, so a prompt scrubbed first has no first line
    # left for `prompt_title` to take. The bound is the cap plus one because
    # `clip` appends its ellipsis after cutting, and `safe_text` only ever
    # shortens, so this cannot truncate what rendering already bounded.
    cap = harness_prompts.PROMPT_TITLE_CAP_CHARS
    title, marked = (
        rows.safe_text(
            prompt_words.prompt_title(config, prompt[0] if prompt else "", cap, plain=plain),
            cap + 1,
        ).strip()
        or None
        for plain in (True, False)
    )
    result = {
        "title": title,
        # The same line as the reader typed it, which is what a goal is offered from.
        "title_prompt": marked if marked != title else None,
        # A title also exists for a bare continuation; the row must not adopt that as work.
        "prompt_states_work": bool(prompt and prompt_words.states_work(config, prompt[0])),
        "prompt_at": prompt[1] if prompt and prompt[1] > 0 else None,
        "last_prompt": rows.safe_text(
            prompt[0] if prompt else "", harness_prompts.LAST_PROMPT_CAP_CHARS
        ),
        "instruction": prompt_words.instruction_from(
            config, prompt, preamble, older, title_is_prompt=True
        ),
    }
    if sid:
        result["native_prompt"] = _codex_prompt_ref(config, state, path, prompt_record, sid)
    with state.cache_lock:
        runtime_state.bounded_put(
            state.codex_instruction_cache,
            cache_slot,
            (cache_key, result),
            limit=config.max_cache_entries,
        )
    return result


# ---------------------------------------------------------------------------
# Transcript analyzers (tail pass -> title, prompt, usage, activity)


def _codex_non_turn_record(record_type: object, payload: dict[str, Any], closed: set[str]) -> bool:
    """Whether a rollout record is one of the two measured shapes a turn did not write.

    A closed list on purpose: the guard that retires a turn stop reads anything outside it as
    a turn's work, the direction DRC-4101 requires when a new Codex record type appears.
    """
    if record_type != "event_msg":
        return False
    kind = payload.get("type")
    if kind == "thread_settings_applied":
        return True
    turn = payload.get("turn_id")
    return kind == "item_completed" and isinstance(turn, str) and turn in closed


def _valid_codex_shell_body(p: dict[str, Any]) -> bool:
    if p.get("type") == "custom_tool_call":
        # exec input is JavaScript; accepting it never evaluates or infers its commands.
        body = p.get("input")
        return isinstance(body, str) and bool(body.strip())
    body = p.get("arguments")
    if not isinstance(body, str):
        return False
    try:
        arguments = json.loads(body)
    except (ValueError, RecursionError):
        return False
    if not isinstance(arguments, dict):
        return False
    if p.get("name") == "write_stdin":
        session_id = arguments.get("session_id")
        return isinstance(session_id, int) and not isinstance(session_id, bool)
    command = arguments.get("command" if p.get("name") == "shell_command" else "cmd")
    return isinstance(command, str) and bool(command.strip())


def _update_codex_shell_calls(
    pending: dict[tuple[str, str], tuple[float, str]],
    t: object,
    p: dict[str, Any],
    ep: float | None,
) -> None:
    """Join measured shell-capable calls and outputs inside one bounded rollout tail."""
    pt = p.get("type")
    if t == "event_msg" and pt in ("task_started", "task_complete", "turn_aborted"):
        pending.clear()
    if t == "response_item" and pt == "message" and p.get("role") == "user":
        body = records.extract_text(p.get("content")).strip()
        # Interruptions also classify as injected intent, but they end a foreground wait.
        interrupted = body.startswith(("<turn_aborted>", "[Request interrupted by user"))
        if interrupted or not body or not harness_prompts.injected_prompt(body, "codex"):
            pending.clear()
    if t == "response_item":
        call_id = p.get("call_id")
        if isinstance(call_id, str) and call_id:
            # Current Codex wraps shell calls in custom `exec`; older CLI writes direct
            # function calls. Match both protocol and id, never the last tool name. The
            # measured shapes live in docs/captures/codex/shell-in-flight-macos.jsonl.
            if pt in ("function_call_output", "custom_tool_call_output"):
                pending.pop((pt.removesuffix("_output"), call_id), None)
            elif (
                ep
                and _valid_codex_shell_body(p)
                and (
                    (pt == "custom_tool_call" and p.get("name") == "exec")
                    or (
                        pt == "function_call"
                        and p.get("name") in ("exec_command", "shell_command", "write_stdin")
                    )
                )
            ):
                pending[(pt, call_id)] = (ep, p["name"])


def analyze_codex_transcript(config: RuntimeConfig, path: str) -> dict[str, Any]:
    """Codex rollout tail: token_count (usage), tool calls, rate limits.

    Turn spans come from scan_turns; cwd/subagents from meta; the prompt, the
    title and the instruction line from `codex_instruction`, which walks backward
    because a tail read misses the newest prompt on 62% of the rollouts that
    carry one. This function used to derive the title here too, at a second cap,
    off the one user record shape that CLI 0.149 no longer writes.
    """
    info: dict[str, Any] = {
        "last_output": None,
        "usage_events": [],
        "last_tool": None,
        "last_event_ts": 0,
        "rate_limits": None,  # newest in the tail: (epoch, the raw rate_limits dict)
        # The standing `task_complete` (a turn Codex recorded finishing; `turn_aborted` is not one)
        # and the newest record that belongs to a turn, which the stop guard reads (owner,
        # 2026-11-02, `docs/design-reading-a-session.md`). Two measured shapes are not a turn's:
        # a settings change, and a command the stopped turn left running finishing after it.
        # Every other record counts, timed or not, so a record nobody has measured retires a stop.
        "turn_stop_ts": 0,
        "last_turn_ts": 0,
    }
    closed_turns: set[str] = set()
    pending_shell_calls: dict[tuple[str, str], tuple[float, str]] = {}
    for line in runtime_io.read_tail(config, path):
        if not line or line[0] != "{":
            continue
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        ep = records.parse_ts(d.get("timestamp") or "")
        if ep:
            info["last_event_ts"] = max(info["last_event_ts"], ep)
        t = d.get("type")
        p = records.as_dict(d.get("payload"))
        _update_codex_shell_calls(pending_shell_calls, t, p, ep)
        if not _codex_non_turn_record(t, p, closed_turns):
            # File order distinguishes a later abort even when Codex stamps it at the finish's
            # exact time. A later dated completion can establish a standing stop again.
            info["turn_stop_ts"] = 0
            if ep:
                info["last_turn_ts"] = max(info["last_turn_ts"], ep)
        if t == "event_msg" and p.get("type") in ("task_complete", "turn_aborted"):
            turn = p.get("turn_id")
            if isinstance(turn, str) and turn:
                closed_turns.add(turn)
            if ep and p.get("type") == "task_complete":
                info["turn_stop_ts"] = max(info["turn_stop_ts"], ep)
        if t == "event_msg":
            pt = p.get("type")
            if pt == "token_count":
                out = records.as_dict(records.as_dict(p.get("info")).get("last_token_usage")).get(
                    "output_tokens"
                )
                if ep and out:
                    info["usage_events"].append((ep, out))
                # Quota snapshot, written by the CLI beside the token figures.
                limits = records.as_dict(p.get("rate_limits"))
                held = info["rate_limits"]
                if ep and limits and (held is None or ep >= held[0]):
                    info["rate_limits"] = (ep, limits)
        elif t == "response_item":
            if p.get("type") in ("function_call", "custom_tool_call"):
                info["last_tool"] = p.get("name")
            elif (
                p.get("type") == "message"
                and p.get("role") == "assistant"
                and p.get("phase") == "final_answer"
            ):
                chunks = [
                    str(block["text"])
                    for block in records.as_list(p.get("content"))
                    if isinstance(block, dict)
                    and block.get("type") == "output_text"
                    and isinstance(block.get("text"), str)
                ]
                raw = "\n".join(chunks)
                bounded = "\n".join(
                    rows.safe_text(line, sessions.LAST_OUTPUT_CAP_CHARS) for line in raw.split("\n")
                )[: sessions.LAST_OUTPUT_CAP_CHARS]
                info["last_output"] = bounded or None
    info["pending_shell_calls"] = list(pending_shell_calls.values())
    return info


def codex_analysis(config: RuntimeConfig, state: RuntimeState, path: str) -> dict[str, Any]:
    """`analyze_codex_transcript`, read through a per-file cache.

    A cached sibling rather than a `state` parameter on the analyzer itself:
    the analyzer is called as a `functools.partial` over its config in
    tests/test_transcripts.py and positionally in tests/test_codex.py, so
    widening its signature would be a contract change for a caching detail.

    Callers treat the result as read-only. It is now one dict shared by every
    reader in a cycle, so a consumer that mutated it would poison the entry
    rather than its own copy.
    """
    try:
        stat = os.stat(path)
    except OSError:
        # Gone between the glob and here. Let the analyzer return its own empty
        # shape rather than restating it, and cache nothing, so a rollout still
        # being written is read again next cycle instead of being remembered
        # as absent.
        return analyze_codex_transcript(config, path)
    cache_key = state.codex_key(path, stat)
    with state.cache_lock:
        cached = state.codex_analysis_cache.get(path)
    if cached is not None and cached[0] == cache_key:
        return cached[1]
    info = analyze_codex_transcript(config, path)
    with state.cache_lock:
        runtime_state.bounded_put(
            state.codex_analysis_cache,
            path,
            (cache_key, info),
            limit=config.max_cache_entries,
        )
    return info


# ---------------------------------------------------------------------------
# Codex plan (`update_plan`) -> the task list the operator already sees in the CLI

# Codex caps its own plan well below this, but the record is untrusted input: a
# malformed one must not put an unbounded list on the wire.
CODEX_PLAN_MAX_STEPS: Final = 64
CODEX_PLAN_STEP_CAP_CHARS: Final = 160

_CODEX_PLAN_STATUSES: Final = frozenset({"pending", "in_progress", "completed"})
_JS_IDENT: Final = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")


def _js_to_json(src: str) -> str:
    """A JS object/array literal rewritten as JSON text.

    Needed because the newer Codex `exec` tool carries the plan as JavaScript
    source rather than as a JSON argument, and the model writes it the way it
    writes JavaScript: bare keys (`step:`), single quotes, trailing commas. The
    scan is string-aware rather than a set of regex substitutions — a step whose
    text contains `word:` or an apostrophe is ordinary prose, and a naive rewrite
    corrupts exactly those steps.
    """
    out: list[str] = []
    i, n = 0, len(src)
    while i < n:
        ch = src[i]
        if ch == '"':
            j = i + 1
            while j < n:
                if src[j] == "\\":
                    j += 2
                    continue
                if src[j] == '"':
                    break
                j += 1
            out.append(src[i : j + 1])
            i = j + 1
            continue
        if ch == "'":
            j = i + 1
            body: list[str] = []
            while j < n:
                if src[j] == "\\":
                    body.append(src[j : j + 2])
                    j += 2
                    continue
                if src[j] == "'":
                    break
                body.append(src[j])
                j += 1
            # `\"` and `\'` are both legal inside a single-quoted JS string and
            # neither survives into the JSON one; `json.dumps` re-escapes.
            out.append(json.dumps("".join(body).replace('\\"', '"').replace("\\'", "'")))
            i = j + 1
            continue
        if ch == ",":
            k = i + 1
            while k < n and src[k].isspace():
                k += 1
            if k < n and src[k] in "}]":
                i += 1
                continue
        match = _JS_IDENT.match(src, i)
        if match:
            k = match.end()
            while k < n and src[k].isspace():
                k += 1
            out.append(json.dumps(match.group(0)) if k < n and src[k] == ":" else match.group(0))
            i = match.end()
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _js_balanced(src: str, start: int, opener: str, closer: str) -> str | None:
    """The balanced bracket span opening at ``src[start]``, or nothing."""
    depth, i, n = 0, start, len(src)
    while i < n:
        ch = src[i]
        if ch in "\"'":
            quote = ch
            i += 1
            while i < n:
                if src[i] == "\\":
                    i += 2
                    continue
                if src[i] == quote:
                    break
                i += 1
        elif ch == opener:
            depth += 1
        elif ch == closer:
            depth -= 1
            if depth == 0:
                return src[start : i + 1]
        i += 1
    return None


def _codex_plan_steps(value: Any) -> list[dict[str, Any]] | None:
    """A parsed plan array, if it is one: a non-empty list of `{step: str, …}`."""
    if not isinstance(value, list) or not value:
        return None
    if not all(isinstance(s, dict) and isinstance(s.get("step"), str) for s in value):
        return None
    return value


def _codex_plan_from_script(src: str) -> list[dict[str, Any]] | None:
    """The plan a Codex `exec` script hands to `update_plan`.

    The array is looked for directly rather than through the call site, because
    the model writes the call three ways and only two of them keep the literal
    inside the parentheses: 6 of the 211 local `exec` records bind it first
    (`const plan = [...]; tools.update_plan({plan})`), and a reader anchored on
    `update_plan(` finds an object with no array in it and reports no plan at
    all. The last qualifying array wins — a script that revises its plan before
    sending sends the later one.
    """
    best: list[dict[str, Any]] | None = None
    i = 0
    while True:
        i = src.find("[", i)
        if i < 0:
            return best
        chunk = _js_balanced(src, i, "[", "]")
        if chunk is None:
            return best
        # The cheap substring test first: an exec script holds arrays that are
        # not plans, and each miss would otherwise pay for a whole rewrite.
        if "step" in chunk:
            try:
                parsed = json.loads(_js_to_json(chunk))
            except ValueError:
                parsed = None
            best = _codex_plan_steps(parsed) or best
        i += 1


def _codex_plan_record(record: dict[str, Any]) -> list[dict[str, Any]] | None:
    """The plan one rollout record carries, across both live Codex shapes.

    Both are read because both are live, not for symmetry: across 487 local
    rollouts the older `function_call`/`update_plan` shape accounts for 279 plan
    records and the newer `exec` shape for 211, and a given build writes one or
    the other. All 490 parse.
    """
    payload = records.as_dict(record.get("payload"))
    kind = payload.get("type")
    if kind == "function_call" and payload.get("name") == "update_plan":
        raw = payload.get("arguments")
        try:
            parsed = json.loads(raw) if isinstance(raw, str) else raw
        except ValueError:
            return None
        return _codex_plan_steps(records.as_dict(parsed).get("plan"))
    if kind == "custom_tool_call":
        src = payload.get("input")
        if isinstance(src, str) and "update_plan" in src:
            return _codex_plan_from_script(src)
    return None


def codex_plan(config: RuntimeConfig, state: RuntimeState, path: str) -> list[dict[str, Any]]:
    """The newest plan a Codex rollout carries, shaped like a task list.

    Backward from EOF, stopping at the first plan found, for the reason
    `codex_instruction` walks backward: `reasoning` records carry encrypted
    blobs that flood the tail, so the newest plan sits outside a bounded tail
    read whenever the session has done any work since writing one.

    No compaction gate, unlike the prompt walk. A compaction boundary means the
    model no longer holds what is behind it in context, which is what disowns an
    older prompt — but a plan is state the CLI keeps rendering across a
    compaction, and the operator is still looking at it. Reading past the
    boundary reports what is on their screen; stopping at it would blank the
    panel for exactly the long sessions this exists to make legible.
    """
    try:
        stat = os.stat(path)
    except OSError:
        return []
    cache_key = state.codex_key(path, stat)
    with state.cache_lock:
        cached = state.codex_plan_cache.get(path)
    if cached is not None and cached[0] == cache_key:
        return cached[1]

    steps: list[dict[str, Any]] = []
    for raw in runtime_io.reverse_lines(config, path, contains=b"update_plan"):
        if not raw.startswith(b"{"):
            continue
        try:
            record = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        found = _codex_plan_record(record)
        if found:
            steps = found
            break

    tasks: list[dict[str, Any]] = []
    for index, step in enumerate(steps[:CODEX_PLAN_MAX_STEPS]):
        status = step.get("status")
        subject = rows.safe_text(str(step.get("step") or ""), CODEX_PLAN_STEP_CAP_CHARS).strip()
        if not subject:
            continue
        tasks.append(
            {
                # Positional, because a Codex plan step carries no id of its own
                # and its text is not unique — a revised plan reuses wording. The
                # page keys rows on this, so it has to be stable within a read.
                "id": f"plan-{index}",
                "subject": subject,
                # Codex writes no gerund form. Empty rather than an echo of the
                # subject: both views already fall back to `subject` when this is
                # blank, and an echo would render a step title as though it were
                # measured phrasing for work in flight.
                "activeForm": "",
                "status": status if status in _CODEX_PLAN_STATUSES else "pending",
            }
        )
    with state.cache_lock:
        runtime_state.bounded_put(
            state.codex_plan_cache,
            path,
            (cache_key, tasks),
            limit=config.max_cache_entries,
        )
    return tasks
