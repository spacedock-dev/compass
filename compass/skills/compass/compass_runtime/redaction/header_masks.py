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

from .flags import _DIGEST_ASSIGNMENT_ONLY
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


def _header_pattern(more: str = "", *, colon: str = ":") -> re.Pattern[str]:
    return re.compile(
        rf"""(?i)(?<![\w-])(?:-H)?(?P<dash>--?)?(?:(?P<service>{_SERVICE}){more}"""
        rf"""|(?P<api>{_pattern("header", "api")})|(?P<pairs>{_pattern("header", "pairs")})"""
        rf"""|(?P<scheme>{_pattern("header", "scheme")}))["']?[ \t]*+{colon}[ \t]*+"""
    )


_HEADER = _header_pattern()
# A pattern of its own: one more name in the first would end an older header's value sooner.
_LATE_HEADER = _header_pattern("|(?P<vault>x-vault-token)")
_ANY_NAME = _header_pattern("|x-vault-token", colon="[:=]")
_HINT = re.compile(r"(?i)-key|auth|cookie|team")
_LATE_HINT = re.compile(r"(?i)vault|auth|cookie")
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
# A mask, and what decoding an encoded text makes of one.
_ANY_MARK = rf"(?:{re.escape(_SECRET_MARKER)}|\.\.\.{_SECRET_MARKER[1:]})"
# A cookie with no name, a key where the scheme belongs, and one field of a Digest header or of one
# with no scheme. A name before `=` is a value here only where nothing follows it.
# Punctuation counts as the end only where nothing but a closing mark follows, because
# `<name>=*` and `<name>=.value` have a name before the `=`.
_NAMELESS = re.compile(
    r"""[ \t]*+["']?(([A-Za-z0-9_+/.~%-]{8,}+)={0,2}+)"""
    rf"""(?=(?P<mask>{_ANY_MARK})|[.!:*]*+(?:[\s;,"'&<>)\]}}|\\\x60]|\Z))"""
)
# The `=` after a covered cookie stays, and says that an older reading saw a name there. On one line
# that reading hides the next word, or all of what follows a closing quote.
_COVERED_NAME = re.compile(
    rf"""[ \t]*+["']?{_ANY_MARK}="""
    rf"""(?:[ \t]++([^\s"',;]++)|"([^"{_BREAK_CHARS}]++)|'([^'{_BREAK_CHARS}]++))"""
)
_COVERED_COOKIE = re.compile(rf"{re.escape(_SECRET_MARKER)}[=%&\\]")
_LONE_KEY = re.compile(r"([A-Za-z0-9_+/.~-]{8,}+={0,2}+)(?=[ \t]++[A-Za-z][\w-]*+=(?!=))")
_LETTERS = re.compile(r"[A-Za-z0-9]{4}")
_DIGEST = re.compile(r"""["']?(?i:digest)["']?[ \t]++""")
_FIELD = re.compile(
    r"""([\w-]++)[ \t]*+=[ \t]*+(?:\\?"([^"\\\r\n]++)|'([^'\r\n]++)|([^\s"',;\\]++))\\?["']?"""
)
_MARK = re.compile(re.escape(_SECRET_MARKER))
# From the first word to the last, without the spaces around them.
_WORDS = re.compile(r"\w(?:.*\w)?", re.DOTALL)
_WORD = re.compile(r"\w+")
_RUN_OF_WORDS = re.compile(r"\w(?:\S*\w)?")
# What can stand after a value and is left out when the output prints it again.
_PADDING = re.compile(r"(?:[.)=]|%3[Dd])+\Z")
_NEXT_COOKIE = re.compile("[;,]")
_COMMA = re.compile(r"[ \t]*+,\s*+")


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
    # The words after a covered cookie, which count in this text and are searched for nowhere else.
    beyond: list[tuple[int, int]]
    # A name or a value before an older mask. Only the source can tell which.
    unsure: list[tuple[int, int]]


def _headers(text: str, pattern: re.Pattern[str] = _HEADER) -> Iterator[_Header]:
    names = list(pattern.finditer(text))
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
        found = _Found([], set(), [], [])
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

    def _vault(self, text: str, header: _Header) -> Iterator[tuple[int, int]]:
        # Documents name this header in backticks, and one of those is no value.
        return (span for span in self._api(text, header) if _LETTERS.search(text, *span))

    def _nameless(
        self, text: str, header: _Header, *, masked: bool = False
    ) -> Iterator[tuple[int, int]]:
        line = _LINE.match(text, header.first, header.last)
        at, last = line.span() if line else (header.last, header.last)
        while True:
            value = _NAMELESS.match(text, at, last)
            if value and self._key(value[1]) and bool(value["mask"]) == masked:
                yield value.span(2)
            if (end := _NEXT_COOKIE.search(text, at, last)) is None:
                return
            at = end.end()

    def _after_covered(self, text: str, header: _Header) -> Iterator[tuple[int, int]]:
        line = _LINE.match(text, header.first, header.last)
        at, last = line.span() if line else (header.last, header.last)
        while True:
            # Not only up to `last`: the quote that closes this header reads past the next name.
            if name := _COVERED_NAME.match(text, at):
                yield name.span(name.lastindex or 0)
            if (end := _NEXT_COOKIE.search(text, at, last)) is None:
                return
            at = end.end()

    def _fields(self, text: str, header: _Header) -> Iterator[tuple[int, int]]:
        lone = _LONE_KEY.match(text, header.first, header.last)
        if lone and self._key(lone[1]):
            yield lone.span(1)
            return
        scheme = _DIGEST.match(text, header.first, header.last)
        at = scheme.end() if scheme else header.first
        while field := _FIELD.match(text, at, header.last):
            value = field.lastindex or 0
            ordinary = field[1].lower() in _DIGEST_ASSIGNMENT_ONLY
            # Another header in quotes is no value, and its name is a cue for what follows.
            if not (ordinary or _ANY_NAME.match(field[value])) and self._key(field[value]):
                yield field.span(value)
            comma = _COMMA.match(text, field.end(), header.last)
            if comma is None:
                return
            at = comma.end()

    def _read_late(self, text: str) -> _Found:
        """The shapes no older reading knows, for the step after all of them."""
        found = _Found([], set(), [], [])
        readers = {"vault": self._vault, "pairs": self._nameless, "scheme": self._fields}
        for header in _headers(text, _LATE_HEADER):
            if (read := readers.get(header.kind)) is None:
                continue
            spans = list(read(text, header))
            found.spans.extend(spans)
            if header.kind == "pairs":
                found.beyond.extend(self._after_covered(text, header))
                found.unsure.extend(self._nameless(text, header, masked=True))
            if header.kind == "vault" and header.folded and not spans:
                word = _VALUE.match(text, header.first)
                found.ordinary.update([word[word.lastindex or 0]] if word else [])
        return found

    def _find(self, text: str, *, split: bool, late: bool = False) -> _Found:
        hint = _LATE_HINT if late else _HINT
        # A mask is not ASCII. By the late step most long texts hold one, and decoding is slow.
        typed = text.replace(_SECRET_MARKER, "") if late else text
        encoded = any(c in text for c in "%&\\<") or not typed.isascii()
        if not _COLON.search(text) or not (encoded or hint.search(text)):
            return _Found([], set(), [], [])

        def read(shown: str) -> _Found:
            return self._read_late(shown) if late else self._read(shown, split=split)

        found = read(text)
        for tags in ((False, True) if "<" in text else (False,)) if encoded else ():
            view = _cue_view(text, tags=tags)
            if view.text != text and hint.search(view.text):
                more = read(view.text)
                found.spans.extend(view.interval(*span) for span in more.spans)
                found.ordinary.update(more.ordinary)
                found.beyond.extend(view.interval(*span) for span in more.beyond)
                found.unsure.extend(view.interval(*span) for span in more.unsure)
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
        return self._sought(shown, source, late=False)

    def _sought(self, shown: str, source: str | Sequence[str], *, late: bool) -> list[_SecretSpan]:
        if late:
            split, raw = False, source if isinstance(source, str) else " ".join(source)
            known = self._find(raw, split=split, late=True)
        elif isinstance(source, str):
            split, raw, known = False, source, self._find(source, split=False)
        else:
            split, raw, known = True, " ".join(source), self._find_words(source)
        values = {raw[a:b] for a, b in known.spans}
        ordinary = known.ordinary - values
        own = known if shown == raw else self._find(shown, split=split, late=late)
        found = [span for span in own.spans if shown[slice(*span)] not in ordinary]
        found += [span for span in own.unsure if shown[slice(*span)] in values]
        if values and shown != raw:
            # A cookie's `=` stays in view, and is part of the piece that is looked for.
            padded = {raw[a:b] + pad for a, b in known.spans if (pad := _padding(raw, b)) and late}
            padded -= values
            found.extend(
                (a, a + len(shown[a:b].rstrip("=")) if shown[a:b] in padded else b)
                for a, b in self._located(shown, values | padded)
            )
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
        # A value under one of these masks is hidden whatever a second reading finds.
        owed = _outside(_twice(text), _union(added))
        for _ in range(_PASSES if owed else 0):
            covered, project, _source = _marked_view(text, added)
            lost = _outside(owed, _union(added + project(_twice(covered))))
            if not lost:
                break
            added = added + [_secret_span(s.body_first, s.body_last, _SECRET_MARKER) for s in lost]
        return added

    def _again(self, text: str) -> tuple[list[_SecretSpan], list[_SecretSpan]]:
        """What each second filter hides in a finished answer: one keeps its lines, one joins them.

        Apart, because what one hides says nothing about the other. The masks a row takes from the
        joined line are the core ones only."""
        read, added = _recognize(text), self._added(text, text)
        page = read.bodies() + added + self._beyond(text)
        if (line := _BREAK.sub(" ", text)) == text:
            return page, page
        row = _recognize(line).core + read.display + read.additional + added
        return page, row + self._added(line, line) + self._beyond(line)

    def _beyond(self, text: str) -> list[_SecretSpan]:
        """The words after a cookie the last step covered. An older reading takes them for the
        value of the name it saw there, which the mask took."""
        if not _COVERED_COOKIE.search(text):
            return []
        found = self._find(text, split=False, late=True).beyond
        return [_secret_span(a, b, _SECRET_MARKER) for a, b in found]

    def _older(
        self, shown: str, source: str | Sequence[str], echoed: str | None = None
    ) -> list[_SecretSpan]:
        added = self._added(shown, source)
        if echoed is not None and echoed != shown:
            added = added + _mask_intervals(shown, echoed)
        return self._kept(shown, added) if added else added

    def _below(self, shown: str, masks: list[_SecretSpan]) -> list[_SecretSpan]:
        # A plain word on the line below a covered cookie stays, and a word like a key does not.
        covered, project, _source = _marked_view(shown, masks)
        line = _BREAK.sub(" ", covered)
        below = [(s, line[s.body_first : s.body_last]) for s in self._beyond(line)]
        return project([s for s, word in below if " " not in word and self._key(word)])

    def _masks(
        self,
        shown: str,
        source: str | Sequence[str],
        added: list[_SecretSpan],
        late: str | None = None,
        nested: str | None = None,
        *,
        again: bool = True,
    ) -> list[list[_SecretSpan]]:
        """The masks of the answer without the nested logins, then with them if they add any.

        A login can hold the `=` after a cookie, or a header's name, and its mask then takes the cue
        this step needs. So the answer without them is finished first, and all of it is kept."""
        # `added` is the older answer, whole. What follows reads it and can only add.
        covered, project, _source = _marked_view(shown, added)
        more = project(self._sought(covered, source, late=True))
        if again:
            more += project(self._beyond(covered))
        if late is not None and late != shown:
            more = more + _mask_intervals(shown, late)
        if again and more:
            more = more + self._below(shown, added + more)
        first = self.beside(shown, added, more) if more else added
        if nested is None or nested == shown:
            return [first]
        logins = _mask_intervals(shown, nested)
        if again:
            logins = logins + self._below(shown, first + logins)
        # Often this step hid them already, and a second filter then reads the same text.
        if not _outside(logins, _union(first)):
            return [first]
        return [first, self.beside(shown, first, logins)]

    def beside(
        self, text: str, older: list[_SecretSpan], more: list[_SecretSpan]
    ) -> list[_SecretSpan]:
        """`older` and `more`, and what a second filter hides beside the older masks alone.

        That filter can take a header's name for a value, so a name and a mask stay as they are."""
        covered, project, _source = _marked_view(text, older)
        owed = [_union(project(found)) for found in self._again(covered)]
        free = [mark.span() for mark in _MARK.finditer(text)]
        free += [name.span() for name in _ANY_NAME.finditer(text)]
        if any(c in text for c in "%&\\"):
            view = _cue_view(text, tags=False)
            free += [view.interval(*name.span()) for name in _ANY_NAME.finditer(view.text)]
        added = older + more
        hidden = _union(added, free)
        lost = [gap for due in owed for gap in _gaps(text, due, hidden)]
        for _ in range(_PASSES if lost else 0):
            covered, project, _source = _marked_view(text, added)
            lost = [
                gap
                for due, found in zip(owed, self._again(covered), strict=True)
                for gap in _gaps(text, due, _union(added + project(found), free))
            ]
            if not lost:
                break
            added += lost
        return added

    def cover(
        self,
        shown: str,
        source: str | Sequence[str],
        *,
        echoed: str | None = None,
        late: str | None = None,
        nested: str | None = None,
    ) -> str:
        """`shown` with every header value of `source`, a text or a command's words, covered.

        `shown` is a finished answer. A caller that filters it again asks for the older answers,
        which have no mask of this module, and covers its own once
        ([why](docs/design-redaction.md#header-masks-go-on-last)). `echoed` is `shown` without the
        header values a command held, `late` is `shown` without those of the last list, and `nested`
        is `shown` without the nested logins."""
        # Every search below stops at a text with no colon. The Work map summary asks about 55,000
        # words of a log one at a time, within its hook's two seconds.
        if (
            isinstance(source, str)
            and echoed is late is nested is None
            and _COLON.search(shown) is None
            and (shown == source or _COLON.search(source) is None)
        ):
            return shown
        return _write_marked(
            shown, self._masks(shown, source, self._older(shown, source, echoed), late, nested)[-1]
        )

    def cover_rest(self, shown: str, source: str) -> str:
        """`cover` for a caller's own answer that has masks of this module and is not finished, so
        what a second filter would hide beside them is not looked for yet."""
        older = self._older(shown, source)
        return _write_marked(shown, self._masks(shown, source, older, again=False)[-1])

    def cover_older(self, shown: str, source: str | Sequence[str]) -> str:
        """`cover` without its last step. A caller that searches its own covered text again starts
        here: a mask of the last step can hide the start of a longer value from that search."""
        return _write_marked(shown, self._older(shown, source))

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

    def cover_tail(
        self,
        whole: str,
        limit: int,
        source: str,
        echoed: str,
        late: str | None = None,
        nested: str | None = None,
        *,
        read: Callable[[str], str] | None = None,
    ) -> str:
        """The last `limit` characters of `whole`, covered. The cut stays where it was, and can
        land inside a value whose header it left out. The other texts are as in `cover`, and `read`
        is how whoever takes the tail reads it again."""
        cut = max(0, len(whole) - limit)
        end = whole[cut:]

        def tail(masks: list[_SecretSpan]) -> list[_SecretSpan]:
            return [
                _secret_span(max(0, s.body_first - cut), s.body_last - cut, _SECRET_MARKER)
                for s in masks
                if s.body_last > cut
            ]

        # The older masks are finished on the tail by themselves, then joined with the rest.
        older = self._older(whole, source, echoed)
        alone = self.cover_older(_write_marked(end, tail(older)), source)
        beside = _mask_intervals(end, alone) if alone != end else []
        answers = [
            self.cover_rest(_write_marked(end, tail(masks) + beside), source)
            for masks in self._masks(whole, source, older, late, nested)
        ]
        if len(answers) == 1:
            return answers[0]
        # That last read can lose a cue to a login's mask as well, and so can whoever reads the tail
        # again. So both are held to the answer without the logins.
        first, more = (_mask_intervals(end, text) if text != end else [] for text in answers)
        shown = _write_marked(end, self.beside(end, first, more))
        return _held(answers[0], shown, read) if read else shown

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

    def late_values(self, words: Sequence[str]) -> set[str]:
        """The values only the last step knows. One can be part of a longer value that an older
        list holds, so they are searched for on their own."""
        line = " ".join(words)
        values = {line[a:b] for a, b in self._find(line, split=True, late=True).spans}
        return values | {_PADDING.sub("", value) for value in values}


def _held(first: str, shown: str, read: Callable[[str], str]) -> str:
    """`shown`, which is `first` with more masks, without the words that only `read(shown)` shows.

    It asks the reader itself, so no rule of that reader has to be repeated here."""
    known = read(first)
    for _ in range(_PASSES):
        parts = read(shown).split(_SECRET_MARKER)
        lost = {_unknown(run, known) for part in parts for run in _RUN_OF_WORDS.findall(part)}
        lost.discard("")
        if not lost:
            return shown
        # The longest first, or a short one could take the start of it.
        words = "|".join(map(re.escape, sorted(lost, key=len, reverse=True)))
        # A mark ends in a letter, and a word can stand straight after one.
        found = re.finditer(rf"(?:(?<!\w)|(?<={_MARK.pattern}))(?:{words})(?!\w)", shown)
        spans = [_secret_span(*word.span(), _SECRET_MARKER) for word in found]
        shown = _write_marked(shown, spans)
    # A word the reader puts together itself is nowhere in `shown`.
    return _SECRET_MARKER


def _unknown(run: str, known: str) -> str:
    """`run` without what `known` shows of it at either end, such as the name before a value."""
    if run in known:
        return ""
    words = [word.span() for word in _WORD.finditer(run)]
    first = max(first for first, _last in words if run[:first] in known)
    last = min(last for _first, last in words if run[last:] in known)
    return run[first:last] if first < last else run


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


def _padding(text: str, at: int) -> str:
    end = text[at : at + 2]
    return end[: len(end) - len(end.lstrip("="))]


def _outside(spans: list[_SecretSpan], hidden: list[tuple[int, int]]) -> list[_SecretSpan]:
    starts = [first for first, _last in hidden]
    return [
        span
        for span in spans
        if span.body_first < span.body_last
        and not (
            (i := bisect_right(starts, span.body_first)) and span.body_last <= hidden[i - 1][1]
        )
    ]


def _gaps(
    text: str, owed: list[tuple[int, int]], hidden: list[tuple[int, int]]
) -> list[_SecretSpan]:
    """The words of `owed` that `hidden` leaves in view. Both are in order and apart."""
    starts = [first for first, _last in hidden]
    found = []
    for first, last in owed:
        at = first
        for i in range(max(0, bisect_right(starts, first) - 1), bisect_left(starts, last) + 1):
            left, right = hidden[i] if i < len(hidden) else (last, last)
            if words := _WORDS.search(text, at, max(at, min(left, last))):
                found.append(_secret_span(*words.span(), _SECRET_MARKER))
            at = max(at, right)
    return found


def _union(spans: list[_SecretSpan], free: Sequence[tuple[int, int]] = ()) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for first, last in sorted([*((s.body_first, s.body_last) for s in spans), *free]):
        if merged and first <= merged[-1][1]:
            merged[-1] = merged[-1][0], max(last, merged[-1][1])
        else:
            merged.append((first, last))
    return merged
