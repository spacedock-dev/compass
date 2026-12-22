"""File, vendor, request and curl credential recognizers."""

from __future__ import annotations

import itertools
import re
from typing import TYPE_CHECKING, Final
from urllib.parse import unquote

from .flags import _CURL_EXAMPLES
from .headers import (
    _NAMED_AUTH_PARAMETER,
    _WRAPPED_PARAMS,
    _auth_scheme,
    _credential_name_lower,
    _decodes_to_login,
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
from .spans import (
    _secret_span,
    _SecretSpan,
)
from .view import _SINGLE_BREAK

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


# The command and row views can have spaces where the file had line breaks.
# With metadata, even a long word in a Comment can look like body text.
# Stop at the next armour boundary so unfinished blocks never rescan a suffix.
_ARMOUR_GAP = r"(?:[ \t\r\n]|\\[rn]){0,40}+"
_ARMOUR_HEADER = r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----"
_ARMOUR_END = r"-----END (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----"
_ARMOUR_METADATA = r"(?:Version|Comment|Proc-Type|DEK-Info):"
_ARMOUR = re.compile(
    _ARMOUR_HEADER
    + rf"(?:{_ARMOUR_GAP}{_ARMOUR_METADATA}(?:[^-]++|-(?!----(?:BEGIN|END) ))++{_ARMOUR_END}"
    + rf"|(?:{_ARMOUR_GAP}{_ARMOUR_METADATA}"
    + r"(?:[^-\r\n\\]++|-(?!----(?:BEGIN|END) ))*+(?:\r?\n|\\n))*+"
    + rf"(?:{_ARMOUR_GAP}[A-Za-z0-9+/=]{{16,}}+)++"
    + rf"(?:{_ARMOUR_GAP}[A-Za-z0-9+/=]{{1,15}}(?={_ARMOUR_GAP}-----END))?"
    + rf"(?:{_ARMOUR_GAP}{_ARMOUR_END})?)",
    re.DOTALL,
)
_AWS_FIELDS = _names("assignment", "aws")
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


def _file_matches(text: str) -> Iterator[_SecretSpan]:
    if "-----BEGIN " in text:
        for block in _ARMOUR.finditer(text):
            yield _secret_span(*block.span(), block[0][:11] + _SECRET_MARKER)
    if "=" not in text and ":" not in text:
        return
    if "key" in text.lower() or "auth" in text:
        for field in _CLOUD_FIELD.finditer(text):
            if field["field"] in _LOGIN_FIELDS and not _login_scalar(field["scalar"]):
                continue
            if _code_scalar(field["scalar"]) or (
                field["scalar"] == "see" and text.startswith(" docs", field.end())
            ):
                continue
            yield _secret_span(*field.span("scalar"), _SECRET_MARKER, contextual=True)
            if continuation := _KEY_CONTINUATION.match(text, field.end()):
                yield _secret_span(*continuation.span(), _SECRET_MARKER, contextual=True)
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
            if name in _AWS_FIELDS and not re.fullmatch(r"[A-Za-z0-9/+=]{40}", body[0]):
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


_API_HEADER = re.compile(
    rf"""(?i)(?<![\w-])(?:-H)?{_pattern("header", "api")}[ \t]*:[ \t]*["']?([^\s"',;]+)"""
)
_WEBHOOK = re.compile(
    r"""(?i)\bhttps?://(?:hooks\.slack\.com/(?=services/[^/\s]+/[^/\s]+/)|"""
    r"""(?:canary\.|ptb\.)?discord(?:app)?\.com/(?=api/(?:v[0-9]+/)?webhooks/[0-9]+/))"""
    r"""([^\s"'<>]+)"""
)
_ENV_VALUE = re.compile(
    rf"""(?i)(?<![\w-])(?P<name>(?:[a-z_]\w*_)?{_pattern("assignment", "environment")}"""
    rf"""|[a-z_]\w*_{_pattern("assignment", "environment-suffix")})"""
    r"""[ \t]*=[ \t]*(?:"([^"\r\n]+)|'([^'\r\n]+)|([^\s"',;&)]+))"""
)
_PASSWORD_ELEMENT = re.compile(r"(?i)<password\s*>([^<]++)</password\s*>")
_COOKIE, _SET_COOKIE = _names("header", "pairs")
_COOKIE_START = re.compile(
    rf"(?<![\w-])(?:(?:-H)?(?P<header>(?i:(?P<set>{_SET_COOKIE})|{_COOKIE}))[ \t]*:"
    rf"|(?P<curl>(?i:curl))(?=\s)|(?P<flag>-b|{_pattern('flag', 'cookie')}(?:=|(?=\s))))"
    r"|(?P<end>[;\r\n|&])"
)
_COOKIE_PAIR = re.compile(
    r"""[ \t]*(?P<name>[\w.-]+)[ \t]*=[ \t]*(?:"([^"\r\n]*)"|'([^'\r\n]*)'|([^\s;,'"]+))"""
)
_COOKIE_NEXT = re.compile(r"[\t ]*[;,][\t ]*(?:(?i:secure|httponly|partitioned)[\t ]*;[\t ]*)*+")
_COOKIE_DATE = re.compile(
    r"(?i)(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun),[ \t]+\d{1,2}[ \t]+\w{3}[ \t]+\d{4}[ \t]+[\d:]+[ \t]+GMT"
)


# A pasted key can wrap at spaces as well as physical breaks. A new
# field separator stops the scan, so successive keys never share a tail.
_KEY_CONTINUATION = re.compile(
    r"(?:\s++[a-zA-Z0-9_+/~-]++(?=\s))++(?=\s++(?i:(?:proxy-)?authorization):)"
)
_OPAQUE_ARGUMENT = re.compile(r"""\s++["']?([^\s"',;:]{16,}+)""")
_SCHEME_VALUE = re.compile(r"""[ \t]+["']?([^\s"',;]+)""")


def _header_value(text: str, first: int, last: int) -> Iterator[_SecretSpan]:
    yield _secret_span(first, last, _SECRET_MARKER, contextual=True)
    if text[first:last].lower() in _MASK_AUTH_SCHEMES and (
        value := _SCHEME_VALUE.match(text, last)
    ):
        yield _secret_span(*value.span(1), _SECRET_MARKER, contextual=True)


def _cookies(text: str) -> Iterator[_SecretSpan]:
    if "cookie" not in text.lower() and "-b" not in text:
        return
    curl = False
    through = 0
    for start in _COOKIE_START.finditer(text):
        if start.start() < through:
            continue
        if start["curl"] or start["end"]:
            curl = bool(start["curl"])
            continue
        if start["flag"] and not curl:
            continue
        at = start.end()
        if start["flag"]:
            while at < len(text) and text[at] in " \t":
                at += 1
            if text.startswith(("'", '"'), at):
                at += 1
        attribute = False
        while pair := _COOKIE_PAIR.match(text, at):
            first, last = pair.span(pair.lastindex or 0)
            name = pair["name"].lower()
            if attribute and name in {"path", "domain", "expires", "samesite"}:
                if name == "expires" and (date := _COOKIE_DATE.match(text, first)):
                    last = date.end()
            elif first < last:
                yield from _header_value(text, first, last)
            through = max(last, pair.end())
            separator = _COOKIE_NEXT.match(text, through)
            if not separator:
                break
            attribute = bool(start["set"] and ";" in separator[0])
            at = separator.end()


def _request_matches(text: str) -> Iterator[_SecretSpan]:
    lower = text.lower()
    if "-key" in lower:
        for header in _API_HEADER.finditer(text):
            if (
                _code_scalar(header[1])
                or header[1].lower() in {"header", "required"}
                or (header[1] == "it" and text.startswith(" is", header.end()))
            ):
                continue
            yield from _header_value(text, *header.span(1))
            if continuation := _KEY_CONTINUATION.match(text, header.end()):
                yield _secret_span(*continuation.span(), _SECRET_MARKER, contextual=True)
            if argument := _OPAQUE_ARGUMENT.match(text, header.end()):
                yield _secret_span(*argument.span(1), _SECRET_MARKER, contextual=True)
    if "://" in text:
        for link in _WEBHOOK.finditer(text):
            yield _secret_span(*link.span(1), _SECRET_MARKER, contextual=True)
    if "<password" in lower:
        for element in _PASSWORD_ELEMENT.finditer(text):
            if _code_scalar(element[1]):
                continue
            yield _secret_span(*element.span(1), _SECRET_MARKER, contextual=True)
    if "=" in text and any(hint in lower for hint in ("pass", "_auth", "_credentials", "_salt")):
        for assignment in _ENV_VALUE.finditer(text):
            name = assignment["name"].lower()
            value = assignment[assignment.lastindex or 0]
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
    if "=" in text:
        yield from _cookies(text)


# Without a delimiter only a standalone scheme or netrc password
# can start a contextual body. Prefix searches above this gate still run.
_CONTEXT_WORDS = ("password", "bearer", *_names("scheme", "basic", "token"))


def _secret_matches(
    text: str,
    *,
    source_slice: Callable[[int, int], str] | None = None,
    prose: bool = False,
    pasted: list[_SecretSpan] | None = None,
) -> list[_SecretSpan]:
    """Accepted full and masked-body spans, merged by `_write_marked`."""
    found: list[_SecretSpan] = []
    extra = found if pasted is None else pasted
    extra.extend(_file_matches(text))
    extra.extend(_request_matches(text))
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
_CURL_SHORT_SWITCHES: Final = "aBfgGiIjJklLMnNOpqRsSvVZ"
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
