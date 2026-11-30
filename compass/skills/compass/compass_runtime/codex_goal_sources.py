"""Native record checks for explicit Codex goal actions."""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from . import codex_holds, project_context, record_pages, records, transcripts

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from .config import RuntimeConfig
    from .state import RuntimeState

SourceKey = tuple[str, float]
_TURN_BOUNDARIES = frozenset(
    {"task_started", "task_complete", "turn_aborted", "compacted", "context_compacted"}
)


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


def _prompt_content(record: dict[str, Any]) -> Any:
    payload = records.as_dict(record.get("payload"))
    if record.get("type") == "response_item":
        return payload.get("content")
    if payload.get("type") == "user_message":
        return payload.get("message")
    return records.as_dict(payload.get("item")).get("content")


def _words(record: dict[str, Any]) -> tuple[str, bytes] | None:
    cap = project_context.PRESS_TEXT_MAX_CHARS
    text = records.extract_text(_prompt_content(record), cap=cap + 1)
    if len(text) > cap:
        return None
    words = " ".join(records.strip_prompt_wrappers(records.strip_paste_wrapper(text)).split())
    if not words:
        return None
    excerpt = project_context.READER_WORDS_CAP_CHARS
    # The suffix still distinguishes two messages that share the whole reader-facing excerpt.
    suffix = hashlib.sha256(words[excerpt:].encode("utf-8", "surrogatepass")).digest()
    return words[:excerpt], suffix


@dataclass
class _Latest:
    row: Mapping[str, Any]
    mirror_at: float | None = None
    mirror_ids: set[str] = field(default_factory=set)
    words: tuple[str, bytes] | None = None
    turn_ids: set[str] = field(default_factory=set)
    done: bool = False
    source: dict[str, Any] | None = None

    def begin(
        self,
        config: RuntimeConfig,
        record: dict[str, Any],
        fact: dict[str, Any] | None,
        text: str,
        at: float,
    ) -> None:
        title = transcripts.prompt_title(config, text.strip(), records.PROMPT_TITLE_CAP_CHARS)
        if at != self.row.get("prompt_at") or records.safe_text(
            title, records.PROMPT_TITLE_CAP_CHARS + 1
        ).strip() != self.row.get("title"):
            self.done = True
        elif fact is not None or record.get("type") == "response_item":
            self.done, self.source = True, fact
        else:
            self.mirror_at, self.words = at, _words(record)
            self.mirror_ids = _identities(record, "id", "item_id", "message_id")
            self.turn_ids = _identities(record, "turn_id")
            self.done = self.words is None or len(self.turn_ids) > 1 or len(self.mirror_ids) > 1

    def visit(
        self,
        config: RuntimeConfig,
        record: dict[str, Any],
        fact: dict[str, Any] | None,
        at: float,
    ) -> None:
        payload = records.as_dict(record.get("payload"))
        kind, text, _ = transcripts._codex_scan_record(record)  # noqa: SLF001 - same displayed prompt
        prompt = (
            kind == "prompt" and bool(text.strip()) and not records.injected_prompt(text, "codex")
        )
        if self.mirror_at is None:
            if prompt:
                self.begin(config, record, fact, text, at)
            return
        self.turn_ids.update(_identities(record, "turn_id"))
        if (
            kind in {"floor", "compaction"}
            or record.get("type") == "compacted"
            or payload.get("type") in _TURN_BOUNDARIES
            or len(self.turn_ids) > 1
        ):
            self.done = True
        elif prompt or records.as_dict(payload.get("item")).get("type") == "UserMessage":
            if not (
                0 < at <= self.mirror_at
                and len(self.mirror_ids | _identities(record, "id", "item_id", "message_id")) <= 1
                and (not prompt or _words(record) == self.words)
            ):
                self.done = True
            elif fact is not None:
                if self.source is None:
                    self.source = fact
                else:
                    self.done, self.source = True, None


@dataclass
class _Audit:
    config: RuntimeConfig
    sid: str
    times: set[float]
    latest: _Latest | None
    counts: Counter[SourceKey] = field(default_factory=Counter)
    skipped: set[float] = field(default_factory=set)
    digests: dict[SourceKey, str] = field(default_factory=dict)

    def visit(self, raw: bytes) -> None:
        latest = self.latest
        if (latest is None or latest.done) and b"response_item" not in raw:
            return
        try:
            record = records.as_dict(json.loads(raw))
        except (ValueError, RecursionError):
            if latest is not None and latest.mirror_at is not None:
                latest.done = True
            return
        payload = records.as_dict(record.get("payload"))
        at = records.parse_ts(record.get("timestamp") or "") or 0
        fact = None
        if (
            (at in self.times or (latest is not None and not latest.done))
            and record.get("type") == "response_item"
            and payload.get("type") == "message"
            and payload.get("role") == "user"
        ):
            fact = project_context._ordinary_word_fact(  # noqa: SLF001 - preserve frozen identity
                self.config, record, "codex", self.sid
            )
            if fact is not None and (ref := codex_holds.fact_reference(fact, self.sid)):
                key = _key(ref)
                digest = hashlib.sha256(raw.rstrip(b"\r")).hexdigest()
                fact["request_source_digest"] = digest
                self.counts[key] += 1
                self.digests[key] = digest
        if latest is not None and not latest.done:
            latest.visit(self.config, record, fact, at)
            if latest.source is not None:
                self.times.add(latest.source["at"])

    def skip(self, prefix: bytes) -> None:
        if self.latest is not None and self.latest.mirror_at is not None:
            # The line may hide a turn boundary even when its timestamp is unavailable.
            self.latest.done = True
        stamp = re.search(rb'"timestamp"\s*:\s*"([^"\\]{1,80})"', prefix)
        role = re.search(rb'"role"\s*:\s*"([a-z]+)"', prefix)
        if (
            stamp is not None
            and re.search(rb'"type"\s*:\s*"response_item"', prefix)
            and (role is None or role[1] == b"user")
            and (at := records.parse_ts(stamp[1].decode("ascii", "ignore"))) is not None
        ):
            self.skipped.add(at)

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
        complete_lines=True,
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
            max_bytes=project_context.SEMANTIC_BACKFILL_MAX_BYTES,
            deadline=deadline,
            end=min(project_context.SEMANTIC_BACKFILL_MAX_BYTES - 1, tail.start),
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
) -> list[dict[str, Any]]:
    measured: dict[str, Any] = coverage if coverage is not None else {}
    facts = project_context.transcript_user_facts(
        config, state, path, "codex", sid, goal_choices=True, coverage=measured
    )
    if measured.get("bound") is None and all(fact.get("request_source_digest") for fact in facts):
        return [fact for fact in facts if fact.get(project_context.READER_WORDS_FIELD)]
    checked = _checked(config, path, sid, facts)
    if checked is None:
        measured.update(state="unavailable", bound=None)
        return []
    verified, ambiguous = checked
    if ambiguous:
        measured["ambiguous"] = True
    return verified


def _checked(
    config: RuntimeConfig, path: str, sid: str, facts: Sequence[dict[str, Any]]
) -> tuple[list[dict[str, Any]], bool] | None:
    """Keep independently verified choices, even when another identity collided."""
    if not facts:
        return [], False
    stamp = project_context.transcript_stamp(path)
    if stamp is None or any(fact.get("request_source_stamp") != stamp for fact in facts):
        return None
    audit = _Audit(config, sid, {fact["at"] for fact in facts}, None)
    if not _scan(path, audit, stamp):
        return None
    ambiguous = False
    verified = []
    for fact in facts:
        ref = codex_holds.fact_reference(fact, sid)
        if ref is None:
            continue
        key = _key(ref)
        if audit.ambiguous(key):
            ambiguous = True
        elif audit.counts[key] == 1 and fact.get(project_context.READER_WORDS_FIELD):
            digest = audit.digests[key]
            if fact.get("request_source_digest") in {"", digest}:
                verified.append({**fact, "request_source_digest": digest})
    return verified, ambiguous


def latest(
    config: RuntimeConfig, path: str, sid: str, row: Mapping[str, Any]
) -> dict[str, Any] | None:
    """Proof for the exact title a Save names, resolved while the writer holds its lock."""
    stamp = project_context.transcript_stamp(path)
    if stamp is None:
        return None
    selected = _Latest(row)
    audit = _Audit(config, sid, set(), selected)
    if not _scan(path, audit, stamp) or selected.source is None:
        return None
    ref = codex_holds.fact_reference(selected.source, sid)
    if ref is None or audit.ambiguous(_key(ref)):
        return None
    return selected.source
