"""Closed grammar fields and the validation shared by plan declarations."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from compass_runtime.redaction import rows

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable


class SettingsError(ValueError):
    """The settings file is malformed. Details are intentionally kept out of reports."""


class UnknownKeyError(SettingsError):
    """A record carries keys its kind does not take. Names only, never values."""

    def __init__(self, names: tuple[str, ...]) -> None:
        super().__init__()
        self.names = names


MAX_STRING_CHARS = 128
_BIDI_CONTROLS = frozenset(
    "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
)


# Cc, Cs, Zl and Zp are closed sets of code points, so one character class matches the category
# test exactly (`test_plan_settings` checks every code point). The log reader runs this on each
# line under the SessionStart hook's two-second limit, where the per-character loop cost a second.
_NOT_A_LINE = re.compile(
    "[\x00-\x1f\x7f-\x9f\ud800-\udfff\u2028\u2029\ufeff" + "".join(sorted(_BIDI_CONTROLS)) + "]"
)


_PATH_LABEL = re.compile(
    r"(?:^|\s)(?:(?:[a-z]|file):[/\\]|(?:~|\.\.?)?[/\\])(?=\S|$)", re.IGNORECASE
)


def is_path_shaped_label(label: str) -> bool:
    return _PATH_LABEL.search(label) is not None


def is_line(text: str) -> bool:
    return _NOT_A_LINE.search(text) is None


def string(value: object, max_chars: int = MAX_STRING_CHARS) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= max_chars or not is_line(value):
        raise SettingsError
    return value


def integer(value: object, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise SettingsError
    return value


def boolean(value: object) -> bool:
    if not isinstance(value, bool):
        raise SettingsError
    return value


def choice(value: object, options: Iterable[str]) -> str:
    if not isinstance(value, str) or value not in options:
        raise SettingsError
    return value


def array(value: object, limit: int, *, min_items: int = 0) -> list[object]:
    if not isinstance(value, list) or not min_items <= len(value) <= limit:
        raise SettingsError
    return value


def strings(
    value: object, limit: int, max_chars: int = MAX_STRING_CHARS, *, min_items: int = 0
) -> tuple[str, ...]:
    items = tuple(string(item, max_chars) for item in array(value, limit, min_items=min_items))
    if len(set(items)) != len(items):
        raise SettingsError
    return items


def dictionary(value: object) -> dict[str, object]:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise SettingsError
    return value


def keys(value: object, required: str, *, optional: str = "") -> dict[str, object]:
    record = dictionary(value)
    needed = set(required.split())
    allowed = needed.union(optional.split())
    if not needed <= record.keys() <= allowed:
        extra = sorted(record.keys() - allowed)
        if extra:
            raise UnknownKeyError(tuple(extra))
        raise SettingsError
    return record


def folded(value: str) -> str:
    return unicodedata.normalize("NFC", value).casefold()


_FIELD_PATTERNS = {
    "id": re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]*"),
    "goal_id": re.compile(r"[A-Z][A-Z0-9]*"),
    "numbered_goal_id": re.compile(r"[A-Z][0-9]+[a-z]?"),
    "slug": re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*"),
    "word": re.compile(r"[A-Za-z][A-Za-z0-9_-]*"),
    "integer": re.compile(r"[0-9]+"),
}
_FIELD_CAPS = {
    "id": 64,
    "goal_id": 8,
    "numbered_goal_id": 8,
    "slug": 64,
    "integer": 8,
    "word": 32,
    "enum": 64,
    "text": 512,
    "timestamp": 35,
}
_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(\.[0-9]{1,9})?(Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)
TIMESTAMP_FORMS = ("seconds_z", "fraction_z", "offset", "fraction_offset")
MAX_TEMPLATE_CHARS = 4096


def is_slug(text: str) -> bool:
    return (
        1 <= len(text) <= _FIELD_CAPS["slug"]
        and _FIELD_PATTERNS["slug"].fullmatch(text) is not None
    )


def is_safe_lane_id(text: str) -> bool:
    return is_slug(text) and rows.redact_secrets(text) == text


_LANE_TOKEN = re.compile(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*")


def admit_lane_id(word: str, *, fold: bool) -> str | None:
    """One lane ID from source text. Some secret shapes are case-sensitive, so the text is
    checked before folding as well as after."""
    if rows.redact_secrets(word) != word:
        return None
    lane = folded(word) if fold else word
    return lane if is_safe_lane_id(lane) else None


def lane_mentions(word: str, *, fold: bool) -> tuple[str, ...]:
    """Every lane-ID-shaped word in source text, read after secrets are masked."""
    text = rows._base_secrets(word)  # noqa: SLF001
    if fold:
        text = rows._base_secrets(folded(text))  # noqa: SLF001
        word = folded(word)
    text = rows.HEADERS.cover(text, word)
    words = (part for part in _LANE_TOKEN.findall(text) if is_safe_lane_id(part))
    return tuple(dict.fromkeys(words))


def is_goal_id(text: str) -> bool:
    return 1 <= len(text) <= _FIELD_CAPS["goal_id"] and any(
        _FIELD_PATTERNS[kind].fullmatch(text) for kind in ("goal_id", "numbered_goal_id", "integer")
    )


def is_timestamp(text: str, forms: tuple[str, ...] = TIMESTAMP_FORMS) -> bool:
    matched = _TIMESTAMP.fullmatch(text)
    if matched is None:
        return False
    fraction, zone = matched.groups()
    if zone == "Z":
        style = "fraction_z" if fraction else "seconds_z"
    else:
        style = "fraction_offset" if fraction else "offset"
    if style not in forms:
        return False
    try:
        datetime.fromisoformat(text)
    except ValueError:
        return False
    return True


@dataclass(frozen=True)
class Field:
    name: str
    kind: str
    max_chars: int
    values: tuple[str, ...] = ()

    def accepts(self, part: str, timestamps: tuple[str, ...]) -> bool:
        if not 1 <= len(part) <= self.max_chars:
            return False
        if self.kind == "text":
            return True
        if self.kind == "enum":
            return part in self.values
        if self.kind == "timestamp":
            return is_timestamp(part, timestamps)
        return _FIELD_PATTERNS[self.kind].fullmatch(part) is not None


def _field(value: object) -> Field:
    raw = keys(value, "name kind max_chars", optional="values")
    name = string(raw["name"], 24)
    if re.fullmatch(r"[a-z][a-z_0-9]*", name) is None:
        raise SettingsError
    kind = choice(raw["kind"], _FIELD_CAPS)
    max_chars = integer(raw["max_chars"], _FIELD_CAPS[kind])
    if kind == "enum":
        values = strings(raw.get("values"), 32, max_chars, min_items=1)
    elif "values" in raw:
        raise SettingsError
    else:
        values = ()
    return Field(name, kind, max_chars, values)


@dataclass(frozen=True)
class Template:
    tokens: tuple[str | Field, ...]

    @property
    def fields(self) -> tuple[Field, ...]:
        return tuple(part for part in self.tokens if isinstance(part, Field))

    def match(
        self, line: str, *, timestamps: tuple[str, ...] = TIMESTAMP_FORMS
    ) -> dict[str, str] | None:
        if len(line) > MAX_TEMPLATE_CHARS or not is_line(line):
            return None
        matched = self._consume(line, timestamps)
        return matched[0] if matched is not None and not matched[1] else None

    def trailing_text(self, line: str) -> str | None:
        """Recognise the start of a declared row even when its final text field is invalid."""
        last = self.tokens[-1]
        if not isinstance(last, Field) or last.kind != "text":
            return None
        prefix = Template(self.tokens[:-1])
        bounded = line[:MAX_TEMPLATE_CHARS]
        matched = prefix._consume(bounded, TIMESTAMP_FORMS)
        return line[len(bounded) - len(matched[1]) :] if matched is not None else None

    def _consume(self, line: str, timestamps: tuple[str, ...]) -> tuple[dict[str, str], str] | None:
        fields: dict[str, str] = {}
        rest = line
        for index, token in enumerate(self.tokens):
            if isinstance(token, str):
                if not rest.startswith(token):
                    return None
                rest = rest[len(token) :]
                continue
            separator = self.tokens[index + 1] if index + 1 < len(self.tokens) else None
            if isinstance(separator, str):
                end = rest.find(separator)
                if end == -1:
                    return None
            else:
                end = len(rest)
            part, rest = rest[:end], rest[end:]
            if not token.accepts(part, timestamps):
                return None
            fields[token.name] = part
        return fields, rest


def template(value: object, *, allow_inner_text: bool = False) -> Template:
    tokens: list[str | Field] = []
    names: set[str] = set()
    for raw in array(value, 16, min_items=1):
        if isinstance(raw, str):
            literal = string(raw)
            if tokens and isinstance(tokens[-1], str):
                tokens[-1] += literal
            else:
                tokens.append(literal)
            continue
        item = _field(raw)
        if item.name in names or (tokens and isinstance(tokens[-1], Field)):
            raise SettingsError
        tokens.append(item)
        names.add(item.name)
    if not names or (
        not allow_inner_text
        and any(isinstance(token, Field) and token.kind == "text" for token in tokens[:-1])
    ):
        raise SettingsError
    return Template(tuple(tokens))


def templates(value: object) -> tuple[Template, ...]:
    result = tuple(template(item) for item in array(value, 32, min_items=1))
    if len(set(result)) != len(result):
        raise SettingsError
    return result


def word_map(
    value: object, groups: Iterable[str], normalise: Callable[[str], str]
) -> dict[str, str]:
    words = dictionary(value)
    if not 1 <= len(words) <= 64:
        raise SettingsError
    result = {}
    for word, group in words.items():
        name = normalise(string(word, 32))
        if not name.strip() or name in result:
            raise SettingsError
        result[name] = choice(group, groups)
    return result
