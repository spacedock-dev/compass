"""File, vendor, request and curl credential recognizers."""

from __future__ import annotations

import itertools
import re
from typing import TYPE_CHECKING, Final
from urllib.parse import unquote

from .flags import _CURL_EXAMPLES
from .headers import (
    _HEADER_NAME,
    _NAMED_AUTH_PARAMETER,
    _WORD_PATH,
    _WRAPPED_PARAMS,
    _auth_scheme,
    _credential_name_lower,
    _decodes_to_login,
    _each_header,
    _laid_flat,
    _mark_secret,
    _may_wrap_header,
    _wrapped_values,
)
from .patterns import (
    _AMBIGUOUS_VENDOR,
    _ASSIGN_SUFFIXES,
    _AUTH_PLACEHOLDER,
    _AUTH_QUOTED_VALUE,
    _BASIC_WRAPPED_PAD,
    _BOT_TOKEN,
    _BREAK_CHARS,
    _CAPPED_CONTEXT_NAMES,
    _CODE_VALUE_RE,
    _MASK_AUTH_SCHEMES,
    _MASK_PROSE_LINE_BREAK,
    _OVERLAP_CONTEXT_RES,
    _OVERLAP_PREFIX_RE,
    _SECRET_CHARACTER_EVIDENCE,
    _SECRET_CUE_HINTS,
    _SECRET_HINTS,
    _SECRET_MARKER,
    _SECRET_MIN_CHARS,
    _SECRET_OPENER_RE,
    _STRUCTURAL_KEY_ROLES,
    _VENDOR_BODIES,
    _VENDOR_OPENER,
    _alternatives,
    _names,
    _pattern,
)
from .programs import _MASK_KNOWN_PROGRAMS
from .spans import (
    _secret_span,
    _SecretSpan,
)
from .view import _SINGLE_BREAK

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterator


# The command and row views can have spaces where the file had line breaks.
# With metadata, even a long word in a Comment can look like body text.
# Stop at the next armour boundary so unfinished blocks never rescan a suffix.
_ARMOUR_EDGE = re.compile(r"-----(BEGIN|END) (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----")
_ARMOUR_METADATA = re.compile(r"(?:\s|\\[rn])*+[\w-]++:")
_ARMOUR_RUN = re.compile(r"(?:\s|\\[rn])*+([A-Za-z0-9+/=]++)")
_ARMOUR_LONG = re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/=]{16,}+")
_ARMOUR_TAIL = re.compile(r"(?:\s|\\[rn])*+([A-Za-z0-9+/=]{1,15})(?![A-Za-z0-9+/=])")
_AFTER_TAIL = re.compile(r"[ \t]++[A-Z][a-z]++[ \t]++[a-z]")
_SENTENCE_REST = re.compile(r"[ \t]++[a-z][^\r\n]{0,160}[.!?](?=\s|$)")
_ARMOUR_BACK = re.compile(r"(?:\s|[rn]\\)*+((?:(?![rn]\\)[A-Za-z0-9+/=])++)")


def _armour(text: str) -> Iterator[_SecretSpan]:
    opener = None
    previous = 0
    for edge in itertools.chain(_ARMOUR_EDGE.finditer(text), (None,)):
        stop = edge.start() if edge else len(text)
        closed = edge is not None and edge[1] == "END"
        if opener:
            start = opener.start()
            at = opener.end()
            metadata = _ARMOUR_METADATA.match(text, at, stop)
            # A tutorial may name both delimiters around ordinary prose.
            # A run on its own line can be short even in a closed copy.
            run = _ARMOUR_RUN.match(text, at, stop)
            if (
                edge
                and closed
                and (
                    metadata
                    or (
                        run
                        and (len(run[1]) >= 16 or "\n" in run[0] or re.search(r"[0-9+/=]", run[1]))
                    )
                )
            ):
                yield _secret_span(start, edge.end(), text[start : start + 11] + _SECRET_MARKER)
            else:
                # In flattened metadata even a comment can look like data.
                # Carry the mask from the opener through the first long run.
                while metadata and (body := _ARMOUR_LONG.search(text, metadata.end(), stop)):
                    at = body.end()
                    # A long comment word is not necessarily the body.
                    # Look past trailing words within the same comment.
                    if body[0].isalpha() and (later := _ARMOUR_LONG.search(text, at, stop)):
                        at = later.end()
                    metadata = _ARMOUR_METADATA.match(text, at, stop)
                while run := _ARMOUR_RUN.match(text, at, stop):
                    if len(run[1]) < 16:
                        break
                    at = run.end()
                if (
                    (at > opener.end() or not metadata)
                    and (tail := _ARMOUR_TAIL.match(text, at, stop))
                    and (
                        (
                            at > opener.end()
                            and tail[1].isalpha()
                            and (
                                text.startswith(("\r", "\n", r"\n", r"\r"), tail.end())
                                or _AFTER_TAIL.match(text, tail.end(), stop)
                            )
                        )
                        or re.search(r"[+/=]", tail[1])
                        or (
                            re.search(r"\d", tail[1])
                            and not (
                                re.fullmatch(r"[A-Z]*[0-9]{1,4}", tail[1])
                                and _SENTENCE_REST.match(text, tail.end(), stop)
                            )
                        )
                        or (tail.end() == len(text) and (at > opener.end() or "\n" in tail[0]))
                    )
                ):
                    at = tail.end()
                if at > opener.end():
                    yield _secret_span(start, at, text[start : start + 11] + _SECRET_MARKER)
        elif closed:
            # A pasted tail may have lost BEGIN. Walk back once from END,
            # allowing only the line nearest it to be short.
            reverse = text[previous:stop][::-1]
            offset = 0
            while line := _ARMOUR_BACK.match(reverse, offset):
                if len(line[1]) < 16:
                    prior = _ARMOUR_BACK.match(reverse, line.end())
                    if offset or not prior or len(prior[1]) < 16:
                        break
                yield _secret_span(stop - line.end(), stop - line.start(1), _SECRET_MARKER)
                offset = line.end()
        opener = edge if edge and not closed else None
        previous = edge.end() if edge else stop


_AWS_FIELDS = _names("assignment", "aws")
_FOLDED_KEY = re.compile(r"(?i)\bclient-key-data\s*+:\s*+[>|][0-9+-]*+")
_KEY_LINE = re.compile(r"([ \t\r\n]++)([A-Za-z0-9+/]++={0,2})(?=\s|$)")
_LOGIN_FIELDS = _names("assignment", "login")
_CLOUD_FIELD = re.compile(
    rf"""(?<![\w-])(?P<field>{_pattern("assignment", "cloud", "file", "login")})["']?\s*[:=]\s*"""
    r"""["']?(?P<scalar>[^\s"'\x60,;&)}\]]++)"""
)
# Parse delimiters at the original offsets. In a JSON string containing JSON,
# one slash quotes the delimiter and three quote a literal quote in the body.
_JSON_SUFFIX = _alternatives((*_ASSIGN_SUFFIXES, "_key"))
_JSON_FIELD = re.compile(
    rf'(?P<outer>\\?)"(?P<name>[\w-]*?(?i:{_JSON_SUFFIX})|'
    rf"{_pattern('assignment', 'cloud', 'aws', 'login')})"
    r'(?P=outer)"\s*:\s*(?P=outer)"'
)
_JSON_BODY = re.compile(r'(?:[^"\\\r\n]++|\\.)*+')
_NESTED_BODY = re.compile(r'(?:[^"\\\r\n]++|\\{3}"|\\\\|\\[^"])*+')


def _login_scalar(value: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", value)) and _decodes_to_login(value)


def _code_scalar(value: str) -> bool:
    return (
        bool(_CODE_VALUE_RE.match(value))
        or value.lower() in {"str", "string", "path"}
        or bool(_AUTH_PLACEHOLDER.fullmatch(value))
    )


_CONNECTION_FIELD = re.compile(r"(?i)(?:^|;)(Endpoint|Region|AccountName)=([^;\s]++)")
_ORIGIN = re.compile(r"(?i)(?:[a-z][a-z0-9+.-]*://)?[a-z0-9.-]+(?::[0-9]{1,5})?/?")
# Even an alphabetic path can be opaque. Admit a single route
# letter and a two-letter language choice, not general query pairs.
_PUBLIC_ENDPOINT = re.compile(
    r"https?://(?:[a-z]{1,15}\.)++[a-z]{2,10}(?:/[a-z]?)?(?:\?lang=[a-z]{2})?"
)
_PUBLIC_WORD = re.compile(r"[a-zA-Z]{1,15}")
_MAPPING_LABEL = re.compile(r"""(?i)\b(?:headers|cookies)=\{["']?([\w.-]++)["']?:""")
_ACCEPT = re.compile(r"""(?i)["']Accept["']:\s*+["']([^"'\r\n]++)["']""")


def _connection_matches(text: str) -> Iterator[_SecretSpan]:
    # Judge whole fields. An endpoint path or second query parameter
    # can carry another value even when its host looks familiar.
    for word in re.finditer(r"\S+", text):
        if ";" not in word[0] or "key=" not in word[0].lower():
            continue
        for field in _CONNECTION_FIELD.finditer(word[0]):
            endpoint = field[1].lower() == "endpoint"
            if endpoint and _PUBLIC_ENDPOINT.fullmatch(field[2]):
                continue
            public = _ORIGIN if endpoint else _PUBLIC_WORD
            if (
                re.fullmatch(r"[\w.:/-]+", field[2]) or (endpoint and "?" in field[2])
            ) and not public.fullmatch(field[2]):
                yield _secret_span(
                    word.start() + field.start(2),
                    word.start() + field.end(2),
                    _SECRET_MARKER,
                    contextual=True,
                )


def _file_matches(
    text: str, source_slice: Callable[[int, int], str] | None = None
) -> Iterator[_SecretSpan]:
    if "-----BEGIN " in text or "-----END " in text:
        yield from _armour(text)
    if "=" not in text and ":" not in text:
        return
    if ";" in text and "key=" in text.lower():
        yield from _connection_matches(text)
    if "key" in text.lower() or "auth" in text:
        if "client-key-data" in text:
            for folded in _FOLDED_KEY.finditer(text):
                at = folded.end()
                while line := _KEY_LINE.match(text, at):
                    if (
                        "\n" not in line[1]
                        and len(line[2]) < 16
                        and not re.search(r"[0-9+/=]", line[2])
                    ):
                        break
                    gap = source_slice(*line.span(1)) if source_slice else line[1]
                    if "\n" in gap and not gap.endswith((" ", "\t")):
                        break
                    if (
                        "\n" not in gap
                        and re.fullmatch(r"[A-Z]*[0-9]{1,4}", line[2])
                        and _SENTENCE_REST.match(text, line.end())
                    ):
                        break
                    yield _secret_span(*line.span(2), _SECRET_MARKER, contextual=True)
                    at = line.end()
        for field in _CLOUD_FIELD.finditer(text):
            if field["field"] == "client-key-data" and field["scalar"].startswith((">", "|")):
                continue
            if field["field"] in _LOGIN_FIELDS and not _login_scalar(field["scalar"]):
                continue
            if _code_scalar(field["scalar"]) or (
                field["scalar"] == "see" and text.startswith(" docs", field.end())
            ):
                continue
            yield _secret_span(*field.span("scalar"), _SECRET_MARKER, contextual=True)
            yield from _key_tail(text, field.end())
    if '"' in text:
        for cue in _JSON_FIELD.finditer(text):
            pattern = _NESTED_BODY if cue["outer"] else _JSON_BODY
            body = pattern.match(text, cue.end())
            if not body or not body[0]:
                continue
            if _code_scalar(body[0]):
                continue
            name = cue["name"]
            if name in _LOGIN_FIELDS and not _login_scalar(body[0]):
                continue
            if (
                name.lower().endswith("_key")
                and not name.isupper()
                and (
                    name[:-4].lower().split("_")[-1] in _STRUCTURAL_KEY_ROLES
                    or (cue["outer"] and name == "project_key")
                )
            ):
                continue
            if name in _AWS_FIELDS:
                decoded = body[0].replace(r"\\/" if cue["outer"] else r"\/", "/")
                if not re.fullmatch(r"[A-Za-z0-9/+=]{40}", decoded):
                    continue
            yield _secret_span(*body.span(), _SECRET_MARKER, contextual=True)


_IDENTIFIER_BODY = re.compile(r"[a-z]+(?:[._-][a-z]+)+(?:[0-9]+)?$")


def _vendor_evidence(prefix: str, body: str) -> bool:
    # An ambiguous prefix always needs character evidence, so test it first:
    # a run of rejected openers then skips the backtracking shape checks below
    # (a million-character pasted run took 3.9 s locally against a 4 s bound).
    if prefix in _AMBIGUOUS_VENDOR and not _SECRET_CHARACTER_EVIDENCE.search(body):
        return False
    # Version suffixes and date-stamped identifiers provide digits even
    # when every component is a word. A path segment can also be a hash.
    if prefix == "key-" and (
        re.fullmatch(r"[a-f0-9]+", body) or re.fullmatch(r"[a-z]+20\d\d[a-z]+", body)
    ):
        return False
    if prefix in _AMBIGUOUS_VENDOR and re.fullmatch(r"[A-Za-z]+(?:[-_][A-Za-z]+)+[0-9]+", body):
        return False
    if (prefix in {"pypi-", "sbp_", "hvs.", "hvb.", "hvr."} or prefix.startswith("gl")) and (
        _IDENTIFIER_BODY.fullmatch(body) or (body.islower() and body.isalpha())
    ):
        return False
    return prefix not in _AMBIGUOUS_VENDOR or bool(_SECRET_CHARACTER_EVIDENCE.search(body))


def _vendor_matches(text: str) -> Iterator[_SecretSpan]:
    if ":" in text:
        for bot in _BOT_TOKEN.finditer(text):
            yield _secret_span(*bot.span(), bot[1] + _SECRET_MARKER)
    for start in _VENDOR_OPENER.finditer(text):
        prefix = start[0]
        body = _VENDOR_BODIES[prefix].match(text, start.end())
        if prefix == "1//" and start.start() and text[start.start() - 1].isalnum():
            continue
        if body and _vendor_evidence(prefix, body[0]):
            yield _secret_span(start.start(), body.end(), prefix + _SECRET_MARKER)


_QUOTED_SCALAR = r""""((?:[^"\\\r\n]++|\\.)*+)"?|'((?:[^'\\\r\n]++|\\.)*+)'?"""
_API_HEADER = re.compile(
    rf"""(?i)(?<![\w-])(?:-H)?(?:{_pattern("header", "api")}|"""
    rf"""(?P<scheme>{_pattern("header", "scheme")})(?=["']))"""
    rf"""(?:["']\s*+:\s*+(?=["'])|["']?[ \t]*+:[ \t]*+)"""
    rf"""(?:(?(scheme)[fb]?)(?:{_QUOTED_SCALAR})|([^\s"',;]+))"""
)
_API_HINTS = (
    "-key",
    *_names("header", "scheme"),
    *(name for name in _names("header", "api") if "-key" not in name),
)
_WEBHOOK = re.compile(
    r"""(?i)\bhttps?://(?:hooks\.slack\.com(?::443|:80)?/(?=services/[^/\s]+/[^/\s]+/)|"""
    r"""(?:canary\.|ptb\.)?discord(?:app)?\.com(?::443|:80)?/(?=api/(?:v[0-9]+/)?webhooks/[0-9]+/))"""
    r"""([^\s"'<>]+)"""
)
_ASSIGNED_VALUE = rf"""[ \t]*=[ \t]*(?:{_QUOTED_SCALAR}|([^\s"',;&)]+))"""
_ENV_VALUE = re.compile(
    rf"""(?i)(?<![\w-])(?P<name>(?:[a-z_]\w*_)?{_pattern("assignment", "environment")}"""
    rf"""|[a-z_]\w*_{_pattern("assignment", "environment-suffix")})""" + _ASSIGNED_VALUE
)
# A deferred ordinary password may itself contain a pasted assignment.
_PASSWORD_VALUE = re.compile(r"(?i)(?<![\w-])(?P<name>(?:[a-z_]\w*_)?password)" + _ASSIGNED_VALUE)
_PASSWORD_ELEMENT = re.compile(
    r"(?i)<password(?:\s[^<>]*+)?>"
    r"(?:<!\[CDATA\[((?:[^\]<]++|<(?!password\b)|\](?!\]>))*+)\]\]>|([^<]++))</password\s*>"
)
_COOKIE, _SET_COOKIE = _names("header", "pairs")
_CURL_SHORT_SWITCHES: Final = "aBfgGiIjJklLMnNOpqRsSvVZ"
_COOKIE_START = re.compile(
    rf"""(?<![\w-])(?:(?:-H)?(?P<header>(?i:(?P<set>{_SET_COOKIE})|{_COOKIE}))"""
    r"""(?P<dict>["'])?[ \t]*:"""
    rf"|(?P<curl>(?i:curl))(?=\s)|(?P<flag>-[{_CURL_SHORT_SWITCHES}]*+b"
    rf"|{_pattern('flag', 'cookie')}(?:=|(?=\s))))"
    r"""|(?P<continue>\\(?:\r?\n|["'\\&;|]))"""
    r"""|(?P<data>--data(?:-raw)?[ \t]+|-d[ \t]+)(?=["'])"""
    r"""|(?P<quote>["'])|(?P<end>[;\r\n|&])"""
)
_COOKIE_NAME = r"[\w!#$%&'*+.^`|~-]++"
_COOKIE_PAIR = re.compile(
    rf"""[ \t]*+(?P<name>{_COOKIE_NAME})[ \t]*+=[ \t]*+(?:{_QUOTED_SCALAR}|"""
    r"""(\[[^\]\r\n;]*+\][^\s;,"']*+)|"""
    rf"""((?:[^\s;,"']++|'(?=[^\s;,"}}])|,(?![ \t]*+{_COOKIE_NAME}[ \t]*+=(?!=)))*+))"""
)
_COOKIE_ARGUMENT = re.compile(r"""(?:[ \t]|\\(?:\r?\n|[ \t]))*+["']?""")
_COOKIE_DICT = re.compile(r"""(?i)\bcookies?["']?\s*+[:=]\s*+[\[{]""")
_COOKIE_FIELD = r"""(?:[^\s{}[\],:'"]++|"[^"\r\n]*+"|'[^'\r\n]*+')"""
_COOKIE_ITEM = re.compile(
    rf"""\s*+({_COOKIE_FIELD})\s*+:\s*+(?:{_QUOTED_SCALAR}|([^\s,{{}}\[\]'"]++))\s*+,?"""
)
_COOKIE_NEST = re.compile(rf"""\s*+(?:{_COOKIE_FIELD}\s*+:\s*+)?([\[{{}}\]])\s*+,?""")
_NEXT_SENTENCE = re.compile(r"(?<![ \t])[ \t]++[A-Z][a-z]++[,]?(?:[ \t]++\S+){0,24}[.!?](?=\s|$)")
_COOKIE_PART = re.compile(r"""(?!https?://)[^\s;,"']++(?=[ \t]*+;|$)""")
_COOKIE_NEXT = re.compile(
    r"[\t ]*[;,](?:\r?\n)?[\t ]*(?:(?i:secure|httponly|partitioned)[\t ]*;[\t ]*)*+"
)
_COOKIE_DATE = re.compile(
    r"(?i)(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun),[ \t]+\d{1,2}[ \t]+\w{3}[ \t]+\d{4}[ \t]+[\d:]+[ \t]+GMT"
)


# A pasted key can wrap at spaces as well as physical breaks. A new
# field separator stops the scan, so successive keys never share a tail.
_KEY_CONTINUATION = re.compile(
    r"""(?:\s++[a-zA-Z0-9_+/~-]++(?=\s|=))++={0,2}(?=["']?\s++(?i:(?:proxy-)?authorization):)"""
)
_OPAQUE_ARGUMENT = re.compile(r"""\s++["']?([^\s"',;:]{16,}+)""")
_SCHEME_PREFIX = re.compile(r"[\w!#$%&*+.^\x60|~-]++[ \t]++(?=\S)")
_SCHEME_VALUE = re.compile(r"""[ \t]+["']?([^\s"',;]+)""")


def _key_tail(text: str, at: int, path: tuple[int, int] | None = None) -> Iterator[_SecretSpan]:
    continuation = _KEY_CONTINUATION.match(text, at)
    if not continuation or (path and continuation.end() == path[1]):
        return
    # Keep the entire wrap unless it is known wording introducing the
    # header. A short final fragment can precede any other phrase, so
    # match whole words and never peel words off a longer run.
    if not re.fullmatch(
        r"\s++(?:Next[ \t]++steps[ \t]++for|along[ \t]++with[ \t]++the[ \t]++usual)",
        continuation[0],
    ):
        yield _secret_span(*continuation.span(), _SECRET_MARKER, contextual=True)


# A header line ends at a break that does not fold into the next line.
_FOLD = re.compile(rf"[{_BREAK_CHARS}][ \t]")
_LINE_END = re.compile(rf"[ \t]*+[{_BREAK_CHARS}]++")
# The gap before a token that starts a line of its own.
_OWN_LINE = re.compile(r"[ \t]*+[\r\n]++")
_NEXT_TOKEN = re.compile(r"\s++(\S++)")
# Some keys are written in capitals alone, so a name such as README cannot prove a path.
_CAPITALS = re.compile(r"[A-Z](?![a-z])")
_PATH_SENTENCE = re.compile(r"\s*+(?:$|[A-Z]?[a-z]++ [a-z]++(?=[\s.!?]|$))")
_SPACES = re.compile(r"\s*+")


def _path_line(
    text: str, header: re.Match[str], source_slice: Callable[[int, int], str] | None, *, split: bool
) -> tuple[int, int] | None:
    """A file path that starts its own line under a key, so not the rest of the key."""
    token = _NEXT_TOKEN.match(text, header.end())
    if token is None or not _WORD_PATH.fullmatch(token[1]) or _CAPITALS.search(token[1]):
        return None
    source = source_slice or (lambda a, b: text[a:b])
    gap = source(token.start(), token.start(1))
    # A review reads its own masked line again. A path the first reading took for a key is gone.
    if gap == " " and header[header.lastindex or 0] == _SECRET_MARKER:
        return token.span(1)
    # A command split into words has lost its line breaks. There a path has to end the command
    # or open a sentence, because a wrapped key can go on after a piece that looks like a path.
    if not _OWN_LINE.fullmatch(gap) and not (
        split and gap == " " and _PATH_SENTENCE.match(text, token.end())
    ):
        return None
    if (spaces := _SPACES.match(text, token.end())) and _FOLD.search(source(*spaces.span())):
        return None
    # A quote still open on the header's line holds the next line too.
    window = max(0, header.start() - 512)
    above = _MASK_PROSE_LINE_BREAK.split(source(window, header.start()))
    line = above[-1] + source(*header.span())
    if (window and len(above) == 1) or any(line.count(quote) % 2 for quote in "'\""):
        return None
    return token.span(1)


def _public_argument(
    argument: re.Match[str], start: int, source_slice: Callable[[int, int], str] | None
) -> bool:
    # Check the whole token, including any punctuation the scalar
    # recognizer stopped before. A suffix alone cannot prove a path.
    text = argument.string
    first, end = argument.start(1), argument.end()
    if (end < len(text) and not text[end].isspace()) or text[first - 1] in "'\"":
        return False
    # The header value can fold around the token or stay inside an open
    # quote. Admit it only where the header line visibly ends. A row
    # flattens breaks, so read the gaps from the original text.
    source = source_slice or (lambda a, b: text[a:b])
    window = max(0, start - 512)
    line = max((b.end() for b in _MASK_PROSE_LINE_BREAK.finditer(text, window, start)), default=0)
    following = len(text) if (spaces := _SPACES.match(text, end)) is None else spaces.end()
    if (
        line < window
        or any(source(line, first).count(q) % 2 for q in "'\"")
        or _FOLD.search(source(argument.start(), first))
        or (following < len(text) and not _LINE_END.fullmatch(source(end, following)))
    ):
        return False
    return bool(
        re.fullmatch(
            r"--[a-z]{2,12}(?:-[a-z]{2,12})++|"
            r"(?:(?:[a-z]{2,12}\.)++[a-z]{2,8})?/v[0-9]{1,2}(?:/[a-z]{2,12})++|"
            r"(?:[a-z]{2,12}/)++[A-Z]?[a-z]{2,12}(?:-[a-z]{2,12})*+\.[a-z]{2,5}",
            argument[1],
        )
    )


def _header_value(text: str, first: int, last: int) -> Iterator[_SecretSpan]:
    yield _secret_span(first, last, _SECRET_MARKER, contextual=True)
    # Keep the shorter echo known before compound values were recognized.
    if (prefix := re.match(r"""[^\s"',;]+""", text[first:last])) and prefix.end() < last - first:
        yield _secret_span(first, first + prefix.end(), _SECRET_MARKER, contextual=True)
    if text[first:last].lower() in _MASK_AUTH_SCHEMES and (
        value := _SCHEME_VALUE.match(text, last)
    ):
        yield _secret_span(*value.span(1), _SECRET_MARKER, contextual=True)


def _cookie_mappings(text: str) -> Iterator[_SecretSpan]:
    # A mapping cue within a quoted item must not start another walk
    # over the same suffix.
    at = 0
    for mapping in _COOKIE_DICT.finditer(text):
        if mapping.start() < at:
            continue
        at = mapping.end()
        jar = mapping[0].endswith("[")
        depth = 1
        while depth:
            if item := _COOKIE_ITEM.match(text, at):
                first, last = item.span(item.lastindex or 0)
                if first < last and (not jar or item[1].strip("'\"").lower() == "value"):
                    yield _secret_span(first, last, _SECRET_MARKER, contextual=True)
                at = item.end()
            elif nest := _COOKIE_NEST.match(text, at):
                depth += 1 if nest[1] in "[{" else -1
                at = nest.end()
            else:
                break


def _cookie_pairs(
    text: str,
    at: int,
    quote: str,
    set_cookie: bool,
    source_slice: Callable[[int, int], str] | None,
) -> Generator[_SecretSpan, None, int]:
    through = at
    attribute = False
    while pair := _COOKIE_PAIR.match(text, at):
        first, last = pair.span(pair.lastindex or 0)
        if pair.lastindex == 5:
            if (
                quote == "'"
                and (end := text.find(quote, first, last)) >= 0
                and text[end + 1 : end + 2] in ("&", "|", ")")
            ):
                last = end
            if text.endswith(",", first, last):
                last -= 1
        # A split command and a row can both flatten the newline
        # after a cut quote. Keep the following sentence outside it.
        if pair.lastindex in (2, 3) and last == pair.end():
            if source_slice:
                for gap in re.finditer(r"[ \t]", text[first:last]):
                    pos = first + gap.start()
                    if "\n" in source_slice(pos, pos + 1):
                        last = pos
                        break
            sentence = _NEXT_SENTENCE.search(text, first, last)
            if sentence:
                last = sentence.start()
        name = pair["name"].lower()
        if attribute and (
            name in {"path", "domain", "expires", "samesite"}
            or (name == "max-age" and text[first:last].removeprefix("-").isdecimal())
        ):
            if name == "expires" and (date := _COOKIE_DATE.match(text, first)):
                last = date.end()
        elif first < last:
            yield from _header_value(text, first, last)
        through = last if pair.lastindex == 5 else max(last, pair.end())
        if not quote and text.startswith("'", through):
            through += 1
        separator = _COOKIE_NEXT.match(text, through)
        # A comma may separate components of one value. Do not
        # treat a URL operand after curl as a continuation.
        if (
            separator
            and "," in separator[0]
            and not _COOKIE_PAIR.match(text, separator.end())
            and (part := _COOKIE_PART.match(text, separator.end()))
        ):
            yield _secret_span(*part.span(), _SECRET_MARKER, contextual=True)
            through = part.end()
            separator = _COOKIE_NEXT.match(text, through)
        if not separator:
            break
        attribute = bool(set_cookie and ";" in separator[0])
        at = separator.end()
    return through


def _cookies(
    text: str, source_slice: Callable[[int, int], str] | None = None
) -> Iterator[_SecretSpan]:
    yield from _cookie_mappings(text)
    curl = multiline = False
    quote = ""
    through = 0
    for start in _COOKIE_START.finditer(text):
        if start.start() < through or start["continue"]:
            continue
        if start["data"]:
            if curl and not quote:
                multiline = True
            continue
        if start["quote"]:
            if curl and (not quote or quote == start[0]):
                quote = "" if quote else start[0]
                if not quote:
                    multiline = False
            continue
        if start["curl"] or start["end"]:
            if not quote or (not multiline and start[0] in "\r\n"):
                curl = bool(start["curl"])
                quote = ""
            continue
        if start["flag"] and not curl:
            continue
        at = start.end()
        if (start["flag"] or start["dict"]) and (argument := _COOKIE_ARGUMENT.match(text, at)):
            at = argument.end()
            if curl and argument[0].endswith(("'", '"')):
                quote = argument[0][-1]
        through = yield from _cookie_pairs(text, at, quote, bool(start["set"]), source_slice)


def _webhooks(text: str) -> Iterator[_SecretSpan]:
    for link in _WEBHOOK.finditer(text):
        yield _secret_span(*link.span(1), _SECRET_MARKER, contextual=True)


def _decoded_requests(text: str) -> Iterator[_SecretSpan]:
    # Encoded punctuation can be far from a label. Recheck only that
    # grammar. Reading unrelated schemes again can turn an escaped API
    # key into a Basic cue that swallows the word after it.
    lower = text.lower()
    if "cookie" in lower or "curl" in lower:
        yield from _cookies(text)
    if "-----BEGIN " in text or "-----END " in text:
        yield from _armour(text)
    if "://" in text:
        yield from _webhooks(text)


_JOINED_PROGRAM = re.compile(rf"[&|;(]++{_alternatives(_MASK_KNOWN_PROGRAMS)}\Z")
_JOINED = re.compile(r"(?:%[0-9a-fA-F]{2}|&#?\w{1,8};)++")
_BEFORE_NAME = re.compile(r"(?:%[0-9a-fA-F]{2}|&#?\w{1,8};|[^\w%])++$")


def _before_program(text: str, first: int, last: int) -> int:
    """Where a value ends when a command is joined to it. Its login needs the program's name."""
    joined = _JOINED_PROGRAM.search(text, max(first, last - 32), last)
    return joined.start() if joined else last


def _before_next_cue(text: str, first: int, last: int) -> int:
    """Where a value ends when another cue is joined to it.

    That cue can owe a value of its own, so its name has to stay in view."""
    if name := _HEADER_NAME.search(text, first, last + 1):
        start = max(first, name.start() - 32)
        join = _BEFORE_NAME.search(text[start : name.start()])
        last = start + join.start() if join else name.start()
    if (joined := _JOINED.search(text, first, last)) and _SHORT_CUES.search(
        text[joined.end() : last].lower()
    ):
        return joined.start()
    return last


def _laid_out_matches(
    text: str, source_slice: Callable[[int, int], str] | None, *, split: bool
) -> Iterator[_SecretSpan]:
    """A header value behind a dash or on the folded line, read as one plain line would be."""
    flat, bare = _laid_flat(text, source_slice)
    found = (
        _secret_matches(
            flat,
            source_slice=source_slice or (lambda first, last: text[first:last]),
            # Reading the copy's own copy would go as deep as a run of header names is long.
            laid_out=False,
            split=split,
        )
        if flat != text
        else ()
    )
    for first, last in itertools.chain(((s.body_first, s.body_last) for s in found), bare):
        if (end := _before_next_cue(text, first, last)) > first:
            yield _secret_span(first, end, _SECRET_MARKER, contextual=True)


def _request_matches(
    text: str,
    source_slice: Callable[[int, int], str] | None = None,
    *,
    laid_out: bool = True,
    split: bool = False,
) -> Iterator[_SecretSpan]:
    lower = text.lower()
    if "headers={" in lower or "cookies={" in lower:
        for label in _MAPPING_LABEL.finditer(text):
            if len(label[1]) >= 16 and not _API_HEADER.match(text, label.start(1)):
                yield _secret_span(*label.span(1), _SECRET_MARKER, contextual=True)
        for accept in _ACCEPT.finditer(text):
            if not re.fullmatch("[a-zA-Z]{1,15}(?:/[a-zA-Z]{1,15})?", accept[1]):
                yield _secret_span(*accept.span(1), _SECRET_MARKER, contextual=True)
    if any(map(lower.__contains__, _API_HINTS)):
        for header in _each_header(_API_HEADER, text):
            group = header.lastindex or 0
            if (
                not header[group]
                or _code_scalar(header[group])
                or header[group].lower() in {"header", "required"}
                or (header[group] == "it" and text.startswith(" is", header.end()))
            ):
                continue
            first, last = header.span(group)
            if header["scheme"] and (scheme := _SCHEME_PREFIX.match(text, first, last)):
                first = scheme.end()
            if first < last:
                yield from _header_value(text, first, _before_program(text, first, last))
            if header["scheme"]:
                continue
            path = _path_line(text, header, source_slice, split=split)
            yield from _key_tail(text, header.end(), path)
            if path:
                continue
            argument = _OPAQUE_ARGUMENT.match(text, header.end())
            # The next line's header name is long too, and it can owe a value of its own.
            if (
                argument
                and not _HEADER_NAME.match(text, argument.start(1))
                and not _public_argument(argument, header.start(), source_slice)
            ):
                yield _secret_span(*argument.span(1), _SECRET_MARKER, contextual=True)
    if "://" in text:
        yield from _webhooks(text)
    if "<password" in lower:
        for element in _PASSWORD_ELEMENT.finditer(text):
            group = element.lastindex or 0
            if _code_scalar(element[group]):
                continue
            yield _secret_span(*element.span(group), _SECRET_MARKER, contextual=True)
    if "=" in text and any(hint in lower for hint in ("pass", "_auth", "_credentials", "_salt")):
        xml = "<" in text
        passwords = _PASSWORD_VALUE.finditer(text) if xml or r"\"" in text else ()
        for assignment in itertools.chain(_ENV_VALUE.finditer(text), passwords):
            name = assignment["name"].lower()
            value = assignment[assignment.lastindex or 0]
            # Ordinary password assignments already have a separate
            # admission policy. Cover XML attributes and escaped quotes here.
            if name.endswith("password") and not xml and r"\"" not in value:
                continue
            if _CODE_VALUE_RE.match(value) or value.lower() in {"yes", "no", "enabled", "disabled"}:
                continue
            if value.isdecimal() and (
                name in {"second_pass", "render_pass", "tests_pass", "no_auth", "use_auth"}
                or (
                    name == "pass"
                    and re.match(
                        r"(?i)[ \t]+(?:fail=|tests?\b)",
                        text[assignment.end() : assignment.end() + 16],
                    )
                )
            ):
                continue
            if assignment["name"].lower() != "first_pass":
                yield _secret_span(
                    *assignment.span(assignment.lastindex or 0), _SECRET_MARKER, contextual=True
                )
    if "cookie" in lower or ("curl" in lower and "=" in text):
        yield from _cookies(text, source_slice)
    # An earlier reading of a command leaves these out, so that hiding one keeps every word
    # the title hid beside it.
    if laid_out and ("cookie" in lower or any(map(lower.__contains__, _API_HINTS))):
        yield from _laid_out_matches(text, source_slice, split=split)


# Without a delimiter only a standalone scheme or netrc password
# can start a contextual body. Prefix searches above this gate still run.
_CONTEXT_WORDS = ("password", "bearer", *_names("scheme", "basic", "token"))


def _secret_matches(
    text: str,
    *,
    source_slice: Callable[[int, int], str] | None = None,
    prose: bool = False,
    pasted: list[_SecretSpan] | None = None,
    laid_out: bool = True,
    split: bool = False,
) -> list[_SecretSpan]:
    """Accepted full and masked-body spans, merged by `_write_marked`."""
    found: list[_SecretSpan] = []
    extra = found if pasted is None else pasted
    extra.extend(_file_matches(text, source_slice))
    extra.extend(_request_matches(text, source_slice, laid_out=laid_out, split=split))
    extra.extend(_vendor_matches(text))
    if _may_wrap_header(text) and _MASK_PROSE_LINE_BREAK.search(text):
        found.extend(
            _secret_span(
                header.start(),
                header.end(),
                text[header.start() : header.start("params")] + _SECRET_MARKER,
                contextual=True,
            )
            for header in _WRAPPED_PARAMS.finditer(text)
            # After a blank line or a scheme on its own line, even a quoted
            # assignment or a comma-separated list may be unrelated output.
            if (
                not header["both"]
                and (not header["after"] or _SINGLE_BREAK.fullmatch(header["after"].strip(" \t")))
            )
            or _NAMED_AUTH_PARAMETER.search(header["params"])
        )
        found.extend(
            _secret_span(first, last, _SECRET_MARKER, contextual=True)
            for first, last in _wrapped_values(text, source_slice)
        )
    for opener in _SECRET_OPENER_RE.finditer(text):
        nested = _OVERLAP_PREFIX_RE.match(text, opener.start())
        if nested is not None and (replacement := _mark_secret(nested)) is not None:
            found.append(_secret_span(nested.start(), nested.end(), replacement))
    # Independent streams retain a cue enclosing a prefix and non-prefix
    # credentials crossing another shape's cap. Restart rejected candidates as
    # before, while accepted unbounded spans are traversed only once per shape.
    if not any(map(text.__contains__, (":", "=", "%", "-", ","))) and not any(
        map(_credential_name_lower(text).__contains__, _CONTEXT_WORDS)
    ):
        return found
    for pattern in _OVERLAP_CONTEXT_RES:
        pos = 0
        while (match := pattern.search(text, pos)) is not None:
            marked = _mark_secret(match, source_slice=source_slice, prose=prose)
            end = match.end()
            if marked is not None:
                # The same wrapped header can match again as a Bearer cue,
                # a flattened row, or an already masked direction.
                if (
                    text[end - 1] == "."
                    and marked.endswith(_SECRET_MARKER)
                    and (
                        (match.lastgroup == "authorization" and len(match["authval"]) > 1)
                        or (
                            match.lastgroup == "cued"
                            and match["cueauth"]
                            and len(match["cuedvalue"] or "") > 1
                        )
                    )
                ):
                    source = match[0] if source_slice is None else source_slice(match.start(), end)
                    if _MASK_PROSE_LINE_BREAK.search(source) or source.endswith(
                        _SECRET_MARKER + "."
                    ):
                        marked += "."
                if (
                    match.lastgroup in {"authorization", "authencoded"}
                    and (pad := _BASIC_WRAPPED_PAD.match(text, end))
                    and _auth_scheme(match["authkind"] or match["encodedkind"]).strip("'\"")
                    == "basic"
                ):
                    # safe_text flattens a line break to a space before this scan.
                    gap = pad[1] if source_slice is None else source_slice(*pad.span(1))
                    if _MASK_PROSE_LINE_BREAK.search(gap):
                        end = pad.end()
                found.append(
                    _secret_span(match.start(), end, marked, contextual=match.lastgroup != "pem")
                )
            pos = (
                end
                if marked is not None and match.lastgroup not in _CAPPED_CONTEXT_NAMES
                else match.start() + 1
            )
    return found


def _short_hints(names: tuple[str, ...]) -> re.Pattern[str]:
    # Grouping literal hints by initial saves a Python call per spelling
    # on short rows. Longer logs still benefit from C substring searches.
    return re.compile(
        "|".join(
            re.escape(first) + _alternatives(name[1:] for name in group)
            for first, group in itertools.groupby(sorted(set(names)), key=lambda name: name[0])
        )
    )


_SHORT_OPENERS = _short_hints(_SECRET_HINTS)
_SHORT_CUES = _short_hints(_SECRET_CUE_HINTS)


def _needs_secret_scan(text: str) -> bool:
    if "headers={" in text.lower():
        return True
    scheme = text.find("://")
    if scheme != -1 and ("@" in text or ":" in text[scheme + 3 :]):
        return True
    if ":" in text and _BOT_TOKEN.search(text):
        return True
    if len(text) < _SECRET_MIN_CHARS:
        return False
    if len(text) <= 128:
        if _SHORT_OPENERS.search(text) or _SHORT_CUES.search(_credential_name_lower(text)):
            return True
    elif any(map(text.__contains__, _SECRET_HINTS)) or any(
        map(_credential_name_lower(text).__contains__, _SECRET_CUE_HINTS)
    ):
        return True
    if "%" not in text:
        return False
    decoded = _credential_name_lower(unquote(text))
    return any(map(decoded.__contains__, _SECRET_CUE_HINTS))


# One forward pass tracks curl until a command boundary. Starting a new search
# at every `curl` and scanning to a later `-u` would rescan long rejected lines.
_CURL_DOUBLE_BODY: Final = r'(?:[^"\\\r\n]|\\(?:[^\r\n]|(?=[\r\n]|$)))++'
_CURL_WORD_DELIMITERS: Final = r"\s\"';|&"
_CURL_UNQUOTED_END_RE: Final = re.compile(rf"[{_CURL_WORD_DELIMITERS}]")
_CURL_USER_RE: Final = re.compile(
    r"(?P<curl>(?<![\w.-])(?i:curl)(?=[ \t]))"
    r"|(?P<dotted_curl>(?<=\.)curl(?=[ \t]))"
    r"|(?P<continuation>\\\r?\n)"
    r"|(?P<end>[\r\n;|&])"
    r"|(?<![\w-])(?P<optionquote>(?:(?P<optiondouble>\")|')(?=--(?:proxy-)?user=|-u[^ \t]))?"
    rf"(?:-u[ \t]*|(?P<cluster>-[{_CURL_SHORT_SWITCHES}]+u)[ \t]+"
    r"|(?:--user|(?P<proxy>--proxy-user))(?:=|[ \t]+))"
    rf"(?(optionquote)(?P<quotedoptionval>(?(optiondouble){_CURL_DOUBLE_BODY}|[^'\r\n]+))"
    r"(?:(?P=optionquote)|(?=[\r\n]|$))|"
    r"(?P<userquote>(?P<userdouble>\")|')?(?P<userval>(?(userquote)"
    rf"(?(userdouble){_CURL_DOUBLE_BODY}|[^'\r\n]+)"
    rf"|[^{_CURL_WORD_DELIMITERS}]++(?:(?<=:){_AUTH_QUOTED_VALUE})?))"
    r"(?(userquote)(?:(?P=userquote)|(?=[\r\n]|$))))"
)


def _curl_text_example(
    value: str,
    first: int,
    *,
    unquoted: bool,
    markdown: bool,
    source_slice: Callable[[int, int], str] | None,
) -> bool:
    literal = value
    if unquoted:
        example, tick, after = value.partition("`")
        if tick and (not after or (markdown and after[0] in ",.)]")):
            value, literal = example, example + tick
    return value in _CURL_EXAMPLES and (
        source_slice is None or source_slice(first, first + len(literal)) == literal
    )


def _curl_password_is_reference(match: re.Match[str], password: str, *, full_login: bool) -> bool:
    if _CODE_VALUE_RE.match(password):
        return True
    if not _AUTH_PLACEHOLDER.fullmatch(password):
        return False
    # A longer quoted match can turn a formerly masked prefix into a placeholder.
    if not full_login:
        return True
    if match.group("optionquote"):
        return _CURL_UNQUOTED_END_RE.search(password) is None
    return not (match.group("userdouble") and '"' in password)


def _curl_secret_matches(
    text: str, *, source_slice: Callable[[int, int], str] | None = None
) -> list[_SecretSpan]:
    if "-" not in text or "curl" not in text.lower():
        return []
    found: list[_SecretSpan] = []
    curl = legacy_curl = literal_curl = markdown = False
    for match in _CURL_USER_RE.finditer(text):
        if match.group("dotted_curl"):
            legacy_curl = True
        elif command := match.group("curl"):
            # Older direct user flags also masked after `.curl` and URL tokens.
            # That evidence must survive without arming the newer proxy and cluster forms.
            legacy_curl |= command == "curl"
            token_start = match.start()
            while token_start and not text[token_start - 1].isspace():
                token_start -= 1
            if text.find("://", token_start, match.start()) != -1:
                continue
            curl = True
            literal_curl = source_slice is None or source_slice(*match.span()) == command
            markdown = text.startswith("`", token_start) and not text.startswith("``", token_start)
        elif match.group("continuation"):
            continue
        elif match.group("end"):
            curl = legacy_curl = literal_curl = markdown = False
        elif curl or legacy_curl:
            group = "quotedoptionval" if match.group("optionquote") else "userval"
            first, last = match.span(group)
            value = match.group(group)
            user, colon, password = value.partition(":")
            proxy = match.group("proxy") is not None
            cluster = match.group("cluster") is not None
            unquoted = group == "userval" and not match.group("userquote")
            if (
                not colon
                or (not curl and (proxy or cluster))
                or (
                    not proxy
                    and literal_curl
                    and _curl_text_example(
                        value,
                        first,
                        unquoted=unquoted,
                        markdown=markdown,
                        source_slice=source_slice,
                    )
                    and (
                        source_slice is None
                        or source_slice(match.start(), first) == text[match.start() : first]
                    )
                )
            ):
                continue
            quote = ""
            tail = ""
            if unquoted and password.startswith(("'", '"')):
                quote = password[0]
                password = password[1:]
                if password.endswith(quote):
                    tail = quote
                    password = password[:-1]
            full_login = bool(user) and legacy_curl and not proxy and not cluster
            if not proxy and _curl_password_is_reference(match, password, full_login=full_login):
                if full_login and quote:
                    # The old unquoted match covered the login even if the quoted value is code.
                    found.append(_secret_span(first, first + len(user) + 1, _SECRET_MARKER))
                continue
            # Prose can drop a closing option quote on its first pass. A later
            # pass must keep neighboring words after the already masked option.
            if (password == _SECRET_MARKER and not full_login) or (
                group == "quotedoptionval"
                and last == match.end()
                and (first_word := value.partition(" ")[0])
                and (
                    first_word == _SECRET_MARKER
                    or (not full_login and first_word.partition(":")[2] == _SECRET_MARKER)
                )
            ):
                continue
            # A bare login can carry the credential itself. Lowercase -u and --user also
            # masked the entire login before the password-only recognizers were added.
            head = "" if full_login or not password else user + colon + quote
            if full_login or not password:
                tail = ""
            found.append(
                _SecretSpan(first, last, head, tail, first + len(head), last - len(tail), True)
            )
    return found
