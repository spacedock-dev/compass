"""Private status-word diagnostics from the board's last complete tracker reads."""

from __future__ import annotations

import base64
import json
import os
import re
import threading
import unicodedata
from dataclasses import dataclass

from compass_runtime import io
from compass_runtime.redaction import flags, recognition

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


def _valid_stored_word(text: str) -> bool:
    return (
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
        and not _credential_in_label(text)
    )


def status_word(text: str) -> str:
    return _screen_flags(text) if _valid_stored_word(text) else markdown.STATUS_UNKNOWN


# The record redactor needs evidence in the value before it masks some schemes. A short
# status can instead refuse the entire label, even when no value was marked.
_STATUS_CUE = re.compile(
    r"\b(?P<cue>basic|default[ -]+password|token|bearer|ntlm|negotiate|authorization"
    r"|(?:login|machine)[ -]+\S+[ -]+password)\b(?P<join>[ ,'\u2019-]+)(?=\S)",
    re.IGNORECASE,
)
# A netrc entry puts a machine, login or account before "default password <word>".
_NETRC_ENTRY = re.compile(r"\b(?:machine|login|account)\b", re.IGNORECASE)


# These flags already invalidated a stored record before the command flag screen
# widened. Keep checking them even against a preceding word.
_STORED_FLAGS = {
    "--password",
    "--passwd",
    "--token",
    "--secret",
    "--secret-string",
    "--api-key",
    "--apikey",
}
# Retain explicit credential cues even inside a word. For other flags the
# double hyphen can be a dash, as in Waiting--auth review or Review--pass rate.
_EXPLICIT_FLAGS = {"--client-secret", "--access-token", "--bearer", "--passphrase"}
_STATUS_FLAGS = flags.CREDENTIAL_FLAGS | _STORED_FLAGS | _EXPLICIT_FLAGS
# Unlike \w, the label grammar keeps a combining mark with the preceding word.
_FLAG_BOUNDARY = rf"(?<![^{re.escape(_SEPARATORS)}])"
_SEPARATOR = rf"[{re.escape(_SEPARATORS)}]"
_LABEL_CHAR = rf"[^{re.escape(_SEPARATORS)}]"
# A value may open with a combining mark, which \w does not match.
_VALUE_FOLLOWS = rf"(?={_SEPARATOR}+{_LABEL_CHAR})"


def _flag_names(flags: set[str] | frozenset[str]) -> str:
    # Commit to the longest name before looking for a value. Otherwise --secret
    # can take the last part of --secret-string as its value.
    # In --secret-stringmore only --secret is a complete name.
    names = "|".join(map(re.escape, sorted(flags, key=len, reverse=True)))
    return rf"(?>(?:{names})(?={_SEPARATOR}|$))"


_STORED_FLAG = re.compile(_flag_names(_STORED_FLAGS) + _VALUE_FOLLOWS, re.IGNORECASE)
# A single-dash flag like -pass cannot start at the second dash of --pass.
_FLAG_BEFORE_VALUE = re.compile(
    "(?>"
    + _FLAG_BOUNDARY
    + r"(?:(?=--)|(?<!-))"
    + "(?:"
    + flags.COMPOUND_CREDENTIAL_FLAG
    + rf"(?={_SEPARATOR}|$)|"
    + _flag_names(_STATUS_FLAGS - _STORED_FLAGS)
    + ")|"
    + _flag_names(_EXPLICIT_FLAGS)
    + ")"
    + _VALUE_FOLLOWS,
    re.IGNORECASE,
)
# Don't read the second hyphen of --passenger as the start of -pVALUE.
_FLAG_WITH_JOINED_VALUE = re.compile(
    _FLAG_BOUNDARY
    + r"(?<!-)(?:"
    + "|".join(map(re.escape, sorted(flags.JOINED_CREDENTIAL_FLAGS)))
    + rf"){_LABEL_CHAR}",
    re.IGNORECASE,
)


def _label_cues(text: str) -> str:
    # Hyphens normally introduce values. Only strip a terminal source
    # suffix on a long flag, keeping all earlier cues and their operands.
    stem, _, source = text.rpartition("-")
    if source.lower() in ("file", "stdin") and (flag := re.search(r"(?:^|[ ,])(--[\w-]+)$", stem)):
        name = flag[1].lower()
        if name in _STATUS_FLAGS or re.fullmatch(flags.COMPOUND_CREDENTIAL_FLAG, name):
            return stem
    return text


def _screen_flags(text: str) -> str:
    cues = _label_cues(text)
    if _FLAG_BEFORE_VALUE.search(cues) or _FLAG_WITH_JOINED_VALUE.search(cues):
        return markdown.STATUS_UNKNOWN
    return text


def _credential_in_label(label: str) -> bool:
    text = _label_cues(label)
    if _STORED_FLAG.search(text):
        return True
    allowed = None
    match = _STATUS_CUE.search(text)
    if match:
        prefix = text[: match.start()]
        cue = " ".join(match["cue"].replace("-", " ").split()).casefold()
        value = text[match.end() :]
        # Judge the entire tail. A second word can hide a later value from a one-word scan.
        if not (
            match["join"].isspace()
            and not (cue == "default password" and _NETRC_ENTRY.search(prefix))
            and (
                (
                    prefix.endswith((" ", "-"))
                    and any(char.isalpha() for char in prefix)
                    and _named_after_cue(cue, value)
                )
                or _lowercase_after_scheme(cue, value)
            )
        ):
            return True
        allowed = (match[0], value)

    # Retry after each hyphen, since a hyphen can hide the opening boundary of a credential.
    # Keep the original cue for comparison. A flag's own double hyphen is screened above.
    return any(
        not cued or (head, body) != allowed
        for boundary in re.finditer(r"^|(?<=-)", label)
        for head, body, cued in recognition.secret_values(
            label[boundary.start() :], stored_label=True
        )
    )


def _named_after_cue(cue: str, value: str) -> bool:
    return (
        cue in {"basic", "default password"}
        and len(value) < 16
        and _WORD_CASE.fullmatch(_case(value)) is not None
        and not _encoded_credential(cue, value)
    )


# A lone lowercase word after a scheme names a step, as in "Token review". A password can be
# a plain word, so the login and default password cues never take this route.
_SCHEME_CUES = frozenset({"basic", "token", "bearer", "ntlm", "negotiate", "authorization"})
_LOWERCASE_WORD = re.compile(r"[a-z]{1,15}")


def _lowercase_after_scheme(cue: str, value: str) -> bool:
    # Random base64 is almost never all lowercase, so only a decoded login refuses one here.
    return (
        cue in _SCHEME_CUES
        and _LOWERCASE_WORD.fullmatch(value) is not None
        and not _encoded_credential(cue, value, canonical=False)
    )


def _encoded_credential(cue: str, value: str, *, canonical: bool = True) -> bool:
    # A decoded login refuses either cue, even with nonzero pad bits. After Basic, any
    # canonical base64 is ambiguous, including eight letters with one initial capital.
    # A lone trailing character cannot be padded. The complete groups can still
    # contain the colon, but only the original word can pass the round trip.
    candidate = value[:-1] if cue == "basic" and len(value) % 4 == 1 else value
    try:
        decoded = base64.b64decode(candidate + "=" * (-len(candidate) % 4), validate=True)
    except ValueError:
        return False
    return b":" in decoded or (
        canonical and cue == "basic" and base64.b64encode(decoded).decode().rstrip("=") == value
    )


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
    if not all(isinstance(word, str) and _valid_stored_word(word) for word in words):
        return None
    if len(set(words)) != len(words):
        return None
    # An older board could save labels now withheld by the expanded flag screen.
    # Validate counts and uniqueness before different names collapse to one placeholder.
    screened = dict.fromkeys(_screen_flags(word) for word in words)
    return Snapshot(read_at, model.StatusWords(tuple(screened), truncated))
