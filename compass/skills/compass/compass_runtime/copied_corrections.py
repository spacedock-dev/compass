"""Copied corrections: a correction the reader copied, recognised when it comes back.

Item 9 of
[DEC-24](docs/design-reading-a-session.md#dec-24-your-intent-is-a-drafted-goal-and-a-checklist-and-a-correction-is-yours-to-copy)
binds a copy to the transcript prefix at the press. Claude Code can match a later paste,
including whitespace reflow. Codex checks just the next user message for an exact paste.
The native fact ID carries that decision to reading, adoption and Activity. Only digests,
positions and fact IDs are stored.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from contextlib import suppress
from enum import StrEnum
from typing import TYPE_CHECKING, Any, NamedTuple, NotRequired, TypedDict

from compass_runtime.config import (
    remove_state_file,
)

from . import io as runtime_io
from . import observer, project_context, reading, records, transcripts
from . import state as runtime_state

if TYPE_CHECKING:
    from _hashlib import HASH
    from collections.abc import Callable, Iterable, Mapping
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
# Allow room for the shared prefix proof and each recognised Codex occurrence.
_READ_CAP_BYTES = 5 << 20
_KEY_CAP_CHARS = 64
# The copy route's own body bound, derived so no correction the box composes is refused for its
# bytes (review, 2026-10-20): the shared 12,288 refused 4,216 CJK characters, the page still said
# Copied, and the paste then counted as the reader's words. Twelve bytes a character is the widest
# any JSON encoding spells one code point (an escaped surrogate pair), for the text and for both
# identity fields at the widest this store keeps them, with room for the object around them:
# 12 * (9,700 + 2 * 64) + 256 = 118,192 bytes.
COPY_BODY_CAP_BYTES = 12 * (CORRECTION_CAP_CHARS + 2 * _KEY_CAP_CHARS) + 256
_LOCK_WAIT_SECONDS = 10.0
HARNESSES = frozenset({"claude", "codex"})

OUTCOME_STORED = "stored"
OUTCOME_UNCHANGED = "unchanged"
OUTCOME_REFUSED = "refused"
OUTCOME_UNWRITABLE = "unwritable"

FACT_PROVENANCE = "copy_provenance"
PROMPT_PROVENANCE = "prompt_provenance"
_PROMPT_FIELDS = ("title", "last_prompt", "first_prompt", "instruction")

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
    ino: NotRequired[int]
    boundary: NotRequired[Boundary]
    source: NotRequired[str]


class Held(NamedTuple):
    copies: tuple[Copy, ...]
    matches: tuple[Match, ...]


class Provenance(StrEnum):
    READER = "reader"
    COPY = "copy"
    UNRESOLVED = "unresolved"


class SourceVersion(NamedTuple):
    path: str
    stamp: tuple[int, int, int, int, int]


class _CodexProof(NamedTuple):
    version: SourceVersion | None = None
    matches: tuple[Match, ...] = ()
    ambiguous: frozenset[str] = frozenset()

    def fact(self, fact_id: str, source: str | None) -> Provenance:
        if self.version is None or fact_id in self.ambiguous:
            return Provenance.UNRESOLVED
        for match in self.matches:
            if match["fact_id"] == fact_id:
                return (
                    Provenance.COPY
                    if not source or source == match.get("source")
                    else Provenance.UNRESOLVED
                )
        return Provenance.READER

    def published_matches(self) -> tuple[Match, ...]:
        return tuple(match for match in self.matches if match["fact_id"] not in self.ambiguous)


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


def prompt_reader(row: Mapping[str, Any], field: str, *, require: bool = False) -> bool:
    if row.get("harness") != "codex":
        return not reading.prompt_copied(row, field)
    provenance = row.get(PROMPT_PROVENANCE)
    if provenance is None and not require:
        return not reading.prompt_copied(row, field)
    return records.as_dict(provenance).get(field) == Provenance.READER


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
    match: Match = {"fact_id": fact_id, "at": at, "copied_at": copied_at}
    ino, boundary = _count(value.get("ino")), _boundary(value.get("boundary"))
    source = _source_digest(value.get("source"))
    if ino is not None and boundary and source:
        match["ino"], match["boundary"], match["source"] = ino, boundary, source
    return match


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


def _read(config: RuntimeConfig) -> dict[tuple[str, str], Held]:
    """Every session's copies and recognised messages on disk. A file that cannot be read holds
    none.

    An unreadable file is written over by the next copy rather than refused, unlike the annotation
    store: what it loses is digests, and a digest lost only makes a pasted correction read as the
    reader's own words, the direction that never hides a real direction.
    """
    try:
        with os.fdopen(
            runtime_io.open_regular(store_path(config), root=str(config.state_home)), "rb"
        ) as handle:
            raw = handle.read(_READ_CAP_BYTES + 1)
    except OSError:
        return {}
    if len(raw) > _READ_CAP_BYTES:
        return {}
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return {}
    entries = data.get("entries") if isinstance(data, dict) else None
    held: dict[tuple[str, str], Held] = {}
    for value in entries if isinstance(entries, list) else ():
        if not isinstance(value, dict):
            continue
        key = _key(value.get("harness"), value.get("sid"))
        raw_copies, raw_matches = value.get("copies"), value.get("matches")
        if not key[0] or not key[1]:
            continue
        found = _held(
            (c for c in map(_copy, raw_copies if isinstance(raw_copies, list) else ()) if c),
            (m for m in map(_match, raw_matches if isinstance(raw_matches, list) else ()) if m),
        )
        if found.copies or found.matches:
            held[key] = found
    return held


def load(config: RuntimeConfig) -> dict[tuple[str, str], Held]:
    """Every session's copies and recognised messages, or none under `--no-annotations`."""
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


def codex_version(config: RuntimeConfig, state: RuntimeState, sid: str) -> SourceVersion | None:
    path = observer.resolve_transcript(config, state, "codex", sid)
    if path:
        try:
            return SourceVersion(path, _stamp(os.stat(path)))
        except OSError:
            pass
    return None


def _visit_codex_records(chunk: bytes, partial: bytearray, visit: Callable[[bytes], None]) -> None:
    first = chunk.find(b"\n")
    if first < 0:
        partial.extend(chunk)
        return
    partial.extend(chunk[:first])
    visit(bytes(partial))
    partial.clear()
    last = chunk.rfind(b"\n")
    # Encrypted reasoning can occupy most of a rollout. Skip whole ranges with
    # neither a role key nor an escape that could spell one, leaving the hash intact.
    if chunk.find(b'"role"', first + 1, last) >= 0 or chunk.find(b"\\", first + 1, last) >= 0:
        for line in chunk[first + 1 : last].split(b"\n"):
            visit(line)
    partial.extend(chunk[last + 1 :])


def _prefixes(
    handle: BinaryIO,
    ends: Iterable[int],
    extent: int,
    *,
    visit: Callable[[bytes], None] | None = None,
) -> dict[int, HASH]:
    """Hash requested prefixes in one pass, retaining the state at each boundary."""
    result: dict[int, HASH] = {}
    proof = hashlib.sha256()
    partial = bytearray()
    handle.seek(0)
    boundaries = set(ends)
    if visit is not None:
        boundaries.add(extent)
    for end in sorted(boundaries):
        if end > extent:
            break
        while (left := end - handle.tell()) > 0:
            chunk = handle.read(min(left, 1 << 20))
            if not chunk:
                return result
            proof.update(chunk)
            if visit is not None:
                _visit_codex_records(chunk, partial, visit)
        result[end] = proof.copy()
    return result


def _native_user(raw: bytes, harness: str) -> dict[str, Any] | None:
    if not project_context._could_be_instruction(raw, harness):  # noqa: SLF001
        return None
    try:
        record = records.as_dict(json.loads(raw))
    except (ValueError, RecursionError):
        return None
    if harness == "codex":
        if record.get("type") != "response_item" or observer.message_record_role(record) != "user":
            return None
        text = _codex_text(record)
        if text and (records.injected_prompt(text, harness) or records.codex_compass_command(text)):
            return None
    elif not observer.reader_record_candidate(record):
        return None
    return record


def _codex_text(record: dict[str, Any]) -> str:
    content = records.as_list(records.as_dict(record.get("payload")).get("content"))
    if any(records.as_dict(block).get("type") != "input_text" for block in content):
        return ""
    return records.extract_text(content, cap=_MESSAGE_READ_CAP)


def transcript_position(
    config: RuntimeConfig, state: RuntimeState, harness: str, sid: str
) -> Position | None:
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
                if raw.endswith(b"\n") and _native_user(raw, harness) is not None:
                    last_user = (position, hashlib.sha256(raw).hexdigest())
            boundary: Boundary = {
                "device": info.st_dev,
                "end": info.st_size,
                "prefix": proof.hexdigest(),
            }
            if not _still_current(handle, path, info):
                after = os.stat(path)
                prefixes = _prefixes(handle, [info.st_size], after.st_size)
                if (
                    (info.st_dev, info.st_ino) != (after.st_dev, after.st_ino)
                    or after.st_size <= info.st_size
                    or info.st_size not in prefixes
                    or prefixes[info.st_size].hexdigest() != boundary["prefix"]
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
            stored = change(_read(config))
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
    }
    if key[0] == "claude":
        copy["folded"] = folded_digest(text)

    def change(stored: dict[tuple[str, str], Held]) -> dict[tuple[str, str], Held] | None:
        prior = stored.get(key, Held((), ()))
        if any(held["digest"] == copy["digest"] and "boundary" in held for held in prior.copies):
            return None
        waiting = (
            held
            for held in prior.copies
            if held.get("boundary") or held["digest"] != copy["digest"]
        )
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
    config: RuntimeConfig, path: str, sid: str, start: int, end: int
) -> tuple[list[_Message], int]:
    """Each user message whose record begins in `[start, end)`, and where the scan stopped.

    The fact id is recomputed exactly as `project_context.direction_text` recomputes it. The
    digest is taken from the record's raw content, before the redaction and the clipping every
    published copy of it goes through, and is None for a message too long to be any correction.
    A record `start` falls inside was being written before it, so it is skipped; a last line with
    no newline is still being written, so the scan stops before it and reads it next time.
    """
    out: list[_Message] = []
    # The collector's own spelling, frozen.
    steer = project_context._SEMANTIC_FACT_TYPES["steer"]  # noqa: SLF001
    with os.fdopen(runtime_io.open_harness(path), "rb") as handle:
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


def _opening_messages(
    config: RuntimeConfig,
    path: str,
    sid: str,
    info: os.stat_result,
    cached: dict[str, Any] | None,
    start: int,
    end: int,
    tail_start: int,
) -> list[_Message]:
    """Copied exclusions must cover the same opening sources the prompt menu can offer."""
    if start >= tail_start or start >= end:
        return []
    if (
        cached is not None
        and cached["ino"] == info.st_ino
        and cached.get("opening_start") == start
        and cached.get("opening_end") == end
    ):
        return list(cached.get("opening", ()))
    return _scan(config, path, sid, start, end)[0]


def _messages(
    config: RuntimeConfig, state: RuntimeState, path: str, sid: str, start: int, *, pending: bool
) -> tuple[list[_Message], int, int]:
    """The user messages from `start` to the end of the transcript, with its inode and size.

    Read incrementally: what an earlier collection scanned is kept in memory and only the bytes
    since are read, so a copy waiting for its message costs one read of the transcript, not one
    per collection. First of a duplicate pair, as `direction_text` keeps it.
    """
    info = os.stat(path)
    opening_start = max(start, 0)
    start = max(start, info.st_size - config.direction_scan_max_bytes, 0)
    cache_key = f"copied-corrections:{sid}:{path}"
    with state.cache_lock:
        cached = None if pending else state.metadata_cache.get(cache_key)
    if (
        cached is not None
        and cached["ino"] == info.st_ino
        and cached["start"] <= start
        and cached["end"] <= info.st_size
    ):
        more, end = _scan(config, path, sid, max(cached["end"], start), info.st_size)
        found = [m for m in cached["messages"] if m.position >= start] + more
    else:
        found, end = _scan(config, path, sid, start, info.st_size)
    opening_end = min(info.st_size, _OPENING_SCAN_CAP_BYTES)
    opening = _opening_messages(config, path, sid, info, cached, opening_start, opening_end, start)
    found = sorted([*opening, *found], key=lambda message: message.position)
    seen: set[str] = set()
    messages = []
    for message in found:
        if message.fact_id not in seen:
            seen.add(message.fact_id)
            messages.append(message)
    with state.cache_lock:
        runtime_state.bounded_put(
            state.metadata_cache,
            cache_key,
            {
                "ino": info.st_ino,
                "start": start,
                "end": end,
                "messages": tuple(messages),
                "opening_start": opening_start,
                "opening_end": opening_end,
                "opening": tuple(opening),
            },
            limit=config.max_cache_entries,
        )
    return messages, info.st_ino, info.st_size


def _same(message: _Message, copy: Copy) -> bool:
    """Whether this message is the copied text: exactly, or with only its whitespace reflowed."""
    if message.digest is None:
        return False
    folded = copy.get("folded")
    return message.digest == copy["digest"] or (folded is not None and message.folded == folded)


def _verified(
    handle: BinaryIO,
    info: os.stat_result,
    entries: Iterable[Copy | Match],
    *,
    visit: Callable[[bytes], None] | None = None,
) -> dict[int, HASH]:
    ends = (entry["boundary"]["end"] for entry in entries if _same_file(entry, info))
    if visit is None:
        return _prefixes(handle, ends, info.st_size)
    return _prefixes(handle, ends, info.st_size, visit=visit)


def _same_file(entry: Copy | Match, info: os.stat_result) -> bool:
    boundary = entry.get("boundary")
    return bool(boundary and entry.get("ino") == info.st_ino and boundary["device"] == info.st_dev)


def _bound_proof(
    entry: Copy | Match, info: os.stat_result, prefixes: dict[int, HASH]
) -> HASH | None:
    if not _same_file(entry, info):
        return None
    boundary = entry["boundary"]
    proof = prefixes.get(boundary["end"])
    return proof if proof is not None and proof.hexdigest() == boundary["prefix"] else None


def _copy_proof(
    handle: BinaryIO, copy: Copy, info: os.stat_result, prefixes: dict[int, HASH]
) -> HASH | None:
    proof = _bound_proof(copy, info, prefixes)
    anchor = copy.get("last_user")
    if proof is None or anchor is None:
        return proof
    position, expected = anchor
    handle.seek(position)
    raw = handle.readline(copy["offset"] - position)
    return proof if raw.endswith(b"\n") and hashlib.sha256(raw).hexdigest() == expected else None


def _recognise_claude(
    config: RuntimeConfig, state: RuntimeState, path: str, key: tuple[str, str], held: Held
) -> tuple[tuple[Match, ...], list[_Message]]:
    cache_key = f"claude-copy-proof:{key[1]}:{path}"
    try:
        with os.fdopen(runtime_io.open_harness(path), "rb") as handle:
            info = os.fstat(handle.fileno())
            stamp = _stamp(info)
            with state.cache_lock:
                cached = state.metadata_cache.get(cache_key)
            if cached is not None and cached["stamp"] == stamp and cached["held"] == held:
                if _still_current(handle, path, info):
                    return cached["matches"], list(cached["messages"])
                return held.matches, []
            prefixes = _verified(handle, info, held.copies)
            waiting = [
                copy
                for copy in held.copies
                if _copy_proof(handle, copy, info, prefixes) is not None
            ]
            start = min([max(0, info.st_size - config.tail_bytes), *(c["offset"] for c in waiting)])
            messages, _, _ = _messages(config, state, path, key[1], start, pending=bool(waiting))
            if held.copies and not _still_current(handle, path, info):
                return held.matches, []
    except OSError:
        return held.matches, []
    taken = {match["fact_id"] for match in held.matches}
    found: list[tuple[Copy, Match]] = []
    for copy in waiting:
        for message in messages:
            if (
                message.position >= copy["offset"]
                and _same(message, copy)
                and message.fact_id not in taken
            ):
                taken.add(message.fact_id)
                found.append(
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
    spent: list[tuple[Copy, Match | None]] = [
        *found,
        *((copy, None) for copy in held.copies if copy not in waiting),
    ]
    updated = _after_spent(held, spent)
    if spent:
        _record(config, key, spent)
    if held.copies:
        with state.cache_lock:
            runtime_state.bounded_put(
                state.metadata_cache,
                cache_key,
                {
                    "stamp": stamp,
                    "held": updated,
                    "matches": updated.matches,
                    "messages": tuple(messages),
                },
                limit=config.max_cache_entries,
            )
    return updated.matches, messages


def _next_codex_user(
    handle: BinaryIO, copy: Copy, extent: int
) -> tuple[dict[str, Any], bytes] | None:
    offset = copy["offset"]
    handle.seek(max(0, offset - 1))
    if offset and handle.read(1) != b"\n":
        # A record already being written when Copy was pressed belongs before it.
        handle.readline(extent - offset)
    while (left := extent - handle.tell()) > 0:
        raw = handle.readline(left)
        if not raw.endswith(b"\n"):
            break
        record = _native_user(raw, "codex")
        if record is not None:
            return record, raw.rstrip(b"\r\n")
    return None


def _codex_match(
    config: RuntimeConfig,
    sid: str,
    copy: Copy,
    candidate: tuple[dict[str, Any], bytes],
    info: os.stat_result,
    end: int,
) -> Match | None:
    record, raw = candidate
    text = _codex_text(record)
    if not text or len(text) >= _MESSAGE_READ_CAP or digest(text) != copy["digest"]:
        return None
    event = project_context._instruction_event(config, record, "codex", sid)  # noqa: SLF001
    if event is None:
        return None
    fact = project_context._semantic_fact_from_event(event, "steer", "user_message", "")  # noqa: SLF001
    return {
        "fact_id": str(fact["fact_id"]),
        "at": float(event["at"]),
        "copied_at": copy["copied_at"],
        "ino": info.st_ino,
        "boundary": {"device": info.st_dev, "end": end, "prefix": ""},
        "source": hashlib.sha256(raw).hexdigest(),
    }


def _codex_candidates(
    config: RuntimeConfig, handle: BinaryIO, sid: str, info: os.stat_result, copies: Iterable[Copy]
) -> list[tuple[Copy, bool, Match | None]]:
    candidates: list[tuple[Copy, bool, Match | None]] = []
    for copy in copies:
        candidate = (
            _next_codex_user(handle, copy, info.st_size)
            if _same_file(copy, info) and copy["offset"] < info.st_size
            else None
        )
        match = (
            _codex_match(config, sid, copy, candidate, info, handle.tell())
            if candidate is not None
            else None
        )
        candidates.append((copy, candidate is not None, match))
    return candidates


def _recognise_codex(
    config: RuntimeConfig, state: RuntimeState, path: str, key: tuple[str, str], held: Held
) -> _CodexProof:
    cache_key = f"codex-copies:{key[1]}:{path}"
    try:
        with os.fdopen(runtime_io.open_harness(path), "rb") as handle:
            info = os.fstat(handle.fileno())
            stamp = _stamp(info)
            with state.cache_lock:
                cached = state.metadata_cache.get(cache_key)
            if cached is not None and cached["stamp"] == stamp and cached["held"] == held:
                return cached["proof"] if _still_current(handle, path, info) else _CodexProof()
            candidates = _codex_candidates(config, handle, key[1], info, held.copies)
            proposed = tuple(match for _, _, match in candidates if match is not None)
            possible = tuple(
                match
                for match in (*held.matches, *proposed)
                if _same_file(match, info) and match["boundary"]["end"] <= info.st_size
            )
            ambiguous, visit = _codex_occurrences(config, key[1], possible)
            prefixes = _verified(
                handle, info, (*held.copies, *possible), visit=visit if possible else None
            )
            matches = [match for match in held.matches if _bound_proof(match, info, prefixes)]
            spent: list[tuple[Copy, Match | None]] = []
            for copy, has_message, match in candidates:
                if _copy_proof(handle, copy, info, prefixes) is None:
                    spent.append((copy, None))
                    continue
                if has_message:
                    if match is not None:
                        prefix = prefixes.get(match["boundary"]["end"])
                        if prefix is None:
                            return _CodexProof()
                        match["boundary"]["prefix"] = prefix.hexdigest()
                        matches.append(match)
                    spent.append((copy, match))
            if not _still_current(handle, path, info):
                return _CodexProof()
    except OSError:
        return _CodexProof()
    result = _CodexProof(
        SourceVersion(path, stamp), _held((), matches).matches, frozenset(ambiguous)
    )
    if spent:
        _record(config, key, spent)
    with state.cache_lock:
        runtime_state.bounded_put(
            state.metadata_cache,
            cache_key,
            {"stamp": stamp, "held": _after_spent(held, spent) if spent else held, "proof": result},
            limit=config.max_cache_entries,
        )
    return result


def _codex_occurrences(
    config: RuntimeConfig, sid: str, matches: Iterable[Match]
) -> tuple[set[str], Callable[[bytes], None]]:
    """Resolve collisions while hashing, retaining only identities relevant to a copy."""
    wanted = {match["fact_id"] for match in matches}
    seen: set[str] = set()
    ambiguous: set[str] = set()

    def visit(raw: bytes) -> None:
        if b'"role"' not in raw and b"\\u" not in raw:
            return
        record = _native_user(raw, "codex")
        if record is None:
            return
        event = project_context._instruction_event(config, record, "codex", sid)  # noqa: SLF001
        if event is None:
            return
        fact = project_context._semantic_fact_from_event(event, "steer", "user_message", "")  # noqa: SLF001
        fact_id = str(fact["fact_id"])
        if fact_id in wanted:
            if fact_id in seen:
                ambiguous.add(fact_id)
            seen.add(fact_id)

    return ambiguous, visit


def _recognise(
    config: RuntimeConfig, state: RuntimeState, key: tuple[str, str], held: Held
) -> tuple[tuple[Match, ...], list[_Message]]:
    harness, sid = key
    path = observer.resolve_transcript(config, state, harness, sid)
    if harness == "codex":
        return (_codex_proof(config, state, sid, held).published_matches() if path else ()), []
    if harness == "claude":
        return _recognise_claude(config, state, path, key, held) if path else (held.matches, [])
    return (), []


def _codex_proof(
    config: RuntimeConfig, state: RuntimeState, sid: str, held: Held | None = None
) -> _CodexProof:
    key = ("codex", sid)
    for _ in range(2):
        version = codex_version(config, state, sid)
        if version is None:
            break
        entry = held if held is not None else load(config).get(key, Held((), ()))
        proof = _recognise_codex(config, state, version.path, key, entry)
        if proof.version == version and version == codex_version(config, state, sid):
            return proof
    return _CodexProof()


def matched(
    config: RuntimeConfig,
    state: RuntimeState,
    harness: str,
    sid: str,
    held: Held | None = None,
) -> tuple[dict[str, Any], ...]:
    """The messages in this session recognised as a copied correction, oldest first.

    A Claude Code copy can match a later message. A Codex copy considers only the next user
    message. Each result is bound to a position in the transcript, regardless of its clock.
    """
    key = _key(harness, sid)
    entry = held if held is not None else load(config).get(key)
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


def _codex_prompt_record(raw: bytes) -> tuple[str, float, bool] | None:
    if b'"user' not in raw and b"UserMessage" not in raw and b"\\u" not in raw:
        return None
    try:
        record = records.as_dict(json.loads(raw))
    except (ValueError, RecursionError):
        return None
    kind, text, at = transcripts._codex_scan_record(record)  # noqa: SLF001
    if kind != "prompt" or not text.strip() or records.injected_prompt(text, "codex"):
        return None
    native = record.get("type") == "response_item"
    return text.strip(), at, native


def _codex_render(config: RuntimeConfig, text: str, cap: int) -> str:
    return records.safe_text(transcripts.prompt_title(config, text, cap), cap + 1)


def _latest_fields(
    config: RuntimeConfig, row: Mapping[str, Any], text: str, at: float
) -> list[str]:
    if at != row.get("prompt_at"):
        return []
    if records.safe_text(text, records.LAST_PROMPT_CAP_CHARS) != row.get("last_prompt"):
        return []
    fields = ["last_prompt"]
    title = _codex_render(config, text, records.PROMPT_TITLE_CAP_CHARS).strip()
    if title and title == row.get("title"):
        fields.append("title")
    return fields


def _codex_row_sources(config: RuntimeConfig, path: str, row: Mapping[str, Any]) -> dict[str, str]:
    sources: dict[str, str] = {}
    instruction = records.as_dict(row.get("instruction"))
    earlier = instruction if instruction.get("label") == "earlier" else {}
    need_latest = reading.valid_prompt_time(row.get("prompt_at")) is not None
    earlier_at = reading.valid_prompt_time(earlier.get("at"))
    aliases: dict[str, str] = {}
    for raw in runtime_io.reverse_lines(config, path):
        if not need_latest and earlier_at is None and not aliases:
            break
        prompt = _codex_prompt_record(raw)
        if prompt is None:
            continue
        text, at, native = prompt
        if native:
            # The companion event can have a different clock from the response. It
            # belongs to the preceding user occurrence, never to an older same-time prompt.
            sources.update(
                (field, hashlib.sha256(raw.rstrip(b"\r")).hexdigest())
                for field, words in aliases.items()
                if words == text
            )
            aliases.clear()
        # The native title and last prompt share one occurrence, even at a shared time.
        fields = _latest_fields(config, row, text, at) if need_latest else []
        need_latest = False
        if earlier_at == at and (
            _codex_render(config, text, records.INSTRUCTION_CAP_CHARS).strip()
            == earlier.get("text")
        ):
            fields.append("instruction")
            earlier_at = None
        for field in fields:
            if native:
                sources[field] = hashlib.sha256(raw.rstrip(b"\r")).hexdigest()
            else:
                aliases[field] = text
    if row.get("first_prompt"):
        source = _codex_first_source(config, path, row)
        if source:
            sources["first_prompt"] = source
    return sources


def _codex_first_source(config: RuntimeConfig, path: str, row: Mapping[str, Any]) -> str:
    # Use the opening prompt reader's byte window and the same admission rule.
    with os.fdopen(runtime_io.open_harness(path), "rb") as handle:
        remaining = 2 << 20
        while remaining > 0:
            raw = handle.readline(remaining + 1)
            if not raw or len(raw) > remaining:
                break
            remaining -= len(raw)
            prompt = _codex_prompt_record(raw)
            if prompt is not None:
                text, at, native = prompt
                rendered = _codex_render(config, text, records.INSTRUCTION_CAP_CHARS)
                if (
                    native
                    and at == row.get("first_prompt_at")
                    and rendered == row.get("first_prompt")
                ):
                    return hashlib.sha256(raw.rstrip(b"\r\n")).hexdigest()
                break
    return ""


def _bind_codex_row(
    config: RuntimeConfig,
    state: RuntimeState,
    row: dict[str, Any],
    proof: _CodexProof,
    *,
    use_cache: bool = True,
) -> bool:
    provenance = dict.fromkeys(_PROMPT_FIELDS, Provenance.UNRESOLVED)
    sources: dict[str, str] = {}
    version = proof.version
    if version is not None:
        with suppress(OSError):
            sources = _row_sources(config, state, row, version, use_cache=use_cache)
    current = version is not None and version == codex_version(config, state, str(row["sid"]))
    by_source = {match.get("source"): match["fact_id"] for match in proof.matches}
    if current:
        for field, source in sources.items():
            fact_id = by_source.get(source)
            provenance[field] = proof.fact(fact_id, source) if fact_id else Provenance.READER
    row[PROMPT_PROVENANCE] = provenance
    row[reading.COPIED_PROMPTS] = [
        {
            **item,
            reading.QUOTED_AS: [
                field
                for field in sources
                if provenance[field] is Provenance.COPY
                and by_source[sources[field]] == item["fact_id"]
            ],
        }
        for item in _published(proof.published_matches() if current else ())
    ]
    return current


def _row_sources(
    config: RuntimeConfig,
    state: RuntimeState,
    row: Mapping[str, Any],
    version: SourceVersion,
    *,
    use_cache: bool,
) -> dict[str, str]:
    key = f"codex-prompt-sources:{row['sid']}:{version.path}"
    fields = ("title", "last_prompt", "prompt_at", "instruction", "first_prompt", "first_prompt_at")
    expected = (version, records.record_fingerprint([row.get(field) for field in fields]))
    with state.cache_lock:
        cached = state.metadata_cache.get(key) if use_cache else None
    if cached is not None and cached["version"] == expected:
        return dict(cached["sources"])
    sources = _codex_row_sources(config, version.path, row)
    if version == codex_version(config, state, str(row["sid"])):
        with state.cache_lock:
            runtime_state.bounded_put(
                state.metadata_cache,
                key,
                {"version": expected, "sources": sources},
                limit=config.max_cache_entries,
            )
    return sources


def refresh_codex_row(
    config: RuntimeConfig,
    state: RuntimeState,
    row: dict[str, Any],
    *,
    use_cache: bool = True,
    codex_versions: Mapping[str, SourceVersion | None] | None = None,
) -> dict[str, Any]:
    """Bind the focused or adopting row to the current rollout, even on a warm board."""
    if row.get("harness") != "codex":
        return row
    sid = str(row["sid"])
    fresh = dict(row)
    for _ in range(2):
        proof = _codex_proof(config, state, sid)
        if codex_versions is not None and proof.version != codex_versions.get(sid):
            proof = _CodexProof()
        if proof.version is not None:
            path = proof.version.path
            fresh.update(transcripts.first_prompt(config, state, path, "codex"))
            fresh.update(transcripts.codex_instruction(config, state, path))
        if (
            _bind_codex_row(config, state, fresh, proof, use_cache=use_cache)
            or proof.version is None
        ):
            break
    return fresh


def attach(config: RuntimeConfig, state: RuntimeState, rows: Iterable[dict[str, Any]]) -> None:
    """Put each session's recognised messages on its row, as `[]` where there are none.

    Each entry is `{"fact_id", "at", "quoted_as"}`, the last naming the row's prompt fields that
    quote it (`reading.QUOTED_AS`).
    """
    held = load(config)
    for row in rows:
        key = _key(row.get("harness"), row.get("sid"))
        entry = held.get(key)
        if key[0] == "codex":
            if entry is None:
                row[PROMPT_PROVENANCE] = dict.fromkeys(_PROMPT_FIELDS, Provenance.READER)
                row[reading.COPIED_PROMPTS] = []
                continue
            proof = _codex_proof(config, state, key[1], entry)
            if not _bind_codex_row(config, state, row, proof) and proof.version is not None:
                _bind_codex_row(config, state, row, _codex_proof(config, state, key[1]))
            continue
        found, messages = _recognise(config, state, key, entry) if entry else ((), [])
        quoted = _quoted_as(row, found, messages)
        row[reading.COPIED_PROMPTS] = [
            {**item, reading.QUOTED_AS: quoted.get(item["fact_id"], [])}
            for item in _published(found)
        ]


def mark_current(
    config: RuntimeConfig,
    state: RuntimeState,
    context: Mapping[str, Any],
    rows: Iterable[Mapping[str, Any]],
    *,
    source_digests: Mapping[str, str] | None = None,
    codex_versions: Mapping[str, SourceVersion | None] | None = None,
) -> dict[str, Any]:
    # Focused reads can see a different rollout extent than the memoised board.
    scoped = list(rows)
    codex = [row for row in scoped if row.get("harness") == "codex"]
    if not codex:
        return mark(context, scoped)
    fresh = [row for row in scoped if row.get("harness") != "codex"]
    for row in codex:
        sid = str(row["sid"])
        proof = _codex_proof(config, state, sid)
        if codex_versions is not None and proof.version != codex_versions.get(sid):
            proof = _CodexProof()
        fresh.append(
            {
                **row,
                "_copy_proof": proof,
            }
        )
    return mark(context, fresh, source_digests=source_digests)


def mark(
    context: Mapping[str, Any],
    rows: Iterable[Mapping[str, Any]],
    *,
    source_digests: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """The project context with each recognised user message marked `copied`.

    A copy of each marked fact, never the fact itself, so a cached context another caller holds
    is not changed under it.
    """
    scoped = list(rows)
    proofs = {
        _key(row.get("harness"), row.get("sid")): row["_copy_proof"]
        for row in scoped
        if "_copy_proof" in row
    }
    wanted = {
        _key(row.get("harness"), row.get("sid")): {
            str(entry.get("fact_id")): entry.get("source")
            for entry in row.get(reading.COPIED_PROMPTS) or ()
            if isinstance(entry, dict)
        }
        for row in scoped
        if row.get(reading.COPIED_PROMPTS)
    }
    raw = context.get("semantic")
    semantic: dict[str, Any] = raw if isinstance(raw, dict) else {}
    facts = semantic.get("facts")
    if not (wanted or proofs) or not isinstance(facts, list):
        return dict(context)

    def marked(fact: Any) -> Any:
        if not isinstance(fact, dict) or fact.get("type") != "user_message":
            return fact
        session = fact.get("source_session")
        if not isinstance(session, dict):
            return fact
        key = _key(session.get("harness"), session.get("sid"))
        ids = wanted.get(key, {})
        fact_id = str(fact.get("fact_id"))
        proof = (
            source_digests.get(fact_id)
            if source_digests is not None
            else fact.get("request_source_digest")
        )
        if key in proofs:
            provenance = (
                Provenance.UNRESOLVED
                if source_digests is not None and not proof
                else proofs[key].fact(fact_id, proof)
            )
            return {
                **fact,
                FACT_PROVENANCE: provenance,
                reading.COPIED_FLAG: provenance is Provenance.COPY,
            }
        if fact_id in ids and (not proof or not ids[fact_id] or proof == ids[fact_id]):
            return {**fact, reading.COPIED_FLAG: True}
        return fact

    return {**context, "semantic": {**semantic, "facts": [marked(fact) for fact in facts]}}
