"""Source intervals, overlap resolution and projection through masks."""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from typing import TYPE_CHECKING, Final, NamedTuple

from .patterns import (
    _INLINE_MARKUP_START_RE,
    _SECRET_MARKER,
)
from .view import _markup_spans

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


class _SecretSpan(NamedTuple):
    first: int
    last: int
    head: str
    tail: str
    body_first: int
    body_last: int
    contextual: bool = False


def _secret_span(first: int, last: int, marked: str, *, contextual: bool = False) -> _SecretSpan:
    head = marked[: marked.index(_SECRET_MARKER)]
    tail = marked[marked.rindex(_SECRET_MARKER) + len(_SECRET_MARKER) :]
    return _SecretSpan(first, last, head, tail, first + len(head), last - len(tail), contextual)


def _view(text: str, spans: list[tuple[int, int]]) -> tuple[str, list[int], list[int]]:
    """`text` without `spans`, the view offsets where something was removed, and the count
    removed before each, which is what `bisect` maps a view offset back with."""
    spans.sort()
    parts: list[str] = []
    cuts: list[int] = []
    removed: list[int] = []
    cursor = length = 0
    for first, last in spans:
        # A hidden run inside a tag or a comment is already gone. A run cannot hold `<` or `>`,
        # so it is either wholly inside one or wholly outside: nothing here overlaps partly.
        if last <= cursor:
            continue
        part = text[cursor:first]
        parts.append(part)
        length += len(part)
        # Touching spans share one cut, which `bisect` needs strictly increasing.
        if cuts and cuts[-1] == length:
            removed[-1] = last - length
        else:
            cuts.append(length)
            removed.append(last - length)
        cursor = last
    parts.append(text[cursor:])
    return "".join(parts), cuts, removed


def _after_view_cut(cuts: list[int], removed: list[int], at: int) -> int:
    cut = bisect_right(cuts, at)
    return at + (removed[cut - 1] if cut else 0)


def _before_view_cut(cuts: list[int], removed: list[int], at: int) -> int:
    cut = bisect_left(cuts, at)
    return at + (removed[cut - 1] if cut else 0)


def _trim_secret_context(text: str, span: _SecretSpan) -> _SecretSpan:
    # Raw, unchanged cues need no replacement. Leaving them in a match merges
    # disjoint masked values in its head, such as NAME=Basic followed by a token.
    # Prefix overlaps still coalesce the whole opener when another capped body
    # swallowed part of it; trimming that head left a dangling partial prefix.
    if not span.contextual:
        return span
    head_same = span.body_first - span.first == len(span.head) and text.startswith(
        span.head, span.first, span.body_first
    )
    tail_same = span.last - span.body_last == len(span.tail) and text.startswith(
        span.tail, span.body_last, span.last
    )
    return _SecretSpan(
        span.body_first if head_same else span.first,
        span.body_last if tail_same else span.last,
        "" if head_same else span.head,
        "" if tail_same else span.tail,
        span.body_first,
        span.body_last,
        span.contextual,
    )


def _marked_parts(
    text: str, found: list[_SecretSpan], *, marker: str = _SECRET_MARKER
) -> Iterator[tuple[str, int, int]]:
    """Rendered pieces and the original interval each represents."""
    found = [_trim_secret_context(text, span) for span in found]
    found.sort(key=lambda span: (span.first, span.last))
    # Track the outermost masked body coordinates, not copies of the preserved
    # text. A cue name or authorization tail can be unbounded; comparing its
    # unchanged words at every nested key made aggregate merge work quadratic.
    merged: list[tuple[int, int, _SecretSpan, _SecretSpan]] = []
    for span in found:
        if merged and span.first < merged[-1][1]:
            first, last, left, right = merged[-1]
            if span.body_first < left.body_first:
                left = span
            if span.body_last > right.body_last:
                right = span
            merged[-1] = (first, max(last, span.last), left, right)
        else:
            merged.append((span.first, span.last, span, span))
    cursor = 0
    for _, last, left, right in merged:
        yield text[cursor : left.first], cursor, left.first
        yield left.head, left.first, left.body_first
        yield marker, left.body_first, right.body_last
        yield right.tail, right.body_last, right.last
        yield text[right.last : last], right.last, last
        cursor = last
    yield text[cursor:], cursor, len(text)


def _write_marked(text: str, found: list[_SecretSpan]) -> str:
    """Replace overlapping matches without restoring a body from another match's head or tail."""
    if not found:
        return text
    return "".join(part for part, _, _ in _marked_parts(text, found))


def _marked_view(
    text: str, found: list[_SecretSpan], *, marker: str = _SECRET_MARKER
) -> tuple[
    str, Callable[[list[_SecretSpan]], list[_SecretSpan]], Callable[[int, int], tuple[int, int]]
]:
    # Earlier masks can remove a quote or whitespace that blocked a later
    # recognizer. A bounded derived pass supplements the original-input passes;
    # mapping its bodies back means it can only withhold more source text.
    parts: list[str] = []
    starts: list[int] = []
    sources: list[tuple[int, int, bool]] = []
    length = 0
    for part, first, last in _marked_parts(text, found, marker=marker):
        if part:
            starts.append(length)
            sources.append(
                (first, last, last - first == len(part) and text.startswith(part, first))
            )
            parts.append(part)
            length += len(part)

    def source_interval(first: int, last: int) -> tuple[int, int]:
        left = bisect_right(starts, first) - 1
        right = bisect_left(starts, last) - 1
        if left < 0 or right < 0:
            return first, last
        source_first, _, copied = sources[left]
        if copied:
            source_first += first - starts[left]
        right_first, source_last, copied = sources[right]
        if copied:
            source_last = right_first + last - starts[right]
        return source_first, source_last

    def project(matches: list[_SecretSpan]) -> list[_SecretSpan]:
        mapped = []
        for span in matches:
            if not starts or span.body_last <= span.body_first:
                continue
            first, last = source_interval(span.body_first, span.body_last)
            mapped.append(_secret_span(first, last, _SECRET_MARKER, contextual=True))
        return mapped

    return "".join(parts), project, source_interval


def _ordered_secret_spans(found: list[_SecretSpan]) -> list[_SecretSpan]:
    # The supplemental command view also needs left-to-right recognition: an
    # inner independent match can otherwise swallow the executable which the
    # enclosing assignment's earlier match left visible. All matches still
    # participate in the final source union.
    ordered = []
    end = 0
    for span in sorted(found, key=lambda span: span.first):
        if span.first >= end:
            ordered.append(span)
            end = span.last
    return ordered


# A quoted attribute can contain markup that looks like the end of a value.
# Keep the old refusal for ambiguous boundaries, before the per-role lookbacks.
_LONG_MARKUP_THRESHOLD: Final = 16_384
_ATTRIBUTE_SYNTAX = re.compile(r"""['"\x60]""")


def _long_markup(text: str) -> bool:
    return (
        len(text) > _LONG_MARKUP_THRESHOLD
        and "<" in text
        and _INLINE_MARKUP_START_RE.search(text) is not None
    )


def _withhold_markup(text: str) -> bool:
    if not _long_markup(text):
        return False
    # Empty brackets can force a repeated role lookup over the preceding
    # 16 KiB. Keep malformed markup off that path.
    if "<>" in text:
        return True
    spans = iter(_markup_spans(text))
    span = next(spans, None)
    for opener in _INLINE_MARKUP_START_RE.finditer(text):
        while span and span[1] <= opener.start():
            span = next(spans, None)
        if span and span[0] <= opener.start():
            if span[0] == opener.start() and text.find("<", opener.end(), span[1]) >= 0:
                return True
            continue
        # A bare mention such as "use <a here" has no attribute to lose.
        stop = text.find("<", opener.end())
        # Adjacent unfinished openers have no intervening text boundary.
        if stop >= 0 and not text[opener.end() : stop].strip():
            return True
        if _ATTRIBUTE_SYNTAX.search(text, opener.end(), len(text) if stop < 0 else stop):
            return True
    return False


def _mask_intervals(source: str, shown: str) -> list[_SecretSpan]:
    # A scrub replaces source intervals with markers. Repeated text can make
    # their locations ambiguous. Take the earliest start and latest end of
    # each gap, with one forward scan in each direction.
    def ends(text: str, parts: list[str]) -> list[int]:
        cursor = 0
        result = []
        for part in parts[:-1]:
            at = text.find(part, cursor)
            if at < 0:
                return []
            cursor = at + len(part)
            result.append(cursor)
        return result

    pieces = shown.split(_SECRET_MARKER)
    starts = ends(source, pieces)
    stops = ends(source[::-1], [piece[::-1] for piece in reversed(pieces)])
    if not starts or len(starts) != len(stops):
        return [_secret_span(0, len(source), _SECRET_MARKER)]
    return [
        _secret_span(first, len(source) - back, _SECRET_MARKER)
        for first, back in zip(starts, reversed(stops), strict=True)
        if first < len(source) - back
    ]
