"""Authorization schemes, header values and wrapped sentences."""

from __future__ import annotations

import binascii
import re
from typing import TYPE_CHECKING
from urllib.parse import unquote

from .patterns import (
    _AUTH_CREDENTIAL_WORD,
    _AUTH_NAME,
    _AUTH_PARAMETER,
    _AUTH_PARAMS,
    _AUTH_PLACEHOLDER,
    _AUTH_QUOTED_VALUE,
    _AUTH_SPACE,
    _AUTH_TOKEN_SCHEMES,
    _AUTH_VALUE_END,
    _BASIC_BASE64,
    _BASIC_PROSE,
    _BASIC_TOKEN_END,
    _BEARER_TOKEN_PLACEHOLDER,
    _BREAK_CHARS,
    _CODE_VALUE_RE,
    _CREDENTIAL_LIKE_RE,
    _CUE_STRICT,
    _CURL_HEADER_FLAG,
    _CUT_MATCH_CHARS,
    _EXTRA_AUTH_RE,
    _HIDDEN_CHARS_RE,
    _INLINE_MARKUP_RE,
    _MASK_PROSE_LINE_BREAK,
    _OPENAI_GLUED_IDENTIFIER,
    _OPENROUTER_BODY,
    _ROLE_LOOKBACK_CHARS,
    _SECRET_ANCHORED,
    _SECRET_CHARACTER_EVIDENCE,
    _SECRET_DISTINCTIVE,
    _SECRET_KEEP,
    _SECRET_KEEP_TO_BODY,
    _SECRET_MARKER,
    _SECRET_UNAMBIGUOUS,
    _SECRET_VALUE_GROUP,
    _SERVICE_HEADERS,
    _STRUCTURAL_KEY_ROLES,
    _TOKEN_CHARS,
    _alternatives,
    _names,
    _pattern,
)
from .spans import (
    _secret_span,
    _write_marked,
)
from .view import (
    _CueView,
    _markup_spans,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


def _credential_name_lower(text: str) -> str:
    # Match IGNORECASE on ASCII letters. Lowercasing alone handles the Kelvin
    # sign but misses long s and both dotted and dotless I.
    if not text.isascii():
        text = text.replace("\u017f", "s").replace("\u0130", "i").replace("\u0131", "i")
    return text.lower()


def _auth_scheme(word: str, *, decode: bool = True) -> str:
    return _credential_name_lower(unquote(word) if decode else word)


def _has_non_ascii_letter(word: str) -> bool:
    return any(not ch.isascii() and ch.isalpha() for ch in unquote(word))


def _standalone_base64_is_secret(scheme: str, value: str) -> bool:
    if _BASIC_BASE64.fullmatch(value):
        return True
    # A short Basic login can look like a capitalized word. Require its separator
    # before hiding prose such as "Basic Settings" on the strength of that first letter.
    if (
        not re.fullmatch(r"(?i:basic)", scheme)
        or value.lower() in _BASIC_PROSE
        or not re.fullmatch(r"[A-Z](?=[^a-z]*[a-z])[a-z0-9+/]{7,}={0,2}", value)
    ):
        return False
    return _decodes_to_login(value)


def _decodes_to_login(value: str) -> bool:
    try:
        return b":" in binascii.a2b_base64(value + "=" * (-len(value) % 4))
    except binascii.Error:
        return False


def _explicit_basic_value_is_secret(value: str, *, at_end: bool) -> bool:
    # Quotes can arrive percent-encoded around the value, so strip again after decoding.
    value = unquote(value.strip("'\"")).strip("'\"")
    return (
        value.lower() not in _BASIC_PROSE
        and not _CODE_VALUE_RE.match(value)
        and not _AUTH_PLACEHOLDER.fullmatch(value)
        and (not value.isalpha() or at_end)
        and bool(re.fullmatch(r"[A-Za-z0-9+/=]+", value))
    )


def _auth_value_is_secret(
    value: str,
    *,
    cued: bool = False,
    basic: bool = False,
    bearer: bool = False,
    literal: bool = True,
) -> bool:
    value = value.strip("'\"")
    if bearer:
        return not _CODE_VALUE_RE.match(value) and not (
            _BEARER_TOKEN_PLACEHOLDER.fullmatch(value) and literal
        )
    return (
        not _CODE_VALUE_RE.match(value)
        and not _AUTH_PLACEHOLDER.fullmatch(value)
        and (
            cued
            or (basic and bool(_BASIC_BASE64.fullmatch(value)))
            or (
                not any(ch.isspace() for ch in value) and bool(_CREDENTIAL_LIKE_RE.fullmatch(value))
            )
        )
    )


def _structural_key_role_start(match: re.Match[str]) -> int | None:
    # The raw recognizer can start at `rt_key` in `so<wbr>rt_key`.
    # Read only the final role across transparent formatting; scanning the
    # whole prefix per candidate would reintroduce quadratic work.
    text = match.string
    at = match.end("cuename") - len("_key")
    role: list[str] = []
    longest = max(map(len, _STRUCTURAL_KEY_ROLES))
    markup: dict[int, int] | None = None
    while at and len(role) <= longest:
        if _HIDDEN_CHARS_RE.fullmatch(text, at - 1, at):
            at -= 1
            continue
        if text[at - 1] == ">":
            floor = max(0, at - _ROLE_LOOKBACK_CHARS)
            first = text.rfind("<", floor, at)
            if first >= 0 and _INLINE_MARKUP_RE.fullmatch(text, first, at):
                at = first
                continue
            if markup is None:
                markup = {
                    floor + last: floor + first for first, last in _markup_spans(text[floor:at])
                }
            first = markup.get(at, -1)
            if first >= 0:
                at = first
                continue
        ch = text[at - 1]
        if not ch.isascii() or not ch.isalnum():
            break
        role.append(ch)
        at -= 1
    return at if "".join(reversed(role)).lower() in _STRUCTURAL_KEY_ROLES else None


def _literal_bearer_value(
    value: str, first: int, source_slice: Callable[[int, int], str] | None
) -> bool:
    # Formatting removal can join fragments into an apparent example.
    if isinstance(source_slice, _CueView) and _BEARER_TOKEN_PLACEHOLDER.fullmatch(
        value.strip("'\"")
    ):
        raw = source_slice(first, first + len(value))
        if value[0] in "'\"" and value[-1] == value[0]:
            if not (raw.startswith(value[0]) and raw.endswith(value[0])):
                return False
            raw = raw[1:-1]
        return _BEARER_TOKEN_PLACEHOLDER.fullmatch(raw) is not None
    return source_slice is None or (
        _BEARER_TOKEN_PLACEHOLDER.fullmatch(value.strip("'\"")) is not None
        and source_slice(first, first + len(value)).strip("'\"") == value.strip("'\"")
    )


def _cued_value_is_secret(
    match: re.Match[str], source_slice: Callable[[int, int], str] | None, *, prose: bool
) -> bool:
    """Whether a `cued` candidate holds a credential, per the rules beside the shape."""
    quoted = match.group("cuedquoted")
    value = quoted if quoted is not None else match.group("cuedvalue") or ""
    if _CODE_VALUE_RE.match(value.strip()):
        return False
    if (
        not quoted
        and isinstance(source_slice, _CueView)
        and source_slice.escaped_delimiter(match.end())
        and source_slice.compound_operand(match.start("cuedvalue"), match.end())
    ):
        value += source_slice(match.end(), match.end() + 1)
    if match.group("cueauth") is not None:
        group = "cuedquoted" if quoted is not None else "cuedvalue"
        return _auth_value_is_secret(
            value,
            bearer=True,
            literal=_literal_bearer_value(value, match.start(group), source_slice),
        )
    if match.group("cueflag") is not None:
        return True
    if match.group("cuebearer") is not None:
        return len(value) >= 16 and bool(_CREDENTIAL_LIKE_RE.match(value))
    return _assignment_is_secret(match, value, quoted=quoted is not None, prose=prose)


def _assignment_is_secret(
    match: re.Match[str],
    value: str,
    *,
    quoted: bool,
    prose: bool = False,
    supplemental: bool = False,
) -> bool:
    raw_name = match.group("cuename") or ""
    name = _credential_name_lower(raw_name)
    bare_key = name.endswith("key") and not re.search(r"(?i:api_?key)$", raw_name)
    if bare_key and (
        # Short lookup fields already have a source-aware scalar pass.
        # Decoding a serialized document can turn one into a new assignment.
        (supplemental and quoted and match["cuesep"] == ":" and len(value) <= _CUT_MATCH_CHARS)
        or not name.endswith("_key")
        or (not raw_name.isupper() and _structural_key_role_start(match) is not None)
    ):
        return False
    if name.endswith("pwd") and value.startswith(("/", "~", ".")):
        # The shell's working directory, `PWD=/home/…`, not a password.
        return False
    if quoted:
        return True
    # Only the supplemental scan joins a short prefix through an
    # apostrophe. Sentence stops on a contraction add no value evidence.
    if (
        supplemental
        and match["cuesep"] == ":"
        and re.fullmatch(r"(?i:it's|we'(?:re|ve|ll|d)|i'(?:m|ve|ll|d))\.{1,3}", value)
    ):
        return False
    # Preserve the model's earlier mask even where spacing or markup keeps
    # the assignment out of the word scan. Only the page gains the exemption.
    strict_name = raw_name.lower() if prose else name
    if match.group("cuesep") == ":" or strict_name.endswith(_CUE_STRICT):
        # The scalar grammar already guarantees a non-space run. Avoid
        # rescanning 512 characters at every overlapping assignment.
        if not supplemental and match.end("cuedvalue") - match.start("cuedvalue") >= 16:
            return True
        return len(value) >= 3 and bool(_CREDENTIAL_LIKE_RE.match(value))
    return len(value) >= 3


def _mark_authorization(
    match: re.Match[str], source_slice: Callable[[int, int], str] | None
) -> str | None:
    first, last = match.span("authval")
    value = match["authval"]
    scheme = (
        source_slice.before_fold(*match.span("authkind")).replace("I\u0307", "\u0130")
        if isinstance(source_slice, _CueView)
        else match["authkind"]
    )
    non_ascii = match.re is _EXTRA_AUTH_RE and _has_non_ascii_letter(scheme)
    if match.re is _EXTRA_AUTH_RE and not (match["kindquote"] or non_ascii):
        return None
    prefix = match.string[match.start() : match.start("authkind")]
    # After a comma, a quoted name or argument distinguishes a header call
    # from prose such as "Without authorization, José cannot deploy."
    if non_ascii and "," in prefix and '"' not in prefix and "'" not in prefix:
        return None
    kind = _auth_scheme(match.group("authkind"))
    escaped_header = "\\" in prefix
    # Keep a bracket only if the older recognizer left it visible.
    if (
        kind == "basic"
        and not match.group("authquote")
        and (token := _BASIC_TOKEN_END.fullmatch(value))
        and (escaped_header or not _auth_value_is_secret(value))
    ):
        last = first + token.end(1)
        value = token[1]
    at_end = bool(_AUTH_VALUE_END.match(match.string, last)) or (
        len(value) > 1 and value[0] in "'\"" and value[-1] == value[0]
    )
    # A following URL leaves a curl header argument as explicit as a closing quote.
    basic_cued = at_end or (
        match.string[match.start("authspace")] == "\\"
        and (
            not escaped_header
            or _CURL_HEADER_FLAG.search(match.string, max(0, match.start() - 64), match.start())
            is not None
        )
    )
    secret = (
        non_ascii
        or (
            isinstance(source_slice, _CueView)
            and source_slice.escaped_delimiter(last)
            and not _CODE_VALUE_RE.match(value)
        )
        or _auth_value_is_secret(
            value,
            cued=bool(match.group("authparams")),
            basic=kind in _AUTH_TOKEN_SCHEMES and (kind != "basic" or basic_cued),
            bearer=kind == "bearer",
            literal=_literal_bearer_value(value, first, source_slice),
        )
        or (kind == "basic" and _explicit_basic_value_is_secret(value, at_end=basic_cued))
    )
    if non_ascii and re.fullmatch(r"[A-Za-z0-9+/=]+<[^<>]+>", value):
        last = first + value.index("<")
    if not secret:
        # A schemeless token followed by prose can occupy the scheme
        # slot. Mark that token, keeping the sentence after it.
        if (
            kind != "signature"
            and kind not in _AUTH_TOKEN_SCHEMES
            and _auth_value_is_secret(match.group("authkind"))
            and not _CODE_VALUE_RE.match(value.strip("'\""))
            and not _AUTH_PLACEHOLDER.fullmatch(value.strip("'\""))
        ):
            first, last = match.span("authkind")
        else:
            return None
    elif value.startswith(("'", '"')):
        first += 1
        if value[-1:] == value[:1] and len(value) > 1:
            last -= 1
    return match.string[match.start() : first] + _SECRET_MARKER + match.string[last : match.end()]


def _mark_secret(
    match: re.Match[str],
    *,
    source_slice: Callable[[int, int], str] | None = None,
    prose: bool = False,
) -> str | None:
    """The marked replacement, or None if admission rejects the candidate.

    None rather than the match text, because the caller has to tell the two
    apart: a rejected span must be re-entered one character in (see
    `_secret_matches`), and `re.sub` cannot express that.
    """
    name = match.lastgroup or ""
    body = match.group()
    unambiguous = _SECRET_UNAMBIGUOUS.get(name)
    anchored = name in _SECRET_ANCHORED and (unambiguous is None or len(body) < unambiguous)
    previous = match.string[match.start() - 1] if match.start() else ""
    if anchored and previous and previous in _TOKEN_CHARS:
        # Complete Google keys admit hyphens too; the other families retain
        # their existing hyphen boundary and glued-identifier safeguards.
        payload = body[_SECRET_KEEP[name] :]
        evidence = bool(_SECRET_CHARACTER_EVIDENCE.search(payload))
        if name == "openai":
            evidence = bool(_OPENROUTER_BODY.fullmatch(payload)) or (
                evidence and not _OPENAI_GLUED_IDENTIFIER.fullmatch(payload)
            )
        if (previous == "-" and name != "google") or not (name in _SECRET_DISTINCTIVE or evidence):
            return None
    if name == "cued":
        if not _cued_value_is_secret(match, source_slice, prose=prose):
            return None
        quoted = match.group("cuedquoted") is not None
        start = match.start("cuedquoted" if quoted else "cuedvalue") - match.start()
        return body[:start] + _SECRET_MARKER + (match.group("cueq") if quoted else "")
    value_group = _SECRET_VALUE_GROUP.get(name)
    if value_group is not None:
        first, last = match.span(value_group)
        if name == "authorization":
            return _mark_authorization(match, source_slice)
        if name == "authscheme":
            value = match.group(value_group)
            # A formatting-free view can reconstruct the documentation example from a credential.
            if value == "PowerShell" and match.group("schemeheader") is None:
                start = match.start("schemeword")
                source = (
                    match.string[start : last + 1]
                    if source_slice is None
                    else source_slice(start, last + 1)
                )
                if isinstance(source_slice, _CueView) and re.fullmatch(
                    r"(?i:token)%20PowerShell", source_slice(start, last)
                ):
                    return None
                if source == "Token PowerShell" or source.startswith(
                    ("Token PowerShell\r", "Token PowerShell\n")
                ):
                    return None
            if not (
                _AUTH_CREDENTIAL_WORD.fullmatch(value)
                or (
                    _AUTH_VALUE_END.match(match.string, last)
                    and _standalone_base64_is_secret(_auth_scheme(match.group("schemeword")), value)
                )
            ):
                return None
        elif name in {"authbare", "authencoded"}:
            value = match.group(value_group)
            kind = _auth_scheme(match.group("encodedkind") or "")
            quoted_kind = len(kind) >= 2 and kind[0] in "'\"" and kind[-1] == kind[0]
            if quoted_kind:
                kind = kind[1:-1]
            if (
                not _has_non_ascii_letter(match["encodedkind"] or "")
                and not (
                    quoted_kind
                    and not _AUTH_PLACEHOLDER.fullmatch(unquote(value))
                    and _auth_value_is_secret(value)
                )
                and not (
                    _explicit_basic_value_is_secret(
                        value, at_end=bool(_AUTH_VALUE_END.match(match.string, last))
                    )
                    if kind == "basic"
                    else _auth_value_is_secret(
                        value,
                        basic=kind in _AUTH_TOKEN_SCHEMES,
                        bearer=kind == "bearer",
                        literal=_literal_bearer_value(value, first, source_slice),
                    )
                )
            ):
                return None
        return body[: first - match.start()] + _SECRET_MARKER + body[last - match.start() :]
    from_body = _SECRET_KEEP_TO_BODY.get(name)
    if from_body is not None:
        return body[:-from_body] + _SECRET_MARKER
    return body[: _SECRET_KEEP.get(name, 0)] + _SECRET_MARKER


_HEADER_BREAK = rf"[ \t]*+[{_BREAK_CHARS}][ \t{_BREAK_CHARS}]*+"
_WRAPPED_PARAMS = re.compile(
    rf"{_AUTH_NAME}[ \t]*[:=](?:(?P<before>{_HEADER_BREAK})|[ \t]*)"
    rf"""(?P<quote>["']?)(?P<authparams>{_AUTH_PARAMS})(?P=quote)"""
    rf"(?(before)(?:[ \t]++|(?P<both>{_HEADER_BREAK}))|(?P<after>{_HEADER_BREAK}))"
    rf"(?P<params>{_AUTH_PARAMETER}(?:{_AUTH_SPACE}*,{_AUTH_SPACE}*{_AUTH_PARAMETER})*)"
)
_NAMED_AUTH_PARAMETER = re.compile(
    r"(?:^|,)[ \t]*(?i:username|realm|nonce|cnonce|nextnonce|uri|response|opaque|qop|nc|algorithm"
    r"|credential|signature)[ \t]*="
)
_SCHEME_WORD = r"[^\W\d_](?:[^\W\d_]|-)*"
_HEADER_SCHEME_WORD = re.compile(r"[\w!#$%&*+.^\x60|~-]+")
_WRAPPED_KIND = rf"""(?P<quote>["']?)(?P<kind>{_HEADER_SCHEME_WORD.pattern})(?P=quote)"""
# The word after the break may itself start another header.
_WRAPPED_VALUE = rf"(?=(?P<value>{_AUTH_QUOTED_VALUE}|[^\s,;)]+))"
_WRAPPED_START = re.compile(
    rf"{_AUTH_NAME}[ \t]*[:=]{_HEADER_BREAK}{_WRAPPED_KIND}[ \t]++{_WRAPPED_VALUE}"
)
_WRAPPED_SCHEME = re.compile(
    rf"{_AUTH_NAME}[ \t]*[:=][ \t]*+(?P<before>{_HEADER_BREAK})?"
    rf"{_WRAPPED_KIND}(?P<after>{_HEADER_BREAK}){_WRAPPED_VALUE}"
)
_SENTENCE_REST = re.compile(r"[ \t]+[^\W\d_]")
_LONE_WORD = re.compile(rf"[ \t]+[^\W\d_]++[ \t]*(?:$|[{_BREAK_CHARS}])")
_COUNTED_NOUN = re.compile(r"[ \t]+[0-9]+[ \t]+[^\W\d_]")
_NEXT_WORD = re.compile(r"[ \t]+(\S+)")
_INSTRUCTIONS = frozenset({"read", "check", "open", "use"})
_STATUS_WORDS = frozenset({"complete", "pending", "done", "ok", "fixed", "failed", "none"})


def _opens_sentence(header: re.Match[str], *, split: bool = False) -> bool:
    word = header["value"]
    # Rows used to flatten page breaks before looking for a value. Keep
    # their mask on a two-word fragment without punctuation. Split argv
    # cannot tell a page break from a newline.
    gap = header["after"]
    if (split or ("\n" not in gap and "\r" not in gap)) and _LONE_WORD.match(
        header.string, header.end("value")
    ):
        return False
    # A contraction such as "Don't" is one word. Keep the existing credential
    # floor even for a long lowercase word followed by prose.
    return (
        (word.isalpha() or word in ("Don't", "don't", "Don\u2019t", "don\u2019t"))
        and (word.islower() or (word[0].isupper() and (len(word) == 1 or word[1:].islower())))
        and not _auth_value_is_secret(word, basic=True)
        and (
            _SENTENCE_REST.match(header.string, header.end("value")) is not None
            or (
                word.lower() in _INSTRUCTIONS
                and _COUNTED_NOUN.match(header.string, header.end("value")) is not None
            )
        )
    )


def _prose_subject(scheme: str, value: str, following: str) -> bool:
    # A product name can have an internal capital, and a status update can
    # start with a date or a numbered item. Require words on both sides.
    if following.lower() == "encoding" and scheme.lower() in {"utf-8", "utf-16", "utf-32"}:
        return value.lower() in {"base16", "base32", "base64"}
    if not scheme.isalpha() or not following[:1].isalnum():
        return False
    report = scheme.lower() in _INSTRUCTIONS or scheme.lower() in _STATUS_WORDS
    if re.fullmatch(r"[0-9]+(?:-[0-9]+)*|(?:[A-Za-z]{3,}|[A-Z]{2})[0-9]+", value):
        return report
    return bool(
        re.fullmatch(r"[A-Z]?[a-z]+(?:[A-Z][a-z]{2,}|[A-Z]{2,})", value)
        and len(value) >= 5
        and (
            report
            or following.rstrip(":.,").lower()
            in {"tutorial", "users", "stores", "documentation", "released"}
        )
    )


def _unknown_scheme_value(value: str, scheme: str, following: str) -> bool:
    # Keep the long-token rule independent. A shorter token needs more
    # than a path separator or an ordinary count ("Check 2 files").
    if _AUTH_CREDENTIAL_WORD.fullmatch(value):
        return True
    if _prose_subject(scheme, value, following):
        return False
    bare = unquote(value.rstrip("."))
    return bool(
        re.fullmatch(r"[A-Za-z0-9+/_~-]{4,}={0,2}", bare)
        and (re.search(r"[0-9=]", bare) or re.search(r"[a-z][A-Z]", bare))
    )


def _unknown_scheme_argument(words: list[str], index: int) -> bool:
    value = words[index + 1].rstrip(",;)").strip("'\"")
    following = words[index + 2] if index + 2 < len(words) and value == words[index + 1] else ""
    # Keep the original length check. A period can be part of a long token.
    return _unknown_scheme_value(value, words[index], following) or _unknown_scheme_value(
        value.rstrip(".").strip("'\""), words[index], following
    )


def _wrapped_value_is_secret(
    header: re.Match[str], source_slice: Callable[[int, int], str] | None, *, split: bool = False
) -> bool:
    kind = _auth_scheme(header["kind"]).strip("'\"")
    value = header["value"]
    if (
        isinstance(source_slice, _CueView)
        and source_slice.escaped_delimiter(header.end("value"))
        and source_slice.compound_operand(*header.span("value"))
    ):
        value += source_slice(header.end("value"), header.end("value") + 1)
    bare = value.strip("'\"")
    after = header.re is _WRAPPED_SCHEME
    scheme = (
        source_slice.before_fold(*header.span("kind")).replace("I\u0307", "\u0130")
        if isinstance(source_slice, _CueView)
        else header["kind"]
    )
    if _has_non_ascii_letter(scheme):
        return not after or not _opens_sentence(header, split=split)
    if after and not header["before"] and _AUTH_CREDENTIAL_WORD.fullmatch(bare):
        return True
    if kind not in _AUTH_TOKEN_SCHEMES and kind != "bearer":
        # _WRAPPED_PARAMS owns parameter lists. A status report after a
        # three-line header can look like a long token with padding.
        if kind in ("digest", "aws4-hmac-sha256") and "=" in bare.rstrip("="):
            return False
        next_word = _NEXT_WORD.match(header.string, header.end("value"))
        following = next_word[1] if next_word and not header["quote"] and bare == value else ""
        return _unknown_scheme_value(bare, header["kind"], following) or bool(
            header["quote"] and _auth_value_is_secret(value)
        )
    at_end = bool(_AUTH_VALUE_END.match(header.string, header.end("value")))
    if kind == "basic":
        # A decoded login supplies the evidence even before more prose.
        # Mixed case alone would hide "Basic JavaScript tutorial".
        decoded = unquote(bare.rstrip("."))
        if re.fullmatch(r"[A-Za-z0-9+/]{4,}={0,2}", decoded) and _decodes_to_login(decoded):
            return True
        if after and not header["quote"] and "%" not in header["kind"]:
            return bool(_BASIC_BASE64.fullmatch(decoded)) and (at_end or not decoded.isalpha())
        if _explicit_basic_value_is_secret(value, at_end=at_end):
            return True
    return _auth_value_is_secret(
        value,
        bearer=kind == "bearer",
        basic=kind in _AUTH_TOKEN_SCHEMES and (kind != "basic" or at_end),
        literal=_literal_bearer_value(value, header.start("value"), source_slice),
    )


_AUTH_LITERAL = re.compile(_names("header", "scheme")[0], re.IGNORECASE)


# A header whose value a dash or a line break keeps from the readings below it.
_LAID_OUT = re.compile(
    rf"""(?i)(?<![\w-])(?:-H|(?P<dash>--?))?(?:(?P<pairs>{_pattern("header", "pairs")})"""
    rf"""|(?P<scheme>{_pattern("header", "scheme")})|{_pattern("header", "api")})["']?[ \t]*+:"""
    rf"""(?P<gap>[ \t]*+(?:(?:\r\n|[{_BREAK_CHARS}])[ \t]*+)?)"""
    rf"""(?P<value>[^\s"',;]++)?(?P<rest>[ \t]++[^\W\d_])?"""
)
_HEADER_NAME = re.compile(
    rf"""(?i)(?:-H|--?)?{_pattern("header", "scheme", "pairs", "api")}["']?[ \t]*+:"""
)
_SERVICE_VALUE = re.compile(rf"(?i){_alternatives(_SERVICE_HEADERS)}[\"']?\s*+:")
_NAME_AT_END = re.compile(
    rf"""(?i)(?<![\w-])(?:-H|--?)?{_pattern("header", "scheme", "pairs", "api")}"""
    r""":?(?:[ \t]++[^\W\d_])?\Z"""
)
# What a line under a header name says when it is not the value.
_LINE_OPENER = re.compile(
    r"""[\w.-]+["']?:$|(?:[*+\u2022-]|[0-9]{1,3}[.)])$|\w+://|[a-zA-Z_]\w*=[^=]"""
)
_WORD = r"(?:[A-Z]?[a-z]++|[A-Z]++)"
_WORDS = rf"{_WORD}(?:['\u2019._-]{_WORD})*+"
_PLAIN_VALUE = re.compile(
    rf"(?:{_WORDS}|[a-z]{{2,}}(?:[A-Z][a-z]{{2,}})+|v?[0-9]{{1,4}}(?:[.:/-][0-9]{{1,4}})*)[.!?)]*"
)
_COUNTED_WORD = re.compile(
    r"(?:[A-Za-z]{2,}-?[0-9]{1,3}|[A-Z][a-z]+[A-Z][a-z]+|v[0-9]{1,2}(?:/[a-z]{2,})+)[.!?)]*"
)
_WHOLE_WORDS = re.compile(_WORDS)
# Whole words between slashes: two slashes, or one and a file extension.
_WORD_PATH = re.compile(
    rf"(?=[^/]*+/[^/]*+(?:/|\.[a-z]{{1,5}}$))"
    rf"/?(?:{_WORDS}|v[0-9]{{1,2}})(?:/(?:{_WORDS}|v[0-9]{{1,2}}))*+/?"
)
# In a command split into words the quotes are gone. A file to search is not a header's value,
# an escape can spell a scheme, and a joined separator can start another command.
_SPLIT_VALUE = re.compile(r"(?![\w./~-]*\.[a-z]{1,5}$)[A-Za-z0-9_+/=.~-]+")
_COOKIE_VALUE = re.compile(r"[\w!#$%&'*+.^\x60|~-]++=(?!=)(.*)")


def _each_header(pattern: re.Pattern[str], text: str) -> Iterator[re.Match[str]]:
    """Every header, and the one whose name the value before it ran into."""
    at = 0
    while header := pattern.search(text, at):
        yield header
        at = header.end()
        # A name is short, so a long value is not read again.
        if name := _NAME_AT_END.search(text, max(header.start() + 1, at - 64), at):
            at = name.start()


def _reads_as_value(header: re.Match[str], gap: str) -> bool:
    """Whether the word after a header is its value and not the start of a line of its own."""
    value = header["value"] or ""
    folded = _MASK_PROSE_LINE_BREAK.search(gap) is not None
    if folded and header["pairs"]:
        if (pair := _COOKIE_VALUE.match(value)) is None:
            return False
        value = pair[1]
        if value and gap[-1] in " \t":
            return True
    elif (
        not value
        or _LINE_OPENER.match(value)
        or _CODE_VALUE_RE.match(value)
        or _AUTH_PLACEHOLDER.fullmatch(value)
    ):
        return False
    if folded and _WORD_PATH.fullmatch(value):
        return False
    if folded and gap[-1] not in " \t":
        # Without an indent the next line is a new one, so ask for more.
        return _WHOLE_WORDS.fullmatch(value) is None and (
            len(value) >= 16 or (len(value) >= 12 and value.isalnum() and not value.isalpha())
        )
    if len(value) >= 16 or not (
        _PLAIN_VALUE.fullmatch(value) or (header["rest"] and _COUNTED_WORD.fullmatch(value))
    ):
        return True
    return not (folded or header["scheme"] or header["rest"])


def _laid_flat(
    text: str, source_slice: Callable[[int, int], str] | None = None
) -> tuple[str, list[tuple[int, int]]]:
    """The text with a header's dashes and the break before its value as spaces, and the
    authorization values that stand alone there.

    The length stays the same, so a match is at the same place in the source."""
    parts: list[str] = []
    bare: list[tuple[int, int]] = []
    at = 0
    for header in _each_header(_LAID_OUT, text):
        first, last = header.span("gap")
        gap = source_slice(first, last) if source_slice else header["gap"]
        if not (header["dash"] or _MASK_PROSE_LINE_BREAK.search(gap)):
            continue
        value = _reads_as_value(header, gap)
        if header["dash"] and (value or header["scheme"] or header["pairs"]):
            parts.extend((text[at : header.start("dash")], " " * len(header["dash"])))
            at = header.end("dash")
        if value and _MASK_PROSE_LINE_BREAK.search(header["gap"]):
            parts.extend((text[at:first], " " * (last - first)))
            at = last
        # With a setting after it, the grammar takes a bare value for the name of a scheme.
        if value and header["scheme"]:
            bare.append(header.span("value"))
    return ("".join((*parts, text[at:])) if parts else text), bare


def _bare_authorization(text: str) -> Iterator[tuple[int, int]]:
    """An authorization value with no scheme, in a command already split into words."""
    for header in _each_header(_LAID_OUT, text):
        if (
            header["scheme"]
            and _SPLIT_VALUE.fullmatch(header["value"] or "")
            and _reads_as_value(header, header["gap"])
        ):
            yield header.span("value")


def _may_wrap_header(text: str) -> bool:
    # C1-heavy logs have breaks everywhere. Both forms of I fold in the
    # grammar, but a z must survive in this particular view.
    return ("z" in text or "Z" in text) and _AUTH_LITERAL.search(text) is not None


def _wrapped_values(
    text: str, source_slice: Callable[[int, int], str] | None = None
) -> Iterator[tuple[int, int]]:
    if not _may_wrap_header(text):
        return
    for pattern in (_WRAPPED_START, _WRAPPED_SCHEME):
        for header in pattern.finditer(text):
            if _wrapped_value_is_secret(header, source_slice):
                first, last = header.span("value")
                yield first, last - int(header["value"].endswith(".") and last > first + 1)


def protect_header_sentence(text: str) -> str:
    """Keep a new sentence distinct from a value when the row loses the line break."""
    if not _may_wrap_header(text) or not _MASK_PROSE_LINE_BREAK.search(text):
        return text
    # On a second pass the flattened row looks like a same-line credential.
    # Mask the unfinished scheme so the next sentence keeps its first word.
    spans = [
        _secret_span(*header.span("kind"), _SECRET_MARKER)
        for header in _WRAPPED_SCHEME.finditer(text)
        if _has_non_ascii_letter(header["kind"]) and _opens_sentence(header)
    ]
    return _write_marked(text, spans) if spans else text
