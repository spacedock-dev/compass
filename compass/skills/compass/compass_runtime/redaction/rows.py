"""Page text, clipped titles and bounded record rows."""

from __future__ import annotations

import itertools
import re
import sys
from bisect import bisect_left, bisect_right
from functools import cache
from typing import TYPE_CHECKING, Any, Final, NamedTuple

from .flags import (
    _additional_matches,
    _flag_fallbacks,
)
from .header_masks import HeaderMasks
from .headers import (
    _structural_key_role_start,
    _wrapped_values,
    protect_header_sentence,
)
from .patterns import (
    _AUTH_HEADERS,
    _HIDDEN_CHARS_RE,
    _KEY_ASSIGNMENT_NAME_RE,
    _LEGACY_MAX_KEEP,
    _MASK_PROSE_LINE_BREAK,
    _OPENAI_GLUED_IDENTIFIER,
    _OPENROUTER_BODY,
    _OVERLAP_PREFIX_RE,
    _SECRET_CHARACTER_EVIDENCE,
    _SECRET_DISTINCTIVE,
    _SECRET_KEEP,
    _SECRET_MARKER,
    _SECRET_MAX_KEEP,
    _SECRET_OPENER_RE,
    _SECRET_UNAMBIGUOUS,
    _UNSAFE_BREAKS,
    _UNSAFE_CHARS,
    _VENDOR_END,
    _pattern,
    _printable_ascii,
)
from .recognition import (
    Redactions,
    _inline_secret_matches,
    _plain_line,
    _Recognition,
    _redaction_spans,
)
from .recognizers import (
    _curl_secret_matches,
    _needs_secret_scan,
    _request_matches,
    _secret_matches,
)
from .spans import (
    _after_view_cut,
    _before_view_cut,
    _marked_view,
    _mask_intervals,
    _secret_span,
    _SecretSpan,
    _view,
    _withhold_markup,
    _write_marked,
)
from .view import _cue_view, _CueView, _markup_spans

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


def _project_prefix_evidence(name: str, candidate: str) -> bool:
    # A dash may also join ordinary words (for example a locale and a
    # documentation slug). Keep the glued-prefix evidence rules of _mark_secret.
    if name in _SECRET_DISTINCTIVE or (
        name in _SECRET_UNAMBIGUOUS and len(candidate) >= _SECRET_UNAMBIGUOUS[name]
    ):
        return True
    payload = candidate[_SECRET_KEEP[name] :]
    if name == "openai":
        if _OPENROUTER_BODY.fullmatch(payload):
            return True
        if _OPENAI_GLUED_IDENTIFIER.fullmatch(payload):
            return False
    return bool(_SECRET_CHARACTER_EVIDENCE.search(payload))


# Consume the full name so a second dash inside it stays part of the header.
_PROJECT_HEADER = re.compile(
    rf"""-(\n?{_pattern("header", "scheme", "pairs", "api")}["']?[ \t]*[:=,][ \t]*\n?)""",
    re.IGNORECASE,
)
_PROJECT_AUTH = re.compile(rf"\n?{_AUTH_HEADERS}\b", re.IGNORECASE)
_PROJECT_SCHEME = re.compile(rf"{_AUTH_HEADERS}|{_pattern('scheme')}", re.IGNORECASE)
_PROJECT_JOIN = re.compile(
    rf"""{_AUTH_HEADERS}["']?[ \t]*[:=,]([ +]*+)(?:[\w.-]++([ +]++))?""", re.IGNORECASE
)
_PROJECT_VERSION = re.compile(r"(?:version|release) [0-9]+", re.IGNORECASE)


# A dash also joins ordinary words, so the added readings need a value that is
# not made of words, versions, dates or short codes. Two such names stay distinct.
_PROJECT_GAP = re.compile(r"""(?:[\s"'\x60.,;&(){}\[\]<>=:+/_!?#-]|[^\w\x00-\x7f])+""")
# A ticket, a dotted version and a calendar date are single words with more
# digits than a word may hold. The bounds keep out card and telephone numbers.
_PROJECT_NUMBER = re.compile(
    r"(?<![^\W_])(?<!\.)(?:[A-Z]{2,10}-[0-9]{1,5}"
    r"|v?[0-9]{1,4}(?:\.[0-9]{1,3}){1,4}(?:[.-]?(?:a|b|rc|alpha|beta|dev|post)[0-9]{1,3})?"
    r"|(?:19|20)[0-9]{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12][0-9]|3[01]))(?!\.?[^\W_])"
)
_PROJECT_LETTERS = re.compile(r"[^\W\d_a-zA-Z]")
_PROJECT_WORD = re.compile(
    # A word with a year; a number; one short number between words, as in
    # OAuth2Client; or a short code in one case, as in k8s, i18n and 3d.
    r"([a-zA-Z]{1,40})\d{0,4}|v?\d{1,4}"
    r"|(?=\w{1,16}\Z)([a-zA-Z]*)\d{1,2}([a-zA-Z]+)"
    r"|(?=\w{1,8}\Z)(?!(?:\D*\d){4})(?:[a-z\d]+|[A-Z\d]+)"
)
_PROJECT_HUMP = re.compile(r"[A-Z]*[a-z]+|[A-Z]+")
_PROJECT_CAPITALS = re.compile(r"[A-Z]{16}")
# Quotes, padding, breaks and underscores can stand between a dash and its cue.
_PROJECT_CUE = re.compile(
    rf"""-(?P<lead>[\s_"']*+)(?P<cue>"""
    rf"""{_AUTH_HEADERS}["']?[ \t]*(?P<join>[:=,])\s*+"""
    rf"""|{_pattern("header", "pairs", "api")}["']?[ \t]*:\s*+"""
    rf"""|bearer\s++|{_pattern("flag", "primary", "scalar", "extended")})""",
    re.IGNORECASE,
)
_PROJECT_CONTEXT = re.compile(rf"{_PROJECT_SCHEME.pattern}|--", re.IGNORECASE)
_PROJECT_COOKIE_LINE = re.compile(
    r"""(?P<cookie>cookie["']?[ \t]*:)|=[ \t]*+\n\s*+(?P<value>[^\s"'\x60,;&]++)|\n""",
    re.IGNORECASE,
)


def _project_letters(text: str) -> bool:
    # Random letters change case at almost every step. Names such as MySQL and
    # PyTorch hold a one-letter step or two.
    humps = _PROJECT_HUMP.findall(text)
    return (
        len(humps) <= 6
        and sum(hump[-1].islower() and hump[-2:-1].isupper() for hump in humps) <= 2
        and not _PROJECT_CAPITALS.search(text)
    )


def _project_words(text: str) -> bool:
    if len(text) <= 256:
        # Every alphabet counts. Only ASCII letters carry a useful change of case.
        plain = _PROJECT_LETTERS.sub("a", _PROJECT_NUMBER.sub(" ", text))
        return sum(map(str.isdigit, plain)) <= 8 and all(
            (found := _PROJECT_WORD.fullmatch(word))
            and all(_project_letters(part) for part in found.groups() if part)
            for word in _PROJECT_GAP.split(plain)
            if word
        )
    return False


# What the row filter turns into a space or leaves out of a name.
_UNSEEN = re.compile(rf" |{_HIDDEN_CHARS_RE.pattern}")

# Every published function below finishes on its `_base_` reading and lays these masks over it.
HEADERS: Final = HeaderMasks(_project_words)


def _header_boundary(m: re.Match[str]) -> str:
    # Only authorization accepts equals or comma. A trailing version
    # number in a project name is not a custom authorization scheme.
    if ":" not in m[1] and (
        not _PROJECT_AUTH.match(m[1])
        or ("," in m[1] and _PROJECT_VERSION.fullmatch(m.string, m.end()))
    ):
        return m[0]
    return " " + m[1].replace("\n", " ")


def _cue_boundary(m: re.Match[str]) -> str:
    # A comma can stand for the header's colon. Every edit keeps its length,
    # so offsets in the edited text remain offsets in the decoded view.
    cue = m["cue"]
    if m["join"] == ",":
        at = m.start("join") - m.start("cue")
        cue = cue[:at] + ":" + cue[at + 1 :]
    return " " + re.sub(r"[\s_]", " ", m["lead"]) + re.sub(r"\s", " ", cue)


def _project_joins(view: _CueView, separated: str) -> dict[int, int]:
    """Where a value cut at an added boundary ends when the dash belongs to it."""
    joins: dict[int, int] = {}
    after = len(view.text)
    end = -1
    cuts = [m for m in _PROJECT_HEADER.finditer(view.text) if separated[m.start()] != "-"]
    # Later cuts resolve first, so each stretch is searched only once.
    for cut in reversed(cuts):
        stop = view.stops.search(view.text, cut.start(), after)
        end = stop.start() if stop else end if end >= 0 else len(view.text)
        after = cut.start()
        joins[after] = end
    return joins


def _project_value_end(view: _CueView, end: int, joins: dict[int, int], starts: list[int]) -> int:
    # An escaped delimiter or a dash inside a value looks like its end.
    # Take the rest too, unless it only holds ordinary words. A header with
    # its own value stays, because a later pass may need it for a wrapped line.
    last = view.operand_end(joins.get(end, end))
    if end in joins and bisect_left(starts, end) < bisect_left(starts, last):
        return end
    return end if last == end or _project_words(view.text[end:last]) else last


def _wrapped_pairs(text: str) -> Iterator[tuple[int, int]]:
    cookie = False
    for part in _PROJECT_COOKIE_LINE.finditer(text):
        if part["value"]:
            if cookie:
                yield part.span("value")
        else:
            cookie = part["cookie"] is not None


def _project_headers(view: _CueView, values: list[tuple[int, int]]) -> Iterator[_SecretSpan]:
    """Masks beyond the plain reading in `values`: tails and more header spellings."""
    narrow = _PROJECT_HEADER.sub(_header_boundary, view.text)
    wide = _PROJECT_CUE.sub(_cue_boundary, view.text)
    for separated in dict.fromkeys((narrow, wide)):
        if separated == view.text:
            continue
        joins = _project_joins(view, separated)
        if separated is not narrow:
            values = list(_separated_values(view, separated, _PROJECT_CONTEXT))
        starts = sorted(first for first, _end in values)
        for first, end in values:
            last = _project_value_end(view, end, joins, starts)
            # The plain reading already decided each narrow value.
            # Only a tail is new there, and a tail is never just words.
            if last > end if separated is narrow else not _project_words(view.text[first:last]):
                yield _secret_span(*view.interval(first, last), _SECRET_MARKER)
        if separated is wide or wide == narrow:
            for first, end in _wrapped_pairs(separated):
                last = _project_value_end(view, end, joins, starts)
                if not _project_words(view.text[first:last]):
                    yield _secret_span(*view.interval(first, last), _SECRET_MARKER)


def _separated_values(
    view: _CueView, separated: str, context: re.Pattern[str]
) -> Iterator[tuple[int, int]]:
    # A form join can be a literal plus in a credential. Keep both readings.
    candidates = [separated]
    if "+" in separated and re.search(r"%[0-9A-Fa-f]{2}", view.raw):
        chars = list(separated)
        for join in _PROJECT_JOIN.finditer(separated):
            # A plus directly after the separator can open a form value.
            # A plus after a word alone is ambiguous, so require a local escape.
            if "+" not in join[1] and "%" not in view(*join.span()):
                continue
            for group in (1, 2):
                for at in range(*join.span(group)):
                    if separated[at] == "+" and view(at, at + 1) == "+":
                        chars[at] = " "
        form = "".join(chars)
        if form != separated:
            candidates.append(form)
    for candidate in candidates:
        # Custom schemes need the authorization reader. Cookie and key
        # headers only need the request grammar at the new boundary.
        spans = (
            Redactions().read(candidate).bodies()
            if context.search(candidate)
            else _request_matches(candidate)
        )
        for span in spans:
            if span.body_first < span.body_last:
                yield span.body_first, span.body_last


def _value_end(text: str, at: int, *, folded: bool = False) -> int:
    """The end of the line a value is on, past every line that still owes one."""
    owed = True
    while (stop := text.find("\n", at)) >= 0:
        line = text[at:stop].strip(" \t\"'`")
        owed = line[-1] in ":=;" if line else owed
        if not owed and not (folded and line and text[stop + 1 : stop + 2] in (" ", "\t")):
            return stop
        at = stop + 1
    return len(text)


def _cued_values(view: _CueView, cue: str, first: int, last: int) -> Iterator[tuple[int, int]]:
    """What the shared reader masks after `cue` when the value is on the same line."""
    shift = first - len(cue)
    for span in Redactions().read(cue + view.text[first:last].replace("\n", " ")).bodies():
        # `cue` is not in the text, so a mask that touches it stops at `first`.
        if span.body_last + shift > first:
            end = _project_value_end(view, span.body_last + shift, {}, [])
            yield max(span.body_first + shift, first), end


# Labels saved before markup was filtered kept their last two dash-separated
# parts, so one can open with the end of a comment that split a value or its cue.
# Only words, versions and years stay on that line, or on the next one when that
# line holds no value.
_CLIPPED_COMMENT = re.compile(r"-?!?>")
_CLIPPED_RUN = re.compile(r"""[^\s"'\x60,;&=:<>]{6,}[^\s"'\x60,;&=:<>.]""")
_CLIPPED_TOKEN = re.compile(r"""[^\s"'\x60;<>]{7,}""")
# Each piece alone passes for a short code. Two in one value do not.
_CLIPPED_PIECE = re.compile(
    r"(?<![^\W_])(?=[^\W_]{3,5}(?![^\W_]))"
    r"(?:(?=[^\W_]*[a-z])(?=[^\W_]*[A-Z])[a-zA-Z]+[0-9]+[a-zA-Z]|[a-zA-Z]+[0-9]+[a-zA-Z]+[0-9])"
)
# The end of a cue still says what follows. One cue of each kind is enough.
# `x-api-key` is only a cue before a colon, so `api_key` is needed for an equals sign.
_CLIPPED_NAME = re.compile(r"""\s*+["'\x60]?([\w-]*+)["'\x60]?\s*+([:=])[\s"'\x60]*+""")
_CLIPPED_CUES = (
    ("password", "passwd", "passphrase", "token", "secret", "api_key", "x-api-key"),
    ("cookie", "cookie: sid", "cookie: session"),
    ("authorization",),
)


def _clipped_cues(view: _CueView, at: int) -> Iterator[tuple[int, int]]:
    cut = _CLIPPED_NAME.match(view.text, at)
    if cut is None:
        return
    name = cut[1].lower()
    last = _value_end(view.text, cut.end())
    for cues in _CLIPPED_CUES:
        cue = next((cue for cue in cues if cue.endswith(name)), None)
        if cue is not None:
            join = ": " if cut[2] == ":" else "="
            yield from _cued_values(view, cue + join, cut.end(), last)


def _clipped_values(view: _CueView, first: int, last: int) -> Iterator[tuple[int, int]]:
    for run in _CLIPPED_RUN.finditer(view.text, first, last):
        # A number of seven digits is as likely a ticket or an order.
        if not _project_words(run[0]) and not (len(run[0]) == 7 and run[0].isdigit()):
            yield run.span()
    for token in _CLIPPED_TOKEN.finditer(view.text, first, last):
        if len(_CLIPPED_PIECE.findall(token[0])) > 1:
            yield token.span()


def _clipped_label(view: _CueView) -> Iterator[_SecretSpan]:
    comment = _CLIPPED_COMMENT.match(view.text)
    if comment is None:
        return
    at = comment.end()
    values = list(_clipped_cues(view, at))
    for _ in range(2):
        last = _value_end(view.text, at)
        values += _clipped_values(view, at, last)
        if values or _SECRET_MARKER in view(at, last):
            break
        at = last + 1
    for first, end in values:
        yield _secret_span(*view.interval(first, end), _SECRET_MARKER)


def _clipped_runs(view: _CueView, first: int, last: int) -> Iterator[tuple[int, int]]:
    for run in _CLIPPED_RUN.finditer(view.text, first, last):
        if len(run[0]) > 7 and not _project_words(run[0]):
            yield view.interval(*run.span())


def _clipped_line(view: _CueView) -> Iterator[_SecretSpan]:
    """Only the long runs on the line of the comment end."""
    comment = _CLIPPED_COMMENT.match(view.text)
    if comment is not None:
        stop = view.text.find("\n")
        for run in _clipped_runs(view, comment.end(), len(view.text) if stop < 0 else stop):
            yield _secret_span(*run, _SECRET_MARKER)


def _shared(left: str, right: str) -> int:
    pairs = zip(left, right, strict=False)
    return sum(1 for _ in itertools.takewhile(lambda pair: pair[0] == pair[1], pairs))


def _hidden_intervals(line: str, shown: str) -> Iterator[tuple[int, int]]:
    """Where `shown` hides part of `line`, with any doubt on the hidden side."""
    if _SECRET_MARKER not in shown:
        return
    # A rewritten cue can lose its markup, and then the pieces no longer line up.
    # What both share outside the masks is still known to be readable.
    before = shown[: shown.index(_SECRET_MARKER)]
    after = shown[shown.rindex(_SECRET_MARKER) + len(_SECRET_MARKER) :]
    first = _shared(line, before)
    last = len(line) - _shared(line[::-1], after[::-1])
    for span in _mask_intervals(line, shown):
        yield max(span.body_first, first), min(span.body_last, last)


def _later_spans(view: _CueView, *, name: bool) -> Iterator[_SecretSpan]:
    """What popups and saved history hide in a label with no more than `_clipped_line`.

    Both read the label as one line after this filter, and history repeats the two.
    A wider mask can swallow the cue those readings need, so they go first.
    """
    text = view.raw
    # The edits `safe_text` makes, in its order, so each offset leads back to `text`.
    breaks = [
        (run.start() + 1, run.end())
        for run in _UNSAFE_BREAKS.finditer(text)
        if run.end() - run.start() > 1
    ]
    line, cuts, removed = _view(text, breaks)
    line, control_cuts, control_removed = _safe_controls(_UNSAFE_BREAKS.sub(" ", line))

    def source(first: int, last: int) -> tuple[int, int]:
        first = _after_view_cut(control_cuts, control_removed, first)
        last = _before_view_cut(control_cuts, control_removed, last)
        return _after_view_cut(cuts, removed, first), _before_view_cut(cuts, removed, last)

    # As one line, every line is the line of the comment end. History masks its long
    # runs itself. Here they stay, because the board shows the lines apart.
    runs = set(_clipped_runs(view, 0, len(view.text)))
    shown = text
    for again in range(3):
        label = _filter_label(shown, _clipped_line, name=name)
        # A marker can be longer than its value. Nothing here is cut.
        after = _base_text(label, len(label) * len(_SECRET_MARKER))
        if after == shown:
            return
        shown = after
        for bounds in _hidden_intervals(line, shown):
            first, last = source(*bounds)
            if first < last and (not again or (first, last) not in runs):
                yield _secret_span(first, last, _SECRET_MARKER)
    # History withholds a label whole when it is still changing here.
    yield _secret_span(0, len(text), _SECRET_MARKER)


# An unmatched session selector is only request text, so a cookie in one can be
# read more widely than in a label: with no pair, over line breaks, or with
# another separator. Only the header form hides a pair whose value is a word.
_SELECTOR_COOKIE = re.compile(
    r"""(?:(?<![^\W_])(?P<header>cookie)2?["'\x60]?\s*+:|cookie[s2]?["'\x60]?\s*+[:=,])"""
    r"""[\s"'\x60]*+""",
    re.IGNORECASE,
)
# The inline tags are gone from one of the views. These start a new line instead.
_SELECTOR_BREAK = re.compile(r"</?(?:br|div|p)\s*/?>", re.IGNORECASE)
_SELECTOR_RUN = re.compile(r"""[^\s"'\x60;]+""")
_SELECTOR_WORD = re.compile(r"[A-Z]?[a-z]{1,15}")
_SELECTOR_PROSE = re.compile(r"[.,:;!?]?[ \t]+[^\W\d_]")


def _selector_name(name: str) -> bool:
    # A padded value such as `<value>==` reads as a pair, and this is then the value.
    return name in (name.lower(), name.upper()) and all(
        _SELECTOR_WORD.fullmatch(word) for word in _PROJECT_GAP.split(name.lower()) if word
    )


def _selector_words(text: str, first: int, last: int) -> bool:
    """Whether what directly follows the separator can only be prose.

    No project name is at stake in a selector, so a short code or a lone
    capitalised word there is as likely the value.
    """
    plain = _PROJECT_LETTERS.sub("a", text[first:last])
    return (plain == plain.lower() or _SELECTOR_PROSE.match(text, last) is not None) and all(
        _SELECTOR_WORD.fullmatch(word) for word in _PROJECT_GAP.split(plain) if word
    )


def _selector_cookies(view: _CueView) -> Iterator[tuple[int, int]]:
    at = 0
    while cue := _SELECTOR_COOKIE.search(view.text, at):
        first = cue.end()
        at = _value_end(view.text, first, folded=True)
        pairs = list(_cued_values(view, cue["header"] + ": ", first, at)) if cue["header"] else []
        yield from pairs
        read = {first for first, _end in pairs}
        direct = True
        for run in _SELECTOR_RUN.finditer(view.text, first, at):
            name = run[0].partition("=")[0]
            # A pair read above keeps its name, as it does in a label.
            if run.start() + len(name) + 1 in read and (
                _selector_name(name) if direct else _project_words(name)
            ):
                direct = False
                continue
            end = run.start() + len(run[0].rstrip(".,"))
            end = _project_value_end(view, end, {}, [])
            if not (
                _selector_words(view.text, run.start(), end)
                if direct
                else _project_words(view.text[run.start() : end])
            ):
                yield run.start(), end
            # A name with nothing behind it still owes its value.
            direct = direct and run[0].endswith("=")


def _selector_spans(before: str, text: str, after: str) -> Iterator[_SecretSpan]:
    whole = before + text + after
    views = [_cue_view(whole, tags=False)]
    if "<" in views[0].text:
        views.append(_cue_view(whole))
    for view in views:
        view.text = _SELECTOR_BREAK.sub(lambda tag: " " * len(tag[0]), view.text)
        for bounds in _selector_cookies(view):
            first, last = view.interval(*bounds)
            first, last = max(first - len(before), 0), min(last - len(before), len(text))
            if first < last:
                yield _secret_span(first, last, _SECRET_MARKER)


class _LabelRead(NamedTuple):
    decoded: _CueView
    headers: list[tuple[_CueView, list[tuple[int, int]]]]
    spans: list[_SecretSpan]


def redact_project_label(
    text: str,
    *,
    clipped: bool = True,
    name: bool = False,
    selector: tuple[str, str] | None = None,
) -> str:
    """Treat each dash in a possibly encoded path as a potential word boundary.

    `clipped` allows for a label an older version cut inside a comment; a folder
    read from disk was never cut. `name` is a folder's own short name, which keeps
    ordinary words after a dashed header so two folders stay apart. `selector` holds
    the text before and after this part of a session selector no session matched.
    """

    def base(label: str) -> str:
        return _base_label(label, clipped=clipped, name=name, selector=selector)

    return settled(text, base, HEADERS.cover_label)


def redact_label_end(text: str, segments: int) -> str:
    """The last `segments` dash-joined parts of a label, which the whole label is masked for first.

    The older masks are read on the whole and again on the part, with no header mask between them
    ([why](docs/design-redaction.md#header-masks-go-on-last))."""
    whole = _base_label(text, clipped=False)
    covered = redact_project_label(text, clipped=False)
    end = "-".join(whole.split("-")[-segments:])
    if end == whole:
        return covered
    first = len(whole) - len(end)
    # Two equal texts have no mask between them, which `_mask_intervals` reads as all of one.
    added = _mask_intervals(whole, covered) if covered != whole else []
    hidden = [
        _secret_span(max(0, span.body_first - first), span.body_last - first, _SECRET_MARKER)
        for span in added
        if span.body_last > first
    ]
    if (older := _base_label(end)) != end:
        hidden += _mask_intervals(end, older)
    # The cut can land inside a comment. The project page accepts a label only
    # when the filter leaves it unchanged, so the cut form settles here.
    return redact_project_label(_write_marked(end, hidden))


def settled(text: str, base: Callable[[str], str], cover: Callable[[str], str]) -> str:
    """`base`, then `cover`, until neither changes the answer. A label or a stored row is looked up
    and saved by what this filter makes of it, so its own answer has to pass unchanged."""
    shown = base(text)
    for _ in range(3):
        covered = cover(shown)
        if covered == shown:
            return shown
        shown = base(covered)
    return _SECRET_MARKER


def _base_label(
    text: str,
    *,
    clipped: bool = True,
    name: bool = False,
    selector: tuple[str, str] | None = None,
) -> str:
    return _filter_label(text, _clipped_label if clipped else None, name=name, selector=selector)


def _filter_label(
    text: str,
    clip: Callable[[_CueView], Iterator[_SecretSpan]] | None,
    *,
    name: bool,
    selector: tuple[str, str] | None = None,
) -> str:
    # A marker can expose the next header. The published key has to survive
    # the same filter on lookup, even for a chain of adjacent headers.
    reads: dict[str, _LabelRead] = {}
    for _ in range(3):
        settled = _settled_label(text, reads, name=name)
        if settled is None:
            return _SECRET_MARKER
        read = reads[text]
        added = [span for view, values in read.headers for span in _project_headers(view, values)]
        if clip is not None and (cut := list(clip(read.decoded))):
            added += cut
            if clip is not _clipped_line:
                added += _later_spans(read.decoded, name=name)
        if selector is not None:
            added.extend(_selector_spans(selector[0], text, selector[1]))
        shown = _write_marked(text, settled + added)
        if shown == text:
            return shown
        text = shown
    return _SECRET_MARKER


def _settled_label(
    text: str, reads: dict[str, _LabelRead], *, name: bool
) -> list[_SecretSpan] | None:
    """Every mask the plain reading reaches by itself, as spans of `text`.

    One mask can be the cue for the next, as when a value folds under a masked
    header. A longer added mask could swallow that cue, so follow the plain
    reading alone to its end first. Added masks can then only hide more.
    """

    def read(shown: str) -> list[_SecretSpan] | None:
        if _withhold_markup(shown):
            return None
        if shown not in reads:
            reads[shown] = _read_label(shown, name=name)
        return reads[shown].spans

    found = read(text)
    if found is None:
        return None
    once, _project, source = _marked_view(text, found)
    if once == text:
        return found
    more = read(once)
    if more is None:
        return None
    twice = _write_marked(once, more)
    if twice != once:
        # A label that still changes on its third reading is withheld whole.
        last = read(twice)
        if last is None or _write_marked(twice, last) != twice:
            return None
    return found + [
        _secret_span(*source(span.body_first, span.body_last), _SECRET_MARKER) for span in more
    ]


def _read_label(text: str, *, name: bool) -> _LabelRead:
    # Keep matches inside markup as well as across it. Each view maps its
    # bodies back to the original label before any shortening or replacement.
    decoded = _cue_view(text, tags=False)
    views = [decoded]
    if "<" in decoded.text:
        views.append(_cue_view(text))
    headers = []
    extra: list[_SecretSpan] = []
    for view in views:
        # Give the shared reader a boundary without splitting dashed names or values.
        narrow = _PROJECT_HEADER.sub(_header_boundary, view.text)
        values = (
            list(_separated_values(view, narrow, _PROJECT_SCHEME)) if narrow != view.text else []
        )
        headers.append((view, values))
        extra.extend(
            _secret_span(*view.interval(first, last), _SECRET_MARKER)
            for first, last in values
            if not name or not _project_words(view.text[first:last])
        )
    if decoded.text != text:
        views.append(_CueView(text))
    for view in views:
        for opener in _SECRET_OPENER_RE.finditer(view.text):
            at = opener.start()
            if not at or view.text[at - 1] != "-":
                continue
            match = _OVERLAP_PREFIX_RE.match(view.text, at)
            if (
                match
                and match.lastgroup
                and _project_prefix_evidence(match.lastgroup, match.group())
            ):
                body = at + _SECRET_KEEP[match.lastgroup]
                extra.append(_secret_span(*view.interval(body, match.end()), _SECRET_MARKER))
    if extra or not _plain_line(text):
        extra = Redactions().read(text).bodies() + extra
    return _LabelRead(decoded, headers, extra)


def redact_secrets(text: str, *, results: Redactions | None = None) -> str:
    """Credential-shaped runs replaced by a visible marker, everything else kept.

    One filter for every published surface rather than a guard per render site,
    because a guard per render site is a list that the next surface forgets to
    join. Called from `safe_text`, which is the layer nearly every untrusted
    string passes through on its way to the DOM — the ask question and its
    options included, since the HTTP ingress bounds those through it. An answer
    needs no cover: it is an index into the options, never text (see `asks`).

    The hand-built row fields are the exception and do not reach `safe_text` at
    all; the collectors slice `title`, `last_prompt`, `state_detail` and a
    subagent name straight out of the transcript. Those are caught by
    `board_rows._redact_published_text`, which calls this directly over the
    assembled rows and owns the list of them.
    """
    return HEADERS.cover(_base_secrets(text, results=results), text)


def redact_tail(text: str, limit: int) -> str:
    shown = _base_secrets(text)
    return HEADERS.cover_tail(shown, limit, text, shown)


# What a prompt keeps of one check's output tail.
SENT_TAIL_CHARS: Final = 400


def sent_tail(tail: str, neutral: Callable[[str], str] = str) -> str:
    """A finished output tail as a prompt sends it: its lines joined, read twice, then covered.

    The ledger builds its field with this, and `cover_tail` asks it what the prompt would hide, so
    the two cannot drift apart. `neutral` takes the menu's own marks out after each reading."""
    shown = neutral(_base_text(tail, SENT_TAIL_CHARS))
    shown = neutral(_base_text(shown, SENT_TAIL_CHARS)).strip()
    return HEADERS.cover(shown, tail)


def redact_label_secrets(text: str) -> str:
    """`redact_secrets` for a folder's name, which joins its words with dashes and is no header
    line: only a service's header is read in it."""
    return HEADERS.cover_label(_base_secrets(text))


def _base_secrets(text: str, *, results: Redactions | None = None) -> str:
    # Stop before the per-role lookbacks. Keep the full scan in secret_values:
    # other fields may echo a value from inside the withheld message.
    if _withhold_markup(text):
        return _SECRET_MARKER
    if results is None and _plain_line(text):
        return text
    return _write_marked(text, (results or Redactions()).read(text).bodies())


def redact_title(
    before: list[str],
    after: list[str],
    limit: int,
    *,
    results: Redactions | None = None,
    earlier: tuple[list[str], list[str]] | None = None,
) -> str:
    """Merge both joined scans before clipping. Quoting can change an entire word."""
    results = results or Redactions()
    line = " ".join(after)
    if before == after and (not earlier or earlier == (before, after)):
        return _base_clip(line, limit, results=results)
    source = " ".join(before)
    if _withhold_markup(source) or _withhold_markup(line):
        return _clip_marked(_SECRET_MARKER, limit)
    found = results.read(line).bodies()
    targets = list(itertools.accumulate((len(w) + 1 for w in after), initial=0))
    if before != after:
        _project_title(before, after, targets, results.read(source).bodies(expanded=False), found)
    if earlier and earlier != (before, after):
        for expanded, words in enumerate(earlier):
            prior = " ".join(words)
            if _withhold_markup(prior):
                return _clip_marked(_SECRET_MARKER, limit)
            spans = results.earlier.read(prior).bodies(expanded=bool(expanded))
            # The final row cleanup may extend a capped body when
            # its original cue survives. Withhold the touched words.
            _project_title(words, after, targets, spans, found, whole=True)
        # Quoting and partial replacement can move both ends inside a word.
        for i, word in enumerate(earlier[1]):
            if word != after[i] and _SECRET_MARKER in word:
                found.append(_secret_span(targets[i], targets[i] + len(after[i]), _SECRET_MARKER))
    return _clip_marked(_write_marked(line, found), limit)


def _project_title(
    before: list[str],
    after: list[str],
    targets: list[int],
    spans: list[_SecretSpan],
    found: list[_SecretSpan],
    *,
    whole: bool = False,
) -> None:
    starts = list(itertools.accumulate((len(w) + 1 for w in before), initial=0))
    for span in spans:
        left = bisect_right(starts, span.body_first) - 1
        right = bisect_left(starts, span.body_last) - 1
        if right < left:
            continue
        first = targets[left]
        last = targets[right] + len(after[right])
        if not whole and before[left] == after[left]:
            first += span.body_first - starts[left]
        if not whole and before[right] == after[right]:
            last = targets[right] + span.body_last - starts[right]
        found.append(_secret_span(first, last, _SECRET_MARKER))


def redact_clip(text: str, limit: int, *, results: Redactions | None = None) -> str:
    """Credential shapes marked, and then the result bounded — in that order.

    The order is the whole point and it is why this is a function rather than
    two lines at each call site. A key cut at a 140-character cap is still a
    hundred usable characters of key, and a shape whose tail fell off no longer
    matches, so a caller that slices first publishes exactly the values the
    filter exists to catch. Ten collectors each remembering to do it in the
    right order is the list `redact_secrets` warns about; this is the one place
    that knows.

    The bound may overrun by up to `_SECRET_MAX_KEEP + len(_SECRET_MARKER)`
    characters, and only ever to finish a marker the cut landed inside. Measured
    on `last_prompt`: a key starting at lead 124 to 131 published a marker with
    its tail cut off, and one at 132 or beyond published the kept prefix and no
    marker at all — a row ending in `sk-ant-` that reads as a truncated key
    rather than a redacted one. No key body was published at any lead, so this
    is about what the operator can believe, not about a leak. `instruction_line`
    takes the same liberty with its cap plus one and for the same reason.

    A cued shape keeps more than `_SECRET_MAX_KEEP` characters in front of its
    marker, so a cut can still land inside `aws_secret_access_key = ` and leave
    it half written. What is lost there is the key's NAME, which is a word like
    any other word the cap cuts; the value is inside the marker either way.
    """
    # Header values are covered last, so the cut lands where it did without them.
    return HEADERS.cover(_base_clip(text, limit, results=results), text)


def _base_clip(text: str, limit: int, *, results: Redactions | None = None) -> str:
    return _clip_marked(_base_secrets(text, results=results), limit)


def _cut_marker(text: str, limit: int) -> tuple[int, int]:
    # A larger blanket window changed the visible question on old ask cards.
    # Extend it only for an actual vendor prefix, including punctuation that
    # the token-character walk in cut_text would otherwise leave behind.
    first = max(limit - len(_SECRET_MARKER) + 1, 0)
    last = limit + _SECRET_MAX_KEEP + len(_SECRET_MARKER) - 1
    start = text.find(_SECRET_MARKER, first, last)
    if start < 0:
        return -1, 0
    prefix = _VENDOR_END.search(text, max(0, start - _SECRET_MAX_KEEP), start)
    keep = start - prefix.start() if prefix else 0
    if start >= limit + max(_LEGACY_MAX_KEEP, keep):
        return -1, 0
    return start, keep


def _clip_marked(marked: str, limit: int) -> str:
    if len(marked) <= limit:
        return marked
    # A marker that begins before the cut, or one whose kept prefix does, and so
    # straddles it either way. The search runs from the earliest offset a
    # straddling marker could start at to the latest, and the first hit is the
    # one the cut is inside.
    start, _ = _cut_marker(marked, limit)
    if start != -1:
        return marked[: start + len(_SECRET_MARKER)]
    return marked[:limit]


def _ordinary_key_name_spans(text: str) -> list[tuple[int, int]]:
    # Controls and markup can split the role, `_key`, or the separator.
    # Keep source intervals: raw and inline matches can start at different
    # fragments of the same name after controls become spaces.
    tags = "<" in text
    if tags and _withhold_markup(text):
        return []
    markup = _markup_spans(text) if tags else []
    hidden = list(markup)
    hidden.extend(match.span() for match in _HIDDEN_CHARS_RE.finditer(text))
    plain, cuts, removed = _view(text, hidden)
    ordinary = []
    markup_at = 0
    for match in _KEY_ASSIGNMENT_NAME_RE.finditer(plain):
        first = _structural_key_role_start(match)
        if first is None or match.group("cuename").isupper():
            continue
        cut = bisect_right(cuts, first)
        first += removed[cut - 1] if cut else 0
        last = match.end("cuename")
        cut = bisect_left(cuts, last)
        last += removed[cut - 1] if cut else 0
        raw_first = last
        while (
            raw_first
            and text[raw_first - 1].isascii()
            and (text[raw_first - 1].isalnum() or text[raw_first - 1] == "_")
        ):
            raw_first -= 1
        raw_name = text[raw_first:last]
        if raw_name.lower().endswith("_key") and raw_name.isupper():
            continue
        # A credential inside a tag/comment still needs control normalization;
        # only the visible name fragments and their hidden characters qualify.
        while markup_at < len(markup) and markup[markup_at][1] <= first:
            markup_at += 1
        while markup_at < len(markup) and markup[markup_at][0] < last:
            tag_first, tag_last = markup[markup_at]
            if first < tag_first:
                ordinary.append((first, tag_first))
            first = tag_last
            markup_at += 1
        if first < last:
            ordinary.append((first, last))
    return ordinary


def _safe_controls(text: str) -> tuple[str, list[int], list[int]]:
    # Turning `so<ZWSP>rt_key` into
    # `so rt_key` would create a new cue after the full name was exempted.
    # Join controls only inside structural names, after original redaction.
    def collapsed(first: int, last: int) -> Iterator[tuple[int, int]]:
        for run in _UNSAFE_CHARS.finditer(text, first, last):
            if run.end() - run.start() > 1:
                yield run.start() + 1, run.end()

    dropped: list[tuple[int, int]] = []
    at = 0
    names = _ordinary_key_name_spans(text) if "k" in text or "K" in text else []
    for first, last in names:
        dropped.extend(collapsed(at, first))
        dropped.extend(run.span() for run in _UNSAFE_CHARS.finditer(text, first, last))
        at = last
    dropped.extend(collapsed(at, len(text)))
    # Literal examples still need the original spelling after control runs become spaces.
    text, cuts, removed = _view(text, dropped) if dropped else (text, [], [])
    return _UNSAFE_CHARS.sub(" ", text), cuts, removed


def safe_text(
    value: Any, limit: int, *, expanded: bool = True, results: Redactions | None = None
) -> str:
    """Untrusted text, safe to put on a row: no control characters, no
    credentials, bounded.

    The bidi and isolate ranges are stripped alongside the C0 set, and not for
    tidiness: those characters reorder how the text after them renders, so a
    harness record could make a row read as something it does not say. Legitimate
    right-to-left text does not need them, since bidi resolves implicitly.

    Redaction runs **before** the bound, and `redact_clip` is where that order
    lives. A key cut at the cap is still a hundred usable characters of key, and
    a shape whose tail fell off no longer matches, so bounding first would
    publish exactly the values this is here to catch.

    An invisible control struck through the middle of a key is masked before it
    becomes a space, by the second view in `redact_secrets` that reads through
    it. As a space first, it split the key: the head matched and redacted, and
    the TAIL behind it published beside the marker, 75 characters of key on a
    probe that put the separator 40 characters in. A tab or line break still does
    that, because it is turned into a space before redaction for the shapes tuned to
    read one, and `SECURITY.md` carries it with the rest of the residual.

    This is a hot path — a tool name, a model id and a title each pass through it
    on every collect — so the redaction is gated. Re-measured 2026-10-03, after
    the `cued` shape added its hints and dropped `_SECRET_MIN_CHARS` to 7, on
    one laptop with `timeit`: 0.49 us on a four-character tool name, 4.7 us on
    a 140-character prompt line, 48 us on a 140-character line naming a key or
    a token (the broad hints send it through the alternation), 68 us on a
    2,000-character observer blob. `_SECRET_HINTS` carries what the gate buys
    and why. End to end a whole collect measured 30.5 ms on
    `bench_collect --simulate balanced-five` the same day; the figures before
    the cued shape were taken on another day and are not compared with it.
    """
    shown = _base_text(value, limit, expanded=expanded, results=results)
    return HEADERS.cover(shown, value if isinstance(value, str) else "")


def _line_masks(plain: str, shown: str) -> list[_SecretSpan]:
    if shown == plain:
        return []
    lines, answers = plain.split("\n"), shown.split("\n")
    if len(lines) != len(answers):
        return _aligned(plain, shown)
    # Line by line, so one that does not line up is hidden alone.
    starts = itertools.accumulate((len(line) + 1 for line in lines), initial=0)
    return [
        _secret_span(at + mask.body_first, at + mask.body_last, _SECRET_MARKER)
        for at, line, answer in zip(starts, lines, answers, strict=False)
        if line != answer
        for mask in _aligned(line, answer)
    ]


def _aligned(plain: str, shown: str) -> list[_SecretSpan]:
    masks = _mask_intervals(plain, shown)
    if shown == _SECRET_MARKER or [(m.body_first, m.body_last) for m in masks] != [(0, len(plain))]:
        return masks
    # A mask can change which hidden characters join a name and which become a space. Without
    # either the two texts still line up.
    bare, cuts, removed = _view(plain, [gap.span() for gap in _UNSEEN.finditer(plain)])
    return [
        _secret_span(
            _after_view_cut(cuts, removed, mask.body_first),
            _before_view_cut(cuts, removed, mask.body_last),
            _SECRET_MARKER,
        )
        for mask in _mask_intervals(bare, _UNSEEN.sub("", shown))
    ]


def _cut_at(plain: str, shown: str, limit: int) -> int:
    """Where the first `limit` characters of `shown` end in `plain`, which has the same lines."""
    if len(shown) <= limit:
        return len(plain)
    first = shown.rfind("\n", 0, limit) + 1
    lines = plain.split("\n")
    row = shown.count("\n", 0, limit)
    at = sum(len(line) + 1 for line in lines[:row])
    if shown[limit] == "\n":
        return at + len(lines[row])
    kept = shown[first:limit]
    # A marker the cut lands in is shown as far as it goes, so its mask starts before the cut.
    marked = shown.rfind(_SECRET_MARKER, first, limit + len(_SECRET_MARKER) - 1)
    inside = marked >= 0 and marked + len(_SECRET_MARKER) >= limit
    if inside:
        kept = shown[first:marked]
    # What the cut leaves out of its line stands as one more mask.
    masks = _aligned(lines[row], kept + _SECRET_MARKER)
    return at + (masks[-1].body_first + inside if masks else len(lines[row]))


def safe_lines(text: str, limit: int) -> str:
    """`safe_text` for an answer that keeps its line breaks.

    A key can stand on the line below its name, so the answer is read as one text as well as line by
    line. Neither reading sees what the other does: a line's own mask can take the cue the next line
    needs. Both start from the answer as it was written, and what either hides stays hidden.

    The cut lands where the lines alone put it, with none of the last header step's masks. A
    shorter text must not bring in words from past it.
    """

    @cache
    def line(shown: str) -> str:
        return HEADERS.cover_older(_base_text(shown, sys.maxsize), shown)

    def lines(shown: str) -> str:
        return "\n".join(map(line, shown.split("\n")))

    text = text.encode("utf-8", "replace").decode("utf-8")
    plain = "\n".join(_safe_controls(_one_line(row)[0])[0] for row in text.split("\n"))
    alone = lines(text)
    older = _line_masks(plain, alone)
    cut = _cut_at(plain, alone, limit)
    # What a session's result hides when it reads those lines again, and what a page hides.
    more = _line_masks(plain, HEADERS.cover(alone, alone))
    more += _line_masks(plain, lines(redact_secrets(text)))
    # Every value is found before the cut, which could leave the first half of one.
    masks = HEADERS.beside(plain, older, more) if more else older
    kept = [mask for mask in masks if mask.body_first < cut]
    return HEADERS.cover_rest(_write_marked(plain[:cut], kept), text)[:limit]


def _base_text(
    value: Any, limit: int, *, expanded: bool = True, results: Redactions | None = None
) -> str:
    text = str(value or "").encode("utf-8", "replace").decode("utf-8")
    if _withhold_markup(text):
        return _clip_marked(_SECRET_MARKER, limit)
    if results is None and _plain_line(text):
        return _clip_marked(text, limit)
    original = protect_header_sentence(text)
    result = (results or Redactions()).read(original)
    if expanded not in result.rows:
        result.rows[expanded] = _row(result, expanded=expanded)
    return _clip_marked(result.rows[expanded], limit)


def _one_line(text: str) -> tuple[str, list[tuple[int, int]], list[int], list[int]]:
    breaks = [
        (match.start() + 1, match.end())
        for match in _UNSAFE_BREAKS.finditer(text)
        if match.end() - match.start() > 1
    ]
    joined, cuts, removed = _view(text, breaks) if breaks else (text, [], [])
    return _UNSAFE_BREAKS.sub(" ", joined), breaks, cuts, removed


def _row(result: _Recognition, *, expanded: bool) -> str:
    original = result.text
    if _printable_ascii(original) or _UNSAFE_CHARS.search(original) is None:
        return _write_marked(original, result.bodies(expanded=expanded))
    text, breaks, cuts, removed = _one_line(original)

    def source_slice(first: int, last: int) -> str:
        return original[
            _after_view_cut(cuts, removed, first) : _after_view_cut(cuts, removed, last)
        ]

    found = _redaction_spans(text, source_slice=source_slice)
    # Flattening loses the distinction between a wrapped login and a
    # tutorial. Merge raw evidence without replacing any overlapping cues.
    additional: list[_SecretSpan] = []
    has_breaks = _UNSAFE_BREAKS.search(original) or _MASK_PROSE_LINE_BREAK.search(original)
    if has_breaks:
        ends = [end for _, end in breaks]

        def flattened(at: int) -> int:
            cut = bisect_right(ends, at)
            return at - (removed[cut - 1] if cut else 0)

        found.extend(
            _secret_span(flattened(first), flattened(last), _SECRET_MARKER)
            for first, last in _wrapped_values(original)
        )
        additional.extend(
            _secret_span(flattened(span.body_first), flattened(span.body_last), _SECRET_MARKER)
            for span in result.display
        )
        if expanded:
            additional.extend(
                _secret_span(flattened(span.body_first), flattened(span.body_last), _SECRET_MARKER)
                for span in result.additional
            )
        if "-p" in original:
            found.extend(
                _secret_span(flattened(span.body_first), flattened(span.body_last), _SECRET_MARKER)
                for span in _flag_fallbacks(original, None)
            )
    if _UNSAFE_CHARS.search(text) is None:
        return _write_marked(text, found + additional)
    if not has_breaks:
        additional.extend(result.display)
    if expanded and not has_breaks:
        additional.extend(result.additional)
    initial = found
    marked, project_initial, source_interval = _marked_view(text, initial)
    normalized, control_cuts, control_removed = _safe_controls(marked)

    def normalized_source(first: int, last: int) -> str:
        return source_slice(
            *source_interval(
                _after_view_cut(control_cuts, control_removed, first),
                _after_view_cut(control_cuts, control_removed, last),
            )
        )

    # Space normalization admits new boundaries (`s<NUL>ORT_KEY`, `Bearer<NUL>`).
    # Controls are already gone: ANSI logs need only the gated contextual scans,
    # while retained joiners/markup may still split a cue beside a new space.
    found = (
        _secret_matches(normalized, source_slice=normalized_source)
        if _needs_secret_scan(normalized)
        else []
    )
    found.extend(_curl_secret_matches(normalized, source_slice=normalized_source))
    if "<" in normalized or not _printable_ascii(normalized):
        inline = _inline_secret_matches(normalized, source_slice=normalized_source)
        found.extend(inline)
        if inline:
            view, project, _ = _marked_view(normalized, found)
            derived = _secret_matches(view) if _needs_secret_scan(view) else []
            derived.extend(_curl_secret_matches(view))
            found.extend(project(derived))
    if expanded and not _MASK_PROSE_LINE_BREAK.search(original):
        found.extend(_additional_matches(normalized))
    if additional:
        # Keep the normalized scan independent. In particular, an earlier
        # mask must never remove the cue for a later command.
        derived = [
            _secret_span(
                _after_view_cut(control_cuts, control_removed, span.body_first),
                _before_view_cut(control_cuts, control_removed, span.body_last),
                _SECRET_MARKER,
            )
            for span in found
        ]
        merged = _write_marked(text, initial + additional + project_initial(derived))
        return _safe_controls(merged)[0]
    return _write_marked(normalized, found)
