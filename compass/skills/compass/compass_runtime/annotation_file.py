"""Read, repair, refresh and write the annotation store, one entry per session."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import time
from collections import Counter
from typing import TYPE_CHECKING, Any, NamedTuple, cast

from compass_runtime import (
    analyze_diagnostics,
    annotation_locks,
    annotation_records,
    annotation_words,
    codex_holds,
    reading_evidence,
    reading_long_diagnostics,
    reading_wording,
    sessions,
)
from compass_runtime import io as runtime_io
from compass_runtime.annotation_locks import _QUEUED, _REFRESH_LOCK_WAIT_SECONDS
from compass_runtime.annotation_records import (
    _WITHHELD_REASON,
    Annotation,
    OutcomeLine,
    Revision,
)
from compass_runtime.collectors import codex
from compass_runtime.redaction import rows as redaction_rows

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, MutableMapping, Sequence

    from compass_runtime.config import RuntimeConfig
    from compass_runtime.state import CodexOwner, RuntimeState


@contextlib.contextmanager
def _locked_store(
    config: RuntimeConfig,
    state: RuntimeState | None,
    diagnostic_sink: Callable[[str], None],
    *,
    why: list[str] | None = None,
    target: tuple[str, str] | None = None,
) -> Iterator[_Store | None]:
    """One write's read, check and rename, exclusive across dashboards (DRC-4661).

    `state.annotation_lock` serialises this process's threads and nothing
    else. Two dashboards on one Compass home are two states, usually two
    processes, and each re-read the file under its own lock, so a writer
    paused after its read let the other commit and then renamed its older copy
    over the newer one. The OS lock is `reading_jobs`' recovery lock, the same
    helper and not a third mechanism. Under it every stale writer is decided
    as it already was in one process: a guarded one (`expected_revision`,
    an empty-goal check) is refused as stale, and an unguarded goal save
    appends after the other dashboard's revision.

    Three locks, in this order, on one ten-second deadline. This process's
    writer lock for the store comes first, so only one thread here ever asks
    the OS: local `flock` and `msvcrt.locking` conflict across handles in one
    process, but Linux NFS emulates `flock` with POSIX locks the process owns,
    where a second thread's open "gets" the lock its sibling holds and either
    close releases it to the other dashboard. Modelled with `lockf` (no NFS
    mount was measured), taking the OS lock per thread lost 6 to 23 of 160
    stored saves. The OS lock gets whatever the writer lock left of the wait.
    `annotation_lock` comes last, because the first version held it through
    the wait and stalled `refresh` and `active` behind every queued save:
    measured, three saves answered at 10, 20 and 30 s while the board stalled
    30 s. Now each waiting save costs at most one wait, and a collection's
    `refresh`, which takes the same three locks, at most its own short one.

    Yields the store as read under the lock, so no writer can check a copy
    read outside it, or None, and the caller then writes nothing, when another
    holder kept the lock past the wait or the lock file refuses this user.
    Only a filesystem that reports it cannot lock yields the store without the
    OS lock, under this process's locks alone, and says once what that costs:
    refusing there would refuse every save on that home. A home that cannot
    take the lock file at all yields the store marked unwritable, so the
    mutator keeps the words for this run and answers `unwritable` without
    writing (DRC-4533): the write's own makedirs could otherwise succeed where
    the lock open failed, and write without the lock.

    `why`, when given, gets `FRESH_BUSY` or `FRESH_UNAVAILABLE` for a None.
    """
    path = annotation_locks.store_path(config)
    wait = annotation_locks._STORE_LOCK_WAIT_SECONDS  # noqa: SLF001
    with annotation_locks._store_locks(config, state, wait=wait, make_home=True) as held:  # noqa: SLF001
        if held == _QUEUED:
            said = (
                f"Compass: an earlier save to the annotation store {runtime_io.value(path)} "
                "was still "
                f"waiting after {wait:g}s; nothing was saved"
            )
        elif held == runtime_io.LOCK_BUSY:
            said = (
                f"Compass: another dashboard held the annotation store {runtime_io.value(path)} "
                f"for {wait:g}s; "
                "nothing was saved"
            )
        elif held == runtime_io.LOCK_DENIED:
            said = (
                "Compass: could not open or lock "
                f"{runtime_io.value(annotation_locks.lock_path(config))}; "
                "nothing was saved to the annotation store"
            )
        else:
            if held == runtime_io.LOCK_UNSUPPORTED:
                annotation_locks._name_unlockable(config, diagnostic_sink)  # noqa: SLF001
            store = _read_store(config)
            # Forget (state=None) has its own exact-source deletion contract.
            if state is not None and held == runtime_io.LOCK_HELD and config.annotations_enabled:
                store = _repair_locked(config, store, diagnostic_sink)
            if state is not None:
                withheld = _check_codex(config, state, store, target)
                if withheld and store.source:
                    store = _parse_entries(
                        config,
                        _envelope(store.source, config.annotation_read_cap_bytes) or [],
                        withheld,
                        raw=store.source,
                    )
            # Kept from every whole read, not only a collection's: a save sees entries another
            # dashboard wrote since, and the next row published must say which of them are held.
            if state is not None:
                _remember_held(state, store)
            yield store._replace(writable=False) if held == runtime_io.LOCK_UNCREATABLE else store
            return
        runtime_io.diag(said, diagnostic_sink)
        if why is not None:
            why.append(
                annotation_locks.FRESH_UNAVAILABLE
                if held == runtime_io.LOCK_DENIED
                else annotation_locks.FRESH_BUSY
            )
        yield None


def _hold_completion(entry: Annotation | None) -> codex_holds.Completion:
    if entry is None:
        return "", 0.0
    return entry.get("reading_generation", ""), entry.get("reading_completed_at", 0.0)


@contextlib.contextmanager
def hold_completions(
    config: RuntimeConfig, sids: set[str], *, wait: float, make_home: bool
) -> Iterator[dict[str, codex_holds.Completion] | None]:
    """Share the publication lock with Copy and lazy closure."""
    with annotation_locks._store_locks(config, None, wait=wait, make_home=make_home) as held:  # noqa: SLF001
        store = _read_store(config) if held == runtime_io.LOCK_HELD else None
        if store is None or not store.trusted:
            yield None
        else:
            yield {
                entry["sid"]: _hold_completion(entry)
                for entry in store.entries
                if entry["harness"] == "codex" and entry["sid"] in sids
            }


def _published_withheld(entry: Annotation | None) -> str:
    if not entry:
        return ""
    sentence = entry.get("withheld", "")
    # Keep the stored sentences stable for the inverse lookup. Recovery can know
    # a call stopped without knowing whether a reservation ever succeeded.
    if annotation_records._failure_reason(_WITHHELD_REASON.get(sentence)):  # noqa: SLF001
        sentence = sentence.replace(", the attempt still counts, and", " and").replace(
            ", the attempt counts, and", " and"
        )
        if entry.get("withheld_spent") is True:
            sentence = (
                sentence.replace(
                    "The check was counted and no new reading was saved.",
                    "No new reading was saved.",
                )
                .replace("The attempt was counted, but the model", "The model")
                .replace("Any recorded calls remain counted, and a", "A")
            )
            sentence += " This check counted against your daily limit."
    if not entry.get("assessment") or "Check progress again" in sentence:
        return sentence
    if "Check progress to try again" in sentence:
        return sentence.replace("Check progress to try again", "Check progress again")
    return sentence.replace("Check progress", "Check progress again")


_ENDED_BY_COMPASS = frozenset(
    {
        reading_wording.WITHHELD_CANCELLED,
        reading_wording.WITHHELD_CANCELLED_UNSENT,
        reading_wording.WITHHELD_INTERRUPTED,
        reading_wording.WITHHELD_STOPPING,
        reading_wording.WITHHELD_UNSTOPPED,
        reading_wording.WITHHELD_OVERSIZED,
    }
)


def _last_written(entry: Annotation) -> float:
    """When anything was last written to this entry, as far as the entry can say.

    Not its newest revision alone. A settle, a reading and a withheld reason
    enlarge an entry without minting a revision, and ranking by revision time
    made the entry being written the first one `_kept` dropped at the cap: the
    save answered `stored` over words it had just deleted. `written` is set by
    every mutator; an entry stored before it existed falls back to the newest
    time it carries.
    """
    stamps = [float(entry.get("written") or 0.0), float(entry.get("discarded") or 0.0)]
    if entry["revisions"]:
        stamps.append(entry["revisions"][-1]["at"])
    settled = entry.get("settled")
    if settled:
        stamps.append(settled["at"])
    assessment = entry.get("assessment")
    if assessment:
        stamps.append(assessment.get("read_at") or 0.0)
    return max(stamps)


def _eviction_rank(entry: Annotation) -> tuple[int, float]:
    """Where this entry stands in the queue to be dropped. Lowest goes first.

    Two keys and not one, because age alone gets it backwards (DRC-4565). A
    discard record is stamped at the moment of the act, which is later than
    every entry typed before it, so oldest-first would keep a record of a
    deletion and evict words the reader still has. Intent outranks a display-only
    label, which outranks a record of absence;
    within each group the least recently written goes first.
    """
    return (2 if entry["revisions"] else 1 if entry.get("group") else 0, _last_written(entry))


def _bounded(entries: Iterable[Annotation], limit: int) -> tuple[Annotation, ...]:
    """The `limit` entries worth keeping, by `_eviction_rank`."""
    ordered = sorted(entries, key=_eviction_rank)
    return tuple(ordered[-limit:]) if limit > 0 else ()


def _on_disk(entry: Annotation) -> dict[str, Any]:
    """One entry as the file holds it.

    `refused` is a fact about the build that just read the file rather than
    about the annotation, so it is dropped. The reading it refused is restored
    under its own name, or a save here would destroy a reading this build
    merely could not parse.
    """
    return {
        **{
            name: field
            for name, field in entry.items()
            if name
            not in {
                "refused",
                "refused_raw",
                "check_attempts",
                "withheld_spent",
                "reading_diagnostic",
                "prompt_sizing",
                "long_diagnostic",
                "reading_evidence",
            }
        },
        **(
            {"withheld_spent": True}
            if entry.get("withheld_spent") is True
            and annotation_records._failure_reason(_WITHHELD_REASON.get(entry.get("withheld", "")))  # noqa: SLF001
            else {}
        ),
        **(
            {"check_attempts": attempts}
            if (attempts := annotation_records._check_attempts(entry.get("check_attempts")))  # noqa: SLF001
            else {}
        ),
        **(
            {"prompt_sizing": sizing}
            if (sizing := analyze_diagnostics.prompt_sizing(entry.get("prompt_sizing"))) is not None
            else {}
        ),
        **(
            {"reading_evidence": evidence}
            if (evidence := reading_evidence.validate(entry.get("reading_evidence"))) is not None
            and ("assessment" in entry or "refused_raw" in entry)
            else {}
        ),
        **(
            {"reading_diagnostic": diagnostic}
            if (diagnostic := analyze_diagnostics.validate(entry.get("reading_diagnostic")))
            is not None
            else {}
        ),
        **({"assessment": entry["refused_raw"]} if "refused_raw" in entry else {}),
        **(
            {"long_diagnostic": long_diagnostic}
            if (long_diagnostic := reading_long_diagnostics.validate(entry.get("long_diagnostic")))
            is not None
            else {}
        ),
        "revisions": [
            {**rev, "lines": [dict(line) for line in rev["lines"]]} for rev in entry["revisions"]
        ],
    }


class _RawRecord(dict[str, Any]):
    """Keep the original JSON spelling, including numbers and escapes, across saves."""

    def __init__(self, row: dict[str, Any], source: str) -> None:
        super().__init__(row)
        self.source = source


class _RejectedDiscard(_RawRecord):
    """A held record with its own repair advice."""


def _raw_json(value: Any) -> str:
    return value.source if isinstance(value, _RawRecord) else json.dumps(value)


def _kept(
    config: RuntimeConfig,
    entries: Iterable[Annotation],
    *,
    keep: tuple[str, str] | None = None,
    store: _Store | None = None,
    raw: Sequence[Any] = (),
) -> tuple[Annotation, ...] | None:
    """The entries a write keeps: the count bound, then the read limit.

    Owner ruling, 2026-09-24. `_read` refuses a file over
    `annotation_read_cap_bytes`, and the next save then wrote only what this
    process held, so a store over the limit lost every reader's words at once.
    The count bounds alone allow more than any fixed limit, because
    `ensure_ascii` writes an astral character as twelve bytes. So the write
    drops entries by `_eviction_rank` until the file fits, and the next read
    reads exactly what this write kept.

    `keep` is the entry the caller is writing, and it is never the one
    dropped: None comes back instead when it cannot fit even alone, and the
    caller answers `unwritable` and writes nothing. `raw` is what this build
    could not read (`_Store.kept_raw`), carried verbatim and never dropped.

    Sized from each entry's own serialisation, for `history._store_bytes`'
    reason: `json.dump` uses the default separators and `ensure_ascii`, so the
    file is the empty envelope plus each entry plus two bytes between entries,
    exactly. A rejected discard retains its original UTF-8 bytes.
    """
    ordered = sorted(entries, key=_eviction_rank)
    written = [entry for entry in ordered if (entry["harness"], entry["sid"]) == keep]
    others = [entry for entry in ordered if (entry["harness"], entry["sid"]) != keep]
    # A colliding note counts as a parsed row on the very next refresh.
    limit = config.annotation_max_sessions - (store.collision_count if store else 0) - len(written)
    if limit < 0:
        return None
    omitted = others[:-limit] if limit else others[:]
    others = others[-limit:] if limit else []
    sizes = [len(json.dumps(_on_disk(_with_extensions(entry, store)))) for entry in others]
    fixed = [len(json.dumps(_on_disk(_with_extensions(entry, store)))) for entry in written]
    fixed += [len(_raw_json(value).encode("utf-8")) for value in raw]
    count = len(sizes) + len(fixed)
    total = (
        len(json.dumps({"v": annotation_records.SCHEMA_VERSION, "entries": []}))
        + sum(sizes)
        + sum(fixed)
    )
    total += 2 * max(0, count - 1)
    dropped = 0
    while dropped < len(others) and total > config.annotation_read_cap_bytes:
        count -= 1
        total -= sizes[dropped] + (2 if count > 0 else 0)
        dropped += 1
    if keep is not None:
        # A pinned display-only write must not buy space with another session's intent.
        removed = [*omitted, *others[:dropped]]
        if total > config.annotation_read_cap_bytes or any(
            _eviction_rank(entry)[0] > _eviction_rank(target)[0]
            for entry in removed
            for target in written
        ):
            return None
    return tuple(sorted([*others[dropped:], *written], key=_eviction_rank))


class _Store(NamedTuple):
    """The file as this build read it.

    `trusted` is False when a file exists and this build could not read it
    whole: unreadable, over the read limit, not JSON or not a store. That is
    not a missing file, and it must never be written over, because the next
    save would keep only what this process holds (owner ruling, 2026-09-24).
    `kept_raw` holds each entry this build refused, verbatim, so a save puts
    it back as `refused_raw` does for a reading.
    """

    entries: tuple[Annotation, ...]
    kept_raw: tuple[Any, ...]
    trusted: bool
    # False when the lock file could not be made (`_locked_store`): nothing
    # may be written, because the write would go ahead without the lock.
    writable: bool = True
    unproven: frozenset[str] = frozenset()
    source: bytes = b""
    collision_count: int = 0
    originals: dict[tuple[str, str], dict[str, Any]] | None = None


# Descend only into known prose. IDs, source references and extensions may
# look like credentials but changing them could reassign a note or citation.
_PROSE = {
    "root": {"entries": "rows"},
    "rows": {"": "row"},
    "row": {
        "group": "text",
        "revisions": "revisions",
        "assessment": "assessment",
        "prior_departures": "priors",
    },
    "revisions": {"": "revision"},
    "revision": {"goal": "text", "output": "text", "lines": "lines"},
    "lines": {"": "line"},
    "line": {"text": "text"},
    "assessment": {
        "stamp": "text",
        "cutoff": "text",
        "criteria": "criteria",
        "goal_verdict": "verdict",
    },
    "verdict": {"path": "text"},
    "priors": {"": "prior"},
    "prior": {"criterion": "criterion"},
    "criterion": {"clause": "text", "detail": "text"},
}


def _prose_spans(source: str, start: int, kind: str) -> Iterator[tuple[int, int, str]]:
    fields = _PROSE.get(kind, {})
    if source[start] != ("[" if "" in fields else "{"):
        return
    for key, _, pos, end, value in annotation_records._json_members(source, start):  # noqa: SLF001
        child = "criterion" if kind == "criteria" else fields.get(key)
        if child == "text":
            if isinstance(value, str):
                masked = redaction_rows.redact_secrets(value)
                if masked != value:
                    # Escaping ordinary UTF-8 can force eviction on the next
                    # save. Only lone surrogates need JSON escapes here.
                    replacement = json.dumps(masked, ensure_ascii=False)
                    yield pos, end, replacement.encode("utf-8", "backslashreplace").decode()
        elif child is not None:
            yield from _prose_spans(source, pos, child)


def _masked_source(store: _Store) -> str | None:
    if not store.trusted or not store.source:
        return None
    # Preserve spelling, duplicate fields and even records beyond the display cap.
    parts: list[str] = []
    cursor = 0
    try:
        source = store.source.decode("utf-8")
        for start, end, replacement in _prose_spans(source, source.index("{"), "root"):
            parts.extend((source[cursor:start], replacement))
            cursor = end
    except (ValueError, RecursionError):
        return None
    if not parts:
        return None
    parts.append(source[cursor:])
    return "".join(parts)


def _repair_locked(
    config: RuntimeConfig,
    store: _Store,
    sink: Callable[[str], None],
    state: RuntimeState | None = None,
) -> _Store:
    """Only under the OS lock. Never apply an unlocked snapshot or run eviction."""
    source = _masked_source(store)
    if source is None:
        if state is not None:
            state.annotation_repair_warning = None
        return store
    raw = source.encode()
    rows = _envelope(raw, config.annotation_read_cap_bytes)
    if rows is not None:
        repaired = _parse_entries(config, rows, raw=raw)
        # Two conflicting revision numbers could become identical after masking.
        # A repair must never make a refused record readable.
        if (
            len(repaired.kept_raw) == len(store.kept_raw)
            and _repair_shape(store) == _repair_shape(repaired)
            and _write(config, (), swept=source, diagnostic_sink=lambda _: None)
        ):
            if state is not None:
                state.annotation_repair_warning = None
            return repaired
    # Suppress repeated collection notices, never the repair itself. Keep
    # only a digest of the last failure, not another copy of the source.
    if state is not None:
        digest = hashlib.sha256(store.source).digest()
        if state.annotation_repair_warning == digest:
            return store
        state.annotation_repair_warning = digest
    sink("Compass: could not mask stored annotation text. Compass will retry on the next read.")
    return store


def _repair_shape(store: _Store) -> list[tuple[str, str, bool]]:
    return [(row["harness"], row["sid"], bool(row.get("refused"))) for row in store.entries]


def load(config: RuntimeConfig) -> tuple[Annotation, ...]:
    """Only an actual repair warrants making a lock file on this read path."""
    if not config.annotations_enabled:
        return ()
    store = _read_store(config)
    if (
        _masked_source(store) is not None
        and annotation_locks.store_path(config) not in annotation_locks._writing()  # noqa: SLF001
    ):
        with annotation_locks._store_locks(  # noqa: SLF001
            config, None, wait=_REFRESH_LOCK_WAIT_SECONDS, make_home=False
        ) as held:
            if held == runtime_io.LOCK_HELD:
                store = _repair_locked(config, _read_store(config), print)
    return store.entries


def _read(config: RuntimeConfig) -> tuple[Annotation, ...]:
    """Every annotation on disk, without attempting repair."""
    return _read_store(config).entries


def _refused_entry(value: Any) -> bool:
    """Keep unbound records whole, including groups and discard records.

    Otherwise keep keyed revisions a newer build wrote, such as a seventh
    line or a source this one does not know.
    """
    if not isinstance(value, dict):
        return False
    sid = value.get("sid")
    if type(sid) in (int, float) or (
        isinstance(sid, str) and annotation_records.session_id_refusal(value.get("harness"), sid)
    ):
        return True
    key = annotation_records._key(value.get("harness"), value.get("sid"))  # noqa: SLF001
    raw = value.get("revisions")
    return bool(key[0] and key[1] and isinstance(raw, list) and raw)


def _envelope(raw: bytes | None, cap: int) -> list[Any] | None:
    """The file's entry list, or None when the file cannot be trusted whole."""
    if raw is None or len(raw) > cap:
        return None
    try:
        data = json.loads(
            raw,
            parse_constant=annotation_records._finite_float,  # noqa: SLF001
            parse_float=annotation_records._finite_float,  # noqa: SLF001
        )
    except (ValueError, RecursionError):
        return None
    entries = data.get("entries") if isinstance(data, dict) else None
    return entries if isinstance(entries, list) else None


def claude_prefix(harness: Any, sid: Any) -> bool:
    return (
        harness == "claude"
        and isinstance(sid, str)
        and len(sid) == annotation_words.DISPLAY_ID_FLOOR
    )


def _claude_paths(config: RuntimeConfig) -> dict[str, str | None]:
    """Match the resolver's namespace, including files too old to appear on the board."""
    paths: dict[str, str | None] = {}
    # glob suppresses listing errors. One unseen project can hide a second match.
    try:
        for root in config.store_roots.get("claude.projects", ()):
            try:
                os.lstat(root)
            except FileNotFoundError:
                continue
            if not runtime_io.admit_harness_root(root):
                return {}
            with os.scandir(root) as projects:
                for project in projects:
                    if project.name.startswith(".") or not project.is_dir():
                        continue
                    with os.scandir(project.path) as files:
                        for file in files:
                            if file.name.startswith(".") or not file.name.endswith(".jsonl"):
                                continue
                            prefix = file.name.removesuffix(".jsonl")[
                                : annotation_words.DISPLAY_ID_FLOOR
                            ]
                            path = file.path if file.is_file(follow_symlinks=False) else None
                            paths[prefix] = None if prefix in paths else path
    except OSError:
        return {}
    return paths


def _matches_resume(expected: str, native: str) -> bool:
    return expected == native or (
        isinstance(expected, str)
        and re.fullmatch(r"[a-fA-F0-9-]+", native) is not None
        and expected.lower() == native.lower()
    )


def _native_id(path: str | None) -> str | None:
    return sessions.resume_token(os.path.basename(path).removesuffix(".jsonl")) if path else None


def _conflicting_revisions(row: dict[str, Any]) -> bool:
    revisions = row.get("revisions")
    if not isinstance(revisions, list):
        return False
    seen: dict[int, Any] = {}
    for revision in revisions:
        number = annotation_records._revision_number(revision)  # noqa: SLF001
        if number is not None:
            prior = seen.setdefault(number, revision)
            if prior is not revision and json.dumps(prior, sort_keys=True) != json.dumps(
                revision, sort_keys=True
            ):
                return True
    return False


def _held_records(entries: list[Any], raw: bytes) -> dict[int, Any]:
    # Only unique keys and revision numbers can identify the source of a field after an edit.
    keys = {
        i: annotation_records._key(row.get("harness"), row.get("sid"))  # noqa: SLF001
        for i, row in enumerate(entries)
        if isinstance(row, dict)
    }
    counts = Counter(keys.values())
    rejected = {}
    invalid_discards = set()
    for i, key in keys.items():
        row = entries[i]
        if "discarded" in row and annotation_records._discard_record(row, *key) is None:  # noqa: SLF001
            invalid_discards.add(i)
        elif not all(key) or (counts[key] == 1 and not _conflicting_revisions(row)):
            continue
        rejected[i] = row
    if rejected and raw:
        source = raw.decode("utf-8")
        # Match json.loads when the envelope repeats the entries key.
        start = [
            pos
            for key, _, pos, _, _ in annotation_records._json_members(source, source.index("{"))  # noqa: SLF001
            if key == "entries"
        ][-1]
        for i, (_, begin, _, end, row) in enumerate(
            annotation_records._json_members(source, start)  # noqa: SLF001
        ):
            if i in rejected:
                kind = _RejectedDiscard if i in invalid_discards else _RawRecord
                rejected[i] = kind(row, source[begin:end])
    return rejected


def _original(value: dict[str, Any], cap: int) -> dict[str, Any]:
    """Keep each surviving line's source position when blank lines disappear."""
    revisions = []
    for revision in value["revisions"]:
        if isinstance(revision, dict) and revision.get("lines"):
            sources: list[Any] = []
            annotation_records._lines(revision, cap, sources=sources)  # noqa: SLF001
            revisions.append({**revision, "lines": sources})
        else:
            revisions.append(revision)
    return {**value, "revisions": revisions}


def _parse_entries(
    config: RuntimeConfig,
    entries: list[Any],
    collisions: frozenset[str] = frozenset(),
    *,
    raw: bytes = b"",
) -> _Store:
    rejected = _held_records(entries, raw)
    parsed: list[Annotation] = []
    originals = {}
    refused: list[Any] = []
    collision_count = 0
    paths = None
    unproven: set[str] = set()
    for i, value in enumerate(entries):
        if i in rejected:
            refused.append(rejected[i])
            continue
        entry = annotation_records._entry(  # noqa: SLF001
            value,
            text_cap=config.annotation_line_cap_chars,
            detail_cap=config.annotation_text_cap_chars,
            revision_cap=config.annotation_max_revisions,
            goal_cap=config.annotation_goal_cap_chars,
        )
        if entry is None and not _refused_entry(value):
            continue
        # Recovery advice also claims ownership, even when no words can be parsed.
        harness, sid = annotation_records._key(value.get("harness"), value.get("sid"))  # noqa: SLF001
        # An unrelated save must neither normalize nor evict an older ambiguous note.
        if harness == "codex" and sid in collisions:
            collision_count += 1
            refused.append(value)
            continue
        if claude_prefix(harness, sid):
            if paths is None:
                paths = _claude_paths(config)
            native = _native_id(paths.get(sid))
            if not native or value.get("claude_id") != native:
                refused.append(value)
                unproven.add(sid)
                continue
            if entry is not None:
                entry["claude_id"] = native
        if entry is None:
            refused.append(value)
            continue
        parsed.append(entry)
        originals[harness, sid] = _original(value, config.annotation_line_cap_chars)
    return _Store(
        _bounded(parsed, config.annotation_max_sessions - collision_count),
        tuple(refused),
        trusted=True,
        unproven=frozenset(unproven),
        collision_count=collision_count,
        source=raw,
        originals=originals,
    )


def _read_store(config: RuntimeConfig, collisions: frozenset[str] = frozenset()) -> _Store:
    """The file, told apart from no file and from a file this build cannot trust.

    Read to a cap with RecursionError caught, for `lifecycle.read_state`'s
    reason: deeply nested JSON blows the recursion limit rather than raising
    ValueError, and a corrupt store must degrade to "no annotations" rather than
    take down a collection. A malformed record is dropped on its own, and one
    refused for revisions this build cannot read is kept raw.
    """
    cap = config.annotation_read_cap_bytes
    try:
        with os.fdopen(
            runtime_io.open_regular(
                annotation_locks.store_path(config), root=str(config.state_home)
            ),
            "rb",
        ) as handle:
            raw = handle.read(cap + 1)
    except (FileNotFoundError, NotADirectoryError):
        # No file, or a state home that cannot hold one: nothing is there to lose.
        raw = b""
    except OSError:
        raw = None
    if raw == b"":
        return _Store((), (), trusted=True)
    entries = _envelope(raw, cap)
    if entries is None or raw is None:
        return _Store((), (), trusted=False)
    try:
        return _parse_entries(config, entries, collisions, raw=raw)
    except UnicodeDecodeError:
        # Re-encoding a foreign store would change the bytes we must preserve.
        return _Store((), (), trusted=False)


def _fsync_directory(path: str) -> None:
    """Flush the directory entry a rename just wrote.

    `os.replace` is atomic against a concurrent reader and says nothing about
    power loss: the new bytes can be durable while the directory still names
    the old file. Opening a directory needs `O_DIRECTORY`, which Windows does
    not have, so there this returns without syncing; anywhere else the caller
    decides what an `OSError` means.
    """
    flag = getattr(os, "O_DIRECTORY", None)
    if flag is None:
        return
    fd = os.open(path, os.O_RDONLY | flag)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save(
    config: RuntimeConfig,
    entries: Iterable[Annotation],
    *,
    diagnostic_sink: Callable[[str], None] = print,
    raw: Sequence[Any] = (),
) -> bool:
    """Write the store, reporting whether it reached disk.

    The flag gate and nothing else. `_write` is the file, for `load`'s reason.
    `raw` is what the read this write follows refused, put back verbatim.
    """
    if not config.annotations_enabled:
        return False
    return _write(config, entries, diagnostic_sink=diagnostic_sink, raw=raw)


def _write(
    config: RuntimeConfig,
    entries: Iterable[Annotation],
    *,
    diagnostic_sink: Callable[[str], None],
    raw: Sequence[Any] = (),
    swept: str | None = None,
) -> bool:
    """Put these entries on disk, reporting whether they reached it.

    Temp file plus `os.replace`, and `0o600` in the `os.open` call rather than a
    chmod afterwards, both copied from `lifecycle.write_state`. The mode matters
    more here than on the state file: this one holds prose the reader composed,
    which `SECURITY.md` treats as the same class as the observer sidecar's goal.
    The mode is advisory and Windows ignores it, which SECURITY.md records.
    """
    target = annotation_locks.store_path(config)
    try:
        if swept is None:
            kept = _kept(config, entries, raw=raw) or ()
            rows = [json.dumps(_on_disk(entry)) for entry in kept]
            rows.extend(_raw_json(value) for value in raw)
            swept = f'{{"v": {annotation_records.SCHEMA_VERSION}, "entries": [{", ".join(rows)}]}}'
        runtime_io.atomic_write_owner_only(
            target,
            swept,
            sync=True,
            replace=_replace_over,
            root=str(config.state_home),
        )
        # A failed directory sync cannot undo the already published words.
        with contextlib.suppress(OSError):
            _fsync_directory(config.state_home)
    except (OSError, ValueError, TypeError, RecursionError):
        _say_unwritten(config, diagnostic_sink)
        return False
    return True


# Windows refuses `os.replace` onto a file something else has open, and an indexer or scanner that
# read the previous version holds it for an instant. The hosted Windows runner's thread test lost
# saves to that ("could not write the annotation store" for words one retry from landing), so a
# refusal is tried again a few times over about a third of a second before it is a failed save.
# Only `PermissionError`, which is what Windows raises for it: a full disk or a missing directory
# fails at once.
_REPLACE_ATTEMPTS = 6
_REPLACE_PAUSE_SECONDS = 0.02


def _replace_over(tmp: str, target: str, **options: Any) -> None:
    for attempt in range(1, _REPLACE_ATTEMPTS + 1):
        try:
            os.replace(tmp, target, **options)
        except PermissionError:
            if attempt == _REPLACE_ATTEMPTS:
                raise
            time.sleep(_REPLACE_PAUSE_SECONDS * attempt)
        else:
            return


def _say_unwritten(config: RuntimeConfig, diagnostic_sink: Callable[[str], None]) -> None:
    runtime_io.diag(
        "Compass: could not write the annotation store "
        f"{runtime_io.value(annotation_locks.store_path(config))}; "
        "what you typed will be gone at the next collection",
        diagnostic_sink,
    )


def _stored(entries: tuple[Annotation, ...]) -> tuple[dict[str, Any], ...]:
    """The same tuple, spelled the way `state` declares it.

    `state` cannot name `Annotation`: this module imports `state` and the arrow
    runs one way only.
    """
    return cast("tuple[dict[str, Any], ...]", entries)


def claude_owner(config: RuntimeConfig, state: RuntimeState, sid: str) -> str | None:
    """Re-resolve even a warm board. A first save has no stored owner to compare."""
    return _board_owner(state, sid, _claude_paths(config).get(sid))


def _board_owner(state: RuntimeState, sid: str, path: str | None) -> str | None:
    owners = state.claude_transcript_owners
    if owners is not None and owners.get(sid) != path:
        return None
    return _native_id(path)


def _unmatched(reason: MutableMapping[str, str | int] | None, message: str) -> str:
    if reason is not None:
        reason.update(code="unmatchable_session", message=message)
    return annotation_words.OUTCOME_REFUSED


def _with_extensions(entry: Annotation, store: _Store | None) -> Annotation:
    """Restore unknown fields only on disk copies, before measuring their size."""
    if not store or not store.originals:
        return entry
    original = store.originals.get((entry["harness"], entry["sid"]))
    if not original or (annotation_records.is_discarded(entry) and "discarded" not in original):
        return entry
    extras = {k: v for k, v in original.items() if k not in Annotation.__annotations__}
    # Revision numbers survive trimming and edits. Never carry old fields to a new revision.
    prior = {
        n: r
        for r in original["revisions"]
        if (n := annotation_records._revision_number(r)) is not None  # noqa: SLF001
    }
    revisions = []
    for revision in entry["revisions"]:
        old = prior.get(revision["n"], {})
        fields = {
            k: v for k, v in old.items() if k not in Revision.__annotations__ and k != "output"
        }
        lines = revision["lines"]
        old_lines = old.get("lines")
        if isinstance(old_lines, list) and len(old_lines) == len(lines):
            lines = tuple(
                cast(
                    "OutcomeLine",
                    {
                        **{k: v for k, v in raw.items() if k not in OutcomeLine.__annotations__},
                        **line,
                    },
                )
                for raw, line in zip(old_lines, lines, strict=True)
            )
        revisions.append({**fields, **revision, "lines": lines})
    return cast("Annotation", {**extras, **entry, "revisions": tuple(revisions)})


def _commit(  # noqa: PLR0913 - independent write guards and receipts
    config: RuntimeConfig,
    state: RuntimeState,
    store: _Store,
    key: tuple[str, str],
    entries: Iterable[Annotation],
    *,
    expected_resume_id: str | None = None,
    reason: MutableMapping[str, str | int] | None = None,
    diagnostic_sink: Callable[[str], None],
    rollout: tuple[str, CodexOwner] | None = None,
    preserve_intent: bool = False,
    unmatched_message: str = annotation_words.CLAUDE_ID_UNPROVEN,
) -> str:
    """Write one mutator's result: trimmed, the written entry kept, the refused kept raw.

    Inside the caller's `_locked_store`, and the cache set before the write, as
    every mutator did before this was shared. Every raw entry goes back as it was:
    a mutator refuses a session held raw before it reaches here (`_held`).
    """
    if claude_prefix(*key):
        native = claude_owner(config, state, key[1])
        previous = find(store.entries, *key)
        if (
            not native
            or (previous and previous.get("claude_id") != native)
            or (expected_resume_id is not None and not _matches_resume(expected_resume_id, native))
        ):
            return _unmatched(reason, unmatched_message)
        entries = tuple(entries)
        target = find(entries, *key)
        if target is not None:
            target["claude_id"] = native
    if rollout:
        path, owner = rollout
        if state.codex_note_paths.get(key[1]) != path or not codex.same_owner(
            config, state, path, owner
        ):
            return _unmatched(reason, annotation_words.CODEX_SCAN_INCOMPLETE)
    raw = store.kept_raw
    kept = _kept(config, entries, keep=key, raw=raw, store=store)
    if kept is None:
        return annotation_words.OUTCOME_UNWRITABLE
    if preserve_intent:
        kept_keys = {(entry["harness"], entry["sid"]) for entry in kept}
        if any(
            entry["revisions"] and (entry["harness"], entry["sid"]) not in kept_keys
            for entry in store.entries
        ):
            return annotation_words.OUTCOME_UNWRITABLE
    _cache(state, kept)
    if not store.writable:
        _say_unwritten(config, diagnostic_sink)
        return annotation_words.OUTCOME_UNWRITABLE
    return (
        annotation_words.OUTCOME_STORED
        if save(
            config,
            tuple(_with_extensions(entry, store) for entry in kept),
            diagnostic_sink=diagnostic_sink,
            raw=raw,
        )
        else annotation_words.OUTCOME_UNWRITABLE
    )


def _damaged_number(value: dict[str, Any]) -> bool:
    # An unknown revision shape alone does not prove damage.
    revisions = value.get("revisions")
    return isinstance(revisions, list) and any(
        isinstance(r, dict) and "goal" in r and annotation_records._revision_number(r) is None  # noqa: SLF001
        for r in revisions
    )


def _remember_held(state: RuntimeState, store: _Store) -> None:
    state.annotations_unproven = store.unproven
    state.annotations_held = frozenset(
        annotation_records._key(value.get("harness"), value.get("sid"))  # noqa: SLF001
        for value in store.kept_raw
    )
    state.annotations_damaged = frozenset(
        annotation_records._key(value.get("harness"), value.get("sid"))  # noqa: SLF001
        for value in store.kept_raw
        if _damaged_number(value)
    )


def _held(store: _Store, key: tuple[str, str]) -> dict[str, Any] | None:
    """The raw entry this build refused on read, if any."""
    return next(
        (
            value
            for value in store.kept_raw
            if annotation_records._key(value.get("harness"), value.get("sid")) == key  # noqa: SLF001
        ),
        None,
    )


def _unwritten(  # noqa: PLR0913 - independent write guards and receipts
    config: RuntimeConfig,
    state: RuntimeState,
    store: _Store | None,
    key: tuple[str, str],
    reason: MutableMapping[str, str | int] | None = None,
    expected_resume_id: str | None = None,
    expected_revision: int | None = None,
    *,
    require_current_revision: bool = False,
    unmatched_message: str = annotation_words.CLAUDE_ID_UNPROVEN,
) -> str:
    """Why a write to this session must not go ahead, or "" when it may.

    Busy (another dashboard held the lock), a file this build cannot trust,
    or this session's own entry held raw, in that order.
    """
    if store is None:
        return annotation_words.OUTCOME_UNWRITABLE
    if not store.trusted:
        return annotation_words.OUTCOME_UNTRUSTED
    if key[0] == "codex" and key[1] in state.codex_collisions | state.codex_unverified:
        return _unmatched(
            reason,
            annotation_words.CODEX_ID_COLLISION
            if key[1] in state.codex_collisions
            else codex_advice(key[1], state.codex_undeclared),
        )
    held = _held(store, key)
    # Even repeats and empty labels acknowledge a save without reaching _commit.
    if claude_prefix(*key):
        native = claude_owner(config, state, key[1])
        previous = find(store.entries, *key)
        # None is a local writer. An empty string is an HTTP draft missing its
        # proof. Group changes and discards require a live matching revision
        # in its place. Plain goal edits keep their existing stale-save rules.
        current = previous["revisions"][-1]["n"] if previous and previous["revisions"] else 0
        if (
            key[1] in store.unproven
            or not native
            or (held and held.get("claude_id") != native)
            or (previous and previous.get("claude_id") != native)
            or (expected_resume_id and not _matches_resume(expected_resume_id, native))
            or (
                not held
                and expected_resume_id == ""
                and (
                    not current
                    or expected_revision == 0
                    or (
                        require_current_revision
                        and (type(expected_revision) is not int or expected_revision != current)
                    )
                )
            )
        ):
            return _unmatched(reason, unmatched_message)
    if held:
        if reason is not None:
            why = (
                annotation_records.DAMAGED_REVISION
                if _damaged_number(held)
                else annotation_records.UNREADABLE_REVISION
            )
            if isinstance(held, _RejectedDiscard):
                why = "Back up compass-annotations.json and repair this session's discard time."
            reason.update(
                code="unreadable_revision",
                message=why + " Your changes weren't saved. Keep a copy of what you typed.",
            )
        return annotation_words.OUTCOME_UNREADABLE
    return ""


def _cache(state: RuntimeState, entries: tuple[Annotation, ...]) -> None:
    """Set this process's copy from a read made under the store's lock, the caller holding it.

    Every caller read the file whole, so the board's unreadable-store notice
    comes down with it rather than waiting for the next collection.
    """
    state.annotations = _stored(entries)
    state.annotations_trusted = True


def codex_conflicts(ids: set[str]) -> frozenset[str]:
    spellings = Counter(sid.strip() for sid in ids)
    return frozenset(sid for sid, count in spellings.items() if count > 1)


def remember_codex_paths(
    state: RuntimeState, witnesses: dict[str, str | None], conflicts: frozenset[str]
) -> None:
    # Under annotation_lock. Keep every spelling's paths through unreadable
    # heads and cache eviction until a complete board can retire the conflict.
    for path, raw in witnesses.items():
        if raw is not None and raw.strip() in conflicts:
            state.codex_conflict_paths.setdefault(raw.strip(), {}).setdefault(raw, set()).add(path)


def codex_advice(sid: str, undeclared: frozenset[str]) -> str:
    return (
        annotation_words.CODEX_UNDECLARED
        if sid in undeclared
        else annotation_words.CODEX_SCAN_INCOMPLETE
    )


def _remember_note_witnesses(
    state: RuntimeState,
    keys: frozenset[str],
    witnesses: dict[str, str | None],
    occupied: set[str],
    *,
    incomplete: bool,
) -> None:
    # A retired spelling can return without changing either timestamp.
    # Keep its path eligible for rereads, independently of the selected owner.
    state.codex_note_witnesses = frozenset(
        (sid, path)
        for sid, path in state.codex_note_witnesses
        if sid in keys and (incomplete or path in occupied)
    ) | frozenset(
        (raw.strip(), path)
        for path, raw in witnesses.items()
        if raw is not None and raw.strip() in keys
    )


def _pending_codex_paths(state: RuntimeState, sid: str) -> set[str]:
    # A first edit has no stored path. Capture the roots the reader saw
    # before the locked scan replaces the previous inventory.
    with state.cache_lock:
        return {
            path
            for path, (_, meta) in state.codex_heads.items()
            if meta.get("owner") and not meta["subagent"] and meta["session_id"] == sid
        }


def _check_codex(
    config: RuntimeConfig,
    state: RuntimeState,
    store: _Store,
    target: tuple[str, str] | None = None,
    scan: codex.RolloutScan | None = None,
) -> frozenset[str]:
    """Check rollout heads under the note lock. Cached rows cannot authorize a write.

    This also protects a cold reading or unrelated save before the first board
    collection. Only a successful Show all collection can retire known conflicts.
    """
    keys = frozenset(sid for harness, sid in store.originals or {} if harness == "codex")
    pending = ""
    if target and target[0] == "codex" and target[1] not in keys:
        pending = target[1]
        keys |= {pending}
    if not keys:
        state.codex_note_paths.clear()
        state.codex_note_witnesses = frozenset()
        return frozenset()
    previous = state.codex_collisions | state.codex_unverified, state.codex_undeclared
    try:
        scan = scan or codex.RolloutScan()
        # A session request can reuse its scan across two views. Another
        # note check in between takes precedence over that earlier evidence.
        if scan.generation != state.codex_scan_generation:
            scan.result = None
            scan.error = None
        state.codex_scan_generation += 1
        scan.generation = state.codex_scan_generation
        prior = _pending_codex_paths(state, pending) if pending else set()
        found, rollouts, _ = scan.read(config, state, verify=keys)
        ids = {sid for sid in found if isinstance(sid, str)}
        state.codex_collisions |= codex_conflicts(ids)
        witnesses = scan.witnesses()
        remember_codex_paths(state, witnesses, state.codex_collisions)
        # The collector already prefers a declaration to a filename. Only
        # the winning root can say whether the note has an owner.
        undeclared = scan.unverified_roots()
        missing = {sid.strip() for sid in undeclared if isinstance(sid, str)}
        occupied = {path for _, _, path, _ in rollouts}
        _remember_note_witnesses(state, keys, witnesses, occupied, incomplete=scan.incomplete)
        # History includes departed sessions. Only a positive replacement
        # can disprove a first edit based on a previously cached declaration.
        paths = {sid: path for sid, path in state.codex_note_paths.items() if sid in keys}
        paths.update((pending, path) for path in sorted(prior) if witnesses.get(path))
        for sid in keys:
            if sid in found and sid not in missing:
                paths[sid] = found[sid][1]
            elif paths.get(sid) in occupied:
                missing.add(sid)
        undeclared.update(missing - ids)
        state.codex_note_paths = paths
        failed = scan.incomplete
        if scan.verified_sibling:
            missing.update(keys - {scan.verified_sibling})
            failed = False
    except Exception:  # noqa: BLE001 - match the collector's failure boundary
        failed = True
    state.codex_unverified = keys if failed else keys & missing
    state.codex_undeclared = frozenset() if failed else keys & undeclared
    withheld = state.codex_collisions | state.codex_unverified
    if (withheld, state.codex_undeclared) != previous:
        state.snapshot.clear()
    return withheld & keys


def refresh(
    config: RuntimeConfig,
    state: RuntimeState,
    *,
    create_lock: bool = True,
    codex_scan: codex.RolloutScan | None = None,
) -> tuple[Annotation, ...]:
    """Re-read the store into this process's copy, and return it.

    Two dashboards can bind on one machine and the file is the record, so a save
    made in one is picked up by the other on its next collection. Whether the
    file could be read whole is kept beside it, for `store_notice`.

    Read under the writers' locks. Windows refuses a rename onto a file another
    handle has open, so a read made outside them held its handle across the
    other dashboard's write and could fail that save; and a save here could
    commit between the read and the copy, which an older version answered by
    keeping the save's copy and returning early, leaving the store notice one
    collection stale. When the locks stay held past `_REFRESH_LOCK_WAIT_SECONDS`
    a write is in progress or stuck, and the copy this process has is kept
    rather than read under it: the next collection reads again. A first
    collection has no copy, and giving up would show every session as one
    nobody typed against and record the words leaving history and coming back,
    so it waits as long as a save does.

    `create_lock` False never makes a lock file that is not there, and reads
    under this process's locks alone when there is none: `--diagnose` writes
    nothing. A serving collection keeps the default, because only a lock file
    lets it keep out of another dashboard's rename.
    """
    if not config.annotations_enabled:
        with state.annotation_lock:
            state.annotations = ()
            state.annotations_trusted = True
            state.annotations_unproven = frozenset()
            state.annotations_held = frozenset()
            state.annotations_damaged = frozenset()
        return ()
    # No file, so no handle to hold open, and a collection on a home that never
    # saved makes no lock file there (`--diagnose` writes nothing). Checked
    # again under `annotation_lock`, which a save here holds from its read
    # through its rename, so a first save cannot be emptied by this answer.
    with state.annotation_lock:
        if not os.path.lexists(annotation_locks.store_path(config)):
            state.annotations = ()
            state.annotations_trusted = True
            state.annotations_unproven = frozenset()
            state.annotations_held = frozenset()
            state.annotations_damaged = frozenset()
            state.codex_note_witnesses = frozenset()
            return ()
        cold = state.annotations is None
    wait = annotation_locks._STORE_LOCK_WAIT_SECONDS if cold else _REFRESH_LOCK_WAIT_SECONDS  # noqa: SLF001
    with annotation_locks._store_locks(  # noqa: SLF001
        config, state, wait=wait, make_home=False, create_lock=create_lock
    ) as held:
        if held in (_QUEUED, runtime_io.LOCK_BUSY):
            with state.annotation_lock:
                return cast("tuple[Annotation, ...]", state.annotations or ())
        # Every other answer holds `annotation_lock` and this process's writer
        # lock. Without the OS lock (a filesystem that cannot lock, a lock file
        # that cannot be made or opened, or none made for `--diagnose`) the
        # read is the one it always was: this process's own saves cannot run
        # beside it either.
        store = _read_store(config)
        if create_lock and held == runtime_io.LOCK_HELD:
            store = _repair_locked(config, store, print, state)
        _check_codex(config, state, store, scan=codex_scan)
        state.annotations = _stored(store.entries)
        state.annotations_trusted = store.trusted
        _remember_held(state, store)
        return store.entries


class Fresh(NamedTuple):
    """`fresh`'s answer: the entries, or None and why there are none."""

    entries: tuple[Annotation, ...] | None
    refusal: str = ""


def fresh(
    config: RuntimeConfig,
    state: RuntimeState,
    diagnostic_sink: Callable[[str], None] = print,
) -> Fresh:
    """The store as it is on disk now, read under its lock, or why it cannot be.

    For a press about to hand an entry to the model: this process's copy
    misses a save another dashboard made since the last collection, and the
    file read under the lock cannot be a write half done (wire review F3).
    No entries when the lock stayed busy (`FRESH_BUSY`), or the lock file
    refuses this user or the file cannot be trusted (`FRESH_UNAVAILABLE`), so
    the press can say which rather than that no session has words.
    """
    why: list[str] = []
    with _locked_store(config, state, diagnostic_sink, why=why) as store:
        if store is None:
            return Fresh(None, why[0] if why else annotation_locks.FRESH_BUSY)
        if not store.trusted:
            return Fresh(None, annotation_locks.FRESH_UNAVAILABLE)
        _cache(state, store.entries)
        return Fresh(_visible(config, state, store.entries))


def store_notice(state: RuntimeState) -> str:
    """The board's sentence while the store cannot be read, or nothing."""
    return "" if state.annotations_trusted else annotation_words.STORE_UNREADABLE


def active(config: RuntimeConfig, state: RuntimeState) -> tuple[Annotation, ...]:
    """This process's copy, loading it once if no collection has run yet."""
    with state.annotation_lock:
        cached = state.annotations
    entries = refresh(config, state) if cached is None else cast("tuple[Annotation, ...]", cached)
    return _visible(config, state, entries)


def without_codex_collisions(
    entries: tuple[Annotation, ...], collisions: frozenset[str]
) -> tuple[Annotation, ...]:
    if not collisions:
        return entries
    return tuple(e for e in entries if e["harness"] != "codex" or e["sid"] not in collisions)


def _visible(
    config: RuntimeConfig, state: RuntimeState, entries: tuple[Annotation, ...]
) -> tuple[Annotation, ...]:
    entries = without_codex_collisions(entries, state.codex_collisions | state.codex_unverified)
    # History and a reading can open before the next collection sees a replacement.
    if not any(claude_prefix(e["harness"], e["sid"]) for e in entries):
        return entries
    paths = _claude_paths(config)
    return tuple(
        entry
        for entry in entries
        if not claude_prefix(entry["harness"], entry["sid"])
        or (
            entry.get("claude_id")
            and entry["claude_id"] == _board_owner(state, entry["sid"], paths.get(entry["sid"]))
        )
    )


def held_key(held: frozenset[tuple[str, str]], harness: Any, sid: Any) -> bool:
    """Whether the last read refused this session's own entry (`RuntimeState.annotations_held`)."""
    return annotation_records._key(harness, sid) in held  # noqa: SLF001


def find(entries: Iterable[Annotation], harness: Any, sid: Any) -> Annotation | None:
    """The annotation bound to this exact session, or nothing.

    Claude prefix entries have already passed the private owner check on load.
    """
    key = annotation_records._key(harness, sid)  # noqa: SLF001
    for entry in entries:
        if (entry["harness"], entry["sid"]) == key:
            return entry
    return None


def _carried(existing: Annotation, updated: Annotation) -> Annotation:
    """Copy every optional field the caller did not set onto the new entry.

    Three mutators rebuild this dict from scratch and each one must carry
    every optional field, so the list lives once. A mutator that forgets one
    silently discards the reader's reading, and nothing about the row would
    look wrong afterwards.
    """
    # The mark was about the reading a new one replaces, so it stays behind. Earlier departures
    # are the new reading's to decide (`_departures_cleared`), so they do too.
    fresh = "assessment" in updated
    for name in (
        "group",
        "long_incarnation",
        "long_receipts",
        "settled",
        "assessment",
        "reading_evidence",
        "reading_completed_at",
        "reading_generation",
        "reading_diagnostic",
        "prompt_sizing",
        "long_diagnostic",
        "readings",
        "check_attempts",
        "withheld",
        "withheld_spent",
        "withheld_at",
        "jobs",
        "not_accurate",
        "prior_departures",
        "claude_id",
    ):
        # The record is the replaced reading's, never the new one's (`_record` sets the new one's).
        if fresh and name in {
            "not_accurate",
            "prior_departures",
            "reading_evidence",
            "reading_completed_at",
            "reading_generation",
        }:
            continue
        if name not in updated and name in existing:
            updated[name] = existing[name]
    updated["long_diagnostic"] = reading_long_diagnostics.validate(updated.get("long_diagnostic"))
    # Validated on every rebuild, and absent rather than None when there is none.
    sizing = analyze_diagnostics.prompt_sizing(updated.pop("prompt_sizing", None))
    if sizing is not None:
        updated["prompt_sizing"] = sizing
    # Words the reader changed are not what an earlier departure was about.
    priors = annotation_records._prior_departures(  # noqa: SLF001
        updated.pop("prior_departures", ()),
        updated["revisions"][-1] if updated["revisions"] else None,
    )
    if priors:
        updated["prior_departures"] = priors
    return updated
