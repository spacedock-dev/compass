"""Private status-word diagnostics from the board's last complete tracker reads."""

from __future__ import annotations

import base64
import json
import os
import re
import threading
import unicodedata
from dataclasses import dataclass

from compass_runtime import io, records

from . import markdown, model
from .settings import digest_on_disk
from .tracker_source import MAX_SOURCES

MAX_WORDS = 20
MAX_WORD_CHARS = 64
_MAX_BYTES = 64 * 1024
_FUTURE_SECONDS = 60
_LOCK_FILENAME = "compass-plan-tracker-status.lock"
_LOCK_WAIT_SECONDS = 0.25
_DIGEST = re.compile(r"[0-9a-f]{64}")
_FIELDS = frozenset({"read_at", "settings", "unmapped", "truncated"})
# On filesystems that emulate flock with process locks, two board threads must still serialize.
_WRITE_LOCK = threading.Lock()


# The letter and mark categories also include a few invisible fillers and selectors.
_HIDDEN_LABEL_CHARS = re.compile(
    r"[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u3164"
    r"\ufe00-\ufe0f\uffa0\U000e0100-\U000e01ef]"
)
_SEPARATORS = " ,'-\u2019"
_TOKEN_OR_LONG_NUMBER = re.compile(
    r"\d{4}|\b[0-9a-f]{24,}\b|\b(?=[a-z0-9]{24,}\b)[a-z0-9]*[0-9][a-z0-9]*\b",
    re.IGNORECASE,
)


def status_word(text: str) -> str:
    if (
        len(text) <= MAX_WORD_CHARS
        and any(char.isalpha() for char in text)
        and all(
            char.isalpha()
            or unicodedata.category(char).startswith("M")
            or char.isdecimal()
            or char in _SEPARATORS
            for char in text
        )
        and _HIDDEN_LABEL_CHARS.search(text) is None
        and _TOKEN_OR_LONG_NUMBER.search(text) is None
        and records.redact_secrets(text) == text
        and not _joined_credential(text)
    ):
        return text
    return markdown.STATUS_UNKNOWN


def _joined_credential(text: str) -> bool:
    # A hyphen can join a credential to a label and hide the credential's opening boundary.
    # Scan the remaining text after each hyphen so hyphens within the credential stay intact.
    # Splitting at spaces, commas or apostrophes adds nothing the whole-word scan misses, and it
    # exposes phrases such as "Basic JavaScript" that the redactor reads as a credential cue.
    # The redactor does not read a cue word glued behind a hyphen as a cue, so the rescan holds a
    # value behind a lone cue word to its own shape: "Docs-Basic JavaScript" is a label, a base64
    # value is not. Any other cue, such as a login before a password, still refuses.
    return any(
        not cued or not _named_after_cue(" ".join(cue.split()).casefold(), value)
        for index, char in enumerate(text)
        if char == "-"
        for cue, value, cued in records.secret_values(text[index + 1 :])
    )


# Only the cues that real status labels need. A word after Token, NTLM or Negotiate refuses.
_LONE_CUES = frozenset({"basic", "default password"})


def _named_after_cue(cue: str, value: str) -> bool:
    # Short base64 can have a word's letters and capitals, so after Basic a value that decodes
    # to name:password refuses even when it is shaped like a word.
    return (
        cue in _LONE_CUES
        and not _credential_shaped(value)
        and not (cue == "basic" and _basic_pair(value))
    )


def _credential_shaped(value: str) -> bool:
    # A hyphen joins a passphrase's words as readily as a label's, so it refuses the value.
    # 16 characters is the length the redactor's own cue rules read as a credential.
    pieces = value.split()
    return (
        "-" in value
        or not pieces
        or any(len(piece) >= 16 or _WORD_CASE.fullmatch(_case(piece)) is None for piece in pieces)
    )


def _basic_pair(value: str) -> bool:
    try:
        decoded = base64.b64decode(value + "=" * (-len(value) % 4), validate=True).decode()
    except ValueError:  # binascii.Error, UnicodeDecodeError and non-ASCII text
        return False
    return ":" in decoded and decoded.isprintable()


# Lowercase, capitalised or camel-case words; each capital leads at least two lowercase letters.
_WORD_CASE = re.compile(r"l*(?:Ul{2,})*")


def _case(piece: str) -> str:
    return "".join("U" if char.isupper() else "l" if char.islower() else "x" for char in piece)


class UnmappedWords:
    def __init__(self) -> None:
        self._words: dict[str, None] = {}
        self._truncated = False

    def add(self, raw: str) -> None:
        if self._truncated:
            return
        word = status_word(raw)
        if word not in self._words:
            if len(self._words) == MAX_WORDS:
                self._truncated = True
            else:
                self._words[word] = None

    def snapshot(self) -> model.StatusWords:
        return model.StatusWords(tuple(self._words), self._truncated)


@dataclass(frozen=True)
class Snapshot:
    read_at: float
    words: model.StatusWords


def _path(home: str, position: int) -> str:
    # One slot per declaration allows parallel sources to replace their own records independently.
    # The settings digest stops a reused position from naming an earlier source's words.
    return os.path.join(home, f"compass-plan-tracker-status-{position}.json")


def forget(home: str) -> bool:
    root = os.path.abspath(home)
    cleared = True
    for position in range(1, MAX_SOURCES + 1):
        try:
            os.unlink(_path(root, position))
        except FileNotFoundError:
            pass
        except OSError:
            cleared = False
    return cleared


def save(home: str, position: int, settings: str, words: model.StatusWords, *, now: float) -> None:
    data = json.dumps(
        {
            "read_at": now,
            "settings": settings,
            "unmapped": words.unmapped,
            "truncated": words.truncated,
        },
        ensure_ascii=True,
        allow_nan=False,
        separators=(",", ":"),
    )
    if len(data) <= _MAX_BYTES:
        root = os.path.abspath(home)
        with (
            _WRITE_LOCK,
            io.held_file_lock(
                os.path.join(root, _LOCK_FILENAME), wait=_LOCK_WAIT_SECONDS, root=root
            ) as held,
        ):
            if held != io.LOCK_HELD:
                return
            # An independently serving board can still hold a result for an earlier settings file.
            # Read after taking the lock so it cannot overwrite a newer board's publication.
            if digest_on_disk(root) == settings:
                io.atomic_write_owner_only(_path(root, position), data, root=root)


def load(home: str, position: int, settings: str, *, now: float) -> Snapshot | None:
    if not _DIGEST.fullmatch(settings):
        return None
    root = os.path.abspath(home)
    try:
        with os.fdopen(io.open_regular(_path(root, position), root=root), "rb") as stream:
            if os.fstat(stream.fileno()).st_nlink != 1:
                return None
            raw = stream.read(_MAX_BYTES + 1)
        if len(raw) > _MAX_BYTES:
            return None
        entry = json.loads(
            raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_refuse_constant
        )
        return _parse(entry, settings, now)
    except (OSError, ValueError, RecursionError):
        return None


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    entry: dict[str, object] = {}
    for key, value in pairs:
        if key in entry:
            raise ValueError
        entry[key] = value
    return entry


def _refuse_constant(_constant: str) -> object:
    raise ValueError


def _parse(entry: object, settings: str, now: float) -> Snapshot | None:
    if not isinstance(entry, dict) or entry.keys() != _FIELDS or entry["settings"] != settings:
        return None
    read_at, words, truncated = entry["read_at"], entry["unmapped"], entry["truncated"]
    if (
        not isinstance(read_at, (int, float))
        or isinstance(read_at, bool)
        or not 0 <= read_at <= now + _FUTURE_SECONDS
    ):
        return None
    if (
        type(truncated) is not bool
        or not isinstance(words, list)
        or len(words) > MAX_WORDS
        or (truncated and len(words) != MAX_WORDS)
    ):
        return None
    if not all(isinstance(word, str) and word == status_word(word) for word in words):
        return None
    if len(set(words)) != len(words):
        return None
    return Snapshot(read_at, model.StatusWords(tuple(words), truncated))
