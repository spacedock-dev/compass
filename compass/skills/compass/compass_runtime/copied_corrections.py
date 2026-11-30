"""Copied corrections: a correction the reader copied, recognised when it comes back.

Item 9 of
[DEC-24](docs/design-reading-a-session.md#dec-24-your-intent-is-a-drafted-goal-and-a-checklist-and-a-correction-is-yours-to-copy)
(DRC-4678). `POST /api/correction/copied` records the digest of the exact text the reader
copied and where the session's transcript ended at that moment; a later Claude Code user message,
written past that point, whose raw text has the same digest is Compass's words, `derived`, for
adoption, rule 7 and the later-direction floor alike. Only digests, positions and fact ids are
stored, never the text.

The digest is computed here by re-reading the transcript from where the copy was made, rather
than inside the collector: the collector's module is frozen with the abstention qualification
(`scripts/mark_abstention.py`, `_PARSER_FILES`), and this read runs only for a session that holds
a copy. Once a message is recognised its fact id is written to the store and published from there,
so what the tail no longer holds stays recognised.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import threading
from typing import TYPE_CHECKING, Any, NamedTuple, NotRequired, TypedDict

from compass_runtime.config import (
    remove_state_file,
)

from . import io as runtime_io
from . import observer, project_context, reading, records, transcripts
from . import state as runtime_state

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from typing import BinaryIO

    from .config import RuntimeConfig
    from .state import RuntimeState

SCHEMA_VERSION = 1

# The most a correction may hold, which is the most item 7 of that ruling lets the box compose:
# its lines' own 2,000, and since the owner's ruling of 2026-10-20 room for eight explanations (the
# goal, six outcome lines and a contradicted claim) of 277 each, the label's 36 and a stored
# detail's 240 and its "…", and since the owner's second ruling of that day room for seven quotes
# of the agent's own words (the goal and six outcome lines) of 132 each. The lines' 2,000 became
# 2,760 when the goal's cap rose to 1,000 (owner, 2026-10-27), then 6,560, re-measured when the
# lines rose to 800 (owner, 2026-11-12; `correction.LINES_CAP_CHARS` has the measurement):
# 6,560 + 8 * 277 + 7 * 132 = 9,700.
# `correction.py` holds the parts and `test_correction` the sum.
CORRECTION_CAP_CHARS = 9700
# The owner's bound, 2026-09-28: eight per session, the oldest dropped. It counts copies still
# waiting for their message; a recognised message moves to `matches` and leaves this count.
COPIES_PER_SESSION = 8
# Recognised messages kept per session, the oldest dropped, and apart from the waiting copies so a
# ninth copy (or a probe) cannot un-mark one.
MATCHES_PER_SESSION = 32
# How much of a message is read to digest it. A tab stored as four spaces makes the stored text
# longer than what was copied, so four times the cap covers any correction the route accepts; a
# message that reaches this is longer than any of them and is never digested, so a correction
# cannot match the opening of a longer message the reader wrote.
_MESSAGE_READ_CAP = 4 * CORRECTION_CAP_CHARS + 1
# The newest bytes of a transcript read for a match: the bound the semantic history store's
# backfill reads a source to, so a message that store publishes is one this can recognise.
_OPENING_SCAN_CAP_BYTES = project_context.SEMANTIC_BACKFILL_MAX_BYTES
# Holds the full ledger at the session, waiting-copy and recognised-match bounds, with space
# for the boundary proof and future fields. The full-bound store test measures that headroom.
_READ_CAP_BYTES = 3 << 20
_PREFIX_CHUNK_BYTES = 1 << 20
_KEY_CAP_CHARS = 64
# The copy route's own body bound, derived so no correction the box composes is refused for its
# bytes (review, 2026-10-20): the shared 12,288 refused 4,216 CJK characters, the page still said
# Copied, and the paste then counted as the reader's words. Twelve bytes a character is the widest
# any JSON encoding spells one code point (an escaped surrogate pair), for the text and for both
# identity fields at the widest this store keeps them, with room for the object around them:
# 12 * (9,700 + 2 * 64) + 256 = 118,192 bytes.
COPY_BODY_CAP_BYTES = 12 * (CORRECTION_CAP_CHARS + 2 * _KEY_CAP_CHARS) + 256
_LOCK_WAIT_SECONDS = 10.0
# Only Claude Code's messages are read for a digest, which is what item 9 rules.
HARNESSES = frozenset({"claude"})

OUTCOME_STORED = "stored"
OUTCOME_UNCHANGED = "unchanged"
OUTCOME_REFUSED = "refused"
OUTCOME_UNWRITABLE = "unwritable"

_WRITE_LOCK = threading.Lock()
_DIGEST = re.compile(r"[0-9a-f]{64}")
_FACT_ID = re.compile(r"fact:[0-9a-f]{16}")


class Boundary(TypedDict):
    device: int
    end: int
    prefix: str


class Position(NamedTuple):
    ino: int
    boundary: Boundary
    last_user: tuple[int, str] | None


class Copy(TypedDict):
    """A copy still waiting for its message: the digest, when, and where the transcript ended."""

    digest: str
    copied_at: float
    ino: int
    offset: int
    # The same text with every run of whitespace folded to one space, so a paste whose only edit
    # was whitespace still comes back as the correction (DRC-4920). Absent on a copy stored before
    # it existed, which keeps matching on `digest` alone.
    folded: NotRequired[str]
    boundary: NotRequired[Boundary]
    last_user: NotRequired[tuple[int, str] | None]


class Match(TypedDict):
    """A message recognised as a copy, kept once found: `at` is the message's own time."""

    fact_id: str
    at: float
    copied_at: float


class Held(NamedTuple):
    copies: tuple[Copy, ...]
    matches: tuple[Match, ...]


class _Message(NamedTuple):
    position: int
    fact_id: str
    at: float
    digest: str | None
    folded: str | None
    # What the row's `instruction` and `first_prompt` would carry for this message, each built
    # as its producer builds it, so the row's field can be placed on the message it quotes.
    line: str
    first: str


def normalise(text: str) -> str:
    """The owner's rule, 2026-09-28, applied to both sides.

    Measured on Claude Code 2.1.283 (paste4678): at paste time CRLF and CR become LF and a tab
    becomes exactly four spaces, and a short paste loses its trailing whitespace on submit while
    a long one keeps it. Trimming both ends makes the two agree; nothing else is folded, so any
    edit is a different digest.
    """
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ").strip()


def digest(text: str) -> str:
    return hashlib.sha256(normalise(text).encode("utf-8", "surrogatepass")).hexdigest()


def folded_digest(text: str) -> str:
    """`digest` after every run of whitespace, inside a line as well as at its ends, is one space.

    A second, looser reading beside the exact one (DRC-4920): the owner's 2026-09-28 normalisation
    stays what `digest` computes, and is what a pasted correction matches first. This one only
    forgives the reader reflowing lines or widening a gap; a changed word, or a space inside a
    word, is still a different text.
    """
    return hashlib.sha256(" ".join(text.split()).encode("utf-8", "surrogatepass")).hexdigest()


def store_path(config: RuntimeConfig) -> str:
    """Beside the annotation store, and not per port, for `annotations.store_path`'s reason."""
    return os.path.join(config.state_home, "compass-copied-corrections.json")


def _lock_path(config: RuntimeConfig) -> str:
    return f"{store_path(config)}.lock"


def _key(harness: Any, sid: Any) -> tuple[str, str]:
    return (
        records.safe_text(harness, _KEY_CAP_CHARS).strip(),
        records.safe_text(sid, _KEY_CAP_CHARS).strip(),
    )


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _source_digest(value: Any) -> str:
    return value if isinstance(value, str) and _DIGEST.fullmatch(value) else ""


def _boundary(value: Any) -> Boundary | None:
    if not isinstance(value, dict):
        return None
    device, end = _count(value.get("device")), _count(value.get("end"))
    prefix = _source_digest(value.get("prefix"))
    if device is None or end is None or not prefix:
        return None
    return {"device": device, "end": end, "prefix": prefix}


def _copy(value: Any) -> Copy | None:
    if not isinstance(value, dict):
        return None
    found = value.get("digest")
    moment = reading.valid_prompt_time(value.get("copied_at"))
    ino, offset = _count(value.get("ino")), _count(value.get("offset"))
    if not isinstance(found, str) or not _DIGEST.fullmatch(found):
        return None
    if moment is None or ino is None or offset is None:
        return None
    copy: Copy = {"digest": found, "copied_at": moment, "ino": ino, "offset": offset}
    folded = value.get("folded")
    if isinstance(folded, str) and _DIGEST.fullmatch(folded):
        copy["folded"] = folded
    boundary = _boundary(value.get("boundary"))
    last = value.get("last_user")
    if boundary is not None and boundary["end"] == offset and "last_user" in value:
        if last is None:
            copy["last_user"] = None
        elif isinstance(last, list) and len(last) == 2:
            at, source = _count(last[0]), _source_digest(last[1])
            if at is not None and at < offset and source:
                copy["last_user"] = (at, source)
        if "last_user" in copy:
            copy["boundary"] = boundary
    return copy


def _match(value: Any) -> Match | None:
    if not isinstance(value, dict):
        return None
    fact_id = value.get("fact_id")
    at = reading.valid_prompt_time(value.get("at"))
    copied_at = reading.valid_prompt_time(value.get("copied_at"))
    if not isinstance(fact_id, str) or not _FACT_ID.fullmatch(fact_id):
        return None
    if at is None or copied_at is None:
        return None
    return {"fact_id": fact_id, "at": at, "copied_at": copied_at}


def _held(copies: Iterable[Copy], matches: Iterable[Match]) -> Held:
    """Each list in recording order, bounded, the oldest dropped; a fact id kept once."""
    ordered = sorted(copies, key=lambda copy: copy["copied_at"])
    unique: dict[str, Match] = {}
    for match in sorted(matches, key=lambda match: match["copied_at"]):
        unique.setdefault(match["fact_id"], match)
    return Held(
        tuple(ordered[-COPIES_PER_SESSION:]),
        tuple(list(unique.values())[-MATCHES_PER_SESSION:]),
    )


def _read(config: RuntimeConfig) -> dict[tuple[str, str], Held] | None:
    """None means the ledger could not be read. A missing ledger is an empty one."""
    try:
        with os.fdopen(
            runtime_io.open_regular(store_path(config), root=str(config.state_home)), "rb"
        ) as handle:
            raw = handle.read(_READ_CAP_BYTES + 1)
    except FileNotFoundError:
        return {}
    except OSError:
        return None
    if len(raw) > _READ_CAP_BYTES:
        return None
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    return _decode_ledger(data)


def _decode_ledger(data: Any) -> dict[tuple[str, str], Held] | None:
    if (
        not isinstance(data, dict)
        or data.get("v") != SCHEMA_VERSION
        or not isinstance(entries := data.get("entries"), list)
    ):
        return None
    held: dict[tuple[str, str], Held] = {}
    for value in entries:
        if not isinstance(value, dict):
            return None
        key = _key(value.get("harness"), value.get("sid"))
        raw_copies, raw_matches = value.get("copies"), value.get("matches")
        if not all(key) or not isinstance(raw_copies, list) or not isinstance(raw_matches, list):
            return None
        copies = [_copy(item) for item in raw_copies]
        matches = [_match(item) for item in raw_matches]
        if None in copies or None in matches or key in held:
            return None
        found = _held(
            (copy for copy in copies if copy is not None), (m for m in matches if m is not None)
        )
        held[key] = found
    return {key: entry for key, entry in held.items() if entry.copies or entry.matches}


def load(config: RuntimeConfig) -> dict[tuple[str, str], Held] | None:
    """The ledger, empty under `--no-annotations`, or None if unavailable."""
    return _read(config) if config.annotations_enabled else {}


def _recency(held: Held) -> float:
    return max(entry["copied_at"] for entry in (*held.copies, *held.matches))


def _bounded(held: dict[tuple[str, str], Held], limit: int) -> dict[tuple[str, str], Held]:
    """The `limit` sessions copied from most recently."""
    ordered = sorted(held.items(), key=lambda item: _recency(item[1]))
    return dict(ordered[-limit:]) if limit > 0 else {}


def _stamp(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _still_current(handle: BinaryIO, path: str, before: os.stat_result) -> bool:
    return _stamp(before) == _stamp(os.fstat(handle.fileno())) == _stamp(os.stat(path))


def _prefixes(handle: BinaryIO, ends: Iterable[int], extent: int) -> dict[int, str]:
    """Hash requested prefixes in one pass without loading them into memory."""
    result: dict[int, str] = {}
    proof = hashlib.sha256()
    handle.seek(0)
    for end in sorted(set(ends)):
        if end > extent:
            break
        while (left := end - handle.tell()) > 0:
            chunk = handle.read(min(left, _PREFIX_CHUNK_BYTES))
            if not chunk:
                return result
            proof.update(chunk)
        result[end] = proof.hexdigest()
    return result


def _claude_user_record(raw: bytes) -> bool:
    if not project_context._could_be_instruction(raw, "claude"):  # noqa: SLF001
        return False
    try:
        return observer.reader_record_candidate(json.loads(raw))
    except (ValueError, RecursionError):
        return False


def transcript_position(
    config: RuntimeConfig, state: RuntimeState, harness: str, sid: str
) -> Position | None:
    if harness not in HARNESSES:
        return None
    path = observer.resolve_transcript(config, state, harness, sid)
    if not path:
        return None
    try:
        with os.fdopen(runtime_io.open_harness(path), "rb") as handle:
            info = os.fstat(handle.fileno())
            proof = hashlib.sha256()
            last_user = None
            while (position := handle.tell()) < info.st_size:
                raw = handle.readline(info.st_size - position)
                if not raw:
                    return None
                proof.update(raw)
                if raw.endswith(b"\n") and _claude_user_record(raw):
                    last_user = (position, hashlib.sha256(raw).hexdigest())
            boundary: Boundary = {
                "device": info.st_dev,
                "end": info.st_size,
                "prefix": proof.hexdigest(),
            }
            # An append during the press is fine if the bytes at the original end still agree.
            if not _still_current(handle, path, info):
                after = os.stat(path)
                prefixes = _prefixes(handle, [info.st_size], after.st_size)
                if (
                    (info.st_dev, info.st_ino) != (after.st_dev, after.st_ino)
                    or after.st_size <= info.st_size
                    or prefixes.get(info.st_size) != boundary["prefix"]
                    or not _still_current(handle, path, after)
                ):
                    return None
            return Position(info.st_ino, boundary, last_user)
    except OSError:
        return None


def _locked_update(config: RuntimeConfig, change: Any, diagnostic_sink: Any) -> str:
    """Apply `change` to the store under both locks and write it; returns an outcome token.

    This process's threads first, then the OS lock another dashboard on this home takes, for the
    order `annotations._locked_store` gives. `change` returns the new store, or None to leave it.
    """
    if not _WRITE_LOCK.acquire(timeout=_LOCK_WAIT_SECONDS):
        return OUTCOME_UNWRITABLE
    try:
        try:
            runtime_io.ensure_owner_dir(str(config.state_home), root=str(config.state_home))
        except OSError:
            return OUTCOME_UNWRITABLE
        with runtime_io.held_file_lock(_lock_path(config), wait=_LOCK_WAIT_SECONDS) as held:
            if held not in (runtime_io.LOCK_HELD, runtime_io.LOCK_UNSUPPORTED):
                return OUTCOME_UNWRITABLE
            prior = _read(config)
            if prior is None:
                return OUTCOME_UNWRITABLE
            stored = change(prior)
            if stored is None:
                return OUTCOME_UNCHANGED
            return _write(config, _bounded(stored, config.annotation_max_sessions), diagnostic_sink)
    finally:
        _WRITE_LOCK.release()


def register(
    config: RuntimeConfig,
    harness: Any,
    sid: Any,
    text: Any,
    *,
    now: float,
    position: Position | None,
    diagnostic_sink: Any = print,
) -> str:
    """Record that this text was copied for this session. Returns an outcome token.

    `position` is where the session's transcript ended when the copy was made
    (`transcript_position`); only a message written past it can match, whatever its clock says.
    A digest still waiting for its message answers `unchanged` and keeps its first position, so
    a second registration cannot move where it matches from or earn a second match.
    """
    key = _key(harness, sid)
    moment = reading.valid_prompt_time(now)
    if (
        not config.annotations_enabled
        or key[0] not in HARNESSES
        or not key[1]
        or not isinstance(text, str)
        or len(text) > CORRECTION_CAP_CHARS
        or not normalise(text)
        or moment is None
        or position is None
    ):
        return OUTCOME_REFUSED
    copy: Copy = {
        "digest": digest(text),
        "copied_at": moment,
        "ino": position.ino,
        "offset": position.boundary["end"],
        "boundary": position.boundary,
        "last_user": position.last_user,
        "folded": folded_digest(text),
    }

    def change(stored: dict[tuple[str, str], Held]) -> dict[tuple[str, str], Held] | None:
        prior = stored.get(key, Held((), ()))
        waiting = tuple(held for held in prior.copies if "boundary" in held)
        if any(held["digest"] == copy["digest"] for held in waiting):
            return None
        stored[key] = _held((*waiting, copy), prior.matches)
        return stored

    return _locked_update(config, change, diagnostic_sink)


def _record(
    config: RuntimeConfig, key: tuple[str, str], spent: list[tuple[Copy, Match | None]]
) -> None:
    def change(stored: dict[tuple[str, str], Held]) -> dict[tuple[str, str], Held] | None:
        prior = stored.get(key)
        if prior is None:
            return None
        current = [(copy, match) for copy, match in spent if copy in prior.copies]
        if not current:
            return None
        updated = _after_spent(prior, current)
        if updated.copies or updated.matches:
            stored[key] = updated
        else:
            del stored[key]
        return stored

    _locked_update(config, change, lambda _message: None)


def _after_spent(held: Held, spent: Iterable[tuple[Copy, Match | None]]) -> Held:
    spent = tuple(spent)
    return _held(
        (copy for copy in held.copies if all(copy != used for used, _ in spent)),
        (*held.matches, *(match for _, match in spent if match is not None)),
    )


def _write(
    config: RuntimeConfig,
    held: dict[tuple[str, str], Held],
    diagnostic_sink: Any,
) -> str:
    payload = {
        "v": SCHEMA_VERSION,
        "entries": [
            {
                "harness": harness,
                "sid": sid,
                "copies": [dict(copy) for copy in entry.copies],
                "matches": [dict(match) for match in entry.matches],
            }
            for (harness, sid), entry in held.items()
        ],
    }
    try:
        target = store_path(config)
        runtime_io.atomic_write_owner_only(target, json.dumps(payload), root=str(config.state_home))
    except (OSError, ValueError):
        runtime_io.diag(
            f"Compass: could not write the copied-correction store "
            f"{runtime_io.value(store_path(config))}",
            diagnostic_sink,
        )
        return OUTCOME_UNWRITABLE
    return OUTCOME_STORED


def forget(config: RuntimeConfig) -> bool:
    """Delete the store, reporting whether there was one. Independent of the flag, for
    `history.forget`'s reason."""
    return remove_state_file(store_path(config))


def _scan(
    config: RuntimeConfig, source: str | BinaryIO, sid: str, start: int, end: int
) -> tuple[list[_Message], int]:
    """Each user message whose complete record begins in `[start, end)`, and the scan end.

    The fact id is recomputed exactly as `project_context.direction_text` recomputes it. The
    digest is taken from the record's raw content, before the redaction and the clipping every
    published copy of it goes through, and is None for a message too long to be any correction.
    A record `start` falls inside was being written before it, so it is skipped; a last line with
    no newline is still being written, so the scan stops before it and reads it next time.
    """
    out: list[_Message] = []
    # The collector's own spelling, frozen.
    steer = project_context._SEMANTIC_FACT_TYPES["steer"]  # noqa: SLF001
    opened = (
        os.fdopen(runtime_io.open_harness(source), "rb")
        if isinstance(source, str)
        else contextlib.nullcontext(source)
    )
    with opened as handle:
        position = start
        if start > 0:
            handle.seek(start - 1)
            if handle.read(1) != b"\n":
                position += len(handle.readline(max(0, end - start)))
        handle.seek(position)
        while position < end:
            raw = handle.readline(end - position)
            if not raw.endswith(b"\n"):
                break
            here, position = position, position + len(raw)
            if not raw.lstrip().startswith(b"{") or not project_context._could_be_instruction(  # noqa: SLF001
                raw, "claude"
            ):
                continue
            try:
                record = json.loads(raw)
            except (ValueError, RecursionError):
                continue
            event = project_context._instruction_event(config, record, "claude", sid)  # noqa: SLF001
            if event is None:
                continue
            fact = project_context._semantic_fact_from_event(event, "steer", steer, "")  # noqa: SLF001
            text = records.extract_text(
                records.message_dict(record).get("content"), cap=_MESSAGE_READ_CAP
            )
            whole = len(text) < _MESSAGE_READ_CAP
            # What was copied is the correction, and Claude Code wraps a paste in its own tags
            # (DRC-4920), so the digest reads the words between them.
            pasted = records.strip_paste_wrapper(text)
            cap = records.INSTRUCTION_CAP_CHARS
            # `claude_data.latest_instruction`'s line, and `transcripts.first_prompt`'s.
            line = records.instruction_line(
                "asked", transcripts.prompt_title(config, text.strip(), cap), 1.0
            )
            first = transcripts.prompt_title(config, text, cap)
            out.append(
                _Message(
                    here,
                    str(fact["fact_id"]),
                    float(event["at"]),
                    digest(pasted) if whole else None,
                    folded_digest(pasted) if whole else None,
                    str(line["text"]) if line else "",
                    records.safe_text(first, cap + 1) if first else "",
                )
            )
    return out, position


def _messages(
    config: RuntimeConfig, handle: BinaryIO, sid: str, start: int, size: int
) -> list[_Message]:
    tail = max(start, size - config.direction_scan_max_bytes)
    opening_end = min(tail, _OPENING_SCAN_CAP_BYTES)
    opening = (
        _scan(config, handle, sid, start, min(size, _OPENING_SCAN_CAP_BYTES))[0]
        if start < opening_end
        else []
    )
    found = sorted(
        [*opening, *_scan(config, handle, sid, tail, size)[0]], key=lambda message: message.position
    )
    # The evidence source keeps the first occurrence of each fact id.
    unique: dict[str, _Message] = {}
    for message in found:
        unique.setdefault(message.fact_id, message)
    return list(unique.values())


def _same(message: _Message, copy: Copy) -> bool:
    """Whether this message is the copied text: exactly, or with only its whitespace reflowed."""
    if message.digest is None:
        return False
    folded = copy.get("folded")
    return message.digest == copy["digest"] or (folded is not None and message.folded == folded)


def _same_file(copy: Copy, info: os.stat_result) -> bool:
    boundary = copy.get("boundary")
    return bool(boundary and copy["ino"] == info.st_ino and boundary["device"] == info.st_dev)


def _copy_proof(
    handle: BinaryIO, copy: Copy, info: os.stat_result, prefixes: dict[int, str]
) -> bool:
    if not _same_file(copy, info) or prefixes.get(copy["offset"]) != copy["boundary"]["prefix"]:
        return False
    anchor = copy["last_user"]
    if anchor is None:
        return True
    position, expected = anchor
    handle.seek(position)
    raw = handle.readline(copy["offset"] - position)
    return raw.endswith(b"\n") and hashlib.sha256(raw).hexdigest() == expected


def _recognise(
    config: RuntimeConfig, state: RuntimeState, key: tuple[str, str], held: Held
) -> tuple[tuple[Match, ...], list[_Message]]:
    harness, sid = key
    if harness not in HARNESSES:
        return (), []
    path = observer.resolve_transcript(config, state, harness, sid)
    if not path:
        return held.matches, []
    cache_key = f"claude-copy-proof:{sid}:{path}"
    try:
        with os.fdopen(runtime_io.open_harness(path), "rb") as handle:
            info = os.fstat(handle.fileno())
            stamp = _stamp(info)
            with state.cache_lock:
                cached = state.metadata_cache.get(cache_key)
            if cached is not None and cached["stamp"] == stamp and cached["held"] == held:
                messages = list(cached["messages"]) if _still_current(handle, path, info) else []
                return held.matches, messages
            prefixes = _prefixes(
                handle,
                (copy["offset"] for copy in held.copies if _same_file(copy, info)),
                info.st_size,
            )
            waiting = [copy for copy in held.copies if _copy_proof(handle, copy, info, prefixes)]
            start = min([max(0, info.st_size - config.tail_bytes), *(c["offset"] for c in waiting)])
            messages = _messages(config, handle, sid, start, info.st_size)
            if not _still_current(handle, path, info):
                return held.matches, []
    except OSError:
        return held.matches, []
    spent = _claude_candidates(held, waiting, messages)
    if spent:
        _record(config, key, spent)
    updated = _after_spent(held, spent)
    with state.cache_lock:
        runtime_state.bounded_put(
            state.metadata_cache,
            cache_key,
            {"stamp": stamp, "held": updated, "messages": tuple(messages)},
            limit=config.max_cache_entries,
        )
    return updated.matches, messages


def _claude_candidates(
    held: Held, waiting: list[Copy], messages: list[_Message]
) -> list[tuple[Copy, Match | None]]:
    taken = {match["fact_id"] for match in held.matches}
    spent: list[tuple[Copy, Match | None]] = [
        (copy, None) for copy in held.copies if copy not in waiting
    ]
    for copy in waiting:
        for message in messages:
            if (
                message.position >= copy["offset"]
                and _same(message, copy)
                and message.fact_id not in taken
            ):
                taken.add(message.fact_id)
                spent.append(
                    (
                        copy,
                        {
                            "fact_id": message.fact_id,
                            "at": message.at,
                            "copied_at": copy["copied_at"],
                        },
                    )
                )
                break
    return spent


def matched(
    config: RuntimeConfig,
    state: RuntimeState,
    harness: str,
    sid: str,
    held: Held | None = None,
) -> tuple[dict[str, Any], ...] | None:
    """The messages in this session recognised as a copied correction, oldest first.

    Each copy binds the first message written after it whose digest it holds, so a digest is used
    once and matches only past its copy, by position in the transcript rather than by clock. A
    message once recognised stays recognised, up to `MATCHES_PER_SESSION`.
    """
    key = _key(harness, sid)
    entry = held
    if entry is None:
        ledger = load(config)
        if ledger is None:
            return None if key[0] in HARNESSES else ()
        entry = ledger.get(key)
    if entry is None:
        return ()
    found, _ = _recognise(config, state, key, entry)
    return _published(found)


def _published(found: Iterable[Match]) -> tuple[dict[str, Any], ...]:
    return tuple(
        {"fact_id": match["fact_id"], "at": match["at"]}
        for match in sorted(found, key=lambda match: match["at"])
    )


def _quoted_as(
    row: Mapping[str, Any], found: Iterable[Match], messages: list[_Message]
) -> dict[str, list[str]]:
    """For each recognised fact id, which of the row's prompt fields quote it.

    Neither field carries a fact id, so each is placed on the message it quotes: the message with
    the field's time whose own rendering is the field's text, the newest for `instruction` and the
    first for `first_prompt`, as their producers choose. A field quotes a recognised message when
    that message's fact id is one, so a message the reader typed in the same second as a paste
    stays theirs. A field no read message renders to (its message older than what was read) falls
    back to its time, which withholds rather than adopts words not known to be the reader's.
    """
    instruction = records.as_dict(row.get("instruction"))
    fields: tuple[tuple[str, Any, Any, str, int], ...] = (
        ("instruction", instruction.get("text"), instruction.get("at"), "line", -1),
        ("first_prompt", row.get("first_prompt"), row.get("first_prompt_at"), "first", 0),
    )
    recognised = {match["fact_id"]: match["at"] for match in found}
    quoted: dict[str, list[str]] = {fact_id: [] for fact_id in recognised}
    for field, text, raw_at, rendering, pick in fields:
        at = reading.valid_prompt_time(raw_at)
        if at is None or not isinstance(text, str) or not text:
            continue
        same = [m for m in messages if m.at == at and getattr(m, rendering) == text]
        if same:
            ids = [same[pick].fact_id]
        else:
            ids = [fact_id for fact_id, moment in recognised.items() if moment == at]
        for fact_id in ids:
            if fact_id in quoted:
                quoted[fact_id].append(field)
    return quoted


def attach(config: RuntimeConfig, state: RuntimeState, rows: Iterable[dict[str, Any]]) -> None:
    """Put each session's recognised messages on its row, or None when unavailable.

    Each entry is `{"fact_id", "at", "quoted_as"}`, the last naming the row's prompt fields that
    quote it (`reading.QUOTED_AS`).
    """
    held = load(config)
    for row in rows:
        key = _key(row.get("harness"), row.get("sid"))
        if held is None and key[0] in HARNESSES:
            row[reading.COPIED_PROMPTS] = None
            continue
        entry = held.get(key) if held is not None else None
        found, messages = _recognise(config, state, key, entry) if entry else ((), [])
        quoted = _quoted_as(row, found, messages) if found else {}
        row[reading.COPIED_PROMPTS] = [
            {**item, reading.QUOTED_AS: quoted.get(item["fact_id"], [])}
            for item in _published(found)
        ]


def mark(context: Mapping[str, Any], rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """The project context with each recognised user message marked `copied`.

    A copy of each marked fact, never the fact itself, so a cached context another caller holds
    is not changed under it.
    """
    wanted = {
        _key(row.get("harness"), row.get("sid")): {
            str(entry.get("fact_id"))
            for entry in row.get(reading.COPIED_PROMPTS) or ()
            if isinstance(entry, dict)
        }
        for row in rows
        if row.get(reading.COPIED_PROMPTS)
    }
    raw = context.get("semantic")
    semantic: dict[str, Any] = raw if isinstance(raw, dict) else {}
    facts = semantic.get("facts")
    if not wanted or not isinstance(facts, list):
        return dict(context)

    def marked(fact: Any) -> Any:
        if not isinstance(fact, dict) or fact.get("type") != "user_message":
            return fact
        session = fact.get("source_session")
        if not isinstance(session, dict):
            return fact
        ids = wanted.get(_key(session.get("harness"), session.get("sid")), set())
        return {**fact, reading.COPIED_FLAG: True} if str(fact.get("fact_id")) in ids else fact

    return {**context, "semantic": {**semantic, "facts": [marked(fact) for fact in facts]}}
