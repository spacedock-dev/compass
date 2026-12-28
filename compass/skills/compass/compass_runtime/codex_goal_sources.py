"""Native record checks for explicit Codex goal actions."""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from . import (
    codex_holds,
    codex_transcripts,
    harness_prompts,
    message_events,
    prompt_words,
    record_pages,
    record_text,
    records,
    transcript_words,
)
from .redaction import prose, rows

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence

    from .config import RuntimeConfig
    from .state import RuntimeState

SourceKey = tuple[str, float]
_TURN_BOUNDARIES = frozenset(
    {"task_started", "task_complete", "turn_aborted", "compacted", "context_compacted"}
)
_JSON_STRUCTURE = re.compile(rb'["{}\[\]:,]|[^\s"{}\[\]:,]+')
_JSON_STRING_EDGE = re.compile(rb'["\\]')
_ENVELOPE_STRING_BYTES = 256
# The Codex 0.172.0 capture (docs/captures/codex/identity-turns-0.172.0-macos.jsonl) wrote each
# user mirror 0 or 1 ms after its native message's envelope. The owner chose a 1 s bound on
# 2026-12-01 so a loaded machine still pairs; the turn, session, words and segment checks carry
# the safety, not the gap.
_MIRROR_LAG_MS = 1000


def _json_tokens(chunks: Iterable[bytes]) -> Iterator[bytes]:
    """Read punctuation and short strings, skipping long values without decoding them."""
    string: bytes | None = None
    quoted = escaped = False
    for chunk in chunks:
        cursor = 0
        while cursor < len(chunk):
            if not quoted:
                match = _JSON_STRUCTURE.search(chunk, cursor)
                if match is None:
                    break
                cursor = match.end()
                token = match[0]
                if token == b'"':
                    quoted, string = True, token
                else:
                    yield token
                continue
            edge = None if escaped else _JSON_STRING_EDGE.search(chunk, cursor)
            end = cursor + 1 if escaped else edge.end() if edge is not None else len(chunk)
            if string is not None:
                string = (
                    string + chunk[cursor:end]
                    if len(string) + end - cursor <= _ENVELOPE_STRING_BYTES
                    else None
                )
            cursor = end
            escaped = edge is not None and edge[0] == b"\\"
            if edge is not None and not escaped:
                quoted = False
                yield string or b'""'


def _short_string(token: bytes) -> str:
    try:
        return str(json.loads(token)) if token.startswith(b'"') else ""
    except ValueError:
        return ""


def _skipped_envelope(chunks: Iterable[bytes]) -> tuple[dict[str, str], dict[str, str], bool]:
    """Project the outer record and payload fields without trusting keys inside attachments."""
    depth = 0
    payload = False
    previous = b""
    key = ""
    outer: dict[str, str] = {}
    inner: dict[str, str] = {}
    may_bound_pair = False
    for token in _json_tokens(chunks):
        may_bound_pair = (
            may_bound_pair
            or (token == b":" and _short_string(previous) == "turn_id")
            or _short_string(token) == "ContextCompaction"
        )
        if previous == b":":
            if depth == 1 and key == "payload":
                inner.clear()
                payload = token == b"{"
            fields = outer if depth == 1 else inner if depth == 2 and payload else None
            if fields is not None and key in {"timestamp", "type", "role"}:
                fields[key] = _short_string(token)
        if token == b":" and (depth == 1 or (depth == 2 and payload)):
            key = _short_string(previous)
        if token in {b"{", b"["}:
            depth += 1
        elif token in {b"}", b"]"}:
            depth -= 1
            if depth == 1:
                payload = False
        previous = token
    return outer, inner, may_bound_pair or depth != 0 or previous != b"}"


def _key(ref: codex_holds.NativeReference) -> SourceKey:
    return ref["fact_id"], ref["at"]


def _metadata(value: dict[str, Any]) -> list[dict[str, Any]]:
    payload = records.as_dict(value.get("payload"))
    item = records.as_dict(payload.get("item"))
    envelopes = [value, payload, item]
    levels = envelopes + [
        records.as_dict(level.get(name))
        for level in envelopes
        for name in ("metadata", "internal_chat_message_metadata_passthrough")
    ]
    levels += [records.as_dict(level.get("retained_source")) for level in levels]
    return levels + [records.as_dict(level.get("id")) for level in levels]


def _identities(record: dict[str, Any], *names: str) -> set[str]:
    return {
        text
        for level in _metadata(record)
        for name in names
        if isinstance(text := level.get(name), str) and text
    }


def _whole_ms(at: float) -> int | None:
    ms = round(at * 1000)
    return ms if ms > 0 and at == ms / 1000 else None


def _completed_mirror_ms(record: dict[str, Any], sid: Any, at: float) -> int | None:
    """The time of a user mirror whose item says it completed when its envelope was written."""
    payload = records.as_dict(record.get("payload"))
    item = records.as_dict(payload.get("item"))
    turn, item_id = payload.get("turn_id"), item.get("id")
    started, completed = payload.get("started_at_ms"), payload.get("completed_at_ms")
    ms = _whole_ms(at)
    if (
        ms is not None
        and record.get("type") == "event_msg"
        and payload.get("type") == "item_completed"
        and item.get("type") == "UserMessage"
        and isinstance(sid, str)
        and sid
        and payload.get("thread_id") == sid
        and isinstance(turn, str)
        and turn
        and isinstance(item_id, str)
        and item_id
        and type(started) is int
        and type(completed) is int
        and started == completed == ms
    ):
        return ms
    return None


def _prompt_content(record: dict[str, Any]) -> Any:
    payload = records.as_dict(record.get("payload"))
    if record.get("type") == "response_item":
        return payload.get("content")
    if payload.get("type") == "user_message":
        return payload.get("message")
    return records.as_dict(payload.get("item")).get("content")


def _words(record: dict[str, Any]) -> tuple[str, bytes] | None:
    cap = message_events.PRESS_TEXT_MAX_CHARS
    text = records.extract_text(_prompt_content(record), cap=cap + 1)
    if len(text) > cap:
        return None
    words = " ".join(
        harness_prompts.strip_prompt_wrappers(harness_prompts.strip_paste_wrapper(text)).split()
    )
    if not words:
        return None
    excerpt = record_text.READER_WORDS_CAP_CHARS
    # The suffix still distinguishes two messages that share the whole reader-facing excerpt.
    suffix = hashlib.sha256(words[excerpt:].encode("utf-8", "surrogatepass")).digest()
    return words[:excerpt], suffix


@dataclass
class _Latest:
    row: Mapping[str, Any]
    mirror_at: float | None = None
    completed_mirror_ms: int | None = None
    mirror_ids: set[str] = field(default_factory=set)
    words: tuple[str, bytes] | None = None
    claimed_turn: set[str] = field(default_factory=set)
    turn_ids: set[str] = field(default_factory=set)
    pending_native: dict[str, Any] | None = None
    paired_by_turn: bool = False
    done: bool = False
    source: dict[str, Any] | None = None

    def gap(self) -> None:
        if self.mirror_at is not None and not self.done:
            self.done, self.source = True, None

    def begin(
        self,
        config: RuntimeConfig,
        record: dict[str, Any],
        fact: dict[str, Any] | None,
        text: str,
        at: float,
    ) -> None:
        title = prompt_words.bounded_title(
            config, text.strip(), harness_prompts.PROMPT_TITLE_CAP_CHARS, plain=True
        )
        if at != self.row.get("prompt_at") or title.strip() != self.row.get("title"):
            self.done = True
        elif fact is not None or record.get("type") == "response_item":
            self.done, self.source = True, fact
        else:
            self.mirror_at, self.words = at, _words(record)
            self.completed_mirror_ms = _completed_mirror_ms(record, self.row.get("sid"), at)
            self.mirror_ids = _identities(record, "id", "item_id", "message_id")
            self.claimed_turn = _identities(record, "turn_id")
            self.turn_ids = self.claimed_turn.copy()
            self.done = self.words is None or len(self.turn_ids) > 1 or len(self.mirror_ids) > 1

    def visit(
        self,
        config: RuntimeConfig,
        record: dict[str, Any],
        fact: dict[str, Any] | None,
        at: float,
    ) -> None:
        if self.mirror_at is None:
            kind, text, _ = codex_transcripts._codex_scan_record(record)  # noqa: SLF001 - same displayed prompt
            if (
                kind == "prompt"
                and text.strip()
                and not harness_prompts.injected_prompt(text, "codex")
            ):
                self.begin(config, record, fact, text, at)
            return
        self.pair(record, fact, at)

    def matches_captured_turn(self, record: dict[str, Any], ids: set[str], at: float) -> bool:
        # Codex 0.172.0 gives a user mirror its own item ID, so only the turn ID ties it to
        # the native message, which carries that ID nested rather than at the top level.
        # The item's own completion time rules out a delayed completion restamped later.
        # Whole-second task times cannot supply this proof.
        mirror_ms, native_ms = self.completed_mirror_ms, _whole_ms(at)
        if (
            mirror_ms is None
            or native_ms is None
            or not 0 <= mirror_ms - native_ms <= _MIRROR_LAG_MS
            or len(self.claimed_turn) != 1
        ):
            return False
        (turn,) = self.claimed_turn
        payload = records.as_dict(record.get("payload"))
        passthrough = records.as_dict(payload.get("internal_chat_message_metadata_passthrough"))
        retained = records.as_dict(records.as_dict(record.get("metadata")).get("retained_source"))
        nested = (passthrough.get("turn_id"), records.as_dict(retained.get("id")).get("turn_id"))
        message_id = payload.get("id")
        return (
            isinstance(message_id, str)
            and ids == {message_id}
            and turn in nested
            and all(value is None or value == turn for value in nested)
        )

    def pair(self, record: dict[str, Any], fact: dict[str, Any] | None, at: float) -> None:
        outer = record.get("type")
        payload = records.as_dict(record.get("payload"))
        kind = payload.get("type")
        item = records.as_dict(payload.get("item")).get("type")
        turns = _identities(record, "turn_id")
        self.turn_ids.update(turns)
        if len(self.turn_ids) > 1:
            self.gap()
            return
        if (
            self.pending_native is not None
            and (outer == "turn_context" or kind == "task_started")
            and turns
            and turns == self.claimed_turn
        ):
            self.source = self.pending_native
        if kind in _TURN_BOUNDARIES or outer == "compacted" or item == "ContextCompaction":
            self.done = True
            return
        user_record = (
            outer == "response_item" and kind == "message" and payload.get("role") == "user"
        ) or (outer == "event_msg" and (kind == "user_message" or item == "UserMessage"))
        if not user_record:
            return
        same = _words(record) == self.words
        if self.pending_native is not None:
            if same:
                self.gap()
            return
        ids = _identities(record, "id", "item_id", "message_id")
        shared_item_id = self.mirror_ids.issubset(ids)
        if (
            fact is None
            or not same
            or self.mirror_at is None
            or not 0 < at <= self.mirror_at
            or len(ids) > 1
            or not (shared_item_id or self.matches_captured_turn(record, ids, at))
        ):
            self.gap()
            return
        self.pending_native = fact
        self.paired_by_turn = not shared_item_id
        if self.claimed_turn.issubset(turns):
            self.source = fact


@dataclass
class _Audit:
    config: RuntimeConfig
    sid: str
    times: set[float]
    latest: _Latest | None
    task_starts: int = 0
    counts: Counter[SourceKey] = field(default_factory=Counter)
    skipped: set[float] = field(default_factory=set)
    digests: dict[SourceKey, str] = field(default_factory=dict)
    needs_words: set[SourceKey] = field(default_factory=set)
    words: dict[SourceKey, str] = field(default_factory=dict)
    review_key: SourceKey | None = None
    review_words: transcript_words.DirectionText | None = None

    def visit(self, raw: bytes) -> None:  # noqa: C901 - audit turn and fact identities in one scan
        latest = self.latest
        if (
            (latest is None or latest.done)
            and b"response_item" not in raw
            and b"\\u" not in raw
            and (latest is None or not latest.paired_by_turn or b"task_started" not in raw)
        ):
            return
        try:
            record = records.as_dict(json.loads(raw))
        except (ValueError, RecursionError):
            if latest is not None:
                latest.gap()
            return
        payload = records.as_dict(record.get("payload"))
        # The nearest boundary closes the prompt search. The rest of the bounded read can
        # still show that an older task used the same turn ID.
        if (
            latest is not None
            and latest.paired_by_turn
            and record.get("type") == "event_msg"
            and payload.get("type") == "task_started"
            and latest.claimed_turn.issubset(_identities(record, "turn_id"))
        ):
            self.task_starts += 1
        at = records.parse_ts(record.get("timestamp") or "") or 0
        fact = None
        if (
            (at in self.times or (latest is not None and not latest.done))
            and record.get("type") == "response_item"
            and payload.get("type") == "message"
            and payload.get("role") == "user"
        ):
            fact = transcript_words._ordinary_word_fact(  # noqa: SLF001 - preserve frozen identity
                self.config, record, "codex", self.sid
            )
            if fact is not None and (ref := codex_holds.fact_reference(fact, self.sid)):
                key = _key(ref)
                digest = hashlib.sha256(raw.rstrip(b"\r")).hexdigest()
                fact["request_source_digest"] = digest
                self.counts[key] += 1
                self.digests[key] = digest
                if key == self.review_key:
                    self.review_words = transcript_words._direction_words(  # noqa: SLF001
                        self.config, record, "codex"
                    )
                if key in self.needs_words and not self.words.get(key):
                    excerpt = transcript_words._direction_words(  # noqa: SLF001 - same picker admission
                        self.config, record, "codex"
                    )
                    # As `transcript_words._unfinished_goal_words` leaves them for the goal menu.
                    self.words[key] = rows._base_text(  # noqa: SLF001
                        " ".join(prose._base_prose(excerpt.text).split()),  # noqa: SLF001
                        self.config.annotation_goal_cap_chars,
                    )
        if latest is not None and not latest.done:
            latest.visit(self.config, record, fact, at)
            if latest.source is not None:
                self.times.add(latest.source["at"])

    def skip(self, chunks: Iterable[bytes]) -> None:
        outer, inner, may_bound_pair = _skipped_envelope(chunks)
        response = outer.get("type") == "response_item"
        if (
            response
            and inner.get("type") == "message"
            and inner.get("role") == "user"
            and (at := records.parse_ts(outer.get("timestamp", ""))) is not None
        ):
            self.skipped.add(at)
        latest = self.latest
        if latest is None or latest.mirror_at is None:
            return
        # A tool result behind an intact pair supplies neither a second native message
        # nor a turn boundary. Unknown skipped records still break the pairing proof.
        if not (
            latest.source is not None
            and response
            and inner.get("type") == "function_call_output"
            and not may_bound_pair
        ):
            latest.gap()

    def ambiguous(self, key: SourceKey) -> bool:
        return self.counts[key] > 1 or key[1] in self.skipped


def _scan(path: str, audit: _Audit, stamp: tuple[int, int, int, int]) -> bool:
    config = audit.config
    deadline = time.monotonic() + config.direction_scan_max_seconds
    tail = record_pages.scan_source(
        config,
        path,
        audit.visit,
        max_bytes=config.direction_scan_max_bytes,
        deadline=deadline,
        expected_stamp=stamp,
        visit_skipped=audit.skip,
        complete_lines=audit.review_key is None,
    )
    if tail.state != "ok":
        return False
    if not tail.reached_start and audit.times:
        if audit.latest is not None and not audit.latest.done:
            audit.latest.done = True
            audit.latest.source = None
        opening = record_pages.scan_source(
            config,
            path,
            audit.visit,
            max_bytes=transcript_words.SEMANTIC_BACKFILL_MAX_BYTES,
            deadline=deadline,
            end=min(transcript_words.SEMANTIC_BACKFILL_MAX_BYTES - 1, tail.start),
            expected_stamp=stamp,
            visit_skipped=audit.skip,
            complete_lines=True,
        )
        if opening.state != "ok":
            return False
    return True


def prompt_facts(
    config: RuntimeConfig,
    state: RuntimeState,
    path: str,
    sid: str,
    coverage: dict[str, Any] | None = None,
    *,
    review: codex_holds.NativeReference | None = None,
) -> list[dict[str, Any]]:
    measured: dict[str, Any] = coverage if coverage is not None else {}
    facts = transcript_words.transcript_user_facts(
        config, state, path, "codex", sid, goal_choices=True, coverage=measured
    )
    if review is not None:
        facts = [fact for fact in facts if codex_holds.fact_reference(fact, sid) == review]
    elif measured.get("bound") is None and all(fact.get("request_source_digest") for fact in facts):
        return [fact for fact in facts if fact.get(record_text.READER_WORDS_FIELD)]
    checked = _checked(config, path, sid, facts, _key(review) if review is not None else None)
    if checked is None:
        measured.update(state="unavailable", bound=None)
        return []
    verified, ambiguous = checked
    if coverage is not None and ambiguous:
        measured["ambiguous_facts"] = ambiguous
    return verified


def _checked(
    config: RuntimeConfig,
    path: str,
    sid: str,
    facts: Sequence[dict[str, Any]],
    review_key: SourceKey | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]] | None:
    """Keep independently verified choices, even when another identity collided."""
    if not facts:
        return [], []
    stamp = transcript_words.transcript_stamp(path)
    if stamp is None or any(fact.get("request_source_stamp") != stamp for fact in facts):
        return None
    audit = _Audit(config, sid, {fact["at"] for fact in facts}, None, review_key=review_key)
    audit.needs_words = {
        _key(ref)
        for fact in facts
        if not fact.get(record_text.READER_WORDS_FIELD)
        and (ref := codex_holds.fact_reference(fact, sid)) is not None
    }
    if not _scan(path, audit, stamp):
        return None
    ambiguous = []
    verified = []
    for fact in facts:
        ref = codex_holds.fact_reference(fact, sid)
        if ref is None:
            continue
        key = _key(ref)
        if audit.ambiguous(key):
            words = fact.get(record_text.READER_WORDS_FIELD) or audit.words.get(key)
            if words:
                ambiguous.append({**fact, record_text.READER_WORDS_FIELD: words})
        elif audit.counts[key] == 1 and fact.get(record_text.READER_WORDS_FIELD):
            digest = audit.digests[key]
            if fact.get("request_source_digest") in {"", digest}:
                verified.append(
                    {
                        **fact,
                        "request_source_digest": digest,
                        **(
                            {"direction_review_words": audit.review_words}
                            if key == audit.review_key
                            else {}
                        ),
                    }
                )
    return verified, ambiguous


def latest(
    config: RuntimeConfig, path: str, sid: str, row: Mapping[str, Any]
) -> dict[str, Any] | None:
    """Proof for the exact title a Save names, resolved while the writer holds its lock."""
    stamp = transcript_words.transcript_stamp(path)
    if stamp is None:
        return None
    selected = _Latest(row)
    audit = _Audit(config, sid, set(), selected)
    if not _scan(path, audit, stamp) or selected.source is None or audit.task_starts > 1:
        return None
    ref = codex_holds.fact_reference(selected.source, sid)
    if ref is None or audit.ambiguous(_key(ref)):
        return None
    return selected.source
