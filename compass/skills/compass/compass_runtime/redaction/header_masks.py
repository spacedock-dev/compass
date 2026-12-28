"""Header values masked last, over an answer every older reading has finished.

An older reading can need any piece of the text as its cue, so nothing here runs inside one. A
published function, or a caller that filters twice, finishes first. This then covers that one answer
([why](docs/design-redaction.md#header-masks-go-on-last)).
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from itertools import accumulate
from typing import TYPE_CHECKING, Final, NamedTuple

from .patterns import _BREAK_CHARS, _MASK_AUTH_WORDS, _SECRET_MARKER, _alternatives, _pattern
from .recognition import _recognize
from .recognizers import _code_scalar
from .spans import _marked_view, _mask_intervals, _secret_span, _SecretSpan, _write_marked
from .view import _cue_view

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence

SERVICE_HEADERS: Final = (
    "x-auth-key",
    "x-functions-key",
    "x-master-key",
    "x-secret-key",
    "x-n8n-api-key",
    "x-consumer-key",
    "x-rapidapi-key",
    "x-registry-auth",
    "fastly-key",
    "x-honeycomb-team",
)
_SERVICE = _alternatives(SERVICE_HEADERS)
_HEADER = re.compile(
    rf"""(?i)(?<![\w-])(?:-H)?(?P<dash>--?)?(?:(?P<service>{_SERVICE})"""
    rf"""|(?P<api>{_pattern("header", "api")})|(?P<pairs>{_pattern("header", "pairs")})"""
    rf"""|(?P<scheme>{_pattern("header", "scheme")}))["']?[ \t]*+:[ \t]*+"""
)
_HINT = re.compile(r"(?i)-key|auth|cookie|team")
# A colon as typed, the start of an encoded one, and every character that reads as one. Decoding a
# long text that has none is most of the cost of this module.
_COLON = re.compile(r"[:%&\\\u2a74\ufe13\ufe55\uff1a]")
_FOLD = re.compile(rf"(?:\r\n|[{_BREAK_CHARS}])([ \t]*+)")
_BREAK = re.compile(rf"[{_BREAK_CHARS}]")
_LINE = re.compile(rf"[^{_BREAK_CHARS}]*+")
_VALUE = re.compile(r""""((?:[^"\\\r\n]++|\\.)++)"?|'((?:[^'\\\r\n]++|\\.)++)'?|([^\s"',;]++)""")
_NEXT = re.compile(rf"""[ \t]*+(?:\r\n|[{_BREAK_CHARS}])?[ \t]*+["']?([^\s"',;:]++)""")
_PAIR = re.compile(r"""[\w!#$%&*+.^\x60|~-]++=(?!=)["']?([^\s;,"']++)""")
# `required for all routes` and `type: string` say something about the header.
_PHRASE = re.compile(r"[A-Za-z]{1,15}(?::[ \t]+\S|(?:[ \t]+[a-z]{1,15}(?![\w=])){2})")
_KEY_CHARS = re.compile(r"[A-Za-z0-9_+/=.~-]{8,}+")
_RUN = re.compile(r"[A-Za-z0-9]{16,}+")
_MIXED = re.compile(r"(?=\D*\d)(?=[^A-Z]*[A-Z])(?=[^a-z]*[a-z])")
_CHANGE = re.compile(r"(?<=[a-z])(?=[A-Z\d])|(?<=[A-Z])(?=[a-z\d])|(?<=\d)(?=[A-Za-z])")
_PADDED = re.compile(r"([A-Za-z0-9+/]++)(={1,2})")
# `region="west"` is a setting of its own, and not the end of a key and its closing quote.
_SETTING = re.compile(r"""[A-Za-z][\w-]*+={1,2}["']\w""")
# Letters and a digit, which a year or a version after a word also has.
_CODED = re.compile(r"(?=\D*\d)(?=[^A-Za-z]*[A-Za-z])[A-Za-z0-9_+]{8,}+={0,2}")
# The end of the quoted text the header stood in, and not `server2024's`.
_CLOSED = re.compile(r"""["'](?!s\b)""")
_LINE_END = re.compile(rf"[ \t]*+(?:[{_BREAK_CHARS}]|\Z)")
_PIECE = re.compile(r"[\w+/=.~%!$*-]{4,}+")
_LABEL_VALUE = re.compile(
    rf"""(?i)(?<![^\W_]){_SERVICE}["']?\s*+:[\s"']*+(?P<value>[^\s"',;&<>]++)"""
)
_ARGUMENT = re.compile(rf"""(?i)["']?{_SERVICE}["']?\s*+:\s*+(?=\S)""")
_ARGUMENT_FLAG = re.compile(r"--(?:proxy-)?header=|-H")
_HEADER_FLAGS = frozenset({"-H", "--header", "--proxy-header"})
_PASSES = 3


class _Header(NamedTuple):
    kind: str
    # The older readings leave this header to this one: a service's name, a dash before the
    # name, or a name the value before it ran into.
    own: bool
    folded: bool
    indented: bool
    first: int
    last: int


class _Found(NamedTuple):
    spans: list[tuple[int, int]]
    # The words after a break that read as an ordinary line. A reading that lost the break
    # cannot tell them from a value.
    ordinary: set[str]


def _headers(text: str) -> Iterator[_Header]:
    names = list(_HEADER.finditer(text))
    for i, name in enumerate(names):
        # A value ends where the next header's name starts, and that header is read as well.
        last = names[i + 1].start() if i + 1 < len(names) else len(text)
        fold = _FOLD.match(text, name.end(), last)
        glued = i > 0 and not any(map(str.isspace, text[names[i - 1].end() : name.start()]))
        yield _Header(
            name.lastgroup or "",
            bool(name["service"] or name["dash"] or glued),
            fold is not None,
            bool(fold and fold[1]),
            fold.end() if fold else name.end(),
            last,
        )


def _changing(value: str, share: int) -> bool:
    # Of 60,000 made values, one in 240 of 16 characters with all three kinds steps between
    # capitals, small letters and digits as rarely as `ReleaseNotes2025`, and two of 29 with
    # slashes in them do.
    return _MIXED.match(value) is not None and share * len(_CHANGE.findall(value)) > len(value)


def _random(run: str) -> bool:
    return _changing(run, 4) or (len(run) >= 24 and _MIXED.match(run) is not None)


def _plain(value: str) -> bool:
    return value == _SECRET_MARKER or _code_scalar(value) or value.lower() in {"header", "required"}


class HeaderMasks:
    """`named` tells the words, versions and dates a name is made of from a value."""

    def __init__(self, named: Callable[[str], bool]) -> None:
        self._named = named

    def _key(self, value: str) -> bool:
        return any(map(_random, _RUN.findall(value))) or (
            _KEY_CHARS.fullmatch(value) is not None and not self._named(value.removeprefix("~/"))
        )

    def _wrapped(self, text: str, at: int, last: int) -> Iterator[tuple[int, int]]:
        # A long key can wrap more than once, and its padding can be all that is left.
        while piece := _NEXT.match(text, at, last):
            word = piece[1]
            # Slashes cut a value into pieces short enough to pass for names one at a time.
            ending = _PADDED.fullmatch(word)
            if _SETTING.match(text, piece.start(1)) or not (
                (len(word) >= 16 and (self._key(word) or _changing(word, 5)))
                or (ending and (ending[2] == "==" or not self._named(ending[1])))
            ):
                return
            yield piece.span(1)
            at = piece.end()

    def _api(self, text: str, header: _Header) -> Iterator[tuple[int, int]]:
        value = _VALUE.match(text, header.first, header.last)
        if value is None:
            return
        first, last = value.span(value.lastindex or 0)
        word = text[first:last]
        if _plain(word) or (value[3] and _PHRASE.match(text, first)):
            return
        if (
            header.folded
            and not self._key(word)
            and not (
                _CODED.fullmatch(word)
                and (
                    (header.indented and _LINE_END.match(text, value.end(), header.last))
                    or (value[3] and _CLOSED.match(text, last))
                )
            )
        ):
            return
        yield first, last
        if word.lower() in _MASK_AUTH_WORDS and (
            login := _NEXT.match(text, value.end(), header.last)
        ):
            yield login.span(1)
            return
        yield from self._wrapped(text, value.end(), header.last)

    def _scheme(self, text: str, header: _Header) -> Iterator[tuple[int, int]]:
        value = _VALUE.match(text, header.first, header.last)
        if value is None:
            return
        first, last = value.span(value.lastindex or 0)
        word = text[first:last]
        # On its own plain line the older readings know this header, and what they left is prose.
        known = not (header.own or header.folded)
        if self._key(word):
            yield first, last
        elif value[3] and word.isalpha():
            login = _NEXT.match(text, last, header.last)
            coded = login is not None and (
                self._key(login[1]) or (not known and _CODED.fullmatch(login[1]))
            )
            if login is not None and coded and not _plain(login[1]):
                yield login.span(1)
            elif known or (header.folded and word.lower() not in _MASK_AUTH_WORDS):
                return
        elif known or header.folded:
            return
        yield from _as_written(text, "Authorization: ", header)

    def _pairs(self, text: str, header: _Header) -> Iterator[tuple[int, int]]:
        if header.folded and not header.indented:
            pair = _PAIR.match(text, header.first, header.last)
            if pair is None or not self._key(pair[1]):
                return
        yield from _as_written(text, "Cookie: ", header)

    def _read(self, text: str, *, split: bool) -> _Found:
        found = _Found([], set())
        for header in _headers(text):
            # A command split at its spaces has no line that a bare login could be prose on.
            if not (header.own or header.folded or (split and header.kind == "scheme")):
                continue
            read = {"scheme": self._scheme, "pairs": self._pairs}.get(header.kind, self._api)
            spans = [(a, b) for a, b in read(text, header) if text[a:b].replace(_SECRET_MARKER, "")]
            found.spans.extend(spans)
            if header.folded and not spans and (word := _VALUE.match(text, header.first)):
                found.ordinary.add(word[word.lastindex or 0])
        return found

    def _find(self, text: str, *, split: bool) -> _Found:
        encoded = any(c in text for c in "%&\\<") or not text.isascii()
        if not _COLON.search(text) or not (encoded or _HINT.search(text)):
            return _Found([], set())
        found = self._read(text, split=split)
        for tags in ((False, True) if "<" in text else (False,)) if encoded else ():
            view = _cue_view(text, tags=tags)
            if view.text != text and _HINT.search(view.text):
                more = self._read(view.text, split=split)
                found.spans.extend(view.interval(*span) for span in more.spans)
                found.ordinary.update(more.ordinary)
        return found

    def _find_words(self, words: Sequence[str]) -> _Found:
        found = self._find(" ".join(words), split=True)
        at = 0
        for i, word in enumerate(words):
            # The whole argument of a header flag is that header, spaces included.
            flag = _ARGUMENT_FLAG.match(word)
            if flag or (i and words[i - 1] in _HEADER_FLAGS):
                name = _ARGUMENT.match(word, flag.end() if flag else 0)
                if name and not _plain(word[name.end() :]):
                    found.spans.append((at + name.end(), at + len(word)))
            at += len(word) + 1
        return found

    def _added(self, shown: str, source: str | Sequence[str]) -> list[_SecretSpan]:
        """What to cover in `shown`: the values it still names a header for, and those `source`
        named one for before an older mask took the name."""
        if isinstance(source, str):
            split, raw, known = False, source, self._find(source, split=False)
        else:
            split, raw, known = True, " ".join(source), self._find_words(source)
        values = {raw[a:b] for a, b in known.spans}
        ordinary = known.ordinary - values
        own = known if shown == raw else self._find(shown, split=split)
        found = [span for span in own.spans if shown[slice(*span)] not in ordinary]
        if values and shown != raw:
            found.extend(self._located(shown, values))
        return [_secret_span(a, b, _SECRET_MARKER) for a, b in found if a < b]

    def _located(self, shown: str, values: set[str]) -> Iterator[tuple[int, int]]:
        pieces = sorted({piece[0] for value in values for piece in _PIECE.finditer(value)})
        # A short piece can also be an ordinary word, so it counts only where the value was:
        # straight after a header's name or after a mask.
        after = {name.end() for name in _HEADER.finditer(shown)}
        at = 0
        for part in shown.split(_SECRET_MARKER):
            open_at = at
            for piece in _PIECE.finditer(shown, at, at + len(part)):
                # A cookie's value stands after a name of its own.
                named = piece.start() + piece[0].rfind("=") + 1
                for first in dict.fromkeys((piece.start(), named)):
                    word = shown[first : piece.end()]
                    i = bisect_left(pieces, word)
                    # An older mask can have taken the end of this one.
                    cut = piece.end() == at + len(part) < len(shown)
                    if not word or i == len(pieces):
                        continue
                    if not (pieces[i].startswith(word) if cut else pieces[i] == word):
                        continue
                    lead = shown[open_at : piece.start()]
                    placed = (at or open_at) and not lead.strip(" \t\r\n\"'")
                    if placed or piece.start() in after or self._key(word):
                        yield first, piece.end()
                        open_at = piece.end()
                    break
            at += len(part) + len(_SECRET_MARKER)

    def _kept(self, text: str, added: list[_SecretSpan]) -> list[_SecretSpan]:
        """`added`, and what the older readings hide in their own answer but not beside it.

        A stored or clipped row is read again, with its lines and as one line. A mask added
        here can take the cue the second reading needs."""
        for _ in range(_PASSES):
            covered, project, _source = _marked_view(text, added)
            hidden = _union(added + project(_twice(covered)))
            starts = [first for first, _last in hidden]
            lost = [
                span
                for span in _twice(text)
                if span.body_first < span.body_last
                and not (
                    (i := bisect_right(starts, span.body_first))
                    and span.body_last <= hidden[i - 1][1]
                )
            ]
            if not lost:
                break
            added = added + [_secret_span(s.body_first, s.body_last, _SECRET_MARKER) for s in lost]
        return added

    def cover(self, shown: str, source: str | Sequence[str], *, echoed: str | None = None) -> str:
        """`shown` with every header value of `source`, a text or a command's words, covered.

        `shown` is a finished answer. A caller that filters it again asks for the older answers,
        which have no mask of this module, and covers its own once
        ([why](docs/design-redaction.md#header-masks-go-on-last)). `echoed` is `shown` without the
        header values and nested logins a command held."""
        added = self._added(shown, source)
        if echoed is not None and echoed != shown:
            added = added + _mask_intervals(shown, echoed)
        return _write_marked(shown, self._kept(shown, added)) if added else shown

    def cover_words(self, shown: list[str], words: list[str]) -> list[str]:
        line = " ".join(shown)
        covered = self.cover(line, words)
        if covered == line:
            return shown
        starts = list(accumulate((len(word) + 1 for word in shown), initial=0))
        spans: dict[int, list[_SecretSpan]] = {}
        for span in _mask_intervals(line, covered):
            for i in range(
                bisect_right(starts, span.body_first) - 1, bisect_left(starts, span.body_last)
            ):
                first = max(0, span.body_first - starts[i])
                last = min(len(shown[i]), span.body_last - starts[i])
                if first < last:
                    spans.setdefault(i, []).append(_secret_span(first, last, _SECRET_MARKER))
        return [_write_marked(word, spans.get(i, [])) for i, word in enumerate(shown)]

    def cover_tail(self, whole: str, limit: int, source: str, echoed: str) -> str:
        """The last `limit` characters of `whole`, covered. The cut stays where it was, and can
        land inside a value whose header it left out. `echoed` is `whole` without the values the
        command itself held."""
        cut = max(0, len(whole) - limit)
        added = self._added(whole, source)
        if echoed != whole:
            added = added + _mask_intervals(whole, echoed)
        if added:
            added = self._kept(whole, added)
        tail = [
            _secret_span(max(0, s.body_first - cut), s.body_last - cut, _SECRET_MARKER)
            for s in added
            if s.body_last > cut
        ]
        return self.cover(_write_marked(whole[cut:], tail), source)

    def cover_label(self, shown: str) -> str:
        """A folder's name with the values of service headers covered. A dash or a break joins
        words there, so the older names stay with the label's own reader."""
        found = []
        if ":" in shown or not shown.isascii() or any(c in shown for c in "%&\\"):
            for tags in (False, True) if "<" in shown else (False,):
                view = _cue_view(shown, tags=tags)
                for value in _LABEL_VALUE.finditer(view.text):
                    word = value["value"].replace(_SECRET_MARKER, "")
                    if word and not _plain(word) and not self._named(word):
                        found.append(
                            _secret_span(*view.interval(*value.span("value")), _SECRET_MARKER)
                        )
        return _write_marked(shown, found)

    def values(self, words: Sequence[str]) -> set[str]:
        """The header values of a command, for its output to be searched for."""
        line = " ".join(words)
        values = {line[a:b] for a, b in self._find_words(words).spans}
        return values | {value.rstrip(".)") for value in values}


def _as_written(text: str, name: str, header: _Header) -> Iterator[tuple[int, int]]:
    """What the older readings mask in this value when its header stands on one plain line."""
    line = _LINE.match(text, header.first, header.last)
    shift = header.first - len(name)
    for span in _recognize(name + (line[0] if line else "")).bodies():
        if span.body_last + shift > header.first:
            yield max(span.body_first + shift, header.first), span.body_last + shift


def _twice(text: str) -> list[_SecretSpan]:
    line = _BREAK.sub(" ", text)
    return _recognize(text).bodies() + (_recognize(line).bodies() if line != text else [])


def _union(spans: list[_SecretSpan]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for first, last in sorted((span.body_first, span.body_last) for span in spans):
        if merged and first <= merged[-1][1]:
            merged[-1] = merged[-1][0], max(last, merged[-1][1])
        else:
            merged.append((first, last))
    return merged
