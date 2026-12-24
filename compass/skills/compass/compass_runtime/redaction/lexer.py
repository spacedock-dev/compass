"""Joined cues, command words and operand boundaries."""

from __future__ import annotations

import re
import unicodedata

from .flags import (
    _ADDITIONAL_FLAG,
    _PRIMARY_FLAGS,
)
from .headers import _assignment_is_secret, _mark_secret, _may_wrap_header
from .logins import _pasted_logins
from .patterns import (
    _ASSIGN_SUFFIXES,
    _AUTH_BASIC,
    _AUTH_NAME,
    _CODE_VALUE_RE,
    _CUE_ASSIGNMENT,
    _CUT_MATCH_CHARS,
    _FLAG_NAME,
    _HIDDEN_CHARS_RE,
    _LEGACY_OPENERS,
    _ODD_BREAK,
    _OVERLAP_PREFIX_RE,
    _SECRET_MARKER,
    _alternatives,
)
from .spans import (
    _secret_span,
    _SecretSpan,
)
from .view import (
    _OPERAND_END,
    _cue_escapes,
    _CueView,
    _markup_spans,
)

_FORM_SEPARATOR = re.compile(rf"{_AUTH_NAME}:([ +]*+)[\w.-]++([ +]++)")


# Zero-width admission leaves each inner opener eligible even if an outer
# candidate fails, reaches its cap or shares the same end.
_LEX_OPEN = re.compile(
    rf"(?=(?P<flag>(?<![\w-])(?:{_FLAG_NAME}|{_ADDITIONAL_FLAG}|-p))"
    rf"|(?P<assignment>(?<![\w])(?i:{_alternatives(_ASSIGN_SUFFIXES)})[\"']?[ \t]*+[=:][ \t]*+)"
    rf"|(?P<prefix>{_alternatives(_LEGACY_OPENERS)}))"
)
_LEX_JOIN = re.compile(r"[ \t\n=,]++")
_SGR = re.compile(r"\[[0-9;]*+m")
_NEXT_SGR = re.compile(r"[ \t]*+(?P<sgr>\[[0-9;]*+m)")
_LEX_STOP = re.compile(r"""[\s"'\x60,;&)|]""")
_ODD_JOIN = re.compile(rf"[{_ODD_BREAK}]")
_LEX_QUOTE_END = {q: re.compile("[" + q + "\n]") for q in "'\""}


_EXTRA_EQUALS = re.compile(r"""[\w.-]{1,128}+(?:[ \t]++=[ \t]*+|=[ \t]++)""")
_EXAMPLE_TAG = re.compile(r"(?:</code>)?, <(b|i|em|strong|code)>")
_SIMPLE_QUOTED = re.compile(r"""(?:'[^'"\s]++'|"[^'"\s]++")(?=\s|$)""")
_PLAIN_SETTING = re.compile(r"[a-z]{1,15}(?=\s|$)")
_TAG_JOIN = re.compile(r"""(?:\\<[/\w-]++\\>|['"]{2})[ \t=]*+""")
_SHORT_AFTER_COMMA = re.compile(r"-[pP][ \t=]*+")
_ANGLE_WORD = re.compile(r"</?[a-zA-Z][a-zA-Z0-9_-]*+/?+>")


def _compound_range(view: _CueView, at: int) -> tuple[int, int] | None:
    text = view.text
    # An encoded comma or quote can be the first unit, or follow
    # a null-like piece rejected by the scalar recognizer.
    if not view.layers or at >= len(text):
        return None
    # A serialized opening quote frames the field. Treating it as an
    # empty first piece would eat both quotes on a second rendering.
    if text[at] == '"' and view(at, at + 1) == r"\"":
        return None
    quoted = text[at] in "'\"" and not view.escaped_delimiter(at)
    first = at + quoted
    stop = _OPERAND_END.search(text, first, first + 513)
    if not stop or not view.escaped_delimiter(stop.start()):
        return None
    last = view.operand_end(stop.start())
    if last <= stop.end() or (quoted and not text.startswith(text[at], last)):
        return None
    if not view.compound_operand(first, stop.start()):
        return None
    if (
        not quoted
        and text[first : stop.start()]
        and not _CODE_VALUE_RE.match(text[first : stop.start()])
    ):
        return None
    return first, last


def _after_extra_equals(
    view: _CueView,
    first: int,
    found: list[_SecretSpan],
    inner: list[tuple[str, str]] | None,
) -> int:
    if extra := _EXTRA_EQUALS.match(view.text, first):
        # The intervening word might itself have been the operand.
        word_end = first + len(extra[0].rstrip(" \t\n="))
        found.append(_secret_span(*view.interval(first, word_end), _SECRET_MARKER, contextual=True))
        if inner is not None:
            inner.append((view.before_fold(first, word_end), _SECRET_MARKER))
        return extra.end()
    return first


def _ends_in_escape(raw: str) -> bool:
    """Whether the source ends in ESC, in any spelling the view decodes."""
    source = _CueView(raw)
    for _ in range(2):
        source.replace(_cue_escapes(source.text))
    return source.text.endswith("\x1b")


def _colour_end(view: _CueView, at: int, gap: str, *, short: bool) -> int:
    colour = _SGR.match(view.text, at)
    if not colour or (short and colour[0] != "[0m"):
        return at
    if not _ends_in_escape(gap):
        return at
    # Adjacent SGRs each need their own escape in the source, spelled the way
    # the first may be. Only blanks and invisible characters can precede it.
    end = colour.end()
    while more := _NEXT_SGR.match(view.text, end):
        first = more.start("sgr")
        left = view.interval(end - 1, end)[1]
        right = view.interval(first, first + 1)[0]
        if not _ends_in_escape(view.raw[left:right]):
            break
        end = more.end()
    join = _LEX_JOIN.match(view.text, end)
    if colour[0] == "[0m" and end != colour.end():
        # A leading reset keeps its old reading, which never joined
        # across a second sequence. Only a value directly after it counts.
        return colour.end() if join else end
    if not join:
        return end
    # Preserve the existing reset join. A new colour alone does not
    # make the first word of the next line part of the command.
    return at if "\n" in join[0] and colour[0] != "[0m" else join.end()


def _joined_start(
    view: _CueView,
    candidate: re.Match[str],
    found: list[_SecretSpan],
    inner: list[tuple[str, str]] | None,
) -> tuple[int, int] | None:
    text, raw = view.text, view.raw
    at = candidate.end("flag")
    join = _LEX_JOIN.match(text, at)
    first = join.end() if join else at
    left = view.interval(at - 1, at)[1]
    right = view.interval(first, first + 1)[0] if first < len(text) else len(raw)
    gap = raw[left:right]
    # A complete empty option before a separate comma terminates the
    # argument. A split equals with an owed value still counts as a join.
    if gap == "= " and candidate["flag"].lower() not in _PRIMARY_FLAGS:
        return None
    tag = _TAG_JOIN.match(text, first)
    if tag and "<" not in view(*tag.span()):
        tag = None
    if (not gap and not tag) or re.match(r"= +,", gap):
        return None
    syntax = text[at:first]
    hidden = gap != syntax and bool(
        _HIDDEN_CHARS_RE.search(gap) or re.search("[\\u115f\\u1160\\u3164\\uffa0]", gap)
    )
    colour = _colour_end(view, first, gap, short=candidate["flag"] == "-p")
    hidden = hidden or colour != first
    if candidate["flag"] == "-p":
        # A complete colour reset is formatting. An isolated ESC
        # still carries join evidence.
        if raw.startswith("\x1b[0m", left):
            return None
        if not (
            hidden or _ODD_JOIN.search(gap) or ("=" in syntax and len(syntax) > 1 and gap != "= ")
        ):
            return None
    elif not (
        hidden
        or tag
        or "<" in gap
        or (
            first < len(text)
            and text[first] in "'\""
            # A primary flag already masks a plain quoted word and
            # registers its bare echo. Punctuation needs the lexer too.
            and not (
                gap == " "
                and not view.layers
                and candidate["flag"].lower() in _PRIMARY_FLAGS
                and _SIMPLE_QUOTED.match(text, first)
            )
        )
        or (
            "\n" not in syntax
            and (extra := _EXTRA_EQUALS.match(text, first))
            and not _PLAIN_SETTING.match(text, extra.end())
        )
        or "," in syntax
        or ("=" in syntax and len(syntax) > 1)
        or view(*candidate.span("flag")) != candidate["flag"]
    ):
        return None
    # Only the new join is optional. The independent word and scalar
    # passes still see the original punctuation and every later cue.
    if gap in (", ", " , = ", " = ") and text.startswith(
        ("<your-token>", "<your_token>", "<token>"), first
    ):
        return None
    if gap in (", ", " , = ") and re.match(
        r"(?:then\b|or neither\b|--[\w-]+(?:, | and | or | "
        rf"{re.escape(unicodedata.normalize('NFKC', _SECRET_MARKER))}))",
        text[first : first + 128],
    ):
        return None
    if (example := _EXAMPLE_TAG.fullmatch(gap)) and re.match(
        rf"(?:[A-Z]?[a-z]{{1,15}}|--[a-z-]{{1,32}})</{example[1]}>[.,!?]?(?:\s|$)",
        raw[right : right + 64],
    ):
        return None
    if "<" in gap:
        # An angle word may itself be the operand, including when
        # punctuation rather than whitespace follows it.
        for start, end in _markup_spans(gap):
            found.append(_secret_span(left + start, left + end, _SECRET_MARKER, contextual=True))
            if inner is not None:
                inner.append((gap[start + 1 : end - 1], _SECRET_MARKER))
        if not hidden and not ("," in syntax or "=" in syntax or gap.rstrip().endswith(">")):
            return None
    original = tag.end() if tag else first
    first = tag.end() if tag else colour
    if "," in syntax and (short := _SHORT_AFTER_COMMA.match(text, first)):
        first = short.end()
    skipped = first != original
    first = _after_extra_equals(view, first, found, inner)
    if inner is not None and (bracket := re.compile(r"<([^<>\s]++)>").match(text, first)):
        inner.append((view(*bracket.span(1)), _SECRET_MARKER))
    while hidden and (tag := _ANGLE_WORD.match(text, first)):
        start, end = view.interval(*tag.span())
        found.append(_secret_span(start, end, _SECRET_MARKER, contextual=True))
        if inner is not None:
            inner.append((raw[start + 1 : end - 1], _SECRET_MARKER))
        if not skipped and (
            tag[0].lower().startswith("<your-") or tag[0].lower() in ("<your_token>", "<token>")
        ):
            return None
        first = tag.end()
        after = _LEX_JOIN.match(text, first)
        if after:
            first = after.end()
    if first >= len(text) or (
        "\n" in syntax and "," in syntax and "=" not in syntax.rpartition("\n")[2] and not hidden
    ):
        return None
    return (original if skipped else first), first


def _join_echoes(
    view: _CueView,
    runs: dict[int, list[tuple[int, int]]],
    found: list[_SecretSpan],
    inner: list[tuple[str, str]] | None,
) -> None:
    for end, starts in runs.items():
        first, last = view.interval(starts[0][1], end)
        found.append(_secret_span(first, last, _SECRET_MARKER, contextual=True))
        if inner is None:
            continue
        for i, (cue, start) in enumerate(starts):
            stop = end
            # Two readings of one cue share the same next boundary.
            following = i + 1
            if following < len(starts) and starts[following][0] == cue:
                following += 1
            if following < len(starts):
                stop = starts[following][0]
                if stop > start and view.text[stop - 1] in ",/":
                    stop -= 1
            if start >= stop:
                continue
            source = view(start, stop)
            decoded = view.before_fold(start, stop)
            inner.append((source, _SECRET_MARKER))
            if decoded != source:
                inner.append((decoded, _SECRET_MARKER))
            if "," in decoded and source != decoded:
                inner.extend((piece, _SECRET_MARKER) for piece in decoded.split(",") if piece)
            if " " in source:
                inner.extend((word, _SECRET_MARKER) for word in source.split())


_FIRST_WORD = re.compile(r"\S++\s*+")
_ASSIGNMENT = re.compile(_CUE_ASSIGNMENT)
_LOGIN = re.compile(
    rf"""{_AUTH_NAME}[ \t]*+[:=]\s++(?:{_AUTH_BASIC}\s++)?["']?"""
    r"""(?P<login>[a-zA-Z0-9+/_~-]{4,}+=*+)(?=["'\s,;.)]|$)"""
)


def _assignment_end(view: _CueView, cue: re.Match[str], first: int, quote: str) -> int:
    text = view.text
    stop = _LEX_QUOTE_END[quote] if quote else _OPERAND_END
    last = first
    admitted = False
    while last < len(text):
        limit = min(len(text), last + _CUT_MATCH_CHARS)
        boundary = stop.search(text, last, limit)
        last = boundary.start() if boundary else limit
        if quote:
            # Like opening quotes delimit disjoint runs. An escaped quote
            # in a literal pair is data, but serialized pairs close normally.
            if not boundary:
                continue
            if text[last] != quote:
                return first
            if view.escaped_delimiter(last) and not view.escaped_delimiter(first - 1):
                last += 1
                continue
        elif (
            boundary
            and 0 < last - first < 3
            and text[last] in "'\""
            and last + 1 < len(text)
            and not _OPERAND_END.match(text, last + 1)
        ):
            # A quote can split off a prefix too short to qualify alone.
            last += 1
            continue
        # Reject code references before following a long bare suffix.
        # Many rejected cues can point into the same word.
        if not admitted:
            # Folding a cut ellipsis to three dots supplies false
            # credential evidence for an ordinary word after a colon.
            value = view.before_fold(first, last)
            if _CODE_VALUE_RE.match(value.strip()):
                return first
            if not quote and boundary and view.escaped_delimiter(last):
                last = view.operand_end(last)
                value = text[first : min(first + _CUT_MATCH_CHARS, last)]
            if not value or not _assignment_is_secret(
                cue, value, quoted=bool(quote), supplemental=True
            ):
                return first
            admitted = True
        if boundary:
            return last if quote else view.operand_end(last)
    return first if quote else last


def _assignment_runs(
    view: _CueView, found: list[_SecretSpan], inner: list[tuple[str, str]] | None
) -> None:
    text = view.text
    runs: dict[int, list[tuple[int, int]]] = {}
    bare_end = word_end = 0
    headers = _may_wrap_header(text)
    for cue in _ASSIGNMENT.finditer(text):
        at = cue.end()
        if at >= len(text):
            continue
        if headers:
            # A preceding assignment can swallow the header during a wrap
            # join. Argv has already turned both line breaks into spaces.
            login = _LOGIN.match(text, at)
            if not login and at >= word_end and (word := _FIRST_WORD.match(text, at)):
                word_end = word.end()
                login = _LOGIN.match(text, word_end)
            if (
                login
                and re.search("[0-9]", login["login"])
                and re.search("[a-zA-Z]", login["login"])
            ):
                first, last = login.span("login")
                runs.setdefault(last, []).append((login.start(), first))
        quote = text[at] if text[at] in "'\"" else ""
        first = at + bool(quote)
        if not quote and first < bare_end:
            continue
        last = _assignment_end(view, cue, first, quote)
        if last <= first:
            continue
        if not quote:
            bare_end = last
        runs.setdefault(last, []).append((cue.start(), first))
    _join_echoes(view, runs, found, inner)


def _view_logins(
    view: _CueView,
    inner: list[tuple[str, str]] | None,
    logins: list[_SecretSpan] | None,
    *,
    offset: int = 0,
    launched: bool = True,
) -> list[_SecretSpan]:
    if not view.layers:
        return []
    found = []
    for span in _pasted_logins(view.text, launched=launched):
        first, last = view.interval(span.body_first, span.body_last)
        found.append(_secret_span(offset + first, offset + last, _SECRET_MARKER, contextual=True))
        if inner is not None:
            inner.append((view.before_fold(span.body_first, span.body_last), _SECRET_MARKER))
    if logins is not None:
        logins.extend(found)
    return found


def _lex(
    view: _CueView,
    inner: list[tuple[str, str]] | None,
    logins: list[_SecretSpan] | None = None,
    *,
    launched: bool = True,
) -> list[_SecretSpan]:
    text = view.text
    found = _view_logins(view, inner, logins, launched=launched)
    # First and adjacent starts suffice for a run of nested flags. Never
    # materialize each remaining suffix just to register a bare echo.
    runs: dict[int, list[tuple[int, int]]] = {}
    bare_end = 0
    for candidate in _LEX_OPEN.finditer(text):
        if candidate["prefix"]:
            match = _OVERLAP_PREFIX_RE.match(text, candidate.start())
            if match and (marked := _mark_secret(match)):
                prefix = _secret_span(*match.span(), marked)
                first, last = view.interval(prefix.body_first, prefix.body_last)
                if view(*match.span()) != match[0]:
                    found.append(_secret_span(first, last, _SECRET_MARKER))
            continue
        if candidate["assignment"]:
            if compound := _compound_range(view, candidate.end("assignment")):
                first, last = compound
                runs.setdefault(last, []).append((candidate.start(), first))
            continue
        start = _joined_start(view, candidate, found, inner)
        if start is None:
            continue
        original, first = start
        skipped = original != first
        if skipped:
            # The prefix can belong to the value. Preserve its whole
            # spelling and the shorter echo even for a reference-like tail.
            if original >= bare_end:
                stop = _LEX_STOP.search(text, original)
                bare_end = stop.start() if stop else len(text)
            runs.setdefault(bare_end, []).append((candidate.start(), original))
        if text[first] in "'\"":
            stop = _LEX_QUOTE_END[text[first]].search(text, first + 1)
            first += 1
            last = stop.start() if stop else len(text)
        else:
            if first >= bare_end:
                stop = _LEX_STOP.search(text, first)
                bare_end = stop.start() if stop else len(text)
            last = bare_end
        # A comma operand can continue past the scalar cap. Preserve a
        # terminal exclamation outside the part that was already covered.
        if (
            last - first > 512
            and text[last - 1] == "!"
            and "," in text[candidate.end("flag") : first]
        ):
            last -= 1
        if last <= first or (
            not skipped
            and _CODE_VALUE_RE.match(text[first : min(first + 512, last)].strip().strip("'\""))
        ):
            continue
        runs.setdefault(last, []).append((candidate.start(), first))
    _join_echoes(view, runs, found, inner)
    return found
