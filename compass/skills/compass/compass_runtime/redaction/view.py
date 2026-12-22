"""Decoded cue views and their source offsets."""

from __future__ import annotations

import itertools
import re
import unicodedata
from array import array
from bisect import bisect_right
from html.entities import html5
from typing import TYPE_CHECKING, Final

from .patterns import (
    _BREAK_CHARS,
    _HIDDEN_CHARS_RE,
    _INLINE_MARKUP_START_RE,
    _printable_ascii,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator


# Keep wrapped headers separate so a new match cannot consume an existing
# same-line cue. A Digest parameter list supplies its own evidence.
_SINGLE_BREAK = re.compile(rf"\r\n|[{_BREAK_CHARS}]")


_COMMENT_START_RE: Final = re.compile(r"<!|<\?|</(?=[\t\n\f\r ])")
_COMMENT_END_RE: Final = re.compile(r"--!?>")


def _element_spans(text: str) -> Iterator[tuple[int, int]]:
    """Resolve every possible element start, including ones inside broken tags.

    At each suffix, remember the end reachable outside quotes and inside each
    quote kind. Crossing a quote backwards swaps two answers. This avoids
    searching the same suffix again from every unsuccessful opening bracket.
    """
    first = _INLINE_MARKUP_START_RE.search(text)
    if first is None:
        return
    ends: list[tuple[int, int]] = []
    outside = single = double = -1
    for at in range(len(text) - 1, first.start() - 1, -1):
        ch = text[at]
        if ch == ">":
            outside = at + 1
        elif ch == "<":
            if outside != -1 and _INLINE_MARKUP_START_RE.match(text, at):
                ends.append((at, outside))
            outside = -1
        elif ch == "'":
            outside, single = single, outside
        elif ch == '"':
            outside, double = double, outside
    yield from reversed(ends)


def _markup_spans(text: str) -> list[tuple[int, int]]:
    """Supported element tags and closed HTML comments, in document order.

    A comment opener in a quoted attribute belongs to the tag; a tag opener
    in a comment belongs to the comment. Cached lookaheads and non-nesting
    comments keep even repeated unclosed openers linear. An unclosed comment
    stays literal, as before, without hiding a later supported tag.
    """
    spans: list[tuple[int, int]] = []
    pos = 0
    elements = _element_spans(text)
    tag = next(elements, None)
    opener = _COMMENT_START_RE.search(text)
    while True:
        while tag is not None and tag[0] < pos:
            tag = next(elements, None)
        if opener is not None and opener.start() < pos:
            opener = _COMMENT_START_RE.search(text, pos)
        if opener is not None and (tag is None or opener.start() < tag[0]):
            first = opener.start()
            if text.startswith("<!--", first):
                body = first + 4
                if text.startswith(">", body):
                    last = body + 1
                elif text.startswith("->", body):
                    last = body + 2
                else:
                    close = _COMMENT_END_RE.search(text, body)
                    last = close.end() if close is not None else -1
            else:
                close_at = text.find(">", opener.end())
                last = close_at + 1 if close_at != -1 else -1
            if last == -1:
                opener = None
                continue
            spans.append((first, last))
            pos = last
        elif tag is not None:
            spans.append(tag)
            pos = tag[1]
        else:
            return spans


# See docs/design-redaction.md#matching-and-offsets. Only edits need entries.
# Unchanged characters between two entries share a single displacement.
class _CueOffsets:
    def __init__(self) -> None:
        self.starts = array("I")
        self.ends = array("I")
        self.left = array("I")
        self.right = array("I")
        self.cursor = 0

    def index(self, at: int) -> int:
        # Most projections move forward. Independent recognizers can restart
        # anywhere, so bound a seek even after a very long overlapping match.
        i = self.cursor
        if i and self.starts[i - 1] > at:
            i = bisect_right(self.starts, at, 0, i)
        elif i < len(self.starts) and self.starts[i] <= at:
            i += 1
            if i < len(self.starts) and self.starts[i] <= at:
                i = bisect_right(self.starts, at, i)
        self.cursor = i
        return i - 1

    def source(self, at: int, *, end: bool) -> int:
        i = self.index(at)
        if i < 0:
            return at + end
        if at < self.ends[i]:
            return self.right[i] if end else self.left[i]
        return at - self.ends[i] + self.right[i] + end


class _CueView:
    def __init__(self, text: str) -> None:
        self.text = self.raw = text
        self.letters: str | None = None
        self.layers: list[_CueOffsets] = []
        self.removed = array("I")
        self.tails: dict[int, int] = {}
        self.stops = _OPERAND_END

    def interval(self, first: int, last: int) -> tuple[int, int]:
        """Enclosing source interval for a nonempty match."""
        for layer in reversed(self.layers):
            first = layer.source(first, end=False)
            last = layer.source(last - 1, end=True)
        return first, last

    def __call__(self, first: int, last: int) -> str:
        if last <= first or first >= len(self.text):
            return ""
        start, end = self.interval(first, min(len(self.text), last))
        return self.raw[start:end]

    def before_fold(self, first: int, last: int) -> str:
        if self.letters is None:
            return self.text[first:last]
        layer = self.layers[-1]
        return self.letters[layer.source(first, end=False) : layer.source(last - 1, end=True)]

    def escaped_delimiter(self, at: int) -> bool:
        if not self.stops.match(self.text, at):
            return False
        raw = self(at, at + 1)
        return raw == r"\"" or _CUE_ENCODED.match(raw) is not None

    def compound_operand(self, start: int, end: int) -> bool:
        # The digits in an entity or percent escape do not distinguish
        # ordinary lower-case words from a credential. Inspect only a
        # bounded candidate, retaining the mask on longer or mixed data.
        last = self.operand_end(end)
        if last - start > 512:
            return True
        return not re.fullmatch(
            r"[a-z]{1,15}(?:[,]|(?:[ \u00a0][a-z]{1,15})+\.?)", self.text[start:last]
        )

    def operand_end(self, end: int) -> int:
        # Multiple overlapping cues may end at different escapes in one
        # operand. Resolve each suffix once, including rejected candidates.
        pending = []
        while self.escaped_delimiter(end):
            if end in self.tails:
                end = self.tails[end]
                break
            pending.append(end)
            stop = self.stops.search(self.text, end + 1)
            end = stop.start() if stop else len(self.text)
        for at in pending:
            self.tails[at] = end
        return end

    def events(self) -> Iterator[tuple[int, int]]:
        for i in range(0, len(self.removed), 2):
            yield self.removed[i], self.removed[i + 1]

    def replace(self, edits: Iterable[tuple[int, int, str]], *, events: bool = False) -> None:
        offsets = _CueOffsets()
        parts = []
        cursor = length = 0
        for first, last, replacement in edits:
            if events:
                self.removed.extend(self.interval(first, last))
            parts.append(self.text[cursor:first])
            parts.append(replacement)
            length += first - cursor
            offsets.starts.append(length)
            length += len(replacement)
            offsets.ends.append(length)
            offsets.left.append(first)
            offsets.right.append(last)
            cursor = last
        if parts:
            parts.append(self.text[cursor:])
            self.text = "".join(parts)
            self.layers.append(offsets)


_CUE_ESCAPE = re.compile(
    r"(?P<percent>%[0-9a-fA-F]{2})"
    r"|&(?P<entity>#[0-9]{1,10}|#[xX][a-fA-F0-9]{1,8}|[a-zA-Z][a-zA-Z0-9]{0,31});"
    r'|\\(?P<escape>["\\/bfnrt]|u[0-9a-fA-F]{4})'
)
_JSON_SHORT = dict(zip('"\\/bfnrt', '"\\/\b\f\n\r\t', strict=True))


def _percent_scalar(text: str, at: int) -> tuple[int, str] | None:
    byte = int(text[at + 1 : at + 3], 16)
    if byte < 128:
        return at + 3, chr(byte)
    if not 194 <= byte <= 244:
        return None
    size = 2 if byte < 224 else 3 if byte < 240 else 4
    end = at + size * 3
    if not re.fullmatch(r"(?:%[a-fA-F0-9]{2})+", text[at:end]) or end > len(text):
        return None
    try:
        value = bytes.fromhex(text[at:end].replace("%", "")).decode("utf-8")
    except ValueError:
        return None
    return end, value


def _reference(name: str) -> str | None:
    if not name.startswith("#"):
        return html5.get(name + ";")
    digits = name[1:]
    point = int(digits[1:], 16) if digits[0] in "xX" else int(digits)
    if not point or point > 0x10FFFF or 0xD800 <= point <= 0xDFFF:
        return None
    return chr(point)


def _cue_escapes(text: str) -> Iterator[tuple[int, int, str]]:
    consumed = 0
    for match in _CUE_ESCAPE.finditer(text):
        first, last = match.span()
        if first < consumed:
            continue
        if match["percent"]:
            scalar = _percent_scalar(text, first)
            if scalar is None:
                continue
            last, value = scalar
        elif match["entity"]:
            reference = _reference(match["entity"])
            if reference is None:
                continue
            value = reference
        elif match["escape"] in _JSON_SHORT:
            value = _JSON_SHORT[match["escape"]]
        else:
            point = int(match["escape"][1:], 16)
            if 0xD800 <= point <= 0xDFFF:
                low = _CUE_ESCAPE.match(text, last)
                if point >= 0xDC00 or not low or not low[0].startswith("\\u"):
                    continue
                tail = int(low["escape"][1:], 16)
                if not 0xDC00 <= tail <= 0xDFFF:
                    continue
                point = 0x10000 + ((point - 0xD800) << 10) + tail - 0xDC00
                last = low.end()
            value = chr(point)
        consumed = last
        yield first, last, value


_CUE_GAP = re.compile(
    rf"\r\n|[{_BREAK_CHARS}]|[\u115f\u1160\u3164\uffa0]|{_HIDDEN_CHARS_RE.pattern[:-1]}"
)
_CUE_UNICODE = re.compile(r"[^\x00-\x7f]")


def _cue_gaps(text: str, tags: bool) -> Iterator[tuple[int, int, str]]:
    cursor = 0
    spans = _markup_spans(text) if tags and "<" in text else []
    for first, last in itertools.chain(spans, [(len(text), len(text))]):
        for gap in _CUE_GAP.finditer(text, cursor, first):
            yield *gap.span(), "\n" if _SINGLE_BREAK.fullmatch(gap[0]) else ""
        if first < last:
            yield first, last, ""
        cursor = last


def _compose_cue(cluster: str) -> str:
    # Python canonically orders by insertion. Bucket a long sequence first
    # so alternating high and low combining classes cannot square the work.
    if len(cluster) > 64:
        ordered: list[str] = []
        marks: dict[int, list[str]] = {}
        for letter in cluster:
            for part in unicodedata.normalize("NFKD", letter):
                rank = unicodedata.combining(part)
                if rank:
                    marks.setdefault(rank, []).append(part)
                else:
                    for key in sorted(marks):
                        ordered.extend(marks[key])
                    marks.clear()
                    ordered.append(part)
        for key in sorted(marks):
            ordered.extend(marks[key])
        cluster = "".join(ordered)
    return (
        unicodedata.normalize("NFKC", cluster)
        .replace("\u0130", "i")
        .replace("\u0131", "i")
        .casefold()
    )


def _cue_folds(text: str) -> Iterator[tuple[int, int, str]]:
    # ASCII case stays available to value admission. Cue patterns already
    # compare ASCII without case. A following mark can compose with ASCII.
    cursor = 0
    while match := _CUE_UNICODE.search(text, cursor):
        first = match.start()
        if first > cursor and unicodedata.combining(unicodedata.normalize("NFKD", match[0])[0]):
            first -= 1
        cursor = match.end()
        while cursor < len(text) and not text[cursor].isascii():
            ch = text[cursor]
            if not unicodedata.combining(unicodedata.normalize("NFKD", ch)[0]):
                # Hangul and some vowel signs compose across class-zero
                # boundaries. Only compare a bounded pair at such a cut.
                pair = text[max(first, cursor - 2) : cursor]
                if unicodedata.normalize("NFKC", pair + ch) == unicodedata.normalize(
                    "NFKC", pair
                ) + unicodedata.normalize("NFKC", ch):
                    break
            cursor += 1
        cluster = text[first:cursor]
        folded = _compose_cue(cluster)
        if cluster != folded or len(cluster) > 1:
            yield first, cursor, folded


def _cue_view(raw: str, *, tags: bool = True, angles: bool = False) -> _CueView:
    view = _CueView(raw)
    if angles:
        # Bare operands in long messages stop at either angle of a real tag.
        view.stops = _ANGLE_END
    if _printable_ascii(raw) and not any(c in raw for c in "%&\\<"):
        return view
    for _ in range(2):
        if not any(c in view.text for c in "%&\\"):
            break
        view.replace(_cue_escapes(view.text))
    view.replace(_cue_gaps(view.text, tags), events=True)
    if not view.text.isascii():
        letters = view.text
        view.replace(_cue_folds(view.text))
        if letters is not view.text:
            view.letters = letters
    return view


# The existing inline pass already sees the common control-only inputs.
# Avoid building a map for every C1 in a large log with no new spelling.
_CUE_TRIGGER = re.compile(r"[^\x00-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]")
# Short JSON quotes by themselves only change string framing. Existing
# quoted-field admission reads that framing directly from the source.
_CUE_ENCODED = re.compile(r"%[0-9a-fA-F]{2}|\\(?:u[0-9a-fA-F]{4}|[btnrf])|&(?:#|[a-zA-Z])")
_OPERAND_END = re.compile(r"""[\s"'\x60,;&)}<]""")
_ANGLE_END = re.compile(_OPERAND_END.pattern + "|>")
