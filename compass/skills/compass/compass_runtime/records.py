"""Pure operations over untrusted harness records."""

from __future__ import annotations

import hashlib
import heapq
import ipaddress
import itertools
import json
import math
import os
import random
import re
import secrets
import shlex
import string
import sys
import unicodedata
from bisect import bisect_left
from datetime import UTC, datetime
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Final, NamedTuple, Protocol
from urllib.parse import urlsplit

from .redaction.flags import _FLAG_BARE as _FLAG_BARE
from .redaction.flags import _LISTED_WRAPPERS as _LISTED_WRAPPERS
from .redaction.flags import _MASK_AWS_VALUE_FLAGS as _MASK_AWS_VALUE_FLAGS
from .redaction.flags import _MASK_COMMAND_FLAGS as _MASK_COMMAND_FLAGS
from .redaction.flags import _MASK_COOKIE_FLAGS as _MASK_COOKIE_FLAGS
from .redaction.flags import _MASK_GH_SECRET_FLAGS as _MASK_GH_SECRET_FLAGS
from .redaction.flags import _MASK_PAIR_FLAGS as _MASK_PAIR_FLAGS
from .redaction.flags import _MASK_PASS_FLAGS as _MASK_PASS_FLAGS
from .redaction.flags import _MASK_USER_FLAGS as _MASK_USER_FLAGS
from .redaction.flags import _RUNNER_VALUE_OPTIONS as _RUNNER_VALUE_OPTIONS
from .redaction.flags import COMPOUND_CREDENTIAL_FLAG as COMPOUND_CREDENTIAL_FLAG
from .redaction.flags import CREDENTIAL_FLAGS as CREDENTIAL_FLAGS
from .redaction.flags import JOINED_CREDENTIAL_FLAGS as JOINED_CREDENTIAL_FLAGS
from .redaction.flags import MASK_FLAGS as MASK_FLAGS
from .redaction.flags import _after_options as _after_options
from .redaction.flags import _after_timeout as _after_timeout
from .redaction.headers import _WRAPPED_PARAMS as _WRAPPED_PARAMS
from .redaction.headers import _WRAPPED_SCHEME as _WRAPPED_SCHEME
from .redaction.headers import _WRAPPED_START as _WRAPPED_START
from .redaction.headers import _credential_name_lower as _credential_name_lower
from .redaction.headers import _mark_secret as _mark_secret
from .redaction.headers import _wrapped_values as _wrapped_values
from .redaction.headers import protect_header_sentence as protect_header_sentence
from .redaction.lexer import _lex as _lex
from .redaction.output import redact_output as redact_output
from .redaction.patterns import _CUES as _CUES
from .redaction.patterns import _CUT_MATCH_LONGEST as _CUT_MATCH_LONGEST
from .redaction.patterns import _LEGACY_MAX_KEEP as _LEGACY_MAX_KEEP
from .redaction.patterns import _MASK_AUTH_WORDS as _MASK_AUTH_WORDS
from .redaction.patterns import _PREFIX_SECRET_RE as _PREFIX_SECRET_RE
from .redaction.patterns import _SECRET_MARKER as _SECRET_MARKER
from .redaction.patterns import _SECRET_OPENERS as _SECRET_OPENERS
from .redaction.patterns import _SECRET_RE as _SECRET_RE
from .redaction.patterns import _SECRET_SHAPES as _SECRET_SHAPES
from .redaction.patterns import _TOKEN_CHARS as _TOKEN_CHARS
from .redaction.patterns import _UNSAFE_CHARS as _UNSAFE_CHARS
from .redaction.patterns import _VENDOR_BODIES as _VENDOR_BODIES
from .redaction.patterns import SECRET_MARKER as SECRET_MARKER
from .redaction.patterns import _Cue as _Cue
from .redaction.prose import mask_prose as mask_prose
from .redaction.recognition import Redactions as Redactions
from .redaction.recognition import _cue_matches as _cue_matches
from .redaction.recognition import _discover_cues as _discover_cues
from .redaction.recognition import _recognize as _recognize
from .redaction.recognition import _redaction_spans as _redaction_spans
from .redaction.recognition import secret_values as secret_values
from .redaction.recognizers import _secret_matches as _secret_matches
from .redaction.rows import _cut_marker as _cut_marker
from .redaction.rows import _ordinary_key_name_spans as _ordinary_key_name_spans
from .redaction.rows import redact_clip as redact_clip
from .redaction.rows import redact_project_label as redact_project_label
from .redaction.rows import redact_secrets as redact_secrets
from .redaction.rows import redact_title as redact_title
from .redaction.rows import safe_text as safe_text
from .redaction.spans import _write_marked as _write_marked
from .redaction.view import _cue_view as _cue_view
from .redaction.view import _CueView as _CueView
from .redaction.view import _markup_spans as _markup_spans
from .redaction.words import EchoValues as EchoValues
from .redaction.words import _mask_words as _mask_words
from .redaction.words import mask_words as mask_words
from .redaction.words import masked_values as masked_values

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping

# Private goal-source metadata; never part of the Analyze words or their cache.
GOAL_SOURCE_CUT_FIELD: Final = "goal_source_cut"
# The closed goal-source tokens an adopted goal carries; `reading` re-exports them and the page
# mirrors them (`vocabulary.json`). `typed`, the fallback, is not one of them.
PROMPT_CHOSEN: Final = "chosen-prompt"
SESSION_GOAL: Final = "session-goal"
# The harnesses whose rows publish `session_goal`: Claude Code, Codex and Antigravity record a
# `/goal` the reader set; no other harness writes one Compass reads. The page holds the same three.
SESSION_GOAL_HARNESSES: Final = ("claude", "codex", "antigravity")
# A first prompt another local Claude Code session sent (`first_prompt_sender`, #1354). It drafts
# and saves under its own token so no reader mistakes the words for the reader's own.
PROMPT_SENT: Final = "sent-prompt"
PROMPT_SOURCES: Final = ("latest-prompt", "first-prompt", PROMPT_CHOSEN, SESSION_GOAL, PROMPT_SENT)


def first_prompt_source(row: Mapping[str, Any]) -> str:
    """The goal source a row's first prompt drafts under: `sent-prompt` when another local session
    sent it (`first_prompt_sender`), else `first-prompt`. The page's `firstPromptSource`."""
    sender = row.get("first_prompt_sender")
    return PROMPT_SENT if isinstance(sender, str) and sender.strip() else "first-prompt"


def sent_by(row: Mapping[str, Any]) -> str:
    """Who sent a `sent-prompt` goal, as the goal's label names them: "session <name>", or
    "another session" once the row no longer says. The page's `sentBy`."""
    sender = row.get("first_prompt_sender")
    name = " ".join(sender.split()) if isinstance(sender, str) else ""
    return f"session {name}" if name else "another session"


# Present, and True, beside a stored reading's other-command counts when the scan that counted them
# began after the start of the session, so both are lower bounds. Spelt here because
# `project_context` sets it and may not import `reading`.
COMMANDS_FLOOR_KEY: Final = "commands_floor"
CUTOFF_CAP_CHARS: Final = 1_800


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
        or redact_secrets(authority) != authority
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


# Commands whose own exit status is always 0, or whose result is not the command's own: a pass of
# one proves nothing. `export`, `unset` and `set` only change the shell, `eval` runs text this
# reading cannot see, and `tee` exits 0 whatever the program feeding it did.
ALWAYS_ZERO_WORDS: Final = frozenset(
    {"true", ":", "printf", "echo", "export", "unset", "set", "eval", "tee"}
)
LAUNCH_WRAPPERS: Final = frozenset({"command", "builtin", "nohup", "exec", "time"})
_DIGITS: Final = re.compile(r"[0-9]+")


ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_WRAPPER_PAIRS = (["uv", "run"], ["poetry", "run"], ["pipenv", "run"], ["pnpm", "exec"])


def _after_launcher(words: list[str], at: int) -> int:
    while at < len(words) and words[at] == "-p":
        at += 1
    return at + 1 if at < len(words) and words[at] == "--" else at


MAX_COMMAND_WRAPPERS: Final = 3


class StrippedCommand(NamedTuple):
    words: list[str]
    filtered: bool
    depth: int
    overflow_start: int = 0
    assignments: tuple[str, ...] = ()
    appends_args: bool = False

    @property
    def incomplete(self) -> bool:
        # xargs can append options from stdin, including git log --output.
        return self.over_limit or self.appends_args

    @property
    def over_limit(self) -> bool:
        return self.depth > MAX_COMMAND_WRAPPERS


def strip_wrappers(
    words: list[str],
    *,
    shorthand: Callable[[list[str]], bool] | None = None,
    listed: bool = False,
) -> StrippedCommand:
    """On overflow retain only the masking boundary. No suffix can prove a read."""
    original = words
    depth = 0
    match_suffix: StrippedCommand | None = None
    assignments: list[str] = []
    rtk = False
    appends_args = False
    while words:
        at = 0
        while at < len(words) and ASSIGNMENT_RE.match(words[at]):
            assignments.append(words[at])
            at += 1
        if at:
            words = words[at:]
            continue
        program = os.path.basename(words[0])
        if program == "rtk":
            # Proxy and its newer name bypass preserve the runner's output and status.
            proxied = words[1:2] in (["proxy"], ["bypass"])
            words, rtk = unwrap_rtk(words), rtk or not proxied
        elif program in LAUNCH_WRAPPERS:
            words = words[_after_launcher(words, 1) :]
        elif program in _LISTED_WRAPPERS:
            appends_args |= program == "xargs"
            # Count every launcher, but keep the exact listed suffix for matching.
            if not listed and match_suffix is None:
                match_suffix = StrippedCommand(words, rtk, depth, assignments=tuple(assignments))
            words = words[_after_options(words, 1, _LISTED_WRAPPERS[program]) :]
        elif [program, *words[1:2]] in _WRAPPER_PAIRS:
            words = words[
                _after_options(words, 2, _RUNNER_VALUE_OPTIONS.get(program, frozenset())) :
            ]
        elif program in ("npx", "bunx"):
            words = words[_after_options(words, 1, _RUNNER_VALUE_OPTIONS[program]) :]
        elif shorthand and shorthand(words):
            words = words[1:]
        elif program == "env":
            command = _env_command(words[1:], assignments)
            if command is None:
                break
            words = command
        elif program == "timeout":
            words = words[_after_timeout(words, 1) :]
        else:
            break
        depth += 1
        if depth > MAX_COMMAND_WRAPPERS:
            return StrippedCommand([], rtk, depth, len(original) - len(words))
    if match_suffix:
        return match_suffix._replace(appends_args=appends_args)
    return StrippedCommand(
        words, rtk, depth, assignments=tuple(assignments), appends_args=appends_args
    )


def _env_command(words: list[str], assignments: list[str]) -> list[str] | None:
    """The command `env` runs, past assignments, `-i`, `-u NAME` and `--`; None
    for any other option. `-S` re-splits a string and `-C` changes directory,
    so neither is a wrapper (owner, 2026-09-25)."""
    at = 0
    while at < len(words):
        word = words[at]
        at += 1
        if ASSIGNMENT_RE.match(word):
            assignments.append(word)
        elif word in ("-u", "--unset"):
            at += 1
        elif word in ("-i", "--ignore-environment", "-") or word.startswith(("--unset=", "-u")):
            continue
        elif word == "--":
            return words[at:] or None
        elif word.startswith("-"):
            return None
        else:
            return words[at - 1 :]
    return None


def unwrap_rtk(words: list[str]) -> list[str]:
    """RTK names file readers and eslint differently. Proxy and bypass take literal commands."""
    if words[1:2] in (["proxy"], ["bypass"]):
        return words[2:]
    if words[1:2] == ["read"]:
        args = words[2:]
        verb = "head" if "--head-lines" in args else "tail" if "--tail-lines" in args else "cat"
        return [verb, *args]
    return ["eslint", *words[2:]] if words[1:2] == ["lint"] else words[1:]


READ_ONLY_WORDS = frozenset(
    {"ls", "cat", "head", "tail", "grep", "rg", "find", "wc", "pwd", "echo", "which", "file",
     "stat", "tree", "less"}
)  # fmt: skip
READ_ONLY_PAIRS = frozenset(
    {
        "git status",
        "git log",
        "git diff",
        "git show",
        "git rev-parse",
        "git merge-base",
        "git fetch",
    }
)
# Owner, 2026-10-27: waiting on CI is not a change. These only read a pull request, a run or a
# pipeline, so a polling loop stops ageing the passes before it. The ruling:
# [DEC-23](docs/design-reading-a-session.md#amended-2026-10-27-owner-ci-polling-commands-are-read-only)  # noqa: E501
# `gh run download` and `gh pr checkout` write files and are deliberately absent; a `--log`
# sent to a file is a redirect, which `_reads_only` already refuses.
READ_ONLY_TRIPLES = frozenset(
    {
        "gh issue view",
        "gh issue list",
        "gh label list",
        "gh project view",
        "gh project item-list",
        "gh project field-list",
        "gh auth status",
        "gh pr diff",
        "gh pr checks",
        "gh pr view",
        "gh run view",
        "gh run list",
        "gh run watch",
        "glab ci status",
        "glab mr view",
        "glab ci list",
        "glab ci get",
        "glab ci trace",
    }
)
# Options that make a read-only command write or run something, per command:
# `find -o` is an OR and stays read-only, `tree -o` writes a file.
_WRITING_OPTIONS = {
    "find": frozenset(
        {"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls"}
    ),
    "tree": frozenset({"-o"}),
    # `less -o FILE` and `-O FILE` write a log of what it reads; the attached `-oFILE` form is
    # caught by `_reads_only`, which sees no `=` to split on.
    "less": frozenset({"-o", "-O", "--log-file", "--LOG-FILE"}),
    "git diff": frozenset({"--output"}),
    "git log": frozenset({"--output"}),
    "git show": frozenset({"--output"}),
}
# `-o FILE` may sit at the end of a flag cluster (`-So FILE`).
_LESS_LOG_RE = re.compile(r"-[A-Za-z]*[oO]|--log-file", re.IGNORECASE)


def gh_api_reads_only(args: list[str]) -> bool:
    """A REST GET without body/field flags, headers, caching or unknown options.

    gh changes its default method to POST when fields are supplied. Cache
    writes locally; a header may override the HTTP method at the endpoint.
    """
    value_options = {"-X", "--method", "-q", "--jq", "-t", "--template", "--hostname"}
    boolean_options = {
        "--paginate",
        "--slurp",
        "--silent",
        "--include",
        "-i",
        "--verbose",
        "--allow-escape-sequences",
    }
    endpoints: list[str] = []
    index = 0
    while index < len(args):
        word = args[index]
        index += 1
        option, sep, value = word.partition("=")
        if not sep and word[:2] in {"-X", "-q", "-t"} and len(word) > 2:
            option, value = word[:2], word[2:]
        if option in value_options:
            if not value:
                if index == len(args):
                    return False
                value = args[index]
                index += 1
            if option in {"-X", "--method"} and value != "GET":
                return False
        elif word in boolean_options:
            continue
        elif word.startswith("-"):
            return False
        else:
            endpoints.append(word)
    return len(endpoints) == 1 and endpoints[0].lstrip("/") != "graphql"


class ExpandedWord(str):
    """Decoded shell text whose runtime value may differ, even after wrapper removal."""

    __slots__ = ()


def _sed_program_acts(program: str) -> bool:
    """Admit only complete, write-free commands. Never rescan an unterminated field."""
    i, n = 0, len(program)

    def field(delimiter: str, *, pattern: bool) -> bool:
        nonlocal i
        while i < n:
            char = program[i]
            i += 1
            if char == delimiter:
                return True
            if char == "\n" or (pattern and char == "["):
                return False
            if char == "\\":
                if i == n or program[i] == "\n":
                    return False
                i += 1
        return False

    def spaces() -> None:
        nonlocal i
        while i < n and program[i] in " \t":
            i += 1

    def address() -> bool:
        nonlocal i
        if i < n and program[i] in "$/":
            i += 1
            return program[i - 1] == "$" or field("/", pattern=True)
        start = i
        while i < n and program[i] in "0123456789":
            i += 1
        return i > start

    seen = False
    while i < n:
        if program[i] in " \t\n;":
            i += 1
            continue
        if program[i] in "$/0123456789":
            if not address():
                return True
            spaces()
            if i < n and program[i] == ",":
                i += 1
                spaces()
                if not address():
                    return True
                spaces()
        if i == n:
            return True
        command = program[i]
        i += 1
        if command == "s":
            if i == n or program[i] not in "/#|:@%":
                return True
            delimiter = program[i]
            i += 1
            if not field(delimiter, pattern=True) or not field(delimiter, pattern=False):
                return True
            while i < n and program[i] in "gpIi":
                i += 1
        elif command not in "pPdDnNhHgGxq=":
            return True
        seen = True
        spaces()
        if i < n and program[i] not in ";\n":
            return True
    return not seen


def sed_is_view(args: list[str], *, require_n: bool = False) -> bool:
    return _sed_view(args, require_n=require_n) is True


def _sed_view(args: list[str], *, require_n: bool) -> bool | None:
    """Only literal programs can rule out a write. An attached -e ends a flag cluster."""
    if any(isinstance(arg, ExpandedWord) for arg in args):
        return False
    programs: list[str] = []
    expect_program = quiet = False
    for index, arg in enumerate(args):
        if expect_program:
            programs.append(arg)
            expect_program = False
        elif arg == "--":
            if not programs:
                programs.extend(args[index + 1 : index + 2])
            break
        elif arg.startswith("--"):
            if arg in {"--quiet", "--silent"}:
                quiet = True
            elif arg == "--expression":
                expect_program = True
            elif arg.startswith("--expression="):
                programs.append(arg.partition("=")[2])
            elif arg not in {
                "--regexp-extended",
                "--posix",
                "--sandbox",
                "--unbuffered",
                "--separate",
                "--null-data",
                "--binary",
                "--debug",
            }:
                return False if arg.partition("=")[0] == "--in-place" else None
        elif arg.startswith("-") and len(arg) > 1:
            flags, expression, tail = arg[1:].partition("e")
            if set(flags) - set("nErsuzb"):
                return False if "i" in flags else None
            quiet |= "n" in flags
            if expression and tail:
                programs.append(tail)
            elif expression:
                expect_program = True
        elif not programs:
            programs.append(arg)
    return (
        (quiet or not require_n)
        and bool(programs)
        and not expect_program
        and not any(
            _sed_program_acts(program)
            for program in programs
            if not (program.lstrip(" \t").startswith("#") and "\n" not in program)
        )
    )


def _branch_listing(args: list[str]) -> bool | None:
    # A name on its own creates a branch. Listing and commit filters accept patterns,
    # but Git can still parse a later option as a request to rename or delete.
    patterns = False
    options = {
        "--all",
        "--remotes",
        "--verbose",
        "--show-current",
        "--no-color",
        "--color",
        "--no-column",
        "--column",
        "--ignore-case",
        "--no-abbrev",
        "--column=always",
    }
    filters = {"--contains", "--no-contains", "--merged", "--no-merged", "--points-at"}
    valued = filters | {"--format", "--sort", "--color"}
    rest = iter(args)
    for word in rest:
        if word == "--":
            return patterns or next(rest, None) is None
        if word == "--list":
            patterns = True
        elif re.fullmatch(r"-[iarvql]+", word):
            patterns |= "l" in word
        elif word in options or re.fullmatch(r"--abbrev=[0-9]+", word):
            continue
        elif word in {"--sort", "--format", "--points-at"}:
            if not next(rest, None):
                return False
            patterns |= word == "--points-at"
        elif word in filters:
            patterns = True
        elif "=" in word and word.partition("=")[0] in valued:
            patterns |= word.partition("=")[0] in filters
        elif word.startswith("-"):
            if re.fullmatch(
                r"-(?:[dDmMcCf]+|[iarvql]*[dD][iarvqldDf]*|u.*)", word
            ) or word.partition("=")[0] in {
                "--delete",
                "--move",
                "--copy",
                "--force",
                "--set-upstream-to",
                "--edit-description",
                "--unset-upstream",
            }:
                return False
            return None
        elif not patterns:
            return False
    return True


_GIT_VALUE_OPTIONS = frozenset(
    {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--super-prefix"}
)
_GIT_FLAGS = frozenset(
    {
        "--no-pager",
        "-P",
        "--paginate",
        "-p",
        "--bare",
        "--no-replace-objects",
        "--no-optional-locks",
        "--literal-pathspecs",
        "--glob-pathspecs",
        "--noglob-pathspecs",
        "--icase-pathspecs",
        "--no-lazy-fetch",
    }
)


def lookup_words(words: list[str]) -> list[str]:
    """Normalize only for read decisions. Exact paths still identify listed checks."""
    if os.path.basename(words[0]) in _LISTED_WRAPPERS:
        command = strip_wrappers(words, listed=True)
        if command.incomplete:
            return words
        words = command.words or words
    program = os.path.basename(words[0]) or words[0]
    at = 1
    if program == "git":
        while at < len(words):
            option = words[at]
            if option in _GIT_VALUE_OPTIONS:
                at += 2
            elif (
                option in _GIT_FLAGS
                or option.startswith(("-C", "-c", "--exec-path="))
                or option.partition("=")[0] in _GIT_VALUE_OPTIONS
            ):
                at += 1
            else:
                break
    return words if at == 1 and program == words[0] else [program, *words[at:]]


def uncertain_listing(words: list[str]) -> bool:
    """An unrecognized listing option can age a pass without proving a change."""
    words = lookup_words(words)
    if words[:2] == ["git", "branch"]:
        return _branch_listing(words[2:]) is None
    return words[:1] == ["sed"] and _sed_view(words[1:], require_n=True) is None


def read_only_command(words: list[str], *, check: bool = False) -> bool:
    """Shared by parsed segments and stored command summaries, before shell redirects."""
    words = lookup_words(words)
    if words[0] == "sed":
        # A literal print without -n cannot prove a check either. Only quiet
        # views belong to the narrower list that keeps an earlier pass fresh.
        return sed_is_view(words[1:], require_n=not check)
    if words[:2] == ["git", "branch"]:
        return _branch_listing(words[2:]) is True
    if words[0] == "date":
        # Both GNU and BSD accept a positional clock-setting operand. Keep
        # the portable display forms closed rather than just excluding -s.
        args = [w for w in words[1:] if w not in {"-u", "--utc", "--universal"}]
        return not args or (len(args) == 1 and args[0].startswith("+"))
    if words[:2] == ["gh", "api"]:
        return gh_api_reads_only(words[2:])
    writing = _WRITING_OPTIONS.get(words[0]) or _WRITING_OPTIONS.get(" ".join(words[:2]))
    if (writing and writing & {w.split("=", 1)[0] for w in words[1:]}) or (
        words[0] == "less" and any(_LESS_LOG_RE.match(w) for w in words[1:])
    ):
        return False
    return (
        " ".join(words[:3]) in READ_ONLY_TRIPLES
        or " ".join(words[:2]) in READ_ONLY_PAIRS
        or words[0] in READ_ONLY_WORDS
        or words[0] == "jq"
    )


# Loop controls with no ordinary command result. In particular, `false` can report a failure.
_NEVER_FAILS_WORDS = frozenset({"sleep", "seq", "test", "[", "[["})


def summary_command(line: str) -> StrippedCommand:
    try:
        words = shlex.split(line)
    except ValueError:
        words = line.split()
    return strip_wrappers(words, listed=True)


def summary_words(line: str) -> list[str]:
    command = summary_command(line)
    if command.incomplete or not command.words:
        return []
    head, *args = command.words
    return [os.path.basename(head) or head, *args]


def excluded_lookup(words: list[str]) -> bool:
    """Nonquiet prints and uncertain options can age a pass but never earn one."""
    return read_only_command(words, check=True) or uncertain_listing(words)


def read_only_report(entry: Mapping[str, Any], line: str | None = None) -> bool:
    """Older collectors marked successful reads as ordinary commands that could fail."""
    if entry.get("subject") not in ("command", "check"):
        return False
    if entry.get("output_redirected") is True and entry.get("cannot_fail") is False:
        return False
    words = summary_words(str(entry.get("summary") or "") if line is None else line)
    if words[:1] == ["sed"] and entry.get("multiline_sed_write") is True:
        return False
    return bool(words) and (excluded_lookup(words) or words[0] in _NEVER_FAILS_WORDS)


def launched_words(words: list[str]) -> list[str]:
    """The words of the program a segment launches: past `command`, `nohup`, `time` and their
    `-p`, with a path (`/bin/true`) reduced to its program name."""
    at = 0
    while at < len(words) and os.path.basename(words[at]) in LAUNCH_WRAPPERS:
        at = _after_launcher(words, at + 1)
    rest = words[at:]
    return [os.path.basename(rest[0]) or rest[0], *rest[1:]] if rest else rest


def always_zero(words: list[str]) -> bool:
    """Whether a segment's exit status is 0 whatever it does, by any spelling of it."""
    rest = launched_words(words)
    if not rest:
        return False
    if rest[0] in ALWAYS_ZERO_WORDS:
        return True
    return rest[0] in {"exit", "return"} and (
        len(rest) == 1 or (_DIGITS.fullmatch(rest[1]) is not None and not rest[1].strip("0"))
    )


# Programs that run a script handed to them on the command line, with the flag that carries it.
# The script is code the reader wrote or the model did, and a literal credential inside it has no
# shape a mask could find, so a line that lists the command shows it as one opaque word.
_INLINE_SCRIPT_FLAG: Final = {
    "python": re.compile(r"^-[A-Za-z]*c$"),
    "node": re.compile(r"^(?:-[ep]|--eval|--print|-pe)$"),
    "ruby": re.compile(r"^-[A-Za-z0-9]*e$"),
    "perl": re.compile(r"^-[A-Za-z0-9]*[eE]$"),
    "bun": re.compile(r"^(?:-[ep]|--eval|--print)$"),
    "php": re.compile(r"^-r$"),
    "deno": re.compile(r"^$"),
}
# `python -c"..."`, `node --eval=...`: the script joined to its flag.
_INLINE_SCRIPT_JOINED: Final = {
    "python": re.compile(r"^(-c).+$", re.DOTALL),
    "node": re.compile(r"^(--eval=|--print=).+$", re.DOTALL),
    "ruby": re.compile(r"^(-e).+$", re.DOTALL),
    "perl": re.compile(r"^(-[eE]).+$", re.DOTALL),
    "bun": re.compile(r"^(--eval=|--print=).+$", re.DOTALL),
    "php": re.compile(r"^(-r).+$", re.DOTALL),
    "deno": re.compile(r"^$"),
}
# Flags that take a word of their own, so it is not read as the script file. One table per
# interpreter, because `-I` and `-i` take no value in python, node or perl and one shared set let
# them swallow the `-c` after them and print the script whole. An unknown flag takes no value, so
# the word after it is met next; a word counts as the script file only when it looks like one
# (`_looks_like_script_file`), and anything else keeps the scan going toward the script flag.
_INLINE_VALUE_FLAGS: Final = {
    "python": frozenset({"-W", "-X"}),
    "node": frozenset(
        {"-r", "--require", "--import", "--loader", "--experimental-loader", "--env-file",
         "--max-old-space-size", "--conditions", "-C", "--stack-size"}
    ),
    "ruby": frozenset({"-r", "-I", "-C"}),
    "perl": frozenset({"-I", "-M", "-m"}),
    "bun": frozenset({"-r", "--preload", "--import", "--env-file", "--cwd", "-c", "--config"}),
    "php": frozenset({"-c", "-d", "-z"}),
    "deno": frozenset({"--ext", "--env", "--env-file", "--import-map", "--config", "-c"}),
}  # fmt: skip
_INLINE_PROGRAMS: Final = re.compile(
    r"^(?:(?P<python>(?:python|pypy)(?:\d+(?:\.\d+)?)?)|(?P<node>node|nodejs)|(?P<ruby>ruby)"
    r"|(?P<perl>perl)|(?P<bun>bun)|(?P<php>php\d*(?:\.\d+)?)|(?P<deno>deno))$"
)


_SCRIPT_FILE: Final = re.compile(r"[/\\]|\.(?:py|pyw|js|mjs|cjs|rb|pl|pm|ts)$")


def _looks_like_script_file(word: str) -> bool:
    return _SCRIPT_FILE.search(word) is not None


def _inline_start(words: list[str]) -> tuple[int, str]:
    """The first word that names a script interpreter, with its kind, or (-1, "").

    Scanned rather than read from `_program`, so `docker exec c python3 -c ...`, `timeout 10
    python3 ...` and `uv run --python 3.12 python -c ...` are found behind their wrappers. A
    word that only looks like one (`echo python`) hides a following flag's value on a tier 3
    line, which is the safe side to err on.
    """
    for at, word in enumerate(words):
        match = _INLINE_PROGRAMS.match(os.path.basename(word))
        if match is not None:
            return at, match.lastgroup or ""
    return -1, ""


def inline_script_words(words: list[str]) -> dict[int, str]:
    """The words that are a script given on the command line, by index, each with the text
    of its own flag that stays visible (`-c`, `--eval=`, or empty for a separate word).

    Read only before the script file or `-m` module, so `python -m pytest -c conf.ini` and
    `node deploy.js -e prod` name a script's own flags and are left alone.
    """
    start, kind = _inline_start(words)
    if not kind:
        return {}
    value_flags = _INLINE_VALUE_FLAGS[kind]
    if kind == "deno":
        return _deno_eval_script(words, start, value_flags)
    found: dict[int, str] = {}
    index = start + 1
    while index < len(words):
        word = words[index]
        if word == "--" or (kind == "python" and word == "-m"):
            break
        if not word.startswith("-"):
            # A path-like word right after an unlisted flag is taken as that flag's value
            # (`node --diagnostic-dir /tmp/x -e ...`), because ending the scan there printed the
            # script whole. The cost is a script's own flag value hidden on a tier 3 line
            # (`node --strict deploy.js -e prod`), which is the safe side.
            if _looks_like_script_file(word) and not words[index - 1].startswith("-"):
                break
            index += 1
            continue
        if _INLINE_SCRIPT_FLAG[kind].match(word):
            if index + 1 < len(words):
                found[index + 1] = ""
            index += 2
            continue
        joined = _INLINE_SCRIPT_JOINED[kind].match(word)
        if joined is not None:
            found[index] = joined.group(1)
        index += 2 if word in value_flags else 1
    return found


def _deno_eval_script(words: list[str], start: int, value_flags: frozenset[str]) -> dict[int, str]:
    """`deno eval [flags] SCRIPT`: every plain word after the subcommand and the listed flags'
    values. An unlisted flag's value looks like the script, and the script follows it, so
    naming only the first plain word printed the real script."""
    if words[start + 1 : start + 2] != ["eval"]:
        return {}
    found: dict[int, str] = {}
    index = start + 2
    while index < len(words):
        word = words[index]
        if not word.startswith("-"):
            found[index] = ""
        index += 2 if word in value_flags else 1
    return found


def fence_nonce() -> str:
    """A number drawn for one prompt, so its fences close only on the tag that carries it."""
    return secrets.token_hex(6)


def fenced(tag: str, text: str, *, nonce: str, **attributes: object) -> str:
    """`text` between `<tag ... id="nonce">` and `</tag id="nonce">`, each on its own line.

    Untrusted words that imitate a closing tag do not carry the nonce, so they cannot end the data
    early and put text where the prompt's instructions are. Attributes are written in the order
    given and are literals the caller writes, never untrusted text.
    """
    attrs = "".join(f' {key}="{value}"' for key, value in attributes.items())
    return f'<{tag}{attrs} id="{nonce}">\n{text}\n</{tag} id="{nonce}">\n'


# Ends text `cut_text` shortened, inside the cap, so a reader sees text is missing.
CUT_MARK: Final = "…"


def cut_text(value: str, cap: int, whole: int) -> tuple[str, bool]:
    """`value` made safe whole, stripped, and past `cap` cut to end in `CUT_MARK`;
    and whether it was cut.

    Made safe at `whole` before the cut, so a credential is redacted on all of
    its characters rather than on whatever half the cap leaves. Unlike
    `redact_clip`, the result never passes `cap`, mark included: a cut that would
    land inside a redaction marker, or inside the kept prefix in front of one,
    moves back to before that prefix rather than finishing the marker past the
    cap. The ask lane promises its caps exactly, and both of its ends run this
    function on the same text so the card and the answer cannot differ.
    """
    text = safe_text(value, whole).strip()
    if len(text) <= cap:
        return text, False
    limit = cap - len(CUT_MARK)
    head = text[:limit]
    # The window `redact_clip` searches, for the same reason.
    start, keep = _cut_marker(text, limit)
    if keep:
        head = text[: min(limit, start - keep)]
    elif start != -1:
        # Back over the kept prefix (`sk-ant-`, `AKIA`) and no further. No shape
        # keeps more than `_SECRET_MAX_KEEP` characters in front of its marker,
        # so a word glued to the key loses at most the difference. Stepping back
        # over every token character instead cut `'y' * 1995 + '_' + key` to
        # `…`, and made two options that differed early read the same.
        floor = max(start - _LEGACY_MAX_KEEP, 0)
        end = min(start, limit)
        # The gcloud prefix keeps a dot, which the token-character walk stops at.
        if text[max(start - 5, 0) : start] == "ya29.":
            end = min(end, start - 5)
        while end > floor and text[end - 1] in _TOKEN_CHARS:
            end -= 1
        head = text[:end]
    return head.rstrip() + CUT_MARK, True


def iso_epoch(value: Any) -> float | None:
    """One ISO-8601 string as epoch seconds, or nothing. **The repo-wide rule.**

    Every ISO timestamp Compass reads comes from outside it — a transcript, a
    SQLite column, a vendor's usage endpoint, a hook payload — and the one thing
    they do not agree on is whether the offset is there at all. So the rule is
    stated once, here, and the parsers that need it call this rather than
    `fromisoformat().timestamp()`:

    **An offset-less stamp is UTC.**

    That is a decision about which wrong answer is survivable, and it was made
    against measurement rather than taste (2026-08-06). Every source checked on a
    live machine sends an explicit offset, and every one of them sends `+00:00`:
    Claude and Pi transcript records, Copilot's `assistant_usage_events.created_at`,
    and all four `resets_at` fields on Anthropic's usage endpoint. So a naive stamp
    from any of them would be one of those same UTC values with the suffix dropped,
    and reading it as UTC recovers the right instant.

    `.timestamp()` on a naive datetime does the opposite: it reads the value as
    *server-local*. In UTC+8 that is an eight-hour error in the direction that
    matters most, making a stamp look older than it is — old enough to fall out of
    an activity window and hide a live session, which is the failure this codebase
    treats as the worst kind.

    Display is unaffected and stays local: `sessions.format_reset` and
    `lifecycle` both `.astimezone()` an epoch value for rendering. This function is
    about reading an instant, not about showing one.

    `Z` is normalized because `fromisoformat` rejected it before Python 3.11 and
    the floor is 3.12; keeping the substitution costs nothing and documents the
    spelling vendors actually send.
    """
    if not isinstance(value, str):
        return None
    text = value.replace("Z", "+00:00") if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.timestamp()


def parse_ts(ts: Any) -> float | None:
    """One ISO-8601 record stamp as epoch seconds, or nothing.

    An offset-less stamp is read as **UTC**, which is the repo-wide rule for every
    ISO string arriving from outside (see `iso_epoch`). Without the explicit
    `tzinfo`, `.timestamp()` reads a naive value as *server-local*, so the same
    transcript produced a reading that moved with the reader's timezone — eight
    hours out in UTC+8, which is enough to place a live turn outside the activity
    window and hide the session.
    """
    return iso_epoch(ts)


def parse_utc_sql(value: Any) -> float:
    """One SQL datetime as epoch seconds, or 0.

    SQLite has no timestamp type, so these arrive as text and usually without an
    offset. Same rule as everywhere else: no offset means UTC. The space-for-T
    substitution is what makes `fromisoformat` accept SQLite's own default
    spelling; 0 rather than None because the callers window on this and treat 0 as
    "not in the window".
    """
    return iso_epoch(str(value).replace(" ", "T")) or 0


def norm_epoch(value: Any) -> float:
    """One record's timestamp in seconds, or 0 for "not observed".

    Bools and non-finite floats are refused alongside the obvious rubbish, and
    both were reachable. `isinstance(True, int)` is true and `True <= 0` is
    false, so a JSON `true` in a store file became the epoch 1. A NaN passes
    every comparison it is given, so it walked through both guards a reading
    uses to decide whether a session had settled and published a final verdict
    on a session that had not ended.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    if not math.isfinite(value) or value <= 0:
        return 0
    return value / 1000 if value > 1e12 else value


EXTRACT_TEXT_CAP_CHARS: Final = 2000


def extract_text(value: Any, depth: int = 0, *, cap: int = EXTRACT_TEXT_CAP_CHARS) -> str:
    """One record's text, bounded.

    The bound is on both branches, which it was not: a list of blocks was capped
    and a bare string was returned whole. A prompt is a bare string on most
    harnesses and there is no bound on how long one is, so `safe_text` scanned
    the entire pasted file to publish 140 characters of it, and the Codex
    instruction walk ran `states_work` and `injected_prompt` over the same. The
    default is 2,000 because that is what the list branch already used, and it is
    fourteen times the widest field anything downstream publishes.

    `cap` exists because a caller that reads the text for a SIGNAL rather than
    for publication needs a different bound, and the default silently took one
    away: the observer scans the newest assistant message for a block indicator
    anywhere in it, so a 2,000-character bound made an indicator past that offset
    unreachable and the block field came back empty. A caller passing its own cap
    has to be able to vouch for it, which is why this is keyword-only.
    """
    if depth > 4 or value is None:
        return ""
    if isinstance(value, str):
        return value[:cap]
    if isinstance(value, list):
        parts = (extract_text(item, depth + 1, cap=cap) for item in value)
        return " ".join(part for part in parts if part)[:cap]
    if isinstance(value, dict):
        for key in ("text", "content", "message", "prompt", "value"):
            if key in value:
                text = extract_text(value[key], depth + 1, cap=cap)
                if text:
                    return text
    return ""


def as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def message_dict(record: Any) -> dict[str, Any]:
    return as_dict(as_dict(record).get("message"))


def alnum(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def size_in_kb(byte_count: int) -> str:
    """Round a byte count to whole KB on the board's 1,024-byte scale."""
    if 0 < byte_count < 1024:
        return "<1 KB"
    return f"{(byte_count + 512) // 1024:,} KB"


def record_fingerprint(record: Any) -> bytes:
    raw = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8", "replace"
    )
    return hashlib.blake2b(raw, digest_size=16).digest()


def gemini_records(record: Any) -> tuple[Any, ...]:
    snapshot = record.get("$set")
    messages = snapshot.get("messages") if isinstance(snapshot, dict) else None
    if isinstance(messages, list):
        return tuple(message for message in messages if isinstance(message, dict))
    return (record,)


def incremental_gemini_records(
    record: Any,
    state: dict[str, Any],
) -> tuple[Any, ...]:
    snapshot = record.get("$set")
    messages = snapshot.get("messages") if isinstance(snapshot, dict) else None
    if not isinstance(messages, list):
        return (record,)
    messages = tuple(message for message in messages if isinstance(message, dict))
    previous_count = state["gemini_snapshot_count"]
    start = 0
    if (
        previous_count
        and len(messages) >= previous_count
        and record_fingerprint(messages[previous_count - 1]) == state["gemini_snapshot_tail"]
    ):
        start = previous_count
    state["gemini_snapshot_count"] = len(messages)
    state["gemini_snapshot_tail"] = record_fingerprint(messages[-1]) if messages else None
    return messages[start:]


def model_signal(record: dict[str, Any], harness: str, limit: int) -> str | None:
    """The model one transcript record declares, bounded, or nothing.

    Codex re-declares the model at the head of every turn, in a `turn_context`
    record written one to six lines after each `task_started`. The last such
    record a rollout carries is therefore the model the session is running on
    now, which is the only question this answers: it reports a value, not a
    history, so a caller keeps the newest hit and does not compare it to the
    ones before it.

    Gated on the harness for the reason `_turn_signal` is gated: `scan_turns`
    runs this over five harnesses' transcripts, and an ungated read would let
    any of them publish a model out of a record that merely shares a type name.

    Nothing is inferred. A harness with no such record, a payload with no
    `model`, a non-string value, and a string that bounds away to nothing all
    yield None, which every consumer reads as "not measured" rather than as a
    statement about which model ran.
    """
    if harness != "codex" or record.get("type") != "turn_context":
        return None
    value = as_dict(record.get("payload")).get("model")
    if not isinstance(value, str):
        return None
    # Untrusted vendor text on its way to the DOM: bounded here, escaped again
    # at the render site.
    return safe_text(value, limit).strip() or None


def usage_signal(record: dict[str, Any], harness: str) -> int | None:
    """The measured output tokens one transcript record reports, or nothing.

    Claude assistant records are the only scanner input with a reviewed usage
    shape. The harness gate is part of the contract: ``scan_turns`` feeds records
    from five harnesses through this function, and a coincidentally Claude-shaped
    record from another one must not turn an unmeasured session into a zero-token
    session.

    Zero is a real reading when the record explicitly reports it. Missing,
    negative, boolean, and non-integer values are unmeasured and return None.
    """
    if harness != "claude" or record.get("type") != "assistant":
        return None
    value = as_dict(message_dict(record).get("usage")).get("output_tokens")
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def tool_outcome(
    record: dict[str, Any], harness: str, limit: int
) -> tuple[dict[str, str], list[tuple[str, bool]]]:
    """The tool calls a record issues and the outcomes a record reports, as
    ``({tool_use_id: tool name}, [(tool_use_id, failed)])``.

    Claude only. Every other harness gets two empty containers, which read as
    "not measured" rather than as "nothing failed": Codex's tool-output records
    carry no error field at all (measured over 15 local rollouts), Copilot's
    analyzer sees no tool-end record, and Droid's block shape looks the same as
    Claude's but no failing Droid call has ever been captured — unmeasured
    semantics do not ship here. Gated on the harness for the same reason
    `_turn_signal` and `model_signal` are: `scan_turns` runs this over five
    harnesses' transcripts, and it is also the cheap way to keep the cost of
    walking content blocks off the four that would learn nothing from it.

    The name and the outcome arrive on different records — the name on the
    `tool_use` block, `is_error` on the `tool_result` block that points back at
    its id — so the id is the only join between them and both halves are
    returned rather than one flattened answer.

    A tool NAME, never its input. The input is the user's command text, and
    nothing here needs it: the consumer counts a run and names the tool it ran
    (see docs/design-runtime-architecture.md for who owns that count).
    """
    if harness != "claude" or record.get("type") not in ("assistant", "user"):
        return ({}, [])
    content = message_dict(record).get("content")
    if not isinstance(content, list):
        return ({}, [])
    calls: dict[str, str] = {}
    results: list[tuple[str, bool]] = []
    for block in content:
        if not isinstance(block, dict):
            continue
        block_type = block.get("type")
        if block_type == "tool_use":
            block_id, name = block.get("id"), block.get("name")
            if isinstance(block_id, str) and block_id and isinstance(name, str):
                # Untrusted vendor text on its way to the DOM: bounded here,
                # escaped again at the render site.
                bounded = safe_text(name, limit).strip()
                if bounded:
                    calls[block_id] = bounded
        elif block_type == "tool_result":
            block_id = block.get("tool_use_id")
            if isinstance(block_id, str) and block_id:
                results.append((block_id, bool(block.get("is_error"))))
    return (calls, results)


def _turn_signal(record: dict[str, Any], harness: str) -> tuple[str, Any] | None:
    record_type = record.get("type")
    if harness == "codex":
        if record_type != "event_msg":
            return None
        payload = as_dict(record.get("payload"))
        payload_type = payload.get("type")
        if payload_type == "task_started":
            return ("start", payload.get("started_at"))
        if payload_type in ("task_complete", "turn_aborted"):
            return ("end", None)
        return None
    if harness == "copilot":
        if record_type == "user.message":
            return ("prompt", None)
        if record_type in ("session.task_complete", "session.shutdown", "abort"):
            return ("end", None)
        return None
    if harness == "gemini":
        if record_type != "user":
            return None
        content = record.get("content")
        if isinstance(content, list) and any(
            isinstance(item, dict) and "functionResponse" in item for item in content
        ):
            return None
        return ("prompt", None)
    if harness == "droid":
        if record_type != "message":
            return None
        message = message_dict(record)
        if message.get("role") != "user":
            return None
        content = message.get("content")
        if isinstance(content, list) and any(
            isinstance(item, dict) and item.get("type") == "tool_result" for item in content
        ):
            return None
        return ("prompt", None)
    if record_type != "user" or record.get("isMeta"):
        return None
    content = message_dict(record).get("content")
    if isinstance(content, list) and any(
        isinstance(item, dict) and item.get("type") == "tool_result" for item in content
    ):
        return None
    # Both names are also in `_CLAUDE_USER_TAGS`, and the duplication is
    # deliberate: this is a RECORD rule and that is a TEXT rule. Here the whole
    # record is discarded before any turn is counted; there the leading tag
    # merely disqualifies the text from standing in for a person's intent. The
    # tag set covers seven further names this must NOT refuse, so it cannot be
    # read from there — but a name added here belongs in both.
    if isinstance(content, str) and content.lstrip().startswith(
        ("<local-command-stdout>", "<local-command-caveat>")
    ):
        return None
    return ("prompt", None)


# ---------------------------------------------------------------------------
# Harness-injected prompts
#
# A "user" record is not the same thing as an operator instruction. Every
# harness writes its own machinery into that channel — skill bodies, hook
# feedback, compaction summaries, subagent notifications — and a reader that
# treats those as things a person said reports the wrong goal, the wrong stage,
# and the wrong idea of who is waiting on whom.
#
# The lists below were derived rather than guessed, and
# `scripts/derive_prompt_shapes.py` is the code that derived them — kept, so a
# reviewer can re-run it against their own store rather than take these on
# trust. Every count below is one of its outputs, re-derived 2026-08-27; every
# entry carries one, and nothing without one is here.
#
# **Which records were counted**, because the two halves count different ones:
#
#   Codex   458 `rollout-*.jsonl` files. The user set counts LEADING tags over
#           the union of two populations — 1,007 `event_msg`/`user_message`
#           texts and 1,734 `response_item` message texts with `role: "user"`.
#           A union rather than a choice because the record shape moved mid-CLI,
#           and it DOUBLE-COUNTS: a build that writes both spells one prompt
#           twice, and 974 of the 1,007 `event_msg` prompts have a matching
#           `response_item`. So these are occurrences of a shape, not prompts.
#   Codex   1,826 `response_item` message texts with `role: "developer"`, for
#           the developer set below.
#   Claude  211,669 user-role texts across 3,774 transcripts matching the
#           collector's own glob.
#
# A live store only grows, so re-running the script produces slightly larger
# figures than these. What has to keep holding is the SHAPE of each claim — which
# tag leads, which never does, which population a count is over — not the digits.
#
# The two harnesses do not share a vocabulary, which is why there are two sets
# rather than one. Codex spells its injections with underscores
# (`<recommended_plugins>`) and Claude with hyphens (`<local-command-caveat>`);
# only five names appear in both. An unmeasured harness gets the union, because
# there is no evidence to narrow it and every name in either set is machinery no
# operator opens a prompt with.

# `<image>` is a WRAPPER, not a rejection. All 36 Codex records that open with
# one carry real operator text after it, so rejecting on the tag would drop
# genuine prompts. Claude spells the same thing in plain text, in three
# populations that behave differently and were once counted as one:
#
#   `[Image: source: /path/…]`  387 records, 387 of them nothing but markers
#   `[Image source: /path/…]`   9 records, all 9 nothing but markers
#   `[Image #1]`                135 records, 134 carrying operator text after it
#
# The first two reach the empty-after-stripping rejection; the third is why this
# is a wrapper at all, and why the separator is a character class rather than a
# literal colon — `#` follows a space, not a colon. The attribute matcher is
# loose because Codex writes `name=[Image #1]` unquoted, spaces and `#` and `]`
# included.
_PROMPT_IMAGE_WRAPPER_RE = re.compile(
    r"^\s*(?:<image\b[^>]*>\s*(?:</image>)?|\[Image[:\s][^\]]*\])\s*",
    re.IGNORECASE,
)

# Only a tag that opens the text, so prose merely containing markup later on is
# left alone. The trailing class separates `<skill>` from a sentence beginning
# "<3 this".
_PROMPT_LEADING_TAG_RE = re.compile(r"^</?([A-Za-z][A-Za-z0-9_-]*)[\s>/]")

# The slash-command tags — `<command-message>`, `<command-name>`,
# `<command-args>` — are deliberately absent from both sets. They WRAP the
# operator's intent rather than replacing it: a slash command is what the
# person asked for, spelled in the harness's own markup. `transcripts.prompt_title`
# already owns rendering them, through a dedicated `_COMMAND_NAME_RE` /
# `_COMMAND_ARGS_RE` path that reads the bytes back out as
# `/claude-code-review 1287 - with a fresh pair of eyes...`, so rejecting them
# here would have left two primitives in one runtime disagreeing about the same
# record. Measured before removal: 1,493 of 15,109 `_turn_signal`-reachable
# Claude prompts carried a `<command-name>` with non-empty `<command-args>` and
# every one was rejected, which left 213 of 3,100 collector-gated sessions with
# no recoverable operator intent at all.
#
# The observed record's event builder (`project_context._instruction_event`)
# reads them through `transcripts.command_direction`, which renders with
# `prompt_title` and refuses a local command and a `harness_control` name, so a
# skill command is a later direction and a person entry while `/clear` is
# neither. Before that it kept the record and published nothing from it, every
# line opening with `<` (DRC-4764). Compass's own command (`compass_command`) is
# neither as well: the reader asked Compass, so the parser refuses it as it
# refuses injected text.
#
# `<teammate-message>` stays listed, and the cost is accepted rather than
# overlooked: a message from another agent is not the operator's instruction,
# so the 563 sessions carrying one show nothing from it.

# Measured LEADING a Codex user-role record, over the union described above.
_CODEX_USER_TAGS = frozenset(
    {
        "recommended_plugins",  # 226
        "skill",  # 99
        "teammate-message",  # 90
        "environment_context",  # 42
        "subagent_notification",  # 36
        "task-notification",  # 34
        "local-command-stdout",  # 18
        "bash-input",  # 14
        "bash-stdout",  # 14
        "user_shell_command",  # 5
        "turn_aborted",  # 3 here, and 52 leading a developer-role record
        # 83 over a later local corpus (codex-cli 0.149 to 0.164), every one written by Codex:
        # 55 `source="user_goal"` lines restating a `/goal` action, 27 `source="goal"` goal
        # continuation instructions, 1 `source="daemon_recovery"`. The goal itself is published
        # as `session_goal` (`claude_data._codex_goal_event`).
        "codex_internal_context",
    }
)

# Measured in the same rollouts, but on a `developer`-role record rather than a
# user-role one. They are listed because the role a Codex build files an
# injection under has already moved once — `turn_aborted` appears under both —
# and the cost is asymmetric: an unlisted tag renders harness markup as a
# person's words, while a listed one that never arrives costs nothing.
#
# LEADING counts, which is the only kind that can make `injected_prompt` fire.
# These were containment counts before, and the difference is not cosmetic: two
# of the seven lead 0 records and can never fire at all, and reading a
# containment count as evidence for a leading rule is what hid
# `collaboration_mode` — 122 containments, 53 of them leading — until someone
# counted the two separately. The zero pair stays for the asymmetry above, but it
# is labelled rather than left looking measured.
_CODEX_DEVELOPER_TAGS = frozenset(
    {
        "permissions",  # 338
        "multi_agent_mode",  # 326
        "skills_instructions",  # 80
        "collaboration_mode",  # 53
        "app-context",  # 2
        "apps_instructions",  # 0 leading (281 contained) — defensive only
        "plugins_instructions",  # 0 leading (244 contained) — defensive only
    }
)

# Measured LEADING a Claude user-role record.
#
# Four of these nine — 1,917 of the 5,393 occurrences — sit on records
# `_turn_signal` already refuses, so they earn their place only on the readers
# that do not go through it (`observer._message_from` is the one that matters).
# The overlap is marked per entry rather than pruned: the two predicates answer
# different questions, and a name dropped here because one caller happens to
# reject it would silently un-reject it for the other.
_CLAUDE_USER_TAGS = frozenset(
    {
        "task-notification",  # 1804
        "teammate-message",  # 1184
        "local-command-caveat",  # 1065, all refused by `_turn_signal`
        "local-command-stdout",  # 621, all refused by `_turn_signal`
        "bash-input",  # 242
        "bash-stdout",  # 241
        "system-reminder",  # 227, 223 of them refused by `_turn_signal`
        # The fourth refused entry, and the header's total needs it: 1,065 + 621
        # + 223 + 8 = 1,917.
        "channel",  # 8, all refused by `_turn_signal` — a Slack-plugin envelope
        "local-command-stderr",  # 1
    }
)

_INJECTED_TAGS = {
    "codex": _CODEX_USER_TAGS | _CODEX_DEVELOPER_TAGS,
    "claude": _CLAUDE_USER_TAGS,
}
_ANY_INJECTED_TAG = frozenset[str]().union(*_INJECTED_TAGS.values())

# Injections no tag regex can reach, because the harness writes them as prose.
# Shared across harnesses rather than split: two were measured in both corpora,
# none of the rest is a phrase an operator opens a prompt with, so splitting
# would buy nothing and would make a harness that borrows another's wording
# silently wrong.
_INJECTED_PROMPT_PREFIXES = (
    "# AGENTS.md instructions",  # codex 165
    "Analyze this conversation and determine",  # claude 1084
    "Another Claude session sent a message:",  # codex 130, claude 645
    "Base directory for this skill:",  # claude 3057
    "Caveat: The messages below were generated by the user while running",  # claude 43
    "Stop hook feedback:",  # claude 581
    "This session is being continued from a previous conversation",  # claude 356
    "[Request interrupted by user",  # codex 4, claude 297
    "[external_agent_tool_result]",  # codex 4
)

# Matched whole rather than as a prefix. All 97 occurrences over the Claude
# population above are exactly this word, and as a prefix it would reject
# "Warmup the cache before the run", which is an operator saying something.
#
# Subagent-only: all 97 are `isSidechain` records, 0 arrive on a Codex rollout,
# and `_turn_signal` already refuses 12 of the 97. So the rule matters to the
# readers that see a subagent's own transcript and to nothing else.
_INJECTED_PROMPTS = frozenset({"Warmup"})


# Trimmed off both ends before anything is matched against the vocabularies.
# `str.strip()` removes whitespace and NONE of these is whitespace to Python, so
# a single U+FEFF in front of `<system-reminder>` defeated the leading-tag regex,
# the prose prefixes and the whole-body set — all three branches of
# `injected_prompt` at once, and it is the one degenerate class that fails OPEN:
# the answer becomes "the operator said this", and harness machinery is published
# as a goal. `safe_text` strips most of the same set, but it runs after this on
# every path that reads a prompt.
#
# The set is whitespace, the zero-width space, the directional marks and the bidi
# ranges, plus U+2060 and U+FEFF: both are invisible joiners no prompt
# legitimately opens with. U+200C and U+200D stay out for the reason
# `_UNSAFE_CHARS` gives — they are orthographic.
_PROMPT_TRIM_CLASS = "\\s\\ufeff\\u200b\\u2060\\u200e\\u200f\\u202a-\\u202e\\u2066-\\u2069"
_PROMPT_TRIM_RE = re.compile(f"^[{_PROMPT_TRIM_CLASS}]+|[{_PROMPT_TRIM_CLASS}]+$")


def strip_prompt_wrappers(text: str) -> str:
    """Peel the harness's image markers off the front of a user prompt.

    Repeatedly, because one message can carry several screenshots and each
    arrives as its own marker. What is left is either the operator's own words
    or nothing at all.
    """
    stripped = _PROMPT_TRIM_RE.sub("", text)
    while True:
        shorter = _PROMPT_TRIM_RE.sub("", _PROMPT_IMAGE_WRAPPER_RE.sub("", stripped, count=1))
        if shorter == stripped:
            return stripped
        stripped = shorter


# Claude Code 2.1.305 stores a paste in the user record's content string as
# `\n\n<pasted_content id="N">\nTEXT\n</pasted_content>\n`, with whatever the reader typed around
# it. Only the two tags are the harness's; the text between them is the reader's, or Compass's for
# a correction pasted back. The attribute list is matched loosely because the shape is measured,
# not documented, and a tag name that only begins the same (`pasted_contents`) is another tag.
_PASTE_TAG_RE = re.compile(r"</?pasted_content(?:\s[^<>]*)?>")


def strip_paste_wrapper(text: str) -> str:
    """The text with the harness's paste tags taken off, trimmed as `strip_prompt_wrappers` does.

    Two readers hold the same rule: what the page quotes of a direction, and the digest that
    recognises a correction pasted back, so a wrapper never reaches either.
    """
    return _PROMPT_TRIM_RE.sub("", _PASTE_TAG_RE.sub("", text))


# Compass's own command, typed. Claude Code 2.1.318 writes it as one string opening with
# `<command-message>` and naming the skill in `<command-name>`, headless and interactive alike
# (docs/captures/claude/skill-action-shapes-2.1.318-macos.jsonl). Keyed on that name and never on
# `attributionSkill`: after the model starts the skill itself, that field stays on the agent's
# later work in the same turn, so it cannot say where Compass's turn ends.
COMPASS_COMMAND: Final = "/compass:compass"
_COMMAND_NAME_FIELD_RE = re.compile(r"<command-name>\s*(.*?)\s*</command-name>", re.DOTALL)


_CODEX_COMPASS_ACTIONS: Final = frozenset(
    {
        "summary",
        "summary update",
        "summary again",
        "summaries off",
        "goal",
        "project",
        "sessions",
        "sessions waiting",
        "drift",
        "drift again",
        "monitor on",
        "monitor off",
        "pause",
    }
)


_CODEX_IMAGE_OPEN_RE = re.compile(r'<image name=\[Image #[1-9][0-9]*\] path="[^"\r\n]+">')


def codex_compass_action(content: Any) -> str | None:
    """The closed action of a whole typed `$compass <closed action>` in Codex's user text.

    Spaces and letter case are folded, as the typed guard folds them; None for anything else.

    CLI 0.167.0 exec records no skill marker: both captured user shapes carry text blocks
    (docs/captures/codex/skill-action-shapes-0.167.0-macos.jsonl). Read their complete original
    text, before redaction or clipping can turn a prose mention into a whole command. Case and
    whitespace follow the typed guard; action names follow the skill's Terminal actions table.
    The image companion capture (skill-action-image-shapes-0.167.0-macos.jsonl beside it)
    supplies image blocks and exact harness wrapper forms to ignore. Only one text block may
    remain; extra text is a direction. This recognises a user message only, never the agent's
    turn or its output.
    """
    if isinstance(content, str):
        text = content
    elif isinstance(content, list) and content:
        texts = []
        for block in content:
            if not isinstance(block, dict):
                return None
            kind = block.get("type")
            if kind in ("input_image", "local_image"):
                continue
            if kind not in ("input_text", "text") or not isinstance(block.get("text"), str):
                return None
            value = block["text"]
            if value == "</image>" or _CODEX_IMAGE_OPEN_RE.fullmatch(value):
                continue
            texts.append(value)
        if len(texts) != 1:
            return None
        text = texts[0]
    else:
        return None
    folded = " ".join(text.split()).casefold()
    action = folded[len("$compass ") :] if folded.startswith("$compass ") else ""
    return action if action in _CODEX_COMPASS_ACTIONS else None


def codex_compass_command(content: Any) -> bool:
    """A whole typed `$compass <closed action>` in Codex's ordinary user text.

    CLI 0.167.0 exec records no skill marker: both captured user shapes carry text blocks
    (docs/captures/codex/skill-action-shapes-0.167.0-macos.jsonl). `codex_compass_action` holds
    the reading of their complete original text.
    """
    return codex_compass_action(content) is not None


def compass_command(text: object) -> bool:
    """Whether a user record's text is the reader typing Compass's own command, any action.

    The reader asked Compass, not the agent, so it is not the reader's message to the session:
    it publishes no entry and is no prompt to adopt, offer or show as the last one. Prose naming
    the command, a project skill called `compass` and another plugin's skill are not it.
    """
    if not isinstance(text, str) or not text.lstrip().startswith("<command-message>"):
        return False
    name = _COMMAND_NAME_FIELD_RE.search(text)
    return name is not None and name.group(1) == COMPASS_COMMAND


def compass_command_record(record: Any) -> bool:
    """A main-thread Claude Code prompt record that is the reader typing Compass's command.

    Only the captured shape: a prompt record (`_turn_signal`, which refuses `isMeta` records and
    tool results) whose content is one string and which carries no `toolUseResult`
    (docs/captures/claude/skill-action-shapes-2.1.318-macos.jsonl, `"content": "str"`). A tool's
    output that opens with the same tags is something the agent read, not the reader typing.
    """
    if not isinstance(record, dict) or record.get("isSidechain") or "toolUseResult" in record:
        return False
    if _turn_signal(record, "claude") != ("prompt", None):
        return False
    content = message_dict(record).get("content")
    return isinstance(content, str) and compass_command(content)


def claude_prompt_record(record: Any) -> bool:
    """A main-thread Claude Code record that starts a turn: typed or harness-injected."""
    return (
        isinstance(record, dict)
        and not record.get("isSidechain")
        and _turn_signal(record, "claude") == ("prompt", None)
    )


def person_prompt_record(record: Any) -> bool:
    """A main-thread Claude Code prompt the reader typed to the session: the record after which
    `claude_data.analyze_transcript` reads `last-prompt` again: those records repeat the command
    until the reader types. Harness-injected prompts and the command are not one."""
    if not isinstance(record, dict) or record.get("isSidechain"):
        return False
    signal = _turn_signal(record, "claude")
    if not signal or signal[0] != "prompt":
        return False
    body = extract_text(message_dict(record).get("content")).strip()
    return bool(body) and not injected_prompt(body, "claude") and not compass_command(body)


def peer_prompt(record: Any) -> tuple[str, str] | None:
    """A message another local Claude Code session sent this one, as (text, sender), or None.

    Only the captured shape of a verified local peer: a main-thread `user` record marked
    `isMeta` whose `origin` has kind `peer`, `verifiedLocal` true, and a string `body` and
    `name` (docs/captures/claude/peer-message-shapes-2.1.337-macos.jsonl). `body` is the text
    the sending session wrote, without the envelope or the harness lines around it, and `name`
    is that session's name. The reader typed none of it, so this is never a person's prompt:
    `_turn_signal` still refuses the record, and only the first-prompt read takes it, under
    a sender
    ([DEC-22](docs/design-reading-a-session.md#amended-2026-12-07-owner-a-message-another-session-sent-may-draft-the-goal)).
    """
    if (
        not isinstance(record, dict)
        or record.get("type") != "user"
        or record.get("isMeta") is not True
        or record.get("isSidechain") is True
    ):
        return None
    origin = record.get("origin")
    if (
        not isinstance(origin, dict)
        or origin.get("kind") != "peer"
        or origin.get("verifiedLocal") is not True
    ):
        return None
    body, name = origin.get("body"), origin.get("name")
    if not isinstance(body, str) or not isinstance(name, str):
        return None
    body, name = body.strip(), " ".join(name.split())
    # A name with nothing visible in it (only format or control characters) names no one.
    if not body or not any(unicodedata.category(c)[0] not in "CZ" for c in name):
        return None
    return body, name


def injected_prompt(text: str, harness: str) -> bool:
    """Is this user-record text the harness talking, rather than the operator?

    True means the record is machinery: a skill body, a hook's feedback, a
    compaction summary, an envelope around something else. Callers use it to
    decide what may stand in for a person's intent, so a false positive costs a
    real prompt and a false negative reports markup as a goal.

    `observer._is_generic_opener` asks the same question of a different thing —
    a real user message that states no goal — and keeps its own short list. The
    two are deliberately disjoint and deliberately separate; that function's
    docstring owns why.
    """
    body = strip_prompt_wrappers(text)
    if not body:
        return True
    tag = _PROMPT_LEADING_TAG_RE.match(body)
    if tag:
        return tag.group(1).casefold() in _INJECTED_TAGS.get(harness, _ANY_INJECTED_TAG)
    return body in _INJECTED_PROMPTS or body.startswith(_INJECTED_PROMPT_PREFIXES)


# ---------------------------------------------------------------------------
# The instruction line
#
# Widths first, in one place, because they were in two and drifted: the 80 was
# applied inside `transcripts.analyze_codex_transcript` and the 140 at
# `collectors/codex.py`, so no reader could see both at once.
#
# 140 is the width `last_prompt` has always been clipped to and is kept rather
# than rederived; 80 is the width `transcripts.prompt_title` already defaults to.
PROMPT_TITLE_CAP_CHARS: Final = 80
LAST_PROMPT_CAP_CHARS: Final = 140
# The line-2 cap. It lives here rather than in `config` because the width is not
# a tuning knob — it is the same untrusted-text bound `last_prompt` carries, on a
# field published beside it — and `config.py` is a documented merge hotspot.
INSTRUCTION_CAP_CHARS: Final = 140

# Lexicon of low-content tokens that appear in prompts that carry no work.
# Extracted from 293 hand-reviewed distinct short prompts in a corpus of 3,774
# Claude transcripts and 458 Codex rollouts, measured 2026-08-27. Words that
# appeared ONLY in "bare continuations" — prompts where the operator told the
# agent to proceed without stating new work — were kept; words that appeared in
# ANY contentful short prompt were rejected, which eliminated false positives like
# "ready" (contentful: "ready to review PR #123") and "run" (contentful: "run the
# integration tests").
#
# A prompt reads as a bare continuation when ALL its tokens (first line only,
# lowercased, stripped of punctuation) appear in this set AND it contains ≤8
# tokens. Both conditions are required: "better" alone would reject prompts about
# code changes, and "better this way than that way" would accept a pasted quote
# that names a choice. The 8-token cap is the one threshold set by data: 924 of
# 925 mid-flight continuation prompts have ≤8 tokens; 402 contentful prompts
# exceed it, with the shortest at 9.
#
# Char counts and word counts alone were measured and rejected: <40 chars would
# replace 402 good lines to fix 81 bad ones. The vocabulary replaces 81 bad ones
# and 9 good ones (98.9% precision, 91.2% recall among the hand-reviewed set).
_CONTINUATION_VOCABULARY: Final = frozenset(
    {
        "yes",
        "yeah",
        "yep",
        "ya",
        "y",
        "no",
        "nope",
        "ok",
        "okay",
        "k",
        "sure",
        "fine",
        "cool",
        "great",
        "nice",
        "perfect",
        "awesome",
        "please",
        "thanks",
        "thank",
        "you",
        "thx",
        "continue",
        "continuing",
        "proceed",
        "proceeding",
        "execute",
        "executing",
        "go",
        "going",
        "ahead",
        "run",
        "start",
        "do",
        "doit",
        "it",
        "this",
        "that",
        "these",
        "those",
        "them",
        "all",
        "both",
        "again",
        "more",
        "next",
        "now",
        "then",
        "and",
        "or",
        "so",
        "approve",
        "approved",
        "approval",
        "accept",
        "accepted",
        "confirm",
        "confirmed",
        "confirmation",
        "looks",
        "look",
        "sounds",
        "sound",
        "good",
        "better",
        "right",
        "correct",
        "im",
        "i",
        "m",
        "am",
        "is",
        "are",
        "was",
        "were",
        "be",
        "lets",
        "let",
        "s",
        "us",
        "we",
        "keep",
        "carry",
        "on",
        "forward",
        "try",
        "retry",
        "rerun",
        "re",
        "same",
        "as",
        "before",
        "option",
        "a",
        "b",
        "c",
        "d",
        "e",
        "1",
        "2",
        "3",
        "4",
        "5",
        "6",
        "7",
        "8",
        "9",
        "0",
        "of",
        "course",
        "with",
        "the",
        "your",
        "my",
        "agree",
        "agreed",
        "send",
        "sent",
        "post",
        "posted",
        "push",
        "pushed",
        "ship",
        "shipped",
        "sequence",
        "subagent",
        "driven",
        "ultrathink",
        "ultracode",
        "hi",
        "hello",
        "hey",
    }
)

_CONTINUATION_PUNCT_RE: Final = re.compile(r"[^a-z0-9']+")


def bare_continuation(text: str) -> bool:
    """Does this prompt carry an instruction, or only tell the agent to go on?

    True for "proceed" and "yes, do that"; false for "resolve the blocker and
    create the pr". Callers use it to decide whether a labelled second line
    earns its space, never to replace what the operator actually said.

    Give it a RENDERED line, not a raw record. A slash command arrives as sixty
    characters of markup that counts as six words and reads as a continuation,
    while the line a person sees is `/burndown DRC-4266 and the board`.
    `transcripts.states_work` is the pairing that gets this right.

    Measured on 3,774 Claude transcripts and 458 Codex rollouts, 2026-08-27:
    the vocabulary-based approach rejects 81 bare continuations (91.2% recall) and
    9 contentful prompts (98.9% precision), against 58 contentful false negatives
    for a word-count threshold.
    """
    stripped = strip_prompt_wrappers(text)
    # First line only, because a multi-line continuation might have detail below
    # the headline — "yes\n details here" — and the count should ignore it.
    first_line = stripped.split("\n")[0]
    # Tokens are case-insensitive and stripped of non-alphanumeric chars (except
    # apostrophes, which are orthographic in contractions).
    tokens = [w for w in _CONTINUATION_PUNCT_RE.split(first_line.lower()) if w]
    if not tokens:
        return True
    # All tokens must be in the vocabulary AND count must be ≤8.
    return len(tokens) <= 8 and all(w in _CONTINUATION_VOCABULARY for w in tokens)


# A rendered directive that is one slash-command token and nothing else. The
# name is matched against the set below; the shape only isolates it.
_BARE_COMMAND_RE = re.compile(r"^/([A-Za-z0-9][A-Za-z0-9:._-]*)$")

# Slash commands that drive the harness rather than the work, with their
# occurrence counts as the last published goal in the local corpus. Shared
# across harnesses rather than split per harness, on the same reasoning as the
# injected-prose prefixes above: `clear` and `login` were measured in both, and
# none of the rest is a name one harness could mean differently.
_HARNESS_CONTROL_COMMANDS: Final = frozenset(
    {
        "add-dir",  # claude 2
        "clear",  # claude 72, codex 1
        "context",  # claude 2
        "exit",  # claude 7
        "insights",  # claude 1
        "login",  # claude 70, codex 3
        "mcp",  # claude 11
        "model",  # claude 5
        "plugin",  # claude 21
        "reload-plugins",  # claude 7
        "reload-skills",  # claude 1
        "stickers",  # claude 1
    }
)


def harness_control(rendered: str | None) -> bool:
    """Whether a *rendered* directive drives the harness rather than the work.

    Applied to what `transcripts.prompt_title` produces, not to the raw record:
    the raw spelling is `<command-name>/clear</command-name>` and the value
    actually published is `/clear`, so a predicate reading the raw text never
    meets the one the page shows.

    A measured name list and NOT the structural rule "a bare command carries no
    arguments, so it carries no goal". That rule was checked against the same
    corpus and is wrong: bare-command goals are also skill invocations —
    `/create-pr`, `/security-review` — and a skill invoked with no arguments is
    exactly what the operator asked for. Compass's own `/compass:compass` was the
    third example until 2026-11-05: it asks Compass, not the agent, and
    `compass_command` now keeps it out of every surface without making it a
    control, so a goal still drafts from the prompt after it. Argument-carrying
    commands are untouched either way; `prompt_title` renders those as
    `/code-review 1287 with fresh eyes`, which never matches here.

    Lives in `records` rather than in any caller because three surfaces publish
    the same reading of the same directive: `observer.py` picks a session goal,
    `transcripts.states_work` picks the instruction line beneath a session
    title, and `transcripts.command_direction` decides whether a command is a
    direction in the observed record. None of them calls this directly: they
    ask `transcripts.harness_control_prompt`, which reads the raw record for a
    local command first and comes here for the name (DRC-4764). Separate lists
    would be chances to disagree about whether `/clear` is an objective.
    """
    match = _BARE_COMMAND_RE.match(rendered or "")
    return match is not None and match.group(1).casefold() in _HARNESS_CONTROL_COMMANDS


def instruction_line(
    label: str,
    text: str | None,
    at: float | None,
    *,
    limit: int = INSTRUCTION_CAP_CHARS,
) -> dict[str, Any] | None:
    """One published line-2 reading, bounded, or nothing.

    ``label`` is what the page prefixes the line with — the reason a stale or
    second-hand line is survivable at all — so a reading with no label is not
    published. ``at`` is the record's own stamp; the page renders the age from
    it, and 0 means unstamped rather than "now".

    The bound is the cap plus one because `transcripts.clip` appends its ellipsis
    AFTER cutting to the cap, so a clipped title is cap + 1 characters and a
    scrub at the cap takes the `…` back off — 29 of 1,906 published Claude lines
    ended in an unmarked mid-token cut that way. `safe_text` only ever shortens,
    so this cannot truncate what rendering already bounded. The same reasoning,
    and the same `+ 1`, guards line 1 in `transcripts.codex_instruction`.
    """
    bounded = safe_text(text, limit + 1).strip()
    if not bounded or not label:
        return None
    return {"label": label, "text": bounded, "at": at if at and at > 0 else 0}


# Shorter pieces of a masked value are not scrubbed from text: a two-letter piece
# would wipe ordinary output, and the check line masks it anyway.
SCRUB_MIN_CHARS: Final = 4

# Words that name no credential even when a command line masked them: an
# environment literal (`CI=true`, `NODE_ENV=production`), a branch, an auth scheme.
_EXPLANATION_WORDS: Final = frozenset(
    {"true", "false", "none", "null", "test", "dev", "prod", "production", "main", "master"}
    | _MASK_AUTH_WORDS
)


def explanation_values(values: Iterable[str]) -> set[str]:
    """The masked values worth removing from prose a reader will read.

    A command line masks every `NAME=value`, so `CI=true` and `--env MODE=test`
    put `true` and `test` in the set, and removing those from an explanation
    would erase ordinary words. This keeps a value that can be a credential: not
    an environment literal, an auth scheme, a bare number or a lowercase word.
    A value with whitespace in it is cut into its words, and an auth scheme is
    never one of them, so `Bearer <token>` costs the token and not `Bearer`.
    The accepted loss is a lowercase-letters-only password, which the check
    line still masks and the output tail still scrubs.
    """
    keep: set[str] = set()
    for value in values:
        pieces = value.split()
        if len(pieces) > 1 and pieces[0].lower() not in _MASK_AUTH_WORDS:
            pieces = [value, *pieces]
        for piece in pieces:
            if (
                len(piece) >= SCRUB_MIN_CHARS
                and piece.lower() not in _EXPLANATION_WORDS
                and not piece.isdigit()
                and not (piece.isalpha() and piece.islower())
            ):
                keep.add(piece)
    return keep


class Scrubbed(NamedTuple):
    """A scrub's text, and whether every masked value was searched for in it.

    When `complete` is false, `text` is the bare marker: a caller that ignores the flag still shows
    nothing it could not search.
    """

    text: str
    complete: bool


# What a scrub may search for, counted in characters of spelling: each value with every quoted
# and escaped form it is looked for in (`spelling_mass`). Compile time follows this mass, not the
# values' own length: one value of 131,064 quotes weighs 19 times its length and took 9.7 s to
# compile cold. The bound is the mass of the largest ordinary press, 4,096 values of 32
# characters, so that press keeps every value. Past it nothing compiles and the scrub withholds.
SCRUB_SPELLING_MASS_MAX: Final = 270_336
_SCRUB_WITHHELD: Final = Scrubbed(_SECRET_MARKER, complete=False)

# Spellings this long are found by `_LongIndex`, not the trie regex: the regex reads a failing long
# literal to its end at every offset, so one value of 30,000 characters cost 1.1 s and one of 60,000
# cost 4.0 s on text that shares its prefix.
_LONG_SPELLING_MIN: Final = 64

# The compiled root holds one branch per distinct first character, and a position the
# before-boundary admits tries every one. Non-ASCII text admits every position, so 4,096
# CJK-led values cost 2.4 s over 120,000 characters of CJK text, and 16,384 cost 18 s. A set
# of spellings with more first characters than this is withheld; every printable ASCII
# character leading a value is 95, with room for accented and CJK values beside them.
_ROOT_FANOUT_MAX: Final = 128


def _spellings(value: str) -> set[str]:
    """Every form a masked value is searched for in: the value and each whitespace piece of it,
    bare, shell-quoted and with each way a shell escapes an apostrophe."""
    return {
        spelling
        for piece in (value, *value.split())
        if len(piece) >= SCRUB_MIN_CHARS
        for spelling in (
            piece,
            shlex.quote(piece),
            "'" + piece.replace("'", "'\\''") + "'",
            piece.replace("'", "'\\''"),
            piece.replace("'", "'\"'\"'"),
        )
    }


def spelling_mass(value: str) -> int:
    """The characters a scrub searches for to remove `value`, counted against
    `SCRUB_SPELLING_MASS_MAX`."""
    return sum(map(len, _spellings(value)))


def scrub_values(text: str, values: Iterable[str], *, prose: bool = False) -> str:
    """`scrub(...).text`: the scrubbed text, or the bare marker when the scrub could not finish.

    A convenience for tests; no runtime module calls it, since each caller acts on `complete`.
    """
    return scrub(text, values, prose=prose).text


def scrub(text: str, values: Iterable[str], *, prose: bool = False) -> Scrubbed:
    """`text` with every value a command line masked replaced by the marker.

    A masked command line still leaves the value in two other places: an echoed
    command in the output, and the agent's own words about it. This removes it
    from either. Filename and path characters stay inside the word, so a password
    `test` does not turn `test_a.py`, `test-file.py` or `src/test` into a
    redacted name.

    Only an ASCII letter, digit or `_`, or one of those filename characters, makes a value part
    of a longer word. A non-ASCII letter, a terminal colour code, a literal escape such as `\\n`,
    or a value already masked does not. A `:` ends a value in both modes, before it or after it.
    `prose` is for a sentence: there a `.` or `,` that ends the sentence, or a bracket or quote
    around the word, does not make the value part of a longer word, while `.` or `/` followed by
    a word character still does. The output tail keeps `.`, `/`, `@`, `+` and `-` inside a word
    because a filename ends in `.py`.

    A value of `_LONG_SPELLING_MIN` characters or more is found by `_LongIndex`, so one very long
    value costs work linear in the text, not text times its length.

    It fails closed. A set of values too heavy to compile (`SCRUB_SPELLING_MASS_MAX`), values
    that each extend the last past `_TRIE_DEPTH_MAX`, a text that holds nearly every stand-in, or
    a text that still changes on the last of `_SCRUB_PASSES` is not searched or not finished, and
    the result is the bare marker marked incomplete, never the text half scrubbed.
    """
    spellings = set().union(*map(_spellings, values))
    if not spellings:
        return Scrubbed(text, complete=True)
    if sum(map(len, spellings)) > SCRUB_SPELLING_MASS_MAX:
        return _SCRUB_WITHHELD
    patterns = _scrub_patterns(tuple(sorted(spellings)), prose)
    if patterns is None:
        return _SCRUB_WITHHELD
    free = itertools.islice(
        (char for char in _SCRUB_STAND_INS if char not in text and char not in patterns.chars), 2
    )
    stand_ins = tuple(free)
    if len(stand_ins) < 2:
        return _SCRUB_WITHHELD
    hold, separator = stand_ins
    if not patterns.reads_marker:
        text = text.replace(_SECRET_MARKER, hold)
    if ("\x1b" in text or "\x9b" in text) and not patterns.chars & {"\x1b", "\x9b"}:
        text = _separate_escapes(text, patterns.bind(text)[0], patterns.longest, separator)
    for _ in range(_SCRUB_PASSES):
        scrubbed = _scrub_pass(text, patterns, hold)
        if scrubbed == text:
            return Scrubbed(
                text.replace(hold, _SECRET_MARKER).replace(separator, ""), complete=True
            )
        text = scrubbed
    return _SCRUB_WITHHELD


# A masked value is held as one character while the passes run, so the marker's last letter makes
# no value after it part of a longer word, and one more character separates a terminal escape from
# the text after it. Both are Unicode noncharacters, which are reserved for a program's internal
# use, and are swapped back before the text is returned. Not the Private Use Area: Nerd Font icons
# live there, and icon-heavy output would run out of free stand-ins and withhold.
_SCRUB_STAND_INS: Final = tuple(chr(code) for code in range(0xFDD0, 0xFDF0))

# A CSI sequence of any length (`\x1b[1m`, `\x1b[38;2;255;255;255;48;2;255;255;255m`, `\x1b[2K`, or
# U+009B for `\x1b[`), an SS2 or SS3 sequence (`\x1bOA`) or a two-byte escape (`\x1b(B`). Its final
# byte is often a letter, which would otherwise make the value after it part of a longer word. The
# parts are disjoint character ranges, so a failed match backtracks nothing.
_TERMINAL_ESCAPE: Final = re.compile(
    r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]|\x1b[NO][ -~]|\x1b[ -/]{0,4}[0-~]"
)

# The last bytes after which a value reads as part of a longer word: the before-boundary's class.
# An escape ending in anything else, such as the `:` of a userinfo head, is left unseparated,
# since a separator there buys nothing and would split `head:<value>@host`.
_JOINING_BYTES: Final = frozenset(string.ascii_letters + string.digits + "_./@+-")

# Passes including the one that confirms nothing changed. A value masked right after another is
# masked in the same pass, so of 31,048 hostile scrubs of touching values (seed `fx`) 4,065 settled
# in one pass, 24,919 in two, 2,055 in three, 7 in four, and 2 needed a fifth and are withheld; on
# seed `7` none did, and 1.44 million realistic and hostile scrubs withheld none. A scrub still
# changing on the last pass withholds its text.
_SCRUB_PASSES: Final = 4


def _separate_escapes(text: str, inner: _Matcher, longest: int, separator: str) -> str:
    """`text` with `separator` after each terminal escape, so no value after one is read as part
    of a longer word.

    Stripping the escape instead would change every coloured line in a prompt, and where the
    escape's final byte is a value's first character (`\\x1b[F…`) it would eat that character and
    show the rest. So no separator goes where a spelling starts inside the escape and runs past its
    end. Only a spelling that starts within `longest` of the end can, so an escape of any length
    costs at most `longest` matches.
    """
    out: list[str] = []
    last = 0
    for escape in _TERMINAL_ESCAPE.finditer(text):
        end = escape.end()
        if text[end - 1] not in _JOINING_BYTES:
            continue
        if any(
            (found := inner.match(text, at)) is not None and found.end() > end
            for at in range(max(escape.start() + 1, end - longest + 1), end)
        ):
            continue
        out.extend((text[last:end], separator))
        last = end
    out.append(text[last:])
    return "".join(out)


def _scrub_pass(text: str, patterns: _ScrubPatterns, hold: str) -> str:
    # Userinfo first: a single-value pass would let a short spelling match inside
    # `user:Fake99!@` in prose and leave the `!` of the longer one, where the one-at-a-time loop
    # took the longest.
    if "@" in text:
        text = _mask_echo_userinfo(text, patterns, hold)
    # A run after the flag is one password (`-pV1V2`), so the flag pass takes all of it.
    text = _mask_flags(text, patterns.flag_starts, patterns.bind(text)[0], patterns.after, hold)
    # Two masked values with nothing between them reject each other at the word boundary, so a
    # run of them is read whole before the single-value pass sees either.
    text = _mask_runs(text, patterns.run_starts, patterns.bind(text)[0], patterns.after, hold)
    return _mask_singles(text, patterns.single_starts, patterns.bind(text)[1], hold)


# Where `user:value@` can begin: the same before-boundary and head the userinfo pattern opens with,
# found without reading a value, so a long value is compared only where a head stands.
_USERINFO_START: Final = re.compile(
    r"(?<![^\s:/@'\"])(?=(?:[A-Za-z][A-Za-z0-9+.-]*://)?[^\s:/@'\"]+:)"
)
_USERINFO_SCHEME: Final = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://")
_USERINFO_HEAD: Final = re.compile(r"[^\s:/@'\"]+:")


def _mask_echo_userinfo(text: str, patterns: _ScrubPatterns, hold: str) -> str:
    inner, single = patterns.bind(text)
    spans = (
        list(_indexed_userinfo_spans(text, inner))
        if patterns.long
        else [(match.end(1), match.start(2)) for match in patterns.userinfo.finditer(text)]
    )
    if not spans:
        return text
    # Replacing an inner login would break a known URL before the single
    # pass sees it. Extend only overlapping masks, leaving runs and flags
    # intact for their own passes. Both streams advance in source order.
    index = 0
    for start in patterns.single_starts.finditer(text):
        first = start.start()
        while index < len(spans) and spans[index][1] <= first:
            index += 1
        if index == len(spans):
            break
        left, right = spans[index]
        if (match := single.match(text, first)) and match.end() > left:
            spans[index] = min(first, left), max(match.end(), right)
    out: list[str] = []
    last = 0
    for left, right in spans:
        if left >= last:
            out.extend((text[last:left], hold))
        last = max(last, right)
    out.append(text[last:])
    return "".join(out)


def _indexed_userinfo_spans(text: str, inner: _Substituter) -> Iterator[tuple[int, int]]:
    """The value spans in each `user:value@`, as the userinfo pattern masked it.

    It reads what that pattern's `re.sub` read, left to right and without overlap: a head with its
    `scheme://` first and then without it, and at the end of the head the longest spelling that an
    `@` follows, falling back to each shorter one. Only the value is read through `inner`, which is
    where the pattern compared a long spelling at every head.
    """
    last = 0
    for start in _USERINFO_START.finditer(text):
        at = start.start()
        if at < last:
            continue
        scheme = _USERINFO_SCHEME.match(text, at)
        for head_from in (at,) if scheme is None else (scheme.end(), at):
            head = _USERINFO_HEAD.match(text, head_from)
            if head is None:
                continue
            end = _value_end_before_at(text, head.end(), inner)
            if end is not None:
                yield head.end(), end
                last = end + 1
                break


def _value_end_before_at(text: str, at: int, inner: _Matcher) -> int | None:
    """The end of the longest spelling at `at` that an `@` follows, or None."""
    found = inner.match(text, at)
    while found is not None:
        end = found.end()
        if text.startswith("@", end):
            return end
        found = inner.match(text, at, end - 1)
    return None


def _chain_ends(text: str, inner: _Matcher) -> Callable[[int], int]:
    """Where a chain of touching spellings from each offset ends, each spelling the longest that
    fits there, followed once and remembered for every offset it passed through."""
    ends: dict[int, int] = {}

    def chain_end(at: int) -> int:
        walked = []
        while at not in ends:
            found = inner.match(text, at)
            if found is None or found.end() == at:
                ends[at] = at
                break
            walked.append(at)
            at = found.end()
        end = ends[at]
        for offset in walked:
            ends[offset] = end
        return end

    return chain_end


def _mask_flags(
    text: str, starts: re.Pattern[str], inner: _Matcher, after: re.Pattern[str], hold: str
) -> str:
    """`text` with the run of values after each `-p` or `-P` masked as one.

    It reads exactly what `{before}(-[pP])(?>(?:{alternation})+){after}` read with `re.sub`: the
    atomic run commits to the longest spelling at each step. A `:` before the flag ends the word,
    as it does before a value, so `-pA:-pB` hides both; the regex restarted at every `-p` inside a
    run of values that hold one and read it to its end again, 3.13 s at 160,000 characters.
    """
    chain_end = _chain_ends(text, inner)
    out: list[str] = []
    last = 0
    for start in starts.finditer(text):
        at = start.start()
        if at < last:
            continue
        end = chain_end(at + 2)
        if end > at + 2 and after.match(text, end):
            out.extend((text[last:at], text[at : at + 2], hold))
            last = end
    out.append(text[last:])
    return "".join(out)


def _mask_singles(text: str, starts: re.Pattern[str], single: _Matcher, hold: str) -> str:
    """`text` with each value masked where the before-boundary admits it, and each value right
    after one masked, as the next pass would read it once the first is a stand-in.

    Each start takes what `{before}(?:{alternation}){after}` takes there. Without the chaining a
    run of values that peel one at a time, where the run as a whole fails its after-boundary,
    needed a pass per value and was withheld past `_SCRUB_PASSES`.
    """
    out: list[str] = []
    last = 0
    offsets: Iterable[int] = (start.start() for start in starts.finditer(text))
    if "\x1b" in text or "\x9b" in text:
        # A crossing spelling or an escape in another value can prevent
        # insertion of a separator. Keep both starts on the same source.
        offsets = heapq.merge(offsets, (m.end() for m in _TERMINAL_ESCAPE.finditer(text)))
    for offset in offsets:
        at = offset
        while (found := single.match(text, at)) is not None and found.end() > at:
            if at >= last:
                out.extend((text[last:at], hold))
            if found.end() <= last:
                break
            last = at = found.end()
    out.append(text[last:])
    return "".join(out)


def _mask_runs(
    text: str,
    starts: re.Pattern[str],
    inner: _Substituter,
    after: re.Pattern[str],
    hold: str,
) -> str:
    """`text` with every run of two or more touching values masked by `_mask_run`.

    It reads exactly what `{before}(?>(?:{alternation}){2,}){after}` read with `re.sub`, from the
    original text, left to right. That atomic run commits to its first success: the longest first
    value that another value follows, then the longest value at each step. The regex restarted the
    run at every offset the before-boundary admits, after each `:` or `!` of a value such as
    `:FakeWxyz`, and read it to its end again: 3.5 s at 160,000 characters. Here the chain from
    each offset is followed once and remembered for every offset it passed through.
    """
    chain_end = _chain_ends(text, inner)

    def longest(at: int) -> int:
        found = inner.match(text, at)
        return -1 if found is None else found.end()

    out: list[str] = []
    last = 0
    for start in starts.finditer(text):
        at = start.start()
        if at < last:
            continue
        # The first value's spellings at `at`, longest first: the tree prefers the deeper branch,
        # so each shorter one is the longest that ends before the last.
        first = longest(at)
        while first > at:
            end = chain_end(first)
            if end != first:
                if after.match(text, end):
                    out.extend((text[last:at], _mask_run(text[at:end], inner, hold)))
                    last = end
                break
            shorter = inner.match(text, at, first - 1)
            first = -1 if shorter is None else shorter.end()
    out.append(text[last:])
    return "".join(out)


def _mask_run(run: str, inner: _Substituter, hold: str) -> str:
    """One stand-in per value in a run of touching values, or one for the run where the values
    cannot be split back out of it."""
    split = inner.sub(hold, run)
    return split if split.replace(hold, "") == "" else hold


def _trie_alternation(spellings: tuple[str, ...]) -> str | None:
    """One regex alternation over `spellings`, shared prefixes factored out, or None past
    `_TRIE_DEPTH_MAX`.

    A flat alternation tries every branch at every offset, and each value has a quote-wrapped
    spelling, so a quote-heavy result cost O(quotes x values): 3.5 s for 100,000 quotes at 4,096
    values. A prefix tree tries only the branches that start with the character in hand. Longer
    branches are tried before the end of a shorter one, so the longest value still wins.
    """
    root: dict[str, Any] = {}
    for spelling in spellings:
        node = root
        for char in spelling:
            node = node.setdefault(char, {})
        node[""] = {}
    if _trie_depth(root) > _TRIE_DEPTH_MAX:
        # Values that each extend the last nest one group per value, and about 400 of them
        # overflow the recursion limit here and the regex parser's own. The flat alternation
        # that stood in brought back O(text x branches): 54 s on 50,000 quotes. Nothing is
        # compiled, and the scrub withholds its text instead.
        return None
    return _trie_regex(root)


# Deeper than any real set of masked values: each level is a value that prefixes another.
_TRIE_DEPTH_MAX: Final = 40


def _trie_depth(root: dict[str, Any]) -> int:
    """How many groups `_trie_regex` would nest, counted without recursing."""
    deepest = 0
    pending = [(root, 0)]
    while pending:
        node, depth = pending.pop()
        deepest = max(deepest, depth)
        for char, child in node.items():
            if not char:
                continue
            below = child
            while len(below) == 1 and "" not in below:
                ((_, below),) = below.items()
            pending.append((below, depth + 1))
    return deepest


def _trie_regex(node: dict[str, Any]) -> str:
    ends = "" in node
    branches = []
    for char in sorted(node):
        if not char:
            continue
        label, child = char, node[char]
        while len(child) == 1 and "" not in child:
            ((next_char, grand),) = child.items()
            label += next_char
            child = grand
        branches.append(re.escape(label) + _trie_regex(child))
    if not branches:
        return ""
    body = branches[0] if len(branches) == 1 else "(?:" + "|".join(branches) + ")"
    return f"(?:{body})?" if ends else body


# A prime modulus and a per-process random base. A collision can only report an occurrence that is
# not there, which masks extra text; it can never hide a real one, so nothing re-checks a hit
# character by character (overlapping true matches would make that check quadratic again).
_HASH_MOD: Final = (1 << 61) - 1
_HASH_BASE: Final = random.SystemRandom().randrange(1 << 20, (1 << 61) - 2)


def _hash(text: str) -> int:
    value = 0
    for char in text:
        value = (value * _HASH_BASE + ord(char)) % _HASH_MOD
    return value


@lru_cache(maxsize=4)
def _spelling_table(
    spellings: tuple[str, ...], prefix_len: int
) -> tuple[dict[str, list[tuple[int, int]]], dict[int, int]]:
    """Each spelling's length and hash under its first `prefix_len` characters, and the power of
    the base for each length. Hashing a 100,000-character spelling per read cost more than the
    reads, and a scrub binds an index for every pass over its text."""
    by_prefix: dict[str, list[tuple[int, int]]] = {}
    for spelling in set(spellings):
        by_prefix.setdefault(spelling[:prefix_len], []).append((len(spelling), _hash(spelling)))
    for candidates in by_prefix.values():
        candidates.sort(reverse=True)
    return by_prefix, {n: pow(_HASH_BASE, n, _HASH_MOD) for n in {len(s) for s in spellings}}


class _LongIndex:
    """Where each long spelling occurs in one text, by rolling hash, in constant work per offset.

    The trie regex reads a failing long literal to its end at every offset, so one long value costs
    O(text x value length). Here an offset is a candidate only when the `prefix_len` characters at
    it are the start of some spelling, and a candidate costs one hash comparison per spelling that
    shares that start. Every spelling must be at least `prefix_len` long.
    """

    def __init__(self, text: str, spellings: tuple[str, ...], prefix_len: int) -> None:
        if any(len(spelling) < prefix_len for spelling in spellings):
            msg = "a spelling shorter than the prefix can never be found"
            raise ValueError(msg)
        self.steps = 0
        self._text = text
        self._prefix_len = prefix_len
        self._by_prefix, self._powers = _spelling_table(spellings, prefix_len)
        self._prefix_hashes: list[int] | None = None
        self._memo: dict[int, tuple[int, ...]] = {}

    def ends(self, at: int) -> tuple[int, ...]:
        """The end of every spelling that occurs at `at`, longest first."""
        known = self._memo.get(at)
        if known is not None:
            return known
        candidates = self._by_prefix.get(self._text[at : at + self._prefix_len])
        found: tuple[int, ...] = ()
        if candidates:
            hashes = self._hashes()
            found = tuple(
                at + length
                for length, full in candidates
                if at + length <= len(self._text) and self._window(hashes, at, length) == full
            )
        self._memo[at] = found
        return found

    def _window(self, hashes: list[int], at: int, length: int) -> int:
        self.steps += 1
        return (hashes[at + length] - hashes[at] * self._powers[length]) % _HASH_MOD

    def _hashes(self) -> list[int]:
        if self._prefix_hashes is None:
            self.steps += len(self._text)
            base, mod = _HASH_BASE, _HASH_MOD
            self._prefix_hashes = list(
                itertools.accumulate(
                    self._text, lambda value, char: (value * base + ord(char)) % mod, initial=0
                )
            )
        return self._prefix_hashes


class _Ended(Protocol):
    def end(self) -> int: ...


class _Matcher(Protocol):
    """What the readers ask of a pattern: where a spelling ends at an offset."""

    def match(self, string: str, pos: int = 0, endpos: int = sys.maxsize) -> _Ended | None: ...


class _Substituter(_Matcher, Protocol):
    def sub(self, repl: str, string: str) -> str: ...


class _Span:
    def __init__(self, end: int) -> None:
        self._end = end

    def end(self) -> int:
        return self._end


class _IndexedMatcher:
    """A scrub's spellings as the readers see them: the short ones through the regex, the long
    ones through `_LongIndex`, bound to the text being read.

    Long spellings are longer than every short one, so the longest end at an offset is a long end
    when there is one. `bounded` is the after-boundary of `single`, which backtracks to a shorter
    spelling exactly as the regex alternation did.
    """

    def __init__(
        self,
        short: re.Pattern[str],
        long: tuple[str, ...],
        prefix_len: int,
        index: _LongIndex,
        text: str,
        after: re.Pattern[str] | None = None,
    ) -> None:
        self._short = short
        self._long = long
        self._prefix_len = prefix_len
        self._text = text
        self._after = after
        self._index = index

    def _index_for(self, string: str) -> _LongIndex:
        if string is self._text:
            return self._index
        return _LongIndex(string, self._long, self._prefix_len)

    def match(self, string: str, pos: int = 0, endpos: int = sys.maxsize) -> _Ended | None:
        return self._match(self._index_for(string), string, pos, endpos)

    def _match(
        self, index: _LongIndex, string: str, pos: int, endpos: int = sys.maxsize
    ) -> _Ended | None:
        for end in index.ends(pos):
            if end <= endpos and (self._after is None or self._after.match(string, end)):
                return _Span(end)
        found = self._short.match(string, pos, endpos)
        return None if found is None or found.end() == pos else found

    def sub(self, repl: str, string: str) -> str:
        # One index for the whole string: `match` would build one per offset for a slice.
        index = self._index_for(string)
        out: list[str] = []
        at = 0
        while at < len(string):
            found = self._match(index, string, at)
            if found is None:
                out.append(string[at])
                at += 1
            else:
                out.append(repl)
                at = found.end()
        return "".join(out)


class _ScrubPatterns(NamedTuple):
    """What a scrub applies, each pattern one alternation over every spelling.

    The three `*_starts` patterns open with the same before-boundary, so a test that narrows where
    a value may start is added in one place.
    """

    single_starts: re.Pattern[str]
    single: re.Pattern[str]
    flag_starts: re.Pattern[str]
    userinfo: re.Pattern[str]
    run_starts: re.Pattern[str]
    inner: re.Pattern[str]
    after: re.Pattern[str]
    # Every character of every spelling: a stand-in must be none of them.
    chars: frozenset[str]
    # The longest spelling, which bounds how far back from an escape's end a crossing one can start.
    longest: int
    # A spelling holds the marker's `…`, or starts with the rest of it and runs on: swapping an
    # upstream marker for a stand-in would cut such a value, so markers in the text stay as text.
    reads_marker: bool
    # The spellings `_LongIndex` finds, and the prefix its candidates share with the text.
    long: tuple[str, ...]
    long_prefix: int

    def bind(self, text: str) -> tuple[_Substituter, _Matcher]:
        """`(inner, single)` for reading `text`: the compiled patterns, or with long spellings
        wrappers that consult an index of that text."""
        if not self.long:
            return self.inner, self.single
        index = _LongIndex(text, self.long, self.long_prefix)
        return (
            _IndexedMatcher(self.inner, self.long, self.long_prefix, index, text),
            _IndexedMatcher(self.single, self.long, self.long_prefix, index, text, self.after),
        )


@lru_cache(maxsize=2)
def _scrub_patterns(spellings: tuple[str, ...], prose: bool) -> _ScrubPatterns | None:
    """The patterns a scrub applies, or None when the spellings nest too deep to compile.

    Compiling three patterns per spelling cost 0.18 s at 512 values and 1.8 s for ten scrubs
    in a press. Longest first, so a value that is a prefix of another leaves no tail: the
    alternation takes the first branch that fits and the trailing boundary rejects a short
    branch that stops inside a longer word. The cache is keyed by the spellings, since a press
    scrubs several explanations and tails against the same set; two entries, because it holds
    real masked values. The userinfo pattern starts only at the head of a run, as
    `_MASK_USERINFO` does, or a long word rescans its rest at every offset. A run of touching
    values is read by `_mask_runs` from the offsets `run_starts` finds, two spellings ahead, so a
    run of overlapping values such as `aaaa`, `aaaaa` and `aaaaaa` is never split in
    exponentially many ways.
    """
    long_min = _LONG_SPELLING_MIN
    short = tuple(spelling for spelling in spellings if len(spelling) < long_min)
    long = tuple(spelling for spelling in spellings if len(spelling) >= long_min)
    prefixes = tuple(sorted({spelling[:long_min] for spelling in long}))
    firsts = {spelling[0] for spelling in spellings}
    if len(firsts) > _ROOT_FANOUT_MAX:
        return None
    alternation = _trie_alternation(short)
    starts = _trie_alternation((*short, *prefixes)) if long else alternation
    lead = _trie_alternation(prefixes)
    if alternation is None or starts is None or lead is None:
        return None
    # ASCII only: `\w` is Unicode in Python, so `密码<value>错误`, `é<value>` or a fullwidth digit
    # made the value part of a longer word and kept it. Not `re.ASCII`, which would also change the
    # `\s` that ends a userinfo head at a no-break space.
    word = "A-Za-z0-9_"
    # A `:` before a word is how `user:password` is written, in prose and in an echoed
    # `curl -u alice:<password>` alike, so it does not make the value part of a longer word; a
    # `/`, `.` or `@` still does. Nor does a literal escape such as the `\n` of a JSON string:
    # one lookbehind admits the position and so can never split a value that holds a backslash.
    before = rf"(?:(?<![{word}./@+\-])|(?<=\\[abefnrtv]))"
    # A `:` after a value ends it in both modes: `<password>: denied`, `<password>:8080` and each
    # value of `V1:V2` are hidden in one pass. An output tail keeps `.`, `/`, `@`, `+` and `-`
    # inside the word, since a filename ends in `.py`; prose lets a `.` or `/` end a sentence
    # unless a word character follows. Either way this only hides more, and text with no masked
    # value in it is untouched.
    after = rf"(?![{word}@+\-]|[./][{word}/])" if prose else rf"(?![{word}./@+\-])"
    # A position whose character cannot begin a spelling is rejected by one set test instead of
    # one trial per root branch. Hostile text made of first characters still reaches the root,
    # which `_ROOT_FANOUT_MAX` bounds.
    gate = "(?=[" + "".join(sorted(map(re.escape, firsts))) + "])"
    body = _SECRET_MARKER[1:]
    # A start is only where to look, so the long spellings' prefixes widen it to a superset and
    # `inner` decides the real end. A run opens with two spellings, or with a long one.
    if not long:
        run = rf"(?:{alternation}){{2}}"
    elif not short:
        run = f"(?:{lead})"
    else:
        run = f"(?:{alternation})(?:{starts})|(?:{lead})"
    return _ScrubPatterns(
        single_starts=re.compile(rf"{before}{gate}(?=(?:{starts}))"),
        single=re.compile(rf"(?:{alternation}){after}"),
        flag_starts=re.compile(rf"{before}-[pP]{gate}(?=(?:{starts}))"),
        userinfo=re.compile(
            rf"((?<![^\s:/@'\"])(?:[A-Za-z][A-Za-z0-9+.-]*://)?[^\s:/@'\"]+:)(?:{alternation})(@)"
        ),
        run_starts=re.compile(rf"{before}{gate}(?={run})"),
        inner=re.compile(rf"(?:{alternation})"),
        after=re.compile(after),
        chars=frozenset("".join(spellings)),
        longest=max(map(len, spellings)),
        reads_marker=any(
            _SECRET_MARKER[0] in spelling or (spelling.startswith(body) and spelling != body)
            for spelling in spellings
        ),
        long=long,
        long_prefix=long_min,
    )
