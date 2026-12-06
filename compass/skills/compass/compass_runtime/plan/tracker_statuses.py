"""Private status-word diagnostics from the board's last complete tracker reads."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass

from compass_runtime import io, records
from compass_runtime.terminal_sessions import printable_text

from . import markdown, model

MAX_WORDS = 20
MAX_WORD_CHARS = 256
_MAX_BYTES = 64 * 1024
_FUTURE_SECONDS = 60


def status_word(text: str) -> str:
    if (
        all(word.isalpha() for word in text.replace("-", " ").split(" "))
        and records.redact_secrets(text) == text
    ):
        return printable_text(text)
    return markdown.STATUS_UNKNOWN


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
        io.atomic_write_owner_only(_path(root, position), data, root=root)


def load(home: str, position: int, settings: str, *, now: float) -> Snapshot | None:
    root = os.path.abspath(home)
    try:
        with os.fdopen(io.open_regular(_path(root, position), root=root), "rb") as stream:
            if os.fstat(stream.fileno()).st_nlink != 1:
                return None
            raw = stream.read(_MAX_BYTES + 1)
        if len(raw) > _MAX_BYTES:
            return None
        return _parse(json.loads(raw), settings, now)
    except (OSError, ValueError, RecursionError):
        return None


def _parse(entry: object, settings: str, now: float) -> Snapshot | None:
    if not isinstance(entry, dict) or entry.get("settings") != settings:
        return None
    read_at, words, truncated = entry.get("read_at"), entry.get("unmapped"), entry.get("truncated")
    if (
        not isinstance(read_at, (int, float))
        or isinstance(read_at, bool)
        or not 0 <= read_at <= now + _FUTURE_SECONDS
    ):
        return None
    if type(truncated) is not bool or not isinstance(words, list) or len(words) > MAX_WORDS:
        return None
    if not all(
        isinstance(word, str)
        and len(word) <= MAX_WORD_CHARS
        and (word == markdown.STATUS_UNKNOWN or word == status_word(word))
        for word in words
    ):
        return None
    return Snapshot(read_at, model.StatusWords(tuple(words), truncated))
