"""Find the links in a text and the one host each names, or say it cannot be known."""

from __future__ import annotations

import heapq
import ipaddress
import itertools
import re
import string
import unicodedata
from bisect import bisect_left
from functools import lru_cache
from typing import TYPE_CHECKING, Final, NamedTuple
from urllib.parse import urlsplit

from .redaction import rows

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


# A host label as both parsers read it alike. The CLI parses a base URL with
# the WHATWG parser and this build with `urlsplit`, and the two differ on a
# backslash (WHATWG reads it as `/`), on tabs and newlines (stripped
# anywhere), on percent-escapes and non-ASCII (decoded and mapped to another
# host), and on a numeric last label (read as an IPv4 address). Measured on
# Claude Code 2.1.287 (consent F1, ui5): `http://127.0.0.1:4597\@127.0.0.1:4598`
# sent every request to 4597 where `urlsplit` reads 4598. So a URL is named only
# when nothing in it is read differently, and anything else is unnamed.
_HOST_LABEL = re.compile(r"[a-z0-9_-]+")
_NUMERIC_HOST_LABEL = re.compile(r"[0-9]+|0[xX][0-9a-fA-F]*")


def plain_url_host(hostname: str, *, bracketed: bool) -> str | None:
    """The host as both parsers name it, or refused where they could differ."""
    if bracketed:
        try:
            return f"[{ipaddress.IPv6Address(hostname).compressed}]"
        except ValueError:
            return None
    labels = hostname.split(".")
    if not all(_HOST_LABEL.fullmatch(label) for label in labels):
        return None
    if _NUMERIC_HOST_LABEL.fullmatch(labels[-1]):
        # WHATWG reads any host ending in a number as an IPv4 address, in
        # forms `ipaddress` refuses (`127.1`, `0x7f.1`, `010.0.0.1`), so only
        # the one canonical dotted quad, which alone `ipaddress` takes, is a
        # name both give.
        try:
            ipaddress.IPv4Address(hostname)
        except ValueError:
            return None
    return hostname


# The link starts the board has always masked. An ASCII boundary admits links after Markdown
# emphasis and adjacent non-ASCII prose. Leading dashes stay outside the authority.
_OPAQUE_SCHEMES: Final = ("mailto", "data", "tel", "urn", "javascript", "blob", "magnet", "slack")
_OPAQUE: Final = "|".join(_OPAQUE_SCHEMES)
_ASCII_HOST: Final = r"""(?:[a-z0-9-]{1,63}\.){1,127}(?:xn--[a-z0-9-]{1,59}|[a-z]{2,63})
                       |localhost|(?:[0-9]{1,3}\.){3}[0-9]{1,3}"""
_URL_START = re.compile(
    rf"""(?ix)
    (?<!(?-i:[A-Za-z0-9.-]))(?P<dash>-*+)(?:
        [a-z][a-z0-9+.-]*:[/\\]+|[/\\]{{2}}|(?:{_OPAQUE}):
        |(?P<domain>{_ASCII_HOST}
                       |[a-z0-9]+[^\W\x00-\x7f][\w.-]*\.[a-z]{{2,63}})
            (?::[0-9]{{1,5}})?(?=[/?#:])
        |www\.
    )
    """
)
# Searched directly, `_URL_START` restarts three branches inside one run: a scheme after each
# `+`, a host whose ASCII head is glued to non-ASCII text after each such letter, and dotted
# labels after each letter IGNORECASE folds to ASCII (the long s, the Kelvin sign and the
# dotted and dotless i). 250 KB of `aä` took 90 seconds, and of 63-letter long-s labels 105.
# `_KnownLinks` finds the same offsets in linear time from these and matches `_URL_START` only
# at the earliest, which picks the branch as a search would.
_URL_START_REST = re.compile(
    rf"""(?ix)
    (?<!(?-i:[A-Za-z0-9.-]))-*+(?:
        [/\\]{{2}}|(?:{_OPAQUE}):|(?:localhost|(?:[0-9]{{1,3}}\.){{3}}[0-9]{{1,3}})
        (?::[0-9]{{1,5}})?(?=[/?#:])|www\.
    )
    """
)
_SCHEME_RUN = re.compile(r"(?i)(?<![a-z0-9+.-])[a-z0-9+.-]++:[/\\]")
_SCHEME_TAIL = re.compile(r"(?i)[a-z0-9+.-]*+:[/\\]")
_SCHEME_HEAD = re.compile(r"(?ix)(?<!(?-i:[A-Za-z0-9.-]))-*+[a-z]")
_GLUED_HEAD = re.compile(r"(?ix)(?<!(?-i:[A-Za-z0-9.-]))-*+[a-z0-9]+?[^\W\x00-\x7f]")
_NOT_HOST_CHAR = re.compile(r"[^\w.-]")
_DOTTED_RUN = re.compile(r"(?i)(?<![a-z0-9.-])[a-z0-9.-]++(?=[/?#:])")
_DOTTED_TAIL = re.compile(r"(?i)[a-z0-9.-]*+(?=[/?#:])")
_DOTTED_TOP_LEVEL = re.compile(r"(?i)xn--[a-z0-9-]{1,59}|[a-z]{2,63}")
_NOT_ASCII = re.compile(r"[^\x00-\x7f]")
_BOUNDARY_CHARS: Final = frozenset(string.ascii_letters + string.digits + ".-")
_TOP_LEVEL_LETTERS = re.compile(r"(?i)[a-z]{2,63}")

# Forms the board masks only where `_URL_START` finds no link before the token ends, so each
# reveals nothing that matcher hid. Every unbounded repetition is possessive and starts only
# where its own run cannot continue, which keeps a scan linear.
#
# Label separators: UTS 46, which WHATWG applies to a host, reads the ideographic,
# full-width and half-width full stops as dots and `urlsplit` does not, so a host spelt with
# one is masked and never named.
_LINK_DOTS: Final = ".\u3002\uff0e\uff61"
# Opaque schemes past the earlier list: `webcal:` and the `web+name:` schemes HTML lets a page
# register.
_ADDED_OPAQUE_SCHEMES: Final = (*_OPAQUE_SCHEMES, "webcal")
_ADDED_OPAQUE: Final = "|".join(_ADDED_OPAQUE_SCHEMES) + r"|web\+[a-z]+"
# Invisible characters that can sit between a host and its path: the zero-width space and
# the other format characters, several of which UTS 46 drops from a host.
_ZERO_WIDTH: Final = r"\u00ad\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u206f\ufeff"
# UTS 46 maps the full-width solidus to `/`, which ends a host.
_FULL_WIDTH_SOLIDUS: Final = "\uff0f"
# What follows a host: a path, a query, a fragment, a port or a backslash, or a full-width
# solidus, or invisible characters before a path or a port. A host followed by either of the
# last two is masked unnamed, since WHATWG and `urlsplit` read it differently.
_HOST_AHEAD: Final = rf"(?=[/?#:\\\uff0f]|[{_ZERO_WIDTH}]++(?:[/?#\\\uff0f]|:[0-9]))"
_HOST_FOLLOWS: Final = "/?#:\\"
# `{label}` is a label character: a word character or a combining mark, which `\w` leaves out
# although Devanagari, Thai and NFD-spelt Latin labels need them.
_ADDED_AFTER_RUN: Final = rf"""
    # `localhost` and dotted quads glued to a word, digit or hyphen before them.
    (?P<glued>localhost|(?:[0-9]{{1,3}}[{_LINK_DOTS}]){{3}}[0-9]{{1,3}})
        (?::[0-9]{{1,5}})?{_HOST_AHEAD}
    |(?<!(?-i:[A-Za-z]))(?:{_ADDED_OPAQUE}):(?=\S)
    # A `data:` URI glued to a letter; a media type or parameter sets it apart from prose.
    |data:(?:[a-z0-9.+-]{{1,63}}/[a-z0-9.+-]{{1,63}})?(?:;[^\s,;]{{1,64}}){{0,8}},
    # An scp-style git remote, `user@host:path`, matched from its `@`; `_link_behind`
    # masks the userinfo. `_AddedLinks` keeps it only when its path holds a slash or ends in
    # `.git`, so `alice@corp: hello` and `image@sha256:abc` stay prose.
    |(?<=[^\s/\\@?#<>"'`()\[\]{{}}])@(?P<scp>\[[0-9a-f:.]{{2,45}}\]|[{{label}}{_LINK_DOTS}-]++):
    # A bracketed IPv6 address, which holds two colons at least, with or without a zone. A
    # letter or digit before it makes it an index, as in `arr[::2]/n`.
    |(?<!(?-i:[A-Za-z0-9]))
        (?P<ipv6>\[(?=[0-9a-f.]{{0,45}}:[0-9a-f.]{{0,45}}:)[0-9a-f:.]{{2,45}}(?:%[\w.~%-]{{1,64}})?\])
        (?::[0-9]{{1,5}})?{_HOST_AHEAD}
"""
# A dotted host read as a whole run of label characters. `_run_host` accepts it only when it
# ends in a top-level domain; otherwise the branches after it are tried at the same offset.
_ADDED_RUN: Final = rf"""
    (?<![{{label}}{_LINK_DOTS}-])(?P<run>[{{label}}{_LINK_DOTS}-]++){_HOST_AHEAD}
    |"""


class _AddedPatterns(NamedTuple):
    start: re.Pattern[str]
    after_run: re.Pattern[str]
    top_level: re.Pattern[str]


@lru_cache(maxsize=1)
def _added_patterns() -> _AddedPatterns:
    # Built on first use: listing the marks takes about 15 ms, too long for every import.
    # Every mark sits below U+20000 or among the variation selectors at U+E0100.
    category = unicodedata.category
    found = [
        code
        for code in itertools.chain(range(0x300, 0x20000), range(0xE0100, 0xE01F0))
        if category(chr(code))[0] == "M"
    ]
    ranges = []
    for _, group in itertools.groupby(enumerate(found), lambda pair: pair[1] - pair[0]):
        codes = [code for _, code in group]
        ranges.append(f"\\U{codes[0]:08x}-\\U{codes[-1]:08x}")
    marks = "".join(ranges)
    label = r"\w" + marks
    after_run = _ADDED_AFTER_RUN.replace("{label}", label)
    return _AddedPatterns(
        re.compile("(?ix)" + _ADDED_RUN.replace("{label}", label) + after_run),
        re.compile("(?ix)" + after_run),
        # A top-level label is all ASCII or all non-ASCII, so prose such as `結果はA` is not one.
        re.compile(
            rf"(?a:xn--[a-z0-9-]{{1,59}}|[a-z]{{2,63}})|(?:[^\W\d_\x00-\x7f]|[{marks}]){{2,63}}",
            re.IGNORECASE,
        ),
    )


_LINK_DOT = re.compile(f"[{_LINK_DOTS}]")
_WIDE_DOT = re.compile("[\u3002\uff0e\uff61]")
# A host is named from its first ASCII letter or digit when only CJK text, a hyphen or an
# underscore comes before it, so CJK prose with no space before a link stays beside it.
_ASCII_ALNUM = re.compile("[A-Za-z0-9]")
_CJK_PREFIX = re.compile(
    "[\u3000-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef_-]+"
)
# A host with a wide dot or a non-ASCII top-level label is a link only before a path or a port,
# and its mask stops at ideographic punctuation: `完了。次は?` and `迁移。下一步:` are prose.
_WIDE_HOST_END = re.compile(rf"[{_ZERO_WIDTH}]*+[/\uff0f]|:[0-9]{{1,5}}(?![0-9])")
_IDEOGRAPHIC_PUNCTUATION = re.compile(
    "[\u3001-\u303f\uff01-\uff0f\uff1a-\uff20\uff3b-\uff40\uff5b-\uff65]"
)
# A CJK top-level label before a full-width solidus is prose, such as `詳細` and `補足` with
# one between them, rather than a host.
_CJK_LABEL = re.compile(
    "[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff\uff66-\uff9f]"
)
_AFTER_ZERO_WIDTH = re.compile(f"[^{_ZERO_WIDTH}]")
_GIT_SUFFIX = re.compile(r"(?i)\.git(?![^\W_]|-)")
# The path an scp remote has always needed: a slash, or a `.git` ending, with no colon first.
_SCP_PATH = re.compile(r"(?i)[^\s:/\\]*+[/\\]|[^\s:/\\][^\s:]*?\.git(?![^\W_]|-)")
_SLASH = re.compile(r"[/\\]")
_AT = re.compile("@")
# What ends the text between userinfo's `@` and the host after it, with whitespace.
_USERINFO_STOPS: Final = frozenset("/\\@?#<>\"'`()[]{}")
# Where the userinfo before a host stops, reading back from its `@`: a quote, a bracket or
# whitespace. A password can hold `/`, `?`, `#` and `@`, and a token used as the user name is
# often base64, which holds `/`, so those do not stop it.
_USERINFO_BREAK: Final = frozenset("<>\"'`()[]{}")
_LINK_SPACE = re.compile(r"\s")
_URL_SYNTAX_END = re.compile(r"""[\s<>"'`]""")
_BARE_BOUNDARY = re.compile(r"""[\s<"'`]""")
_MARKDOWN_DESTINATION = re.compile(
    r"\][ \t]*\(\s*|(?P<ref>\[(?:\\[^\r\n]|[^\\\[\]\r\n]){1,4096}\]):[ \t]*(?:\r?\n[ \t]*)?"
)
_MARKDOWN_BLANK_LINE = re.compile(r"[ \t\r]*(?:\n|$)")
_MARKDOWN_REF_TITLE = re.compile(r"""[ \t]*["']""")
# Preserve the original inline-link span, including a closing parenthesis after a line break.
_COMPLETE_MARKDOWN_LINK = re.compile(
    r"""\]\(\s*(?:<(?P<angle>[^<>\r\n]*)>|(?P<bare>[^()\s<>]+))"""
    r"""(?:[ \t]+(?:"[^"\r\n]*"|'[^'\r\n]*'))?\s*\)"""
)
_URL_UNNAMED: Final = "[link]"


def _userinfo_start(text: str, host: int) -> int:
    if host == 0 or text[host - 1] != "@":
        return host
    start = host - 1
    # Find the userinfo from a known authority. Searching for a long password
    # from every colon would rescan the same token even where it has no host.
    while start:
        char = text[start - 1]
        if char.isspace() or char in "/\\@?#<>\"'`()[]{}":
            break
        start -= 1
    return start if start < host - 1 else host


def _userinfo_reach(text: str, host: int) -> int:
    """Where the userinfo before a known host starts, through the whole token before its `@`."""
    if host == 0 or text[host - 1] != "@":
        return host
    start = _userinfo_back(text, host - 1, 0)
    return start if start < host - 1 else host


def _has_authority(match: re.Match[str]) -> bool:
    """Whether a known link starts at its host, where userinfo before it would sit."""
    return match["domain"] is not None or match[0][len(match["dash"]) :].lower() == "www."


class _KnownLinks:
    """Where `_URL_START` first matches from an offset, found in linear time."""

    def __init__(self, text: str) -> None:
        self.text = text
        # Per branch: the offset searched from and the start found there.
        self._found: dict[int, tuple[int, int | None]] = {}
        # The run of host characters after a glued head: its first head end, its end, its
        # last dot and whether it ends in a top-level domain before a path or port.
        self._run = (0, -1, -1, False)

    def match(self, position: int) -> re.Match[str] | None:
        finders = (self._scheme, self._dotted, self._rest, self._glued)
        while True:
            found = [
                start
                for branch, finder in enumerate(finders)
                if (start := self._cached(branch, position, finder)) is not None
            ]
            if not found:
                return None
            offset = min(found)
            if (match := _URL_START.match(self.text, offset)) is not None:
                return match
            position = offset + 1

    def _cached(
        self, branch: int, position: int, finder: Callable[[int], int | None]
    ) -> int | None:
        searched = self._found.get(branch)
        if searched is not None and searched[0] <= position:
            start = searched[1]
            if start is None or start >= position:
                return start
        start = finder(position)
        self._found[branch] = (position, start)
        return start

    def _scheme(self, position: int) -> int | None:
        text = self.text
        run = _SCHEME_TAIL.match(text, position) or _SCHEME_RUN.search(text, position)
        while run is not None:
            head = _SCHEME_HEAD.search(text, max(position, run.start()), run.end() - 2)
            if head is not None:
                return head.start()
            run = _SCHEME_RUN.search(text, run.end())
        return None

    def _dotted(self, position: int) -> int | None:
        text = self.text
        run = _DOTTED_TAIL.match(text, position) or _DOTTED_RUN.search(text, position)
        while run is not None:
            if (start := self._dotted_start(run.start(), run.end(), position)) is not None:
                return start
            run = _DOTTED_RUN.search(text, run.end())
        return None

    def _dotted_start(self, first: int, end: int, position: int) -> int | None:
        # Where the dotted-label branch first matches in one run of label characters and dots,
        # whose end it must reach. Read from the right: the last label is a top-level one, and
        # each label from the start holds 1 to 63 characters, at most 127 of them.
        text = self.text
        dots = [index for index in range(first, end) if text[index] == "."]
        if not dots or not _DOTTED_TOP_LEVEL.fullmatch(text, dots[-1] + 1, end):
            return None
        floor = first if len(dots) <= 127 else dots[-128] + 1
        for left, right in itertools.pairwise(dots):
            if not 1 <= right - left - 1 <= 63:
                floor = max(floor, left + 1)
        starts = itertools.chain(
            (first,), (letter.end() for letter in _NOT_ASCII.finditer(text, first, end))
        )
        for start in starts:
            if start < position or (start and text[start - 1] in _BOUNDARY_CHARS):
                continue
            label = start
            while label < end and text[label] == "-":
                label += 1
            if label < floor or label > dots[-1]:
                continue
            if 1 <= dots[bisect_left(dots, label)] - label <= 63:
                return start
        return None

    def _rest(self, position: int) -> int | None:
        match = _URL_START_REST.search(self.text, position)
        return None if match is None else match.start()

    def _glued(self, position: int) -> int | None:
        while (head := _GLUED_HEAD.search(self.text, position)) is not None:
            if self._glued_tail(head.end()):
                return head.start()
            position = head.start() + 1
        return None

    def _glued_tail(self, head_end: int) -> bool:
        text = self.text
        first, end, dot, valid = self._run
        if not first <= head_end <= end:
            stop = _NOT_HOST_CHAR.search(text, head_end)
            first, end = head_end, len(text) if stop is None else stop.start()
            dot = text.rfind(".", first, end)
            valid = (
                dot >= 0
                and text[end : end + 1] in ("/", "?", "#", ":")
                and _TOP_LEVEL_LETTERS.fullmatch(text, dot + 1, end) is not None
            )
            self._run = (first, end, dot, valid)
        return valid and dot >= head_end


class _LinkStart(NamedTuple):
    match: re.Match[str]
    start: int
    # The host to name; empty when the link is masked unnamed.
    host: str
    host_end: int
    # For a host with a wide dot or a non-ASCII top-level label, where its path starts: the
    # mask stops at ideographic punctuation after it.
    path: int | None = None
    # A form the board did not mask before: its mask starts where its token does, so it covers
    # any userinfo a form later in the token would have reached back over.
    token: bool = False


def _run_host(run: str) -> tuple[int, str] | None:
    """The offset and text of the dotted host a run of label characters ends with."""
    body = run.rstrip(_LINK_DOTS)
    labels = _LINK_DOT.split(body)
    if len(labels) < 2 or not _added_patterns().top_level.fullmatch(labels[-1]):
        return None
    first = len(labels) - 1
    while first and labels[first - 1]:
        first -= 1
    if first == len(labels) - 1:
        return None
    offset = sum(len(label) + 1 for label in labels[:first])
    if (
        (alnum := _ASCII_ALNUM.search(body, offset)) is not None
        and _CJK_PREFIX.fullmatch(body, offset, alnum.start())
        and _LINK_DOT.search(body, alnum.start()) is not None
    ):
        offset = alnum.start()
    return offset, body[offset:]


# How an scp remote is kept: its host named, unnamed, or unnamed as a form the board did not
# mask before, whose path holds a colon.
_NAMED, _UNNAMED, _NEW = "named", "unnamed", "new"


def _added_start(match: re.Match[str], *, remote: str) -> _LinkStart:
    for group in ("glued", "ipv6"):
        if (host := match[group]) is not None:
            # An IPv6 zone after `%` can hold any text, so a host with one is not named.
            follows = match.string[match.end() : match.end() + 1] in _HOST_FOLLOWS
            named = follows and "%" not in host
            token = group == "ipv6" or not follows
            return _LinkStart(
                match, match.start(), host if named else "", match.end(group), None, token
            )
    if (host := match["scp"]) is not None:
        # An opaque scheme's name before the colon is masked as that scheme, unnamed.
        unnamed = remote != _NAMED or host.lower() in _ADDED_OPAQUE_SCHEMES
        return _LinkStart(
            match,
            match.start("scp"),
            "" if unnamed else host,
            match.end("scp"),
            None,
            remote == _NEW,
        )
    return _LinkStart(match, match.start(), "", match.start())


class _AddedLinks:
    """Where a link form `_URL_START` does not recognise first starts from an offset."""

    def __init__(self, text: str) -> None:
        self.text = text
        self._found: tuple[int, _LinkStart | None] | None = None
        self._token: _RemoteToken | None = None

    def start(self, position: int) -> _LinkStart | None:
        if (searched := self._found) is not None and searched[0] <= position:
            found = searched[1]
            if found is None or found.match.start() >= position:
                return found
        found = self._search(position)
        self._found = (position, found)
        return found

    def _search(self, position: int) -> _LinkStart | None:
        text = self.text
        patterns = _added_patterns()
        while (match := patterns.start.search(text, position)) is not None:
            if (run := match["run"]) is None:
                if (remote := self._remote(match)) is not None:
                    return _added_start(match, remote=remote)
            elif (found := self._run_start(match, run)) is not None:
                return found
            elif (other := patterns.after_run.match(text, match.start())) is not None and (
                remote := self._remote(other)
            ) is not None:
                return _added_start(other, remote=remote)
            position = match.start() + 1
        return None

    def _run_start(self, match: re.Match[str], run: str) -> _LinkStart | None:
        if (found := _run_host(run)) is None:
            return None
        text = self.text
        offset, host = found
        top = _LINK_DOT.split(host)[-1]
        # The pattern's lookahead saw the separator after any invisible characters.
        if (after := _AFTER_ZERO_WIDTH.search(text, match.end())) is None:
            return None
        separator = after.group()
        if separator == _FULL_WIDTH_SOLIDUS and _CJK_LABEL.search(top):
            return None
        path = None
        if _WIDE_DOT.search(host) or not top.isascii():
            if (wide_end := _WIDE_HOST_END.match(text, match.end())) is None:
                return None
            path = wide_end.end()
        start = match.start() + offset
        if after.start() == match.end() and separator in _HOST_FOLLOWS:
            return _LinkStart(match, start, host, start + len(host), path)
        # Masked through the token, with no stop at ideographic punctuation.
        return _LinkStart(match, start, "", start + len(host), None, token=True)

    def _remote(self, match: re.Match[str]) -> str | None:
        """How to keep an scp remote, or None to pass it by.

        Other forms are kept and named. A remote's path needs a slash or a `.git` ending. One
        with no colon before them reads as it always has. One with a colon there is new, and is
        not named, since what follows the colon may be another link form whose userinfo the
        remote is; it is passed by when an `@` comes before its first slash, since
        `a@b:pw@host:org/r.git` is userinfo before `host`. An `@` anywhere after the colon may
        sit in a password, so the host is not named either.
        """
        if match["scp"] is None:
            return _NAMED
        text = self.text
        path = match.end()
        token = self._token
        if token is None or not token.first <= path <= token.end:
            token = self._token = _RemoteToken(text, path)
        if _SCP_PATH.match(text, path) is None:
            slash = token.next(_SLASH, path)
            if slash == token.end and not (token.git > path and text[path] not in ":/\\"):
                return None
            if token.next(_AT, path) < slash:
                return None
            return _NEW
        return _NAMED if token.last_at < path else _UNNAMED


class _RemoteToken:
    """One whitespace-free token an scp remote's path is read in, each part read once.

    A path can hold colons, so a search from each remote in a long token would rescan the rest
    of it; the next slash or `@` is found from where the last search stopped.
    """

    def __init__(self, text: str, first: int) -> None:
        self.text = text
        self.first = first
        stop = _LINK_SPACE.search(text, first)
        self.end = len(text) if stop is None else stop.start()
        self.git = max((m.start() for m in _GIT_SUFFIX.finditer(text, first, self.end)), default=-1)
        self.last_at = text.rfind("@", first, self.end)
        self._next: dict[re.Pattern[str], tuple[int, int]] = {}

    def next(self, pattern: re.Pattern[str], position: int) -> int:
        """Where `pattern` next matches at or after `position`, or the token's end."""
        searched = self._next.get(pattern)
        if searched is not None and searched[0] <= position <= searched[1]:
            return searched[1]
        found = pattern.search(self.text, position, self.end)
        at = self.end if found is None else found.start()
        self._next[pattern] = (position, at)
        return at


def _link_behind(text: str, found: _LinkStart) -> tuple[int, int]:
    """The `@` an added link's userinfo ends at, or -1, and where its mask starts.

    A form the board did not mask before starts its mask where its token does. Read with no
    floor, once for each link, since the scan to the previous link would repeat for each known
    link before it.
    """
    if found.token:
        return -1, _userinfo_back(text, found.start, 0)
    stop = found.start
    while stop and not (text[stop - 1].isspace() or text[stop - 1] in _USERINFO_STOPS):
        stop -= 1
    if stop and text[stop - 1] == "@":
        return stop - 1, _userinfo_back(text, stop - 1, 0)
    return -1, found.start


def _userinfo_back(text: str, at: int, floor: int) -> int:
    """Where the userinfo that ends at `at` starts: back to whitespace, a quote or a bracket."""
    while at > floor and not (text[at - 1].isspace() or text[at - 1] in _USERINFO_BREAK):
        at -= 1
    return at


def _link_target(target: str) -> str:
    if stop := _URL_SYNTAX_END.search(target):
        target = target[: stop.start()]
    target = target.rstrip(".,;)}")
    if target.endswith("]"):
        excess = max(0, target.count("]") - target.count("["))
        target = target[: max(len(target.rstrip("]")), len(target) - excess)]
    return target


def link_host(target: str) -> str | None:
    """Name a link's host without a scheme, port, userinfo, path, query or fragment."""
    target = _link_target(target)
    if "\\" in target:
        return None
    start = _URL_START.match(target)
    if (
        start is None
        and (candidate := _KnownLinks(target).match(0)) is not None
        and candidate["domain"]
        and _userinfo_start(target, candidate.start()) == 0
    ):
        start = candidate
    if start is not None and (domain := start["domain"]):
        return _validated_link_host("//" + domain)
    return _validated_link_host(target[start.end("dash") :] if start is not None else target)


def _validated_link_host(target: str) -> str | None:
    if "\\" in target:
        return None
    if target.lower().startswith("www."):
        target = "//" + target
    try:
        parts = urlsplit(target)
        authority = parts.netloc.rpartition("@")[2]
        hostname = parts.hostname
    except ValueError:
        return None
    if (
        not hostname
        or hostname.startswith("-")
        or len(hostname) > 253
        # Naming no host can end a link early, so this asks what the callers' own first step does.
        or rows._base_secrets(authority) != authority  # noqa: SLF001
    ):
        return None
    return plain_url_host(hostname.removesuffix("."), bracketed=authority.startswith("["))


class _LinkSpan(NamedTuple):
    start: int
    end: int
    replacement: str
    host: str | None


def _token_end(text: str, start: int) -> int:
    stop = _LINK_SPACE.search(text, start)
    return len(text) if stop is None else stop.start()


def _complete_markdown_links(text: str) -> Iterator[_LinkSpan]:
    # Read complete links independently. An ambiguous outer link may otherwise
    # consume an inner link's opener before reaching its destination line.
    for match in _COMPLETE_MARKDOWN_LINK.finditer(text):
        host = _validated_link_host(match["angle"] or match["bare"] or "")
        yield _LinkSpan(
            match.start(), _token_end(text, match.end()), f"] ({host})" if host else "]", host
        )


def _markdown_links(text: str) -> Iterator[_LinkSpan]:
    previous = 0
    while (match := _MARKDOWN_DESTINATION.search(text, previous)) is not None:
        start = match.end()
        reference = match["ref"] is not None
        end = _markdown_destination_end(text, start, reference=reference)
        destination = text[start:end].lstrip()
        if destination.startswith("<"):
            target = destination[1:].partition(">")[0]
        else:
            target = destination.split(maxsplit=1)[0] if destination else ""
        host = link_host(target)
        previous = (
            _token_end(text, end + 1) if not reference and text[end : end + 1] == ")" else end
        )
        # Keep the label in the input so an overlapping URL mask can reach it.
        span_start = match.end("ref") if reference else match.start()
        replacement = "" if reference else "]"
        if host is not None:
            replacement += f" ({host})"
        yield _LinkSpan(span_start, previous, replacement, host)


def _bare_links(text: str) -> Iterator[_LinkSpan]:
    known, added, lines = _KnownLinks(text), _AddedLinks(text), _LineEnds(text)
    previous = 0
    reach = (-1, -1)
    behind: tuple[_LinkStart | None, int, int] = (None, -1, 0)
    while True:
        match = known.match(previous)
        found = added.start(previous)
        # A known link starting before this token ends keeps its own span and host, and an
        # added one masks up to where that span starts, its userinfo included, and names a
        # host only when the host ends before it.
        limit = len(text)
        if match is not None:
            limit = match.start()
            if _has_authority(match):
                # Read once per known link: a long token after many added links would
                # otherwise be read back again for each of them.
                if reach[0] != limit:
                    reach = (limit, _userinfo_reach(text, limit))
                limit = max(previous, reach[1])
        if found is not None:
            if behind[0] is not found:
                behind = (found, *_link_behind(text, found))
            _, at, back = behind
            start = max(previous, back) if found.token or at >= previous else found.start
        if found is not None and start < limit:
            end = _bare_destination_end(text, found.match, lines, limit)
            if found.path is not None and (
                stop := _IDEOGRAPHIC_PUNCTUATION.search(text, found.path, end)
            ):
                end = stop.start()
            if (
                found.token
                and (later := added.start(found.match.end())) is not None
                and later.match.start() < end
            ):
                # A form the board masked before starts inside this one, and its own end can
                # reach the line's end after an unmatched quote, read from where it starts.
                end = lines.next(end, limit)
            named = (
                found.host
                and found.host_end <= limit
                and "\\" not in _link_target(text[found.start : end])
                # Userinfo read back past a backslash ends this span before it, where the
                # board's earlier reading ended it after: the host was unnamed then.
                and (
                    match is None
                    or end < limit
                    or "\\" not in text[limit : _userinfo_start(text, match.start())]
                )
            )
            host = _validated_link_host("//" + found.host) if named else None
            previous = end
            yield _LinkSpan(start, end, host or _URL_UNNAMED, host)
            continue
        if match is None:
            return
        start = match.end("dash")
        end = _bare_destination_end(text, match, lines)
        host = link_host(text[start:end])
        if _has_authority(match) and reach[1] < match.start():
            start = max(previous, reach[1])
        previous = end
        yield _LinkSpan(start, end, host or _URL_UNNAMED, host)


def hosts_only(text: str) -> tuple[str, tuple[str, ...]]:
    """Replace links in redacted text and return the host names in encounter order."""
    hosts: dict[str, None] = {}
    pieces: list[str] = []
    previous = 0
    # Scan the original text. A replacement can introduce whitespace and cut
    # short an overlapping mask. Complete Markdown links keep their authority
    # rules when both Markdown scans match at the same offset.
    spans = heapq.merge(
        _complete_markdown_links(text),
        _markdown_links(text),
        _bare_links(text),
        key=lambda span: span.start,
    )
    for span in spans:
        if span.start >= previous:
            pieces.extend((text[previous : span.start], span.replacement))
            if span.host is not None:
                hosts[span.host] = None
        previous = max(previous, span.end)
    pieces.append(text[previous:])
    return "".join(pieces), tuple(hosts)


def _markdown_destination_end(text: str, start: int, *, reference: bool) -> int:
    line_end = text.find("\n", start)
    depth = 1
    quoted = ""
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if char == "\n":
            if quoted and _MARKDOWN_BLANK_LINE.match(text, index + 1) is None:
                continue
            if reference and index == line_end and _MARKDOWN_REF_TITLE.match(text, index + 1):
                continue
            return index
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif quoted:
            if char == quoted:
                quoted = ""
        elif char in "\"'`<":
            quoted = ">" if char == "<" else char
        elif reference:
            continue
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index
    return len(text)


class _LineEnds:
    """Where the next line break after an offset is, found by bisection.

    A search for it at each quote would reread the rest of a long line once per quote.
    """

    def __init__(self, text: str) -> None:
        self.text = text
        self._breaks: list[int] | None = None

    def next(self, position: int, bound: int) -> int:
        """The first line break at or after `position` and before `bound`, or `bound`."""
        if self._breaks is None:
            self._breaks = [found.start() for found in _LINE_BREAK.finditer(self.text)]
        index = bisect_left(self._breaks, position)
        if index < len(self._breaks) and self._breaks[index] < bound:
            return self._breaks[index]
        return bound


_LINE_BREAK = re.compile("\n")


def _bare_destination_end(
    text: str, match: re.Match[str], lines: _LineEnds, limit: int | None = None
) -> int:
    # `limit` caps the scan as well as the answer, so an added link before a known one reads
    # only up to it; a scan to the line end for each would be quadratic.
    bound = len(text) if limit is None else limit
    start = match.end()
    opener = text[match.start() - 1] if match.start() else ""
    while (stop := _BARE_BOUNDARY.search(text, start, bound)) is not None:
        index = stop.start()
        char = text[index]
        if char.isspace():
            return index
        line_end = lines.next(index + 1, bound)
        close = text.find(">" if char == "<" else char, index + 1, line_end)
        # A quoted value can span token boundaries. An ambiguous unfinished
        # value consumes the rest of the line.
        if close == -1:
            if text[index - 1] != "=" and (
                char == opener or text[index + 1 : index + 2] in (")", "]", "}", ">")
            ):
                space = _LINK_SPACE.search(text, index + 1, bound)
                return bound if space is None else space.start()
            return line_end
        start = close + 1
    return bound
