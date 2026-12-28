"""Credential discovery and request-local recognition results."""

from __future__ import annotations

import itertools
import re
from functools import cached_property
from typing import TYPE_CHECKING

from .flags import (
    _additional_matches,
    _flag_fallbacks,
)
from .headers import (
    _AUTH_LITERAL,
    _WRAPPED_KIND,
    _has_non_ascii_letter,
    _mark_secret,
    _may_wrap_header,
)
from .lexer import (
    _FORM_SEPARATOR,
    _assignment_runs,
    _join_echoes,
    _lex,
    _view_logins,
)
from .logins import _LOGIN_START
from .patterns import (
    _AUTH_BASIC,
    _AUTH_NAME,
    _AUTH_SCHEME,
    _CUES,
    _CUT_MATCH_CHARS,
    _CUT_MATCH_LONGEST,
    _ENCODED_HEADER,
    _HIDDEN_CHARS_RE,
    _LEGACY_OPENERS,
    _OVERLAP_CONTEXT_RES,
    _PREFIX_SECRET_RE,
    _SECRET_ANCHORED,
    _SECRET_MARKER,
    _alternatives,
    _printable_ascii,
)
from .recognizers import (
    _curl_secret_matches,
    _decoded_requests,
    _needs_secret_scan,
    _secret_matches,
)
from .spans import (
    _after_view_cut,
    _before_view_cut,
    _label_end,
    _long_markup,
    _marked_view,
    _secret_span,
    _SecretSpan,
    _view,
    _withhold_markup,
)
from .view import (
    _CUE_ENCODED,
    _CUE_TRIGGER,
    _OPERAND_END,
    _cue_view,
    _CueView,
    _markup_spans,
)

if TYPE_CHECKING:
    from collections.abc import Callable


# Argv collapses a line break to a space. Accept a complete login
# before a new sentence, but not the subject of a continuing sentence.
_ISOLATED_LOGIN = re.compile(
    rf"""{_AUTH_NAME}[ \t]*+[:=]\s++(?:{_AUTH_BASIC}\s++)?["']?"""
    r"""(?P<value>(?:(?P<user>[a-zA-Z0-9+/_~-]++)[:,])?(?P<login>[a-zA-Z0-9+/_~-]{4,}+=*+)!?)"""
    r"""["']?(?=\s|$)"""
)


_NEXT_SENTENCE = re.compile(r"[ \t]*+[\r\n]|[ \t]++[A-Z]")


def _isolated_logins(
    view: _CueView, joined: list[_SecretSpan], aliases: list[tuple[str, str]] | None
) -> None:
    runs = {}
    for match in _ISOLATED_LOGIN.finditer(view.text):
        # A short final word alone can also be a prose example.
        # A separator inside an assignment supplies independent evidence.
        attached = match.start() > 0 and view.text[match.start() - 1] in "&,"
        if not attached and not _NEXT_SENTENCE.match(view.text, match.end()):
            continue
        if _LEGACY_SCHEME.fullmatch(match["login"]):
            continue
        if not (re.search("[0-9]", match["login"]) and re.search("[a-zA-Z]", match["login"])):
            continue
        first, last = match.span("value")
        runs[last] = [(match.start(), first)]
        if aliases is not None and match["value"] != match["login"]:
            for group in ("user", "login"):
                if match[group]:
                    aliases.append((view(*match.span(group)), _SECRET_MARKER))
    _join_echoes(view, runs, joined, aliases)


def _cue_matches(  # noqa: PLR0913 - independent outputs and reading switches
    text: str,
    *,
    legacy_only: bool = False,
    inner: list[tuple[str, str]] | None = None,
    joined: list[_SecretSpan] | None = None,
    aliases: list[tuple[str, str]] | None = None,
    commands: list[_SecretSpan] | None = None,
    logins: list[_SecretSpan] | None = None,
    launched: bool = True,
    laid_out: bool = True,
) -> list[_SecretSpan]:
    encoded = ("%" in text or "\\" in text or "&" in text) and _CUE_ENCODED.search(text)
    transformed = encoded or (not text.isascii() and _CUE_TRIGGER.search(text))
    assignments = not legacy_only and (
        transformed
        or (
            ("=" in text or ":" in text)
            and (
                len(text) >= _CUT_MATCH_CHARS
                or '"' in text
                or "'" in text
                or _may_wrap_header(text)
            )
        )
    )
    lex = transformed or "--" in text or "-p" in text or "-a" in text
    if not lex and not assignments:
        return []
    view = _cue_view(text)
    found: list[_SecretSpan] = []
    if not legacy_only:
        if joined is None:
            joined, aliases = found, inner
        if assignments:
            _assignment_runs(view, joined, aliases)
            if _may_wrap_header(view.text):
                _isolated_logins(view, joined, aliases)
            # Decoding an escaped newline ends a quoted scan early. Keep
            # literal source boundaries as well, without crossing real lines.
            if len(text) > _CUT_MATCH_CHARS and r"\n" in text and ('"' in text or "'" in text):
                _assignment_runs(_CueView(text), joined, aliases)
        if lex:
            command_spans = _lex(view, aliases, logins, launched=launched)
            joined.extend(command_spans)
            if commands is not None:
                commands.extend(command_spans)
    if not transformed or view.text == text:
        return found
    found.extend(_discover_cues(view, inner, aliases, laid_out=laid_out))
    # A tag can hold a second cue which the visible stream never sees.
    # Their interiors are disjoint, so each is inspected at most once.
    for first, last in view.events():
        if text[first] == "<":
            attribute = _cue_view(text[first:last], tags=False)
            if joined is not None and launched:
                joined.extend(_view_logins(attribute, aliases, logins, offset=first))
            found.extend(
                _secret_span(
                    first + s.body_first, first + s.body_last, _SECRET_MARKER, contextual=True
                )
                for s in _discover_cues(attribute, inner, aliases, laid_out=laid_out)
            )
    # Assignment runs and decoded commands can register the same echo.
    # Keep its first position, as the command scrubber does.
    if aliases:
        aliases[:] = dict.fromkeys(aliases)
    return found


# Reuse the inventory for the prefilter. Decoding a quoted document can
# change values and examples even when every cue was already legible.
_CUE_WORD = re.compile(
    rf"(?i)(?=({_alternatives(dict.fromkeys(name for row in _CUES for name in row.names))}))"
)
_CUE_JOIN = re.compile(r"""["']?[ \t\n]*+[=:,]?[ \t\n]*+""")
_LEGACY_SCHEME = re.compile(_AUTH_SCHEME)
_MAPPED_SCHEME = re.compile(rf"{_WRAPPED_KIND}(?P<gap>[ \t\n]++)")


def _new_cue(view: _CueView) -> bool:
    next_stop = header_kind = -1
    for candidate in _CUE_WORD.finditer(view.text):
        first, last = candidate.span(1)
        source = view(first, last)
        join = _CUE_JOIN.match(view.text, last)
        # Token is both a scheme and an assignment suffix. Only the
        # scheme recognizer already reads percent escapes in its name.
        if source != candidate[1] and (
            (candidate[1].lower() == "bearer" and first != header_kind)
            or not _LEGACY_SCHEME.fullmatch(source)
            or (join and (":" in join[0] or "=" in join[0]))
        ):
            return True
        if not join or not join[0]:
            continue
        operand = join.end()
        if _AUTH_LITERAL.search(source):
            operand = -1
            scheme = _MAPPED_SCHEME.match(view.text, join.end())
            if scheme:
                # Legacy header recognition can end at the scheme, even
                # when the second join is the only changed spelling.
                header_kind = scheme.start("kind")
                spelling = view(*scheme.span("kind"))
                gap = view(*scheme.span("gap"))
                if (
                    spelling != scheme["kind"]
                    and not _has_non_ascii_letter(spelling)
                    and (
                        _has_non_ascii_letter(view.before_fold(*scheme.span("kind")))
                        or (not _LEGACY_SCHEME.fullmatch(spelling) and scheme["kind"].isalpha())
                    )
                ):
                    return True
                if (
                    gap != scheme["gap"]
                    and _CUE_ENCODED.search(gap)
                    and (gap.lower() != "%20" or not view(*join.span()).lower().startswith("%3a"))
                ):
                    return True
                operand = scheme.end()
        # An escaped opening quote in a serialized document frames
        # the field. Only a stop inside an unquoted operand is data.
        if (
            operand >= 0
            and view.text.startswith('"', operand)
            and view(operand, operand + 1) == r"\""
        ):
            operand = -1
        if next_stop < operand:
            stop = _OPERAND_END.search(view.text, operand)
            next_stop = stop.start() if stop else len(view.text)
        if operand >= 0 and view.escaped_delimiter(next_stop):
            return True
        separator = view(*join.span())
        if separator == join[0] or (
            not _CUE_ENCODED.search(separator) and view.before_fold(*join.span()) == join[0]
        ):
            continue
        if (
            _AUTH_LITERAL.search(source)
            and _ENCODED_HEADER.match(
                view.raw,
                view.interval(first, last)[0],
                view.interval(first, last)[1] + _CUT_MATCH_CHARS,
            )
            and "%25" not in separator
        ):
            continue
        return True
    return False


def _discover_cues(
    view: _CueView,
    inner: list[tuple[str, str]] | None,
    aliases: list[tuple[str, str]] | None = None,
    *,
    laid_out: bool = True,
) -> list[_SecretSpan]:
    plain = view.text
    mixed_form = False
    if "+" in plain and _may_wrap_header(plain):
        # Form encoding applies to the join only. Plus in a body is data.
        chars = list(plain)
        # A percent-encoded plus can occur inside the scheme. Let it
        # match a scheme letter without treating it as a form join.
        syntax = "".join(
            "_" if ch == "+" and view(at, at + 1) != "+" else ch for at, ch in enumerate(plain)
        )
        for match in _FORM_SEPARATOR.finditer(syntax):
            if view(match.start(1) - 1, match.start(1)).startswith("%"):
                mixed_form |= "%25" in view(*match.span())
                for group in (1, 2):
                    for at in range(*match.span(group)):
                        if view(at, at + 1) == "+":
                            chars[at] = " "
        plain = "".join(chars)
    if mixed_form or _new_cue(view) or "aws_secret_access_key" in plain.lower():
        matches = (
            _secret_matches(plain, source_slice=view, laid_out=laid_out)
            if _needs_secret_scan(plain)
            else []
        )
        matches.extend(_additional_matches(plain, launched=False))
        matches.extend(_curl_secret_matches(plain, source_slice=view))
    else:
        matches = list(_decoded_requests(plain))
    intervals = []
    tails: dict[int, int] = {}
    adjacent: dict[int, list[tuple[int, int]]] = {}
    for span in matches:
        start, end = span.body_first, span.body_last
        if end <= start:
            continue
        # Discover new cues only. Re-admitting an untouched cue against
        # different value syntax loses quote and example evidence.
        cue = view(span.first, start)
        extended = view.operand_end(end)
        if extended > end and start and plain[start - 1] == '"' and view(end, end + 1) == r"\"":
            extended = end
        if cue == plain[span.first : start] and span.first < start and extended == end:
            continue
        if extended != end:
            # Keep the individual echo and one enclosing operand per
            # literal boundary. Copying every suffix squares argv storage.
            tails[extended] = min(start, tails.get(extended, start))
            if aliases is not None:
                adjacent.setdefault(extended, []).append((start, span.first))
        intervals.append((start, end))
    found = []
    if aliases is not None:
        for end, starts in adjacent.items():
            if len(starts) < 2:
                continue
            stop = end
            for start, cue_at in sorted(starts, reverse=True):
                if start < stop:
                    aliases.append((view(start, stop), _SECRET_MARKER))
                    aliases.append((view.before_fold(start, stop), _SECRET_MARKER))
                stop = cue_at - int(cue_at > 0 and view.escaped_delimiter(cue_at - 1))
    for start, end in itertools.chain(intervals, ((a, b) for b, a in tails.items())):
        first, last = view.interval(start, end)
        found.append(_secret_span(first, last, _SECRET_MARKER, contextual=True))
        if inner is not None:
            decoded = view.before_fold(start, end)
            if decoded != view.raw[first:last]:
                inner.append((decoded, _SECRET_MARKER))
    return found


def _inline_secret_matches(
    text: str,
    *,
    source_slice: Callable[[int, int], str] | None = None,
    prose: bool = False,
    pasted: list[_SecretSpan] | None = None,
    laid_out: bool = True,
) -> list[_SecretSpan]:
    """Map credentials in a formatting-free view back to their original spans.

    The view drops inline element tags, HTML comments and characters that render
    as nothing. Real spaces/newlines stay in it. Only a credential match changes
    the source; harmless formatting is retained, ZWNJ and ZWJ in the words around
    a key included. The normal raw scan still follows, because a credential in an
    attribute or a comment is absent from this second view.
    """
    tags = "<" in text
    hidden = None if _printable_ascii(text) else _HIDDEN_CHARS_RE.search(text)
    if not tags and hidden is None:
        return []
    if tags and _withhold_markup(text, structural_only=True):
        return [_secret_span(0, len(text), _SECRET_MARKER)]
    spans = _markup_spans(text) if tags else []
    if hidden is not None:
        spans.extend(run.span() for run in _HIDDEN_CHARS_RE.finditer(text, hidden.start()))
    if not spans:
        return []
    plain, cuts, removed = _view(text, spans)
    scan = _needs_secret_scan(plain)

    def start(first: int) -> int:
        return _after_view_cut(cuts, removed, first)

    def end(last: int) -> int:
        return _before_view_cut(cuts, removed, last)

    def from_source(first: int, last: int) -> str:
        first, last = end(first), start(last)
        return text[first:last] if source_slice is None else source_slice(first, last)

    def original(span: _SecretSpan, *, curl: bool = False) -> _SecretSpan:
        # Body coordinates need their own mapping: formatting removed inside
        # a kept prefix or tail changes their distance from the full span ends.
        last = end(span.last)
        body_last = end(span.body_last)
        # A comment or hidden run touching a curl value can split its raw and inline spans.
        if (
            curl
            and body_last == last
            and (text.startswith("<!--", last) or _HIDDEN_CHARS_RE.match(text, last))
        ):
            body_last = last = start(span.last)
        return _SecretSpan(
            start(span.first),
            last,
            span.head,
            span.tail,
            start(span.body_first),
            body_last,
            span.contextual,
        )

    extra: list[_SecretSpan] = []
    found = (
        [
            original(match)
            for match in _secret_matches(
                plain, source_slice=from_source, prose=prose, pasted=extra, laid_out=laid_out
            )
        ]
        if scan
        else []
    )
    (found if pasted is None else pasted).extend(map(original, extra))
    found.extend(
        original(match, curl=True)
        for match in _curl_secret_matches(plain, source_slice=from_source)
    )
    # Also from just after each removed span. There the view joins a key to the word or key in
    # front of it, and a key's capped body can run on into the next key's prefix.
    # Matched on a slice, because the lookbehinds read the characters in
    # front of `pos`, and the span is a boundary. Only where a prefixed shape opens: tried at
    # every alphanumeric cut, the cued name's run scanned to the slice's end each time, and
    # `"a" + ZWSP` repeated over a megabyte ran past three minutes. A cue word after a span is
    # still read from the word's own start, and by the raw scan.
    for cut in cuts:
        if plain.startswith(_LEGACY_OPENERS, cut):
            piece = plain[cut : cut + _CUT_MATCH_CHARS]
            # Prefix-shaped cue names need both candidates, even when the
            # prefix matches. Without a delimiter no contextual shape can open
            # here; avoiding that rescan keeps the million-hidden-prefix bound.
            matchers: tuple[re.Pattern[str], ...] = (_PREFIX_SECRET_RE,)
            if "=" in piece or ":" in piece:
                matchers += _OVERLAP_CONTEXT_RES
            for matcher in matchers:
                match = matcher.match(piece)
                if match is not None and match.end() == _CUT_MATCH_CHARS:
                    match = matcher.match(plain[cut : cut + _CUT_MATCH_LONGEST])
                if match is not None and (marked := _mark_secret(match, prose=prose)) is not None:
                    found.append(
                        original(
                            _secret_span(
                                cut + match.start(),
                                cut + match.end(),
                                marked,
                                contextual=match.lastgroup not in _SECRET_ANCHORED
                                and match.lastgroup != "pem",
                            )
                        )
                    )
    if not found:
        return []
    return found


# A short example can be public on one surface and private on another.
# In formerly withheld messages admit even bare and linked operands, and
# check the next cue independently when it was itself the previous operand.
_LONG_CUE = re.compile(
    r"(?i)username|access\s+code|pw\b|pswd|session[_-]?id|session|pgpassword|pgpass|"
    r"passcode|key_id|otp|pin|jwt|dsn|-u[ \t]+user|"
    rf"{_alternatives(dict.fromkeys(name for row in _CUES for name in row.names))}"
)
# A header may already have a colon when the author adds an arrow
# or another separator. Consume the run once before looking for a quote.
_LONG_SEPARATOR = r"(?:\s|=>|->|[=:,\u2192])"
_LONG_JOIN = re.compile(
    rf"""(?i)["']?{_LONG_SEPARATOR}*+(?:(?:is|was|equals){_LONG_SEPARATOR}++)?"""
)
_LONG_BREAK = re.compile(r"\n[ \t]*+")
_LONG_BODY = re.compile(r"""[^\s<>"'\x60]++""")
_LONG_QUOTES = {q: re.compile(f"[^{q}\r\n]++") for q in "'\"\x60"}


def _long_operands(view: _CueView) -> list[_SecretSpan]:
    text = view.text
    found = []
    end = 0
    for cue in _LONG_CUE.finditer(text):
        join = _LONG_JOIN.match(text, _label_end(cue))
        if join is None:
            continue
        first = join.end()
        if first >= len(text):
            continue
        if (
            first == cue.end()
            and view.interval(first - 1, first)[1] == view.interval(first, first + 1)[0]
        ):
            continue
        quote = _LONG_QUOTES.get(text[first])
        if quote:
            first += 1
        # Nested cues in a bare run share its end. A quoted operand
        # can extend beyond it, but only as far as the next matching quote.
        if first < end and not quote:
            continue
        body = (quote or _LONG_BODY).match(text, first)
        if body:
            last = view.operand_end(body.end())
            if (
                (
                    cue[0].lower() == "session"
                    or text[max(0, cue.end() - 7) : cue.end()].lower() == "compass"
                )
                and join[0].strip() in ("", "is")
                and not quote
                and text[first:last].rstrip(".") in {"working", "ready", "running", "idle"}
            ):
                continue
            # Keep wrapped pieces with digits without taking a following sentence.
            while not quote and (gap := _LONG_BREAK.match(text, last)):
                continuation = _LONG_BODY.match(text, gap.end())
                if not continuation or not any(c.isdigit() for c in continuation[0]):
                    break
                last = view.operand_end(continuation.end())
            end = max(end, last)
            found.append(_secret_span(*view.interval(first, last), _SECRET_MARKER, contextual=True))
    return found


def _long_markup_matches(text: str) -> list[_SecretSpan]:
    # Markdown can escape the opening bracket. A zero-width replacement
    # removes that slash in the joined reading without shifting the source.
    visible = _cue_view(text.replace(r"\<", "\u200b<"), angles=True)
    found = _long_operands(visible)
    # The joined view omits attribute and comment contents. Keep a second
    # reading with the tags present, including escapes in those contents.
    found.extend(_long_operands(_cue_view(text, tags=False, angles=True)))
    return found


class _Recognition:
    def __init__(
        self, text: str, *, earlier: bool = False, launched: bool = True, laid_out: bool = True
    ) -> None:
        self.text = text
        self.laid_out = laid_out
        self.is_earlier = earlier
        self.launched = launched
        self.inner: list[tuple[str, str]] = []
        self.mapped: list[_SecretSpan] = []
        self.commands: list[_SecretSpan] = []
        self.earlier: _Recognition | None = None
        self.logins: list[_SecretSpan] = []
        if not earlier:
            joined: list[_SecretSpan] = []
            aliases: list[tuple[str, str]] = []
            mapped = _cue_matches(
                text,
                inner=self.inner,
                joined=joined,
                aliases=aliases,
                commands=self.commands,
                logins=self.logins,
                launched=launched,
                laid_out=laid_out,
            )
            # A new mask can erase the next cue. Keep independent word and
            # row caches only where the two paths can actually diverge.
            if (
                joined
                or aliases
                or (
                    ("=" in text and "authorization:" in text.lower())
                    or ("://" in text and "hooks" in text.lower())
                )
            ):
                self.earlier = _Recognition(text, earlier=True, launched=False)
                self.earlier.mapped = mapped
                self.earlier.inner = self.inner
            self.mapped = joined + mapped
            self.inner = aliases + self.inner
        self.words: dict[
            tuple[tuple[str, ...], bool, bool], tuple[list[str], list[tuple[str, str]]]
        ] = {}
        self.rows: dict[bool, str] = {}

    @cached_property
    def display(self) -> list[_SecretSpan]:
        return (
            self.mapped + _long_markup_matches(self.text)
            if _long_markup(self.text)
            else self.mapped
        )

    @cached_property
    def core(self) -> list[_SecretSpan]:
        return _redaction_spans(self.text, laid_out=self.laid_out)

    @cached_property
    def additional(self) -> list[_SecretSpan]:
        return list(_additional_matches(self.text, launched=self.launched))

    @cached_property
    def counted(self) -> _Recognition:
        """The reading the output cutoff has always counted. A newer login can
        hide more of a line behind one marker, which shortens the output."""
        if not self.launched or not (self.logins or _LOGIN_START.search(self.text)):
            return self
        return _Recognition(self.text, launched=False)

    def bodies(self, *, expanded: bool = True) -> list[_SecretSpan]:
        return [*self.core, *self.display, *(self.additional if expanded else ())]


def _recognize(text: str) -> _Recognition:
    return _Recognition(text)


def _label_bodies(text: str) -> list[_SecretSpan]:
    """The masks for a folder or selector. A dash or break there is part of a name, never the
    layout of a request header, and hiding more would make two folders look the same."""
    return _Recognition(text, laid_out=False).bodies()


class Redactions:
    """One request only. Raw words, offsets and echo forms never enter a shared cache."""

    def __init__(self, parent: Redactions | None = None, *, launched: bool = True) -> None:
        self.inputs: dict[str, _Recognition] = {} if parent is None else parent.inputs
        self.launched = launched
        self.prior = parent is not None
        self.has_joins = False

    @cached_property
    def earlier(self) -> Redactions:
        return Redactions(self)

    @cached_property
    def counted(self) -> Redactions:
        """Every text as it was read before the wider logins."""
        return Redactions(launched=False)

    def read(self, text: str) -> _Recognition:
        if text not in self.inputs:
            self.inputs[text] = (
                _recognize(text) if self.launched else _Recognition(text, launched=False)
            )
        result = self.inputs[text]
        if result.earlier is not None:
            self.has_joins = True
            if self.prior:
                return result.earlier
        return result.counted if self.prior else result


# An ASCII line without command, markup or escape syntax has only
# the ordinary shape scan left. Prose also admits positional arguments.
_PLAIN_LINE = re.compile(r"[a-zA-Z0-9 .,_/!?]*+")


def _plain_line(text: str) -> bool:
    return len(text) <= 256 and bool(_PLAIN_LINE.fullmatch(text)) and not _needs_secret_scan(text)


def secret_values(text: str, *, stored_label: bool = False) -> list[tuple[str, str, bool]]:
    """Each value `redact_secrets` masks: the text kept in front of it in its match, the value,
    and whether only a cue in front of it made it a credential.

    A recognised shape such as `glpat-…` is a credential on its own. A cued value, such as
    the word after `Basic` or `default password`, is one because of the cue in front of it.
    """
    # Old tracker records reject the entire list on a historical shape.
    # The expanded flag screen instead withholds just the affected label.
    spans = (
        [*_redaction_spans(text), *_cue_matches(text, legacy_only=True)]
        if stored_label
        else _recognize(text).bodies()
    )
    return [
        (
            text[span.first : span.body_first],
            text[span.body_first : span.body_last],
            span.contextual,
        )
        for span in spans
    ]


def _redaction_spans(
    text: str,
    *,
    source_slice: Callable[[int, int], str] | None = None,
    prose: bool = False,
    joined_words: bool = False,
    laid_out: bool = True,
) -> list[_SecretSpan]:
    # Primary recognizers read the same input. Publishing a marker between them
    # can destroy a later cue, command opener, or overlapping credential prefix.
    # A new file or request mask can erase a cue in the marked view.
    # Project its old matches first, then union the new spans at source offsets.
    pasted: list[_SecretSpan] = []
    inline = _inline_secret_matches(
        text, source_slice=source_slice, prose=prose, pasted=pasted, laid_out=laid_out
    )
    derive = bool(inline or pasted)
    found = list(inline)
    found.extend(_curl_secret_matches(text, source_slice=source_slice))
    if _needs_secret_scan(text):
        found.extend(
            _secret_matches(
                text, source_slice=source_slice, prose=prose, pasted=pasted, laid_out=laid_out
            )
        )
    if derive:
        view, project, source_interval = _marked_view(text, found)

        def derived_source(first: int, last: int) -> str:
            first, last = source_interval(first, last)
            return text[first:last] if source_slice is None else source_slice(first, last)

        derived = (
            _secret_matches(view, source_slice=derived_source, prose=prose, laid_out=laid_out)
            if _needs_secret_scan(view)
            else []
        )
        derived.extend(_curl_secret_matches(view, source_slice=derived_source))
        found.extend(project(derived))
    found.extend(pasted)
    # A speculative join across lines must not extend an unfinished
    # flag quote into the first word of the next sentence.
    if not joined_words and ("--" in text or "-p" in text):
        found.extend(_flag_fallbacks(text, source_slice))
    return found
