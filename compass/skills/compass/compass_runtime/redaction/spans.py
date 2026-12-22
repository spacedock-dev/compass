"""Source intervals, overlap resolution and projection through masks."""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from typing import TYPE_CHECKING, Final, NamedTuple

from .patterns import (
    _HIDDEN_CHARS_RE,
    _INLINE_MARKUP_START_RE,
    _SECRET_MARKER,
)
from .view import _cue_view, _CueView, _markup_spans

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
    # Only long tagged messages add display bodies to these rewrites.
    # Short inputs retain their existing choice of cue and tail.
    tagged = _long_markup(text)
    merged: list[tuple[int, int, _SecretSpan, _SecretSpan]] = []
    for span in found:
        if merged and span.first < merged[-1][1]:
            first, last, left, right = merged[-1]
            # A mapped replacement can omit source text outside its body.
            # If the other mask wins that edge, copying up to it would
            # restore the omission. Include the disputed edge in the mask.
            if span.body_first < left.body_first:
                left, displaced = span, left
            else:
                displaced = span
            if (
                tagged
                and displaced.first < left.body_first
                and (
                    displaced.body_first - displaced.first != len(displaced.head)
                    or (displaced.contextual and displaced.first < displaced.body_first)
                )
                and displaced != left
            ):
                left = _secret_span(
                    min(left.first, displaced.first), left.body_last, _SECRET_MARKER
                )
            if span.body_last > right.body_last:
                right, displaced = span, right
            else:
                displaced = span
            if (
                tagged
                and displaced.last > right.body_last
                and (
                    displaced.last - displaced.body_last != len(displaced.tail)
                    or (displaced.contextual and displaced.last > displaced.body_last)
                )
                and displaced != right
            ):
                right = _secret_span(
                    right.body_first, max(right.last, displaced.last), _SECRET_MARKER
                )
            merged[-1] = (first, max(last, span.last), left, right)
        else:
            merged.append((span.first, span.last, span, span))
    # Prose can consume the end of an attribute and leave an unfinished
    # assignment for the next reader. Include its opener in that mask.
    tags = iter(_markup_spans(text) if tagged and merged and "=" in text else ())
    tag = next(tags, None)
    cursor = 0
    for _, last, edge, right in merged:
        left = edge
        while tag and tag[1] <= left.body_first:
            tag = next(tags, None)
        if tag and cursor <= tag[0] < left.body_first and tag[1] <= right.body_last:
            left = _secret_span(min(left.first, tag[0]), left.body_last, _SECRET_MARKER)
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
_TAGGED_ROLE = re.compile(r">[a-z0-9]*_key", re.IGNORECASE)
_ATTRIBUTE_SYNTAX = re.compile(r"""['"\x60=]""")


def _long_markup(text: str) -> bool:
    return (
        len(text) > _LONG_MARKUP_THRESHOLD
        and "<" in text
        and _INLINE_MARKUP_START_RE.search(text) is not None
    )


# These labels can introduce several fields, a list, or a value in
# another language. There is no reliable single operand boundary.
_UNRESOLVED_LABEL = re.compile(
    r"(?i)\b(?:passwords|tokens|keys|creds?|login|cvv|license|seed phrase|connection string|"
    r"mot de passe|passwort|contrase\u00f1a|\u5bc6\u7801|unlock|sid|csrf|nonce|hash|webhook|"
    r"(?<![</])(?<!access )code|user)\b(?=[\s=:])"
)
_SCALAR_LABEL = re.compile(
    r"(?i)password|passwd|passphrase|pass|pwd|pswd|pw\b|pin|access code|token|secret"
)
_INDIRECT = re.compile(r"(?i)(?:now|currently|should|set|changed|to|of|for|value|admin)\b")
_MULTIPLE = re.compile(r"(?i)[ \t]+(?:(?:and|or)\b|[/|,]|[^\s=:]*[0-9])")
_SCALAR_JOIN = re.compile(r"(?i)(?:=>|->|[\s=:,\u2192])*+(?:(?:is|was|equals)\b[\s=:,]*+)?")
_PIECE = re.compile(r"""[^\s<>"'\x60]++""")


def _label_end(cue: re.Match[str]) -> int:
    text = cue.string
    at = cue.end()
    # The npm spelling includes the inner underscore of double emphasis.
    start = cue.start() + int(cue[0].startswith("_"))
    for mark in ("**", "__", "\x60", "*", "_"):
        if text.startswith(mark, at) and text[max(0, start - len(mark)) : start] == mark:
            return at + len(mark)
    return at


def _scalar_end(view: _CueView, first: int, *, joined: bool) -> int | None:
    text = view.text
    if text[first] in "'\"\x60":
        close = text.find(text[first], first + 1)
        if close <= first + 1 or "\n" in text[first:close] or text[close - 1] == "\\":
            return None
        return close + 1
    if (
        _INDIRECT.match(text, first)
        or text[first] in "-|~;/([{*!#?.\\_$<>\u2013\u2014\u2018\u201c\u00ab"
    ):
        return None
    body = _PIECE.match(text, first)
    if not body:
        return None
    end = view.operand_end(body.end())
    if (
        end < len(text)
        and text[end] in "'\"\x60<>"
        and (joined or (text[end] in "'\"\x60" and end + 1 < len(text) and text[end + 1].isalnum()))
    ):
        return None
    return end


def _ambiguous_tail(text: str, first: int, end: int) -> bool:
    if _MULTIPLE.match(text, end) and not _SCALAR_LABEL.fullmatch(text, first, end):
        return True
    if not text.startswith("\n", end):
        return False
    # A capital alone cannot establish a new sentence. Require another
    # word or closing punctuation before releasing a digit-free next line.
    following = re.compile(r"[ \t]*(\S+)").match(text, end + 1)
    if not following or any(c.isdigit() for c in following[1]):
        return False
    return not following[1][0].isupper() or not (
        following[1].endswith((".", "!", "?")) or text.startswith(" ", following.end())
    )


def _uncertain(view: _CueView, *, joined: bool) -> bool:
    text = view.text
    if _UNRESOLVED_LABEL.search(text):
        return True
    end = 0
    for cue in _SCALAR_LABEL.finditer(text):
        at = _label_end(cue)
        if at < end or (not joined and text.startswith(("<", r"\<"), at)):
            continue
        join = _SCALAR_JOIN.match(text, at)
        first = join.end() if join else at
        if first == len(text) or (not joined and text[first] == "<"):
            continue
        if text.startswith("...REDACTED", first):
            continue
        if (
            first == cue.end()
            and view.interval(first - 1, first)[1] == view.interval(first, first + 1)[0]
        ):
            if text[first].isalnum() and not text.startswith(
                ("set", "for", "of", "to", "should", "value"), first
            ):
                continue
            return True
        stop = _scalar_end(view, first, joined=joined)
        if stop is None or _ambiguous_tail(text, first, stop):
            return True
        end = stop
    return False


def _broken_markup(text: str) -> bool:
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


_UNRESOLVED_CONTEXT = re.compile(
    r"(?i)(?:cookie|password|token|secret)[\s:=]*<a\s|pass\s+word|pass(?:word)?[&%]|"
    r"(?:name|type)[\s:=\x22']+password\b"
)


def _withhold_markup(text: str, *, structural_only: bool = False) -> bool:
    if not _long_markup(text):
        return False
    # A closing angle before a role can force another full lookback even
    # when it belongs to a comment, an unknown tag or an arrow.
    if "_" in text:
        roles = _TAGGED_ROLE.finditer(_HIDDEN_CHARS_RE.sub("", text))
        if next(roles, None) and next(roles, None):
            return True
    if "<>" in text or _broken_markup(text):
        return True
    # The publication entry points have already checked the original.
    # A derived scan can turn a wrapped value into two separate words.
    if structural_only:
        return False
    raw = _cue_view(text, tags=False, angles=True)
    nested_comment = (
        "<!--" in text
        and re.search(r"(?i)pass<", raw.text)
        and any(
            text.startswith("<!--", first) and "<" in text[first + 4 : last]
            for first, last in _markup_spans(text)
        )
    )
    if nested_comment or _UNRESOLVED_CONTEXT.search(raw.text) or _uncertain(raw, joined=False):
        return True
    visible = _cue_view(text.replace(r"\<", "\u200b<"), angles=True)
    return _uncertain(visible, joined=True)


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
