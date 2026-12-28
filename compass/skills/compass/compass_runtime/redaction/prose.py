"""Credential masks for prose and model inputs."""

from __future__ import annotations

import itertools
import re
import unicodedata
from bisect import bisect_right
from typing import TYPE_CHECKING, Final

from .direction import (
    _direction_logins,
    _direction_masks,
    _direction_paths,
)
from .flags import (
    _ADDITIONAL_START,
    _FLAG_INVISIBLE,
    _FLAG_TAGS,
    _MASK_ASSIGNMENT_NAME,
    _MASK_HEADER_ALONE,
    _MASK_HEADER_NARROW,
)
from .headers import (
    _HEADER_NAME,
    _SCHEME_WORD,
    _SERVICE_VALUE,
    _auth_scheme,
    _auth_value_is_secret,
    _credential_name_lower,
    _laid_flat,
)
from .patterns import (
    _AUTH_CREDENTIAL_WORD,
    _AUTH_HEADERS,
    _AUTH_PLACEHOLDER,
    _BREAK_CHARS,
    _CODE_VALUE_RE,
    _MASK_AUTH_SCHEMES,
    _MASK_PROSE_LINE_BREAK,
    _SECRET_CUE_HINTS,
    _SECRET_MARKER,
    _printable_ascii,
)
from .recognition import (
    Redactions,
    _cue_matches,
    _plain_line,
    _redaction_spans,
)
from .rows import _ordinary_key_name_spans
from .spans import (
    _after_view_cut,
    _before_view_cut,
    _long_markup,
    _marked_view,
    _ordered_secret_spans,
    _secret_span,
    _SecretSpan,
    _view,
    _withhold_markup,
    _write_marked,
)
from .words import _mask_words

if TYPE_CHECKING:
    from collections.abc import Callable


# A header name standing as its own word in prose, with the value in the words
# after it, and the schemes whose next word is the credential itself.
_MASK_HEADER_WORD: Final = re.compile(
    rf"^['\"]?(?:{_AUTH_HEADERS}|{_MASK_HEADER_NARROW})\s*:(.*)$", re.IGNORECASE | re.DOTALL
)
# `'user:password with spaces@host'`, quoted in prose, where whitespace splits
# the word `_MASK_USERINFO` would otherwise see whole.
_MASK_QUOTED_USERINFO: Final = re.compile(r"(['\"])([^\s:/@'\"]+:)[^'\"]*@")
# Only assignments join quoted words here: joining every prose quote would
# change header and line-wrapped credential recognition. Keep the source quotes
# so the spans still address the original text.
_MASK_PROSE_VALUE: Final = (
    r"(?:[^\s'\"\\]++|\\[\s\S]|'[^']*'"
    r'|"(?:[^"\\]++|\\[\s\S])*"'
    # Userinfo redaction admits an opening quote through `@`, even without
    # its closing quote. That admitted assignment must still be one argument.
    rf"|{_MASK_QUOTED_USERINFO.pattern}[^\s]*|['\"])*"
)
_MASK_PROSE_TOKEN: Final = re.compile(rf"[A-Za-z_][A-Za-z0-9_]*={_MASK_PROSE_VALUE}|\S+")
# Keep the command's word boundaries intact. Joining a newly recognized
# assignment can otherwise change which later words the command masks.
_MASK_PROSE_ASSIGNMENT: Final = re.compile(
    rf"(?<!\S)(?P<name>(?i:{_MASK_ASSIGNMENT_NAME}))(?P<value>{_MASK_PROSE_VALUE})"
)


# Zero-width space, word joiner, invisible operators, BOM, soft hyphen and
# the Mongolian vowel separator: invisible, and none of them spells a word.
_MASK_INVISIBLE: Final = re.compile("[\u200b\u2060\u2061\u2062\u2063\u2064\ufeff\u00ad\u180e]+")
# The control characters `str.splitlines` breaks on, so a key split by any of
# them is still joined and masked.
_LINE_BREAKS: Final = frozenset("\n\r\x0b\x0c\x1c\x1d\x1e\x85")


def _control_secret_matches(
    original: str, context: str, *, source_slice: Callable[[int, int], str]
) -> list[_SecretSpan]:
    # Replacing controls must not invent a mixed-case cue inside an exempt
    # name, including in derived scans whose projected spans keep only bodies.
    # Retain the original name controls in this same-length recognition view;
    # the caller publishes context and retains original credential evidence.
    parts: list[str] = []
    at = 0
    for first, last in _ordinary_key_name_spans(original):
        parts.extend((context[at:first], original[first:last]))
        at = last
    parts.append(context[at:])
    return _redaction_spans("".join(parts), source_slice=source_slice, prose=True)


def _prose_joins(
    results: Redactions,
    source: str,
    original: str,
    invisible: list[tuple[int, int]],
    removed: list[int],
    found: list[_SecretSpan],
) -> None:
    ends = [end for _, end in invisible]

    def position(at: int) -> int:
        cut = bisect_right(ends, at)
        return at - (removed[cut - 1] if cut else 0)

    result = results.read(original)
    for span in itertools.chain(result.additional, result.display):
        first, last = position(span.body_first), position(span.body_last)
        if first < last:
            found.append(_secret_span(first, last, _SECRET_MARKER, contextual=True))
    if original != source:
        # Each replacement retains the flag and one separator. Project
        # original body boundaries through any collapsed separator runs.
        shrunk = [
            (m.end(1) + 1, m.end())
            for m in _FLAG_INVISIBLE.finditer(source)
            if m.end() > m.end(1) + 1
        ]
        ends_before = [end for _, end in shrunk]
        shifts = list(itertools.accumulate((b - a for a, b in shrunk), initial=0))

        def compact(at: int) -> int:
            return position(at - shifts[bisect_right(ends_before, at)])

        for span in results.read(source).display:
            first, last = compact(span.body_first), compact(span.body_last)
            if first < last:
                found.append(_secret_span(first, last, _SECRET_MARKER, contextual=True))


def _prose_controls(text: str) -> str:
    if _printable_ascii(text):
        return text
    return "".join(
        " " if unicodedata.category(ch) == "Cc" and ch not in _LINE_BREAKS else ch for ch in text
    )


_LINE_END_OPERAND = re.compile(
    rf"""(?:,[ \t]*+|'[^'{_BREAK_CHARS}]*+|"[^"{_BREAK_CHARS}]*+)(?=[{_BREAK_CHARS}])"""
)


def _direction_prior(context: str, found: list[_SecretSpan]) -> str:
    # A second scan after whitespace collapse would reopen an unfinished
    # quote or take the next instruction as a comma operand.
    if "--" in context and _MASK_PROSE_LINE_BREAK.search(context):
        found.extend(
            _secret_span(*operand.span(), _SECRET_MARKER, contextual=True)
            for flag in _ADDITIONAL_START.finditer(context)
            if (operand := _LINE_END_OPERAND.match(context, flag.end()))
        )
    # The review ends as one line. A mask can cover the name of a header joined to the value, or a
    # folded value that line takes for a scheme, so read the line while they are still there. Only
    # then: an extra mask anywhere else can take the quote a later reading ends at.
    if _MASK_PROSE_LINE_BREAK.search(context) and (
        _laid_flat(context)[1]
        or any(
            (name := _HEADER_NAME.search(context, span.body_first, span.body_last))
            and name.start() > span.body_first
            for span in found
        )
    ):
        found.extend(Redactions().read(_MASK_PROSE_LINE_BREAK.sub(" ", context)).bodies())
    return " ".join(_write_marked(context, found).split())


def mask_prose(
    text: str,
    *,
    preserve_layout_if_unmasked: bool = False,
    direction: bool = False,
    results: Redactions | None = None,
) -> str:
    """A person's message with every value `mask_words` names masked, as one line.

    For a later direction's whole text (DRC-4682), which reaches further than
    any published summary: prose splits on whitespace where a check line is
    lexed, so three forms need a word more than `mask_words` reads. A header
    name standing alone masks a credential-shaped word after it, and the one
    after that when it is an auth scheme; a quoted `user:password@host` is masked across its
    spaces; and a credential shape wrapped by a line break is masked on both
    sides of the break, because joining the lines is what would publish its
    tail. Over-masking is the accepted direction, as for `MASK_FLAGS`.

    A caller that shares a separate field renderer can preserve the original
    spelling if the prose scan found no mask to apply and the text stays nonempty.
    """

    if _withhold_markup(text):
        return _SECRET_MARKER

    if results is None and _plain_line(text) and "login" not in text and "configure" not in text:
        return text if preserve_layout_if_unmasked and text.strip() else " ".join(text.split())

    # Invisible characters first: a zero-width space after a flag hid it from
    # the match while the page, which strips it, showed the flag bare. Only
    # the ones that can hide a flag or split a key go; the joiners U+200C and
    # U+200D stay, because they spell Persian, Urdu and Kurdish words and join
    # emoji. Other controls become spaces, and every line break stays one.
    # A space retains a long flag's name in excerpts. The short form
    # still needs the control to distinguish it from ordinary -p options.
    def flag_separator(match: re.Match[str]) -> str:
        if match[1] == "-p" or _FLAG_TAGS.match(match.string, match.end()):
            return match[1] + "\x00"
        return match[1] + " "

    results = results or Redactions()
    source = text
    original = _FLAG_INVISIBLE.sub(flag_separator, text) if "--" in text or "-p" in text else text
    invisible = [match.span() for match in _MASK_INVISIBLE.finditer(original)]
    text, cuts, removed = _view(original, invisible) if invisible else (original, [], [])

    def source_slice(first: int, last: int) -> str:
        return original[
            _before_view_cut(cuts, removed, first) : _after_view_cut(cuts, removed, last)
        ]

    found = _redaction_spans(text, source_slice=source_slice if cuts else None, prose=True)
    # An ASCII stand-in keeps a key-shaped NAME=value syntactically an
    # assignment in the derived command view. It is never published.
    raw_evidence = _ordered_secret_spans(found)
    raw_view, raw_project, raw_interval = _marked_view(
        text, raw_evidence, marker="RedactedValue123"
    )
    # Controls become spaces only in the contextual view. Its offsets still map
    # directly to the shape view, which must read through controls inside keys.
    context = _prose_controls(text)
    if context != text:
        found.extend(_control_secret_matches(text, context, source_slice=source_slice))
    found.extend(_prose_userinfo_matches(context))
    view, project, interval = _marked_view(context, found, marker="RedactedValue123")
    wraps: list[_SecretSpan] = []

    def add_prose(
        line: str,
        evidence: list[_SecretSpan],
        source: Callable[[int, int], str] | None,
        project: Callable[[list[_SecretSpan]], list[_SecretSpan]],
        marker: str = _SECRET_MARKER,
    ) -> None:
        extra: list[_SecretSpan] = []
        matches = _prose_secret_matches(line, evidence, extra, marker=marker, source_slice=source)
        found.extend(project(matches))
        wraps.extend(project(extra))

    add_prose(context, found, source_slice if cuts else None, lambda spans: spans)
    if view != context:
        add_prose(view, [], lambda a, b: source_slice(*interval(a, b)), project, "RedactedValue123")
    if raw_view != text and (raw_context := _prose_controls(raw_view)) not in (view, context):
        add_prose(
            raw_context,
            [],
            lambda a, b: source_slice(*raw_interval(a, b)),
            raw_project,
            "RedactedValue123",
        )
    if context != text and raw_evidence:
        # Control normalization historically followed an initial shape pass.
        # Its real marker can expose another header before userinfo is read;
        # the ASCII command stand-in alone cannot preserve that admission.
        control_view, control_project, source_interval = _marked_view(text, raw_evidence)
        # A marker can push a short input past the tagged-text threshold.
        # Its original spelling then has no long operand spans to project.
        if _long_markup(control_view) and not _long_markup(source):
            return _SECRET_MARKER
        control_context = _prose_controls(control_view)

        def control_source(first: int, last: int) -> str:
            return source_slice(*source_interval(first, last))

        control_found = _control_secret_matches(
            control_view, control_context, source_slice=control_source
        )
        control_rendered, body_project, body_interval = _marked_view(control_context, control_found)
        found.extend(control_project(control_found))
        add_prose(
            control_rendered,
            [],
            lambda a, b: control_source(*body_interval(a, b)),
            lambda spans: control_project(body_project(spans)),
        )
    # Retain the old prose evidence before adding spans from the original
    # joins. An invisible join can disappear entirely in the model view.
    prior = _direction_prior(context, found) if direction else ""
    found.extend(wraps)

    def joined(form: str, results: Redactions) -> str:
        spans = found.copy()
        _prose_joins(results, form, original, invisible, removed, spans)
        return " ".join(_write_marked(context, spans).split())

    rendered = joined(original if results.prior else source, results)
    if prior and results.prior:
        return _direction_masks(prior, rendered, results) if prior != rendered else prior
    if prior:
        rendered = _direction_rendering(prior, rendered, (source, original), joined, results)
    if preserve_layout_if_unmasked and rendered and rendered == " ".join(context.split()):
        return _FLAG_INVISIBLE.sub(r"\1 ", source) if original != source else original
    return rendered


def _direction_rendering(
    prior: str,
    rendered: str,
    forms: tuple[str, str],
    joined: Callable[[str, Redactions], str],
    results: Redactions,
) -> str:
    """The review's text, with every mask an earlier reading of the source or
    of its original spelling put there."""
    source, original = forms
    old = joined(original, results.earlier)
    rendered = _direction_paths(prior, old, rendered, results)
    if any(results.read(form).counted is not results.read(form) for form in (original, prior)):
        narrow = joined(source, results.counted)
        rendered = _direction_logins(prior, old, narrow, rendered, results.counted)
    return rendered


def _prose_userinfo_matches(context: str) -> list[_SecretSpan]:
    found = []
    for match in _MASK_QUOTED_USERINFO.finditer(context):
        first = match.start() + len(match.group(1)) + len(match.group(2))
        found.append(_secret_span(first, match.end() - 1, _SECRET_MARKER))
    return found


def _complete_fields(
    token_lines: list[list[tuple[int, int, str]]], bodies: list[tuple[int, int]], marker: str
) -> set[int]:
    # Require a recorded body and a visible terminator. A title-case
    # word can still be the second half of an unquoted value.
    body_ends = {end for _, end in bodies}
    complete: set[int] = set()
    for line in token_lines[:-1]:
        first, last, word = line[-1]
        for suffix in ("'/>", '"/>', "]]></password>", "'", '"'):
            if word.endswith(suffix) and (
                last - len(suffix) in body_ends or (marker != _SECRET_MARKER and marker in word)
            ):
                complete.add(last)
                break
        if (
            ";" in word
            and re.fullmatch(r"(?i)(?:region|accountname)=[a-z]{1,15}", word.rsplit(";", 1)[1])
            and (
                first + word.rfind(";") in body_ends
                or (marker != _SECRET_MARKER and marker in word)
            )
        ):
            complete.add(last)
    return complete


def _prose_wraps(
    complete: set[int],
    token_lines: list[list[tuple[int, int, str]]],
    found: list[_SecretSpan],
    wraps: list[_SecretSpan],
    marker: str,
) -> None:
    # Over the lines with words, so a blank line between the halves is no gap.
    for above, below in itertools.pairwise([line for line in token_lines if line]):
        header = above and below and _MASK_HEADER_ALONE.fullmatch(above[-1][2])
        if header and _SERVICE_VALUE.search(above[-1][2]):
            # The name alone is no half of a value, but the line under it can still hold one
            # around a cue of its own.
            first, last, word = below[0]
            if _redaction_spans(word, joined_words=True):
                found.append(_secret_span(first, last, _SECRET_MARKER))
        elif above and below and not header:
            # A complete pasted field can match on its own. Joining
            # the next sentence to it would hide both the label and
            # the first word of the sentence as a wrapped credential.
            word = above[-1][2]
            marked_assignment = word.endswith((f'="{marker}"', f"='{marker}'"))
            if (
                not marked_assignment
                and len(below) > 1
                and below[0][2].istitle()
                and below[0][2].isalpha()
                and below[1][2][:1].islower()
                and above[-1][1] in complete
                and (
                    _redaction_spans(word, joined_words=True)
                    or _cue_matches(word, legacy_only=True)
                )
            ):
                continue
            joined = word + below[0][2]
            if matches := _redaction_spans(joined, joined_words=True):
                # A complete quoted assignment may already have been masked
                # during extraction. Its marker alone cannot justify taking
                # the first word of the next line on the second pass.
                following = below[0][2].lower()
                if (
                    marked_assignment
                    and all(span.last <= len(word) for span in matches)
                    and following[0].isalpha()
                    and all(ch.isalpha() or unicodedata.category(ch) == "So" for ch in following)
                    and not any(hint in following for hint in _SECRET_CUE_HINTS)
                ):
                    continue
                target = found
            elif _cue_matches(joined, legacy_only=True):
                target = wraps
            else:
                continue
            for first, last, _ in (above[-1], below[0]):
                target.append(_secret_span(first, last, _SECRET_MARKER))


def _prose_secret_matches(
    context: str,
    evidence: list[_SecretSpan],
    wraps: list[_SecretSpan],
    *,
    marker: str = _SECRET_MARKER,
    source_slice: Callable[[int, int], str] | None = None,
) -> list[_SecretSpan]:
    found = _prose_userinfo_matches(context)
    if not context.isascii():
        for assignment in _MASK_PROSE_ASSIGNMENT.finditer(context):
            if not assignment["name"].isascii() and assignment["value"]:
                found.append(_secret_span(*assignment.span("value"), _SECRET_MARKER))
    tokens = [(m.start(), m.end(), m.group()) for m in _MASK_PROSE_TOKEN.finditer(context)]
    token_lines: list[list[tuple[int, int, str]]] = []
    line_starts = set()
    previous_end = 0
    for index, token in enumerate(tokens):
        if not token_lines or _MASK_PROSE_LINE_BREAK.search(context, previous_end, token[0]):
            line_starts.add(index)
            token_lines.append([])
        token_lines[-1].append(token)
        previous_end = token[1]
    lines = [[word for _, _, word in line] for line in token_lines]
    original_words = [word for _, _, word in tokens]
    bodies = sorted((span.body_first, span.body_last) for span in evidence)
    periods = {end + 1 for _, end in bodies if context.startswith(".", end)}
    covered: list[bool] = []
    cursor = body_last = 0
    for first, last, word in tokens:
        while cursor < len(bodies) and bodies[cursor][0] < last:
            body_last = max(body_last, bodies[cursor][1])
            cursor += 1
        covered.append(body_last > first or _SECRET_MARKER in word or marker in word)
    complete = _complete_fields(token_lines, bodies, marker)
    _prose_wraps(complete, token_lines, found, wraps, marker)
    words: list[str] = []
    word_index = 0
    header = scheme_next = unshaped_header = False
    for line in lines:
        # Carry an owed header value across a line only for a token-shaped word,
        # or a scheme followed by one. A new sentence keeps its first word.
        for index, word in enumerate(line):
            masked_here = covered[word_index]
            masked_next = index + 1 < len(line) and covered[word_index + 1]
            word_index += 1
            if (
                header
                and index == 0
                and not (
                    _AUTH_CREDENTIAL_WORD.fullmatch(word.rstrip(",;)").strip("'\""))
                    or (
                        _credential_name_lower(word) in _MASK_AUTH_SCHEMES
                        and index + 1 < len(line)
                        and (
                            _AUTH_CREDENTIAL_WORD.fullmatch(line[index + 1].strip("'\""))
                            or masked_next
                        )
                    )
                    or masked_here
                )
            ):
                header = scheme_next = False
            if (
                header
                and scheme_next
                and (
                    _auth_scheme(word.strip("'\""), decode=not unshaped_header)
                    in _MASK_AUTH_SCHEMES
                    or (not unshaped_header and _auth_scheme(word) == "signature")
                    or (
                        index + 1 < len(line)
                        and (
                            # The next mask can belong to a header joined to this word.
                            (masked_next and not _HEADER_NAME.search(word))
                            or _AUTH_PLACEHOLDER.fullmatch(line[index + 1])
                            or _CODE_VALUE_RE.match(line[index + 1])
                        )
                    )
                    or (index + 1 == len(line) and re.fullmatch(_SCHEME_WORD, word))
                )
            ):
                words.append(word)
                scheme_next = False
                continue
            words.append(
                _SECRET_MARKER
                if header
                and (
                    unshaped_header
                    or _auth_value_is_secret(
                        word,
                        basic=bool(words)
                        and words[-1].strip("'\"").lower() == "basic"
                        and index + 1 == len(line),
                        bearer=bool(words) and words[-1].strip("'\"").lower() == "bearer",
                    )
                    or masked_here
                )
                else word
            )
            named = None if header else _MASK_HEADER_WORD.match(word)
            # `Authorization:` alone owes the next word, or two when the next is
            # a scheme; `authorization:Bearer` owes the one after it.
            header = named is not None
            unshaped_header = named is not None and "x-api-key" in word.lower()
            scheme_next = named is not None and not named.group(1)
            if (
                named is not None
                and named.group(1)
                and (_credential_name_lower(named.group(1).strip("'\"")) not in _MASK_AUTH_SCHEMES)
            ):
                header = False

    def source_unchanged(index: int) -> bool:
        first, last, word = tokens[index]
        return source_slice is None or source_slice(first, last) == word

    for masked in (
        words,
        _mask_words(
            original_words, prose=True, source_unchanged=source_unchanged, line_starts=line_starts
        )[0],
    ):
        for (first, last, word), shown in zip(tokens, masked, strict=True):
            if word != shown:
                period = shown == _SECRET_MARKER and (last in periods or word == marker + ".")
                found.append(_secret_span(first, last - int(period), shown, contextual=True))
    return found
