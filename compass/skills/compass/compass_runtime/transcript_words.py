"""Whole words found again in a transcript: directions, first prompts and final messages."""

from __future__ import annotations

import copy
import dataclasses
import functools
import hashlib
import json
import os
import re
import stat
import time
from typing import TYPE_CHECKING, Any, NamedTuple

from . import (
    codex_transcripts,
    events,
    harness_prompts,
    message_events,
    message_records,
    prompt_words,
    record_text,
    records,
    semantic_facts,
    transcript_lookup,
    transcripts,
)
from . import io as runtime_io
from . import state as runtime_state
from .message_events import _ASSISTANT_TYPE_RE
from .redaction import patterns, prose
from .redaction import rows as redaction_rows

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from . import record_pages
    from .config import RuntimeConfig
    from .state import RuntimeState


SEMANTIC_BACKFILL_MAX_BYTES = 32 * 1024 * 1024
# The newest-final lookup reads recent source only, never more than the other press-only
# lookups, and refuses an assistant record too large to be a reply that could fit the prompt:
# a whole reply must fit the 4,096-byte agent share, so a megabyte-scale record never could.
FINAL_WORDS_SCAN_MAX_BYTES = SEMANTIC_BACKFILL_MAX_BYTES
FINAL_WORDS_RECORD_MAX_BYTES = 1024 * 1024
FINAL_WORDS_STOP_REASON = "end_turn"
# The most a candidate's whole words may hold in memory: the reading's prompt cap
# (`model_runners.OBSERVER_MODEL_MAX_PROMPT_BYTES`) counts bytes and a character is at least one,
# so a reply past it could never fit. It is named apart so a candidate that long is recognised
# without being kept. And the most assistant UUIDs one scan tracks for conflicting duplicates.
FINAL_WORDS_MAX_CHARS = 16_384
FINAL_WORDS_UUIDS_MAX = 100_000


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
            event = message_events._instruction_event(config, record, harness, sid)  # noqa: SLF001
            if event is None:
                continue
            fact = semantic_facts._semantic_fact_from_event(event, "steer", "user_message", "")  # noqa: SLF001
            key = (fact["fact_id"], fact["at"])
            if key not in identities:
                continue
            message = message_records.parse_reader_record(record, cap=len(raw))
            if message is None:
                continue
            text = message["text"]
            # The eligibility parser has already redacted values. Compare a
            # bounded raw-content fingerprint before accepting this identity;
            # equal redacted words cannot vouch for equal source records.
            content = (
                records.as_dict(record.get("payload")).get("content")
                if record is not None and record.get("type") == "response_item"
                else message_records.reader_source_content(record)
                or records.message_dict(record).get("content")
            )
            signature = hashlib.sha256(
                json.dumps(content, sort_keys=True, ensure_ascii=False).encode("utf-8", "replace")
            ).hexdigest()
            masked = message_events._masked_window_words(config, text, harness)  # noqa: SLF001
            previous = found.get(key)
            if previous is not None and previous[0] != signature:
                ambiguous.add(key)
            shown = redaction_rows._base_text(  # noqa: SLF001
                " ".join(masked.split()), record_text.READER_WORDS_CAP_CHARS
            )
            fact[record_text.READER_WORDS_FIELD] = redaction_rows.HEADERS.cover(
                shown, prompt_words.unframed(text)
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
    event = message_events._instruction_event(config, record, harness, sid)  # noqa: SLF001
    kind, fact_type = "steer", "user_message"
    if event is None:
        event = message_events._agent_message_event(config, record, harness, sid)  # noqa: SLF001
        kind, fact_type = "agent_say", "agent_message"
    return (
        semantic_facts._semantic_fact_from_event(event, kind, fact_type, "")  # noqa: SLF001
        if event is not None
        else None
    )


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
            if message_events._message_text_chars(shape) > message_events.PRESS_TEXT_MAX_CHARS:  # noqa: SLF001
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
            # The reading masks these again (`reading_prompt._wider_messages`) and covers them.
            words, _ = message_events.unfinished_words(config, record, harness, len(raw))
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
    full = message_records.parse_message_record(record, cap=size)
    if full is None or len(full["text"]) > FINAL_WORDS_MAX_CHARS:
        return None
    masked = " ".join(prose._base_prose(full["text"]).split())  # noqa: SLF001
    shown = redaction_rows._base_text(masked, FINAL_WORDS_MAX_CHARS + 1)  # noqa: SLF001
    words = redaction_rows.HEADERS.cover(shown, full["text"])
    return words if max(len(shown), len(words)) <= FINAL_WORDS_MAX_CHARS else None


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
        event = message_events._agent_message_event(config, record, harness, sid)  # noqa: SLF001
        if event is None:
            continue
        fact = semantic_facts._semantic_fact_from_event(  # noqa: SLF001
            event,
            record_text._AGENT_SAY,  # noqa: SLF001
            "agent_message",
            "",
        )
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
    if harness not in message_events.AGENT_MESSAGE_HARNESSES or not rows:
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
        kind, text, _ = codex_transcripts._codex_scan_record(record, cap=bound)  # noqa: SLF001
        if kind != "prompt":
            return None
        cut = False
    else:
        peer = harness_prompts.peer_prompt(record)
        message = (
            None if peer is not None else message_records.parse_reader_record(record, cap=bound)
        )
        text = peer[0] if peer is not None else str((message or {}).get("text") or "")
        command = prompt_words._base_direction(config, text) if peer is None else None  # noqa: SLF001
        cut = prompt_words.command_cut(text) if command else False
        text = command or text
    words, clipped = _unfinished_goal_words(text)
    if not words:
        return None
    fields = {
        name: published.get(name)
        for name in ("first_prompt", "first_prompt_at", "native_first_prompt")
    }
    return fields, words, cut or clipped


def _unfinished_goal_words(text: str) -> tuple[str, bool]:
    """Words for the goal menu alone. `annotation_prompts` masks them again and covers its answer
    ([why](docs/design-redaction.md#header-masks-go-on-last))."""
    folded = " ".join(prose._base_prose(text).split())  # noqa: SLF001
    offered = redaction_rows._base_text(folded, record_text.READER_WORDS_CAP_CHARS)  # noqa: SLF001
    # Turning bidi controls into spaces can expose another value to mask.
    # A completed marker can cross the cap without losing a single word.
    clipped = len(
        offered
    ) >= record_text.READER_WORDS_CAP_CHARS and offered != redaction_rows._base_text(  # noqa: SLF001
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
        if not message_events._could_be_instruction(line, harness):  # noqa: SLF001
            continue
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            continue
        event = message_events._instruction_event(config, record, harness, sid)  # noqa: SLF001
        if event is not None:
            yield (
                record,
                semantic_facts._semantic_fact_from_event(event, "steer", "user_message", ""),  # noqa: SLF001
                line,
                event,
            )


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
    masked = prose._base_prose(source.text)  # noqa: SLF001
    shown = redaction_rows._base_text(masked, len(masked) * len(patterns.SECRET_MARKER) + 1)  # noqa: SLF001
    normalised = redaction_rows.HEADERS.cover(shown, source.text)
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
            offered, clipped = _unfinished_goal_words(source_words.text)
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
                old = semantic_facts._fact_identity(event, "steer", None)  # noqa: SLF001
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
    path = transcript_lookup.resolve_transcript(
        config, state, harness, sid
    ) or transcript_lookup.resolve_directions(config, state, harness, sid)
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
        source = message_records.reader_source_content(record) if harness == "claude" else None
        return records.record_fingerprint(source if source is not None else message.get("content"))
    return records.record_fingerprint(record)


def _direction_words(config: RuntimeConfig, record: Any, harness: str) -> DirectionText:
    """The words of one record, which every caller filters and covers in an answer of its own."""
    if harness in transcript_lookup.DIRECTION_HARNESSES:
        direction = transcripts.antigravity_direction(record)
        return DirectionText(direction.text if direction and not direction.truncated else "")
    extraction = message_records.Extraction()
    message = message_records.parse_reader_record(record, extraction=extraction)
    if not message:
        return DirectionText("")
    text = str(message["text"])
    command = prompt_words._base_direction(config, text) if harness == "claude" else None  # noqa: SLF001
    return (
        DirectionText(command, extraction.cut or prompt_words.command_cut(text))
        if command
        else DirectionText(text, extraction.cut or len(text) >= records.EXTRACT_TEXT_CAP_CHARS)
    )
