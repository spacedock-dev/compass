"""First-line metadata, the first prompt, and the readers for harnesses besides Claude and Codex."""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING, Any, Final, NamedTuple

from . import codex_transcripts, harness_prompts, prompt_words, records
from . import io as runtime_io
from . import state as runtime_state
from .redaction import rows

if TYPE_CHECKING:
    from collections.abc import Callable

    from .config import RuntimeConfig
    from .state import RuntimeState

# ---------------------------------------------------------------------------
# First-line metadata cache (JSONL harnesses write immutable line-1 metadata)


def first_line_meta(
    config: RuntimeConfig,
    state: RuntimeState,
    path: str,
    parse: Callable[[dict[str, Any]], dict[str, Any]],
) -> dict[str, Any]:
    """parse(first-line JSON dict) -> dict; cached per path. Not cached on
    read/parse failure so a partially written first line retries later."""
    with state.cache_lock:
        m = state.metadata_cache.get(path)
    if m is not None:
        return m
    d = runtime_io.read_first_json(config, path)
    if not d:
        return {}
    m = parse(d)
    with state.cache_lock:
        cached = state.metadata_cache.get(path)
        if cached is not None:
            return cached
        runtime_state.bounded_put(state.metadata_cache, path, m, limit=config.max_cache_entries)
        return m


def gemini_meta(config: RuntimeConfig, state: RuntimeState, path: str) -> dict[str, Any]:
    """Gemini chat recording line 1: sessionId, kind (main|subagent),
    directories (cwd list)."""

    def parse(d: dict[str, Any]) -> dict[str, Any]:
        dirs = d.get("directories")
        return {
            "session_id": d.get("sessionId"),
            "kind": d.get("kind"),
            "cwd": dirs[0] if isinstance(dirs, list) and dirs else None,
        }

    return first_line_meta(config, state, path, parse)


def copilot_meta(config: RuntimeConfig, state: RuntimeState, path: str) -> dict[str, Any]:
    """Copilot events.jsonl line 1 is normally session.start with
    data.context.cwd."""

    def parse(d: dict[str, Any]) -> dict[str, Any]:
        data = records.as_dict(d.get("data"))
        ctx = records.as_dict(data.get("context"))
        return (
            {"cwd": ctx.get("cwd") or data.get("cwd")} if d.get("type") == "session.start" else {}
        )

    return first_line_meta(config, state, path, parse)


def droid_meta(config: RuntimeConfig, state: RuntimeState, path: str) -> dict[str, Any]:
    """Droid transcript line 1 (session_start): id, session title, cwd."""

    def parse(d: dict[str, Any]) -> dict[str, Any]:
        if d.get("type") != "session_start":
            return {}
        return {
            "session_id": d.get("id"),
            "title": d.get("sessionTitle") or d.get("title"),
            "cwd": d.get("cwd"),
        }

    return first_line_meta(config, state, path, parse)


def pi_meta(config: RuntimeConfig, state: RuntimeState, path: str) -> dict[str, Any]:
    """Pi v3's immutable session header: identity and workspace only."""

    def parse(d: dict[str, Any]) -> dict[str, Any]:
        if d.get("type") != "session":
            return {}
        session_id = d.get("id")
        cwd = d.get("cwd")
        parent_session = d.get("parentSession")
        return {
            "session_id": session_id if isinstance(session_id, str) else None,
            "cwd": cwd if isinstance(cwd, str) else None,
            "parent_session": parent_session if isinstance(parent_session, str) else None,
        }

    return first_line_meta(config, state, path, parse)


def omp_meta(config: RuntimeConfig, state: RuntimeState, path: str) -> dict[str, Any]:
    """OMP rewrites its title slot in place, even when no entry is appended."""
    key = f"omp:{path}"
    try:
        stat = os.stat(path)
        stamp = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
        with state.cache_lock:
            cached = state.metadata_cache.get(key)
            if cached is not None and cached["stamp"] == stamp:
                return cached
        with os.fdopen(runtime_io.open_harness(path, follow_links=False), "rb") as source:
            header = records.as_dict(json.loads(source.readline(config.first_line_json_cap_bytes)))
            title = header.get("title")
            if header.get("type") == "title":
                header = records.as_dict(
                    json.loads(source.readline(config.first_line_json_cap_bytes))
                )
    except (ValueError, RecursionError):
        return {}
    sid = header.get("id")
    if header.get("type") != "session" or not isinstance(sid, str) or not sid:
        return {}
    meta = {
        "stamp": stamp,
        "session_id": sid,
        "cwd": header.get("cwd") if isinstance(header.get("cwd"), str) else None,
        "title": _published_title(title),
        "started_at": records.parse_ts(header.get("timestamp")),
        "parent_session": header.get("parentSession"),
        "fork_trigger": header.get("forkTrigger"),
    }
    with state.cache_lock:
        runtime_state.bounded_put(state.metadata_cache, key, meta, limit=config.max_cache_entries)
    return meta


def _published_title(title: Any) -> str | None:
    """One analyzer's newest prompt line, redacted and then bounded.

    Called once per transcript rather than once per user record, which is not a
    tidy-up: the loops below overwrite `title` on every prompt they pass, and
    redacting inside one of them put `redact_secrets` at the top of a whole
    collection's profile — 3,504 calls and 20% of the time on
    `bench_collect --simulate balanced-five`, where the assembled row needs one.
    """
    if not isinstance(title, str) or not title:
        return None
    return rows.redact_clip(title, harness_prompts.PROMPT_TITLE_CAP_CHARS) or None


def analyze_gemini_transcript(config: RuntimeConfig, path: str) -> dict[str, Any]:
    """Gemini chats/*.jsonl tail: type 'user' | 'gemini' records with
    per-message tokens; resumed-session $set snapshots are expanded."""
    info: dict[str, Any] = {
        "title": None,
        "last_prompt": None,
        "usage_events": [],
        "last_tool": None,
        "last_event_ts": 0,
    }
    seen = set()
    for line in runtime_io.read_tail(config, path):
        if not line or line[0] != "{":
            continue
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        for message in records.gemini_records(d):
            fingerprint = records.record_fingerprint(message)
            if fingerprint in seen:
                continue
            seen.add(fingerprint)
            ep = records.parse_ts(message.get("timestamp") or "")
            if ep:
                info["last_event_ts"] = max(info["last_event_ts"], ep)
            t = message.get("type")
            if t == "user":
                txt = records.extract_text(message.get("content")).strip()
                if txt:
                    info["last_prompt"] = txt
                    info["title"] = txt.split("\n")[0]
            elif t == "gemini":
                toks = message.get("tokens") or {}
                if ep and isinstance(toks, dict) and toks.get("output"):
                    info["usage_events"].append((ep, toks["output"]))
                for tc in records.as_list(message.get("toolCalls")):
                    if isinstance(tc, dict) and tc.get("name"):
                        info["last_tool"] = tc.get("name")
    info["title"] = _published_title(info["title"])
    return info


def _copilot_agent_key(d: dict[str, Any], data: dict[str, Any]) -> str:
    """One subagent's identity, the same across its started/completed/failed events.

    ``agentId`` is tried first because it is the only candidate that holds the
    same value on all three, measured on a live store. The others do not:
    ``subagent.completed`` carries a *different* top-level ``id`` from
    ``subagent.started``, so keying on ``id`` never matched and the caller's
    drop-oldest fallback did all the retiring. That is accidentally right for one
    child and wrong for two — it retires whichever pill happens to be first —
    and now that a pill carries a model, the wrong model goes with the wrong
    label. ``agentId`` is also the value the billing ledger's ``agent_id`` column
    holds, though nothing joins on it; see ``collectors/copilot.py``.

    Coerced to text because the result is a dict key and the record is untrusted:
    a JSON list under ``agentId`` is unhashable, and one would raise out of the
    analyzer and take every other reading of the session with it.
    """
    for candidate in (d.get("agentId"), data.get("id"), data.get("subagentId"), d.get("id")):
        if isinstance(candidate, (str, int, float)) and not isinstance(candidate, bool):
            text = str(candidate)
            if text:
                return text
    return ""


# The two `permissionRequest.kind` spellings recorded in
# `docs/captures/copilot/permission-events-1.0.78-macos.jsonl`. Nothing else is
# published: the value reaches a session card, and an allow-list of a closed
# vendor vocabulary is the only version of that which cannot put an unmeasured
# string on screen. A kind added upstream falls back to an unqualified wait,
# which still reports the gate.
_COPILOT_PERMISSION_KINDS: Final = frozenset({"shell", "url"})


def _copilot_request_key(data: dict[str, Any]) -> str:
    """One permission request's identity, or "" when the record does not carry one.

    ``data.requestId`` and nothing else: it is 1:1 across requested/completed in
    6 of 6 pairs in the capture, which is what lets an answer close the gate it
    actually answered rather than whichever one is open.

    Coerced to text for the same reason ``_copilot_agent_key`` is — the result is
    a dict key and the record is untrusted, so an unhashable value would raise out
    of the analyzer and take every other reading of the session with it. "" is
    returned for a request with no usable id, and the caller drops it: a gate that
    cannot be keyed cannot ever be closed, so recording one would leave a session
    red for the rest of its life.
    """
    value = data.get("requestId")
    if isinstance(value, (str, int, float)) and not isinstance(value, bool):
        return str(value)
    return ""


def _copilot_permission_kind(data: dict[str, Any]) -> str | None:
    """What kind of thing is being asked about, or None when it is not a known one.

    ``permissionRequest.kind`` is read and branched on before anything else under
    it, because the key set is kind-dependent rather than a union: ``kind="url"``
    carries ``{intention, kind, toolCallId, url}`` and none of the shell keys. An
    adapter written from a flattened key list reads fields that do not exist.

    Nothing else under ``permissionRequest`` is read at all. ``fullCommandText``,
    ``commands``, ``commandSegments``, ``possiblePaths``, ``possibleUrls`` and
    ``intention`` are the command line and a model's prose, which is the class
    ``docs/captures/README.md`` excludes and which has no business on a card.
    """
    request = records.as_dict(data.get("permissionRequest"))
    kind = request.get("kind")
    return kind if kind in _COPILOT_PERMISSION_KINDS else None


def analyze_copilot_events(config: RuntimeConfig, path: str) -> dict[str, Any]:
    """Copilot events.jsonl tail: typed events with data payloads. Field
    names inside data are de-facto (not a stable API) — extracted
    defensively."""
    info: dict[str, Any] = {
        "title": None,
        "last_prompt": None,
        "usage_events": [],
        "last_tool": None,
        "last_event_ts": 0,
        "cwd": None,
        # Started-but-not-finished subagents, one `{"name": str, "model": str |
        # None}` each. This is an internal pre-publication shape: the collector
        # adds the always-present `started_at` key, which stays None because
        # Copilot exposes no child transcript here. `model` is the child's own
        # reading and None means the event did not report one — never a guess.
        #
        # The model is carried raw and bounded by the collector, which caps it to
        # the width `sessions` declares for every model on the payload. That
        # width cannot be read from here: this module may not import `sessions`
        # (`test_contracts` pins the runtime import graph), and a second literal
        # 40 beside the declared one is how two caps drift apart. The collector
        # already sanitises the session's own model through one function, so the
        # child goes through the same door rather than a copy of it.
        "pending_agents": {},
        # Permission requests with no answer behind them, `requestId ->
        # {"at": float, "kind": str | None}` in the order they were asked. A
        # non-empty map at the end of the tail is a prompt standing in front of a
        # person: the capture has `permission.requested` on disk in the first
        # frame the dialog is visible, and `permission.completed` arriving only
        # when they answer, 23-48 s later.
        #
        # `at` is the request's own timestamp and 0 when it would not parse; the
        # collector dates the wait from it. `kind` is the closed vocabulary above
        # and nothing else from the request is carried, so no command line and no
        # model's prose can reach a card through this map.
        #
        # Bounded by the tail read, like every other accumulator here. Truncation
        # can only lose a request, never invent one, because the file is append
        # ordered and an answer never precedes its own question.
        #
        # Two things empty it: the answer, and a later `user.message`. The second
        # is the liveness bound — see the branch that does it.
        "pending_permissions": {},
    }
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
        data = records.as_dict(d.get("data"))
        if t == "session.start":
            ctx = records.as_dict(data.get("context"))
            info["cwd"] = ctx.get("cwd") or data.get("cwd") or info["cwd"]
        elif t == "user.message":
            # A prompt the person typed retires every request standing in front
            # of it, and this is the only thing that retires one but the answer.
            # A request whose answer never reached disk — the terminal closed on
            # the dialog, the process killed — otherwise stands for the whole
            # activity window, and it outranks the busy test, so a session that
            # was resumed and is demonstrably working reads Needs input against
            # its own live activity.
            #
            # Keyed on `user.message` and not on "any record written after the
            # request", which is the wider rule the same evidence would allow:
            # the capture has the file quiescent for the whole 36, 44 and 48 s a
            # gate stood, so nothing at all follows a standing request there. But
            # those arms ran no subagent, and a child writing into the parent's
            # file while the parent's dialog stands would silence a real gate
            # under exactly the fan-out where a gate is most likely. A typed
            # prompt needs no such assumption: the dialog owns the input while it
            # is up, so a new user message means it is gone.
            info["pending_permissions"].clear()
            txt = records.extract_text(data).strip()
            if txt:
                info["last_prompt"] = txt
                info["title"] = txt.split("\n")[0]
        elif t == "tool.execution_start":
            name = data.get("toolName") or data.get("name") or data.get("tool")
            if name:
                info["last_tool"] = str(name)
        elif t == "permission.requested":
            request_key = _copilot_request_key(data)
            if request_key:
                info["pending_permissions"][request_key] = {
                    "at": ep,
                    "kind": _copilot_permission_kind(data),
                }
        elif t == "permission.completed":
            # Every `result.kind` closes it, and that is the measured part rather
            # than a simplification. The capture records four spellings —
            # `approved`, `cancelled`, `denied-interactively-by-user`, and
            # `denied-no-approval-rule-and-could-not-request-from-user` — and the
            # last is a headless auto-denial that opens and closes its pair in
            # 1 ms. Branching on the answer would either hold a denied session red
            # forever or flicker a card for every run nobody is watching; the
            # question is over either way, so the join is on `requestId` alone.
            info["pending_permissions"].pop(_copilot_request_key(data), None)
        elif t == "subagent.started":
            label = (
                data.get("name")
                or data.get("agentName")
                or data.get("agent")
                or data.get("agentType")
                or "subagent"
            )
            # The model comes off the same JSON object the label does, so the two
            # are paired by construction rather than by a join. That is the whole
            # reason this is the source: the ledger's `agent_id` is
            # `sidekick-<agentName>-<epoch ms>`, related to the published label by
            # string construction only, and recovering one from the other means
            # prefix-parsing an id — inference, which a measured value must never
            # be mixed with.
            raw = data.get("model")
            info["pending_agents"][_copilot_agent_key(d, data)] = {
                "name": rows.safe_text(label, 70),
                "model": raw if isinstance(raw, str) and raw.strip() else None,
            }
        elif t in ("subagent.completed", "subagent.failed"):
            # `failed` retires the pill for the same reason `completed` does: the
            # child is not running. It was unhandled, so a failed subagent kept
            # its pill for the rest of the session — measured live, on a child
            # that failed with "No response generated" — and it would now keep a
            # model badge with it.
            key = _copilot_agent_key(d, data)
            if key in info["pending_agents"]:
                info["pending_agents"].pop(key)
            elif info["pending_agents"]:  # unmatched key scheme: drop oldest
                info["pending_agents"].pop(next(iter(info["pending_agents"])))
    info["title"] = _published_title(info["title"])
    return info


def analyze_droid_transcript(config: RuntimeConfig, path: str) -> dict[str, Any]:
    """Droid transcript tail: {type: "message", timestamp, message: {role,
    content: [Anthropic-style blocks]}}."""
    info: dict[str, Any] = {
        "title": None,
        "last_prompt": None,
        "usage_events": [],
        "last_tool": None,
        "last_event_ts": 0,
    }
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
        if d.get("type") != "message":
            continue
        msg = records.message_dict(d)
        content = msg.get("content")
        blocks = content if isinstance(content, list) else []
        if msg.get("role") == "user":
            if any(isinstance(c, dict) and c.get("type") == "tool_result" for c in blocks):
                continue
            txt = records.extract_text(content).strip()
            if txt:
                info["last_prompt"] = txt
                info["title"] = txt.split("\n")[0]
        elif msg.get("role") == "assistant":
            for c in blocks:
                if isinstance(c, dict) and c.get("type") == "tool_use":
                    info["last_tool"] = c.get("name")
    info["title"] = _published_title(info["title"])
    return info


def first_prompt(
    config: RuntimeConfig, state: RuntimeState, path: str, harness: str, *, sid: str = ""
) -> dict[str, Any]:
    """The first genuine user record, never a generated title or compacted summary.

    A bounded prefix scan fails absent if a huge initial record hides the first
    prompt; it must not call a later prompt first. The cache follows file identity
    as well as size/mtime, so replacing a transcript cannot preserve an old source.

    A first record that drives the harness (`/clear`, `/login`) is still the
    first prompt, and `first_prompt_control` says so, so the goal drafted from
    it (DRC-4766) offers nothing rather than the command. The read stops there
    either way: a later record is never called first.

    On Claude Code a message another local session sent (`harness_prompts.peer_prompt`) counts too,
    and `first_prompt_sender` names that session, so nothing downstream can mistake it for words the
    reader typed (#1354). It is None for a typed prompt. A peer's text that would be a control
    if typed is passed over rather than stopping the read: the harness does not run it.
    """
    empty: dict[str, Any] = {
        "first_prompt": "",
        "first_prompt_at": None,
        "first_prompt_control": False,
        "first_prompt_sender": None,
        "first_prompt_cut": False,
    }
    try:
        stat = os.stat(path)
    except OSError:
        return empty
    key = f"first-prompt:{harness}:{sid}:{path}"
    stamp = (
        state.codex_key(path, stat)
        if harness == "codex"
        else (stat.st_ino, stat.st_mtime_ns, stat.st_size)
    )
    with state.cache_lock:
        cached = state.metadata_cache.get(key)
    if cached is not None and cached.get("stamp") == stamp:
        return dict(cached["result"])
    found = _scan_first_prompt(config, state, path, harness, sid, refs=True)
    if found is None:
        return empty
    result = found[0] or empty
    with state.cache_lock:
        runtime_state.bounded_put(
            state.metadata_cache,
            key,
            {"stamp": stamp, "result": result},
            limit=config.max_cache_entries,
        )
    return result


def first_prompt_record(
    config: RuntimeConfig, state: RuntimeState, path: str, harness: str, *, sid: str = ""
) -> tuple[dict[str, Any], dict[str, Any], int] | None:
    """What `first_prompt` publishes, read again through the same bounded scan, with the record
    it came from and that record's length in bytes, or None.

    The record is never cached here: one line can be the whole 2 MiB scan. Only the Paseo
    panel's first-message words ask (`transcript_words.first_prompt_words`), which keeps its
    bounded, masked result instead.
    """
    found = _scan_first_prompt(config, state, path, harness, sid, refs=True)
    if found is None or found[0] is None or found[1] is None:
        return None
    try:
        record = json.loads(found[1])
    except (ValueError, RecursionError):
        return None
    return (found[0], record, len(found[1])) if isinstance(record, dict) else None


def _preview_cut(config: RuntimeConfig, body: str, preview: str) -> bool:
    """Whether the first prompt's preview leaves any of its words out: the character bound,
    a line after the first, or a body the record reader bounded without a mark."""
    if len(body) >= records.EXTRACT_TEXT_CAP_CHARS:
        return True
    if prompt_words._COMMAND_NAME_RE.search(body):  # noqa: SLF001
        return preview != (prompt_words.prompt_title(config, body, None) or "")
    masked = rows._base_secrets(body)  # noqa: SLF001
    untagged = prompt_words._PROMPT_TAG_RE.sub("", masked)  # noqa: SLF001
    whole = " ".join(prompt_words.shorten_paths(config, untagged).split())
    return preview != rows.HEADERS.cover(whole, body)


def _scan_first_prompt(
    config: RuntimeConfig, state: RuntimeState, path: str, harness: str, sid: str, *, refs: bool
) -> tuple[dict[str, Any] | None, bytes | None] | None:
    """The first prompt's fields and its record line, both None where there is none, or None
    when the transcript cannot be read. `refs` also reads a Codex prompt's native reference."""
    try:
        with os.fdopen(runtime_io.open_harness(path), "rb") as source:
            remaining = 2 * 1024 * 1024
            while remaining > 0:
                raw = source.readline(remaining + 1)
                if not raw or len(raw) > remaining:
                    break
                remaining -= len(raw)
                try:
                    record = records.decode_line(raw)
                except ValueError:
                    continue
                if not isinstance(record, dict):
                    continue
                candidate = _first_prompt_record(record, harness)
                if candidate is None:
                    continue
                body, at, sender = candidate
                named = rows.safe_text(sender, harness_prompts.PROMPT_TITLE_CAP_CHARS).strip()
                # A peer's control text is not run, and a peer that names no one after the
                # sender's redaction is no attributable sender: neither is a first prompt.
                if sender and (prompt_words.harness_control_prompt(config, body) or not named):
                    continue
                preview = prompt_words.bounded_title(
                    config, body, harness_prompts.INSTRUCTION_CAP_CHARS
                )
                result: dict[str, Any] = {
                    "first_prompt": preview,
                    "first_prompt_at": at if at > 0 else None,
                    # The raw body, as the shared rule requires: only its
                    # opening tag says a command was a local one (DRC-4764).
                    "first_prompt_control": prompt_words.harness_control_prompt(config, body),
                    "first_prompt_sender": named or None,
                    # The preview is the first line, bounded, so a draft made from it says when
                    # it is an excerpt (#1474).
                    "first_prompt_cut": _preview_cut(config, body, preview),
                }
                if refs and harness == "codex" and sid:
                    result["native_first_prompt"] = codex_transcripts._codex_prompt_ref(  # noqa: SLF001
                        config, state, path, record, sid
                    )
                return result, raw
    except OSError:
        return None
    return None, None


def _first_prompt_record(
    record: dict[str, Any], harness: str, *, cap: int = records.EXTRACT_TEXT_CAP_CHARS
) -> tuple[str, float, str] | None:
    """A record's prompt as (text, time, sender), or None. The sender is "" unless the text is
    a verified local peer's (`harness_prompts.peer_prompt`), which only a Claude Code transcript
    has. The text is bounded at `cap`, without a mark; a verified peer's body is never bounded."""
    sender = ""
    if harness == "codex":
        kind, body, at = codex_transcripts._codex_scan_record(record, cap=cap)  # noqa: SLF001
        if kind != "prompt":
            return None
    elif harness == "claude":
        if record.get("isCompactSummary") is True or record.get("isSidechain") is True:
            return None
        peer = harness_prompts.peer_prompt(record)
        if peer is not None:
            body, sender = peer
        else:
            signal = records._turn_signal(record, "claude")  # noqa: SLF001
            if not signal or signal[0] != "prompt":
                return None
            body = records.extract_text(records.message_dict(record).get("content"), cap=cap)
        at = records.parse_ts(record.get("timestamp") or "") or 0.0
    else:
        return None
    # Compass's own command is skipped like an injected record, so the goal drafts from the
    # reader's next prompt; a control such as `/clear` still stops the read (SECURITY.md).
    if (
        not body.strip()
        or harness_prompts.injected_prompt(body, harness)
        or (harness == "claude" and harness_prompts.compass_command(body))
    ):
        return None
    return body, at, sender


# ---------------------------------------------------------------------------
# Antigravity directions (DRC-4689)

# `transcript.jsonl` rather than `transcript_full.jsonl`: the two held the same
# records on 62 of 62 local conversations, and the short one bounds each field,
# so a bounded tail read reaches further back. It truncates `content` on 5 of
# 115 directions, which it marks in `truncated_fields` (1.2.11 capture,
# docs/captures/antigravity/transcript-shapes-1.2.11-macos.jsonl).
ANTIGRAVITY_TRANSCRIPT: Final = (".system_generated", "logs", "transcript.jsonl")
# The whole-field copy beside it, read only for a `/goal`: the short file keeps the first and
# last 2,048 characters of a long input around `<truncated N bytes>` (agy 1.4.7,
# docs/captures/antigravity/goal-1.4.7-macos.jsonl), so a long condition would lose its middle.
ANTIGRAVITY_FULL_TRANSCRIPT: Final = (".system_generated", "logs", "transcript_full.jsonl")


def antigravity_transcript(root: str, sid: str, *, full: bool = False) -> str | None:
    """The conversation's brain transcript under the Antigravity root, a regular
    file reached through no link below `brain/`, or None.

    Every component from `brain/<sid>` down is checked, not just the file: a
    linked conversation or `logs/` directory would otherwise hand the reader a
    file anywhere on disk. A link above `brain/` is the person's own layout and
    is followed. Readers retain final-link refusal after admission. The shared
    directory walk checks ownership but cannot preserve brain containment against
    a later directory rename; ownership alone does not establish containment.
    """
    if not sid or sid.startswith(".") or "/" in sid or os.sep in sid:
        return None
    brain = os.path.join(root, "brain")
    parts = ANTIGRAVITY_FULL_TRANSCRIPT if full else ANTIGRAVITY_TRANSCRIPT
    path = os.path.join(brain, sid, *parts)
    try:
        unlinked = os.path.realpath(path) == os.path.join(os.path.realpath(brain), sid, *parts)
        is_file = unlinked and os.path.isfile(path)
    except (OSError, ValueError):
        return None
    return path if is_file else None


class AntigravityDirection(NamedTuple):
    at: float
    record_id: str
    text: str
    truncated: bool


def antigravity_direction(record: Any) -> AntigravityDirection | None:
    """One direction the person typed, or None for every other record.

    Only `USER_INPUT` from `USER_EXPLICIT`, with string content and a time that
    parses. Nothing else in the file is read: not the planner's responses or
    thinking, not tool calls, not command records or their exit codes. Reading
    work from this harness is out of scope (owner, 2026-09-27), so its
    harness-limit sentence stays true.
    """
    if not isinstance(record, dict):
        return None
    if record.get("type") != "USER_INPUT" or record.get("source") != "USER_EXPLICIT":
        return None
    text, stamp = record.get("content"), record.get("created_at")
    at = records.iso_epoch(stamp) if isinstance(stamp, str) else None
    if not isinstance(text, str) or not text.strip() or at is None:
        return None
    step = record.get("step_index")
    truncated = record.get("truncated_fields")
    return AntigravityDirection(
        at,
        f"step-{step}" if isinstance(step, int) and not isinstance(step, bool) else "",
        text,
        isinstance(truncated, list) and "content" in truncated,
    )


def antigravity_newest_direction(config: RuntimeConfig, path: str) -> str:
    """The newest direction in the bounded tail, or ""."""
    newest: tuple[float, str] | None = None
    for raw in runtime_io.read_tail(config, path, follow_links=False):
        if not raw.lstrip().startswith("{"):
            continue
        try:
            direction = antigravity_direction(json.loads(raw))
        except (ValueError, RecursionError):
            continue
        if direction is not None and (newest is None or direction.at >= newest[0]):
            newest = (direction.at, direction.text)
    return newest[1] if newest else ""
