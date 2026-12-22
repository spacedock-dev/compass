"""Pure operations over untrusted harness records."""

from __future__ import annotations

import binascii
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
from array import array
from bisect import bisect_left, bisect_right
from datetime import UTC, datetime
from functools import cached_property, lru_cache
from html.entities import html5
from typing import TYPE_CHECKING, Any, Final, NamedTuple, Protocol
from urllib.parse import unquote, urlsplit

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

# C0, DEL and C1, the Arabic letter mark, the zero-width space, the two
# directional marks, the Unicode line and paragraph separators, and the bidi
# embedding and isolate ranges. Listed one by one across U+200B to U+200F rather
# than as a range, because U+200C and U+200D are inside it and must survive:
# ZWNJ is orthographic in Persian and several Indic scripts, sitting inside
# words, and ZWJ is what composes an emoji sequence. Neither can reorder text,
# so keeping them costs no protection, and stripping them would break a title in
# those scripts anywhere in the product, not only on the row that prompted this.
_UNSAFE_CHARS = re.compile(
    "[\\x00-\\x1f\\x7f-\\x9f\\u061c\\u200b\\u200e\\u200f\\u2028\\u2029\\u202a-\\u202e\\u2066-\\u2069]+"
)
# The line breaks among them, which `safe_text` turns into spaces before redaction rather than
# after: the PEM body and the cued shapes are tuned to read a space there.
_UNSAFE_BREAKS = re.compile("[\\t\\n\\x0b\\x0c\\r\\u2028\\u2029]+")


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


# ---------------------------------------------------------------------------
# Credential shapes
#
# A transcript records what the operator typed, verbatim, and sometimes what they
# typed was a key. A sweep of the local Claude store found seven Anthropic
# credential-shaped strings in ordinary prompt history, and every prompt-derived surface on
# the dashboard — the instruction line, `last_prompt`, `prompt_title`, the
# observer goal, a Codex title — publishes that text. `127.0.0.1` is not the
# exposure; a screenshot is.
#
# The list below was derived rather than guessed, the way `injected_prompt` and
# `harness_control` were, and by COUNTING rather than by reading: every
# transcript file in the local Claude and Codex store, read end to end. Each
# entry carries its occurrence count and the number of files it appears in. Of
# the genuine operator prompts in that store — the gate the instruction line
# already uses — 20 carry one of these, and those 20 are what the dashboard
# publishes today: 18 of 21,116 on Claude and 2 of 1,004 on Codex, re-measured
# 2026-08-27 with the same figure before and after this branch widened the list.
#
# Redacted **in place**, keeping the words around the match, because the words
# are the instruction and the point of the line. The marker is deliberately
# visible: an operator who sees `sk-ant-…REDACTED` on their own card learns their
# prompt history holds a live key, which is how a rotation ever happens. A silent
# scrub protects the screenshot and tells them nothing.

_SECRET_MARKER: Final = "…REDACTED"  # noqa: S105 - the marker replaces a secret, it is not one
SECRET_MARKER: Final = _SECRET_MARKER

# `(name, characters kept, baseline leading-anchor requirement, pattern)`.
#
# Every body is bounded above as well as below, and the upper bound is the
# vendor's own longest issued key with headroom rather than a round number. An
# open-ended `{n,}` body is greedy across `-` and `_`, so a key glued to the
# words behind it took the words with it: 85 characters matched and 71 of them
# instruction, on a probe. A run longer than any key that format issues is not
# that format, so the cap ends the match there and the rest of the line survives.
#
# Preserve baseline matches before considering glued-prefix evidence. The new
# admission in `_mark_secret` must not expose a body already masked here.
#
# Authorization parameters can contain quoted spaces and commas (Digest), or a
# semicolon-delimited SignedHeaders value (AWS). A comma introduces another
# parameter only when a name and `=` follow it. Plain prose after a token stays.
# Digest/AWS allow a truncated parameter quote. Other schemes need its closing
# quote, to distinguish a parameter from a padded token beside curl's closing quote.
_AUTH_QUOTED_VALUE: Final = (
    r"(?:\"(?:[^\"\\\r\n]|\\(?:[^\r\n]|(?=[\r\n]|$)))*(?:\"|(?=[\r\n]|$))"
    r"|'(?:[^'\\\r\n]|\\(?:[^\r\n]|(?=[\r\n]|$)))*(?:'|(?=[\r\n]|$)))"
)
_AUTH_CLOSED_QUOTED_VALUE: Final = r"(?:\"(?:[^\"\\\r\n]|\\[^\r\n])*\"|'(?:[^'\\\r\n]|\\[^\r\n])*')"
_AUTH_SPACE: Final = r"(?:[ \t]|\\[ \t])"


class _Cue(NamedTuple):
    kind: str
    names: tuple[str, ...]
    value: str
    joins: str
    surfaces: str = "all"
    case: str = "fold"
    programs: tuple[str, ...] = ()
    subcommand: tuple[str, ...] = ()


# "words" includes the command pass in model text and directions. "argv"
# requires a command, and "header" requires an explicit header argument.
# The original six flags participate in the primary shape alternation. Add
# the others independently so they cannot consume the start of another cue.
_HTTP_CLIENTS = ("curl", "wget", "http", "https", "xh")
_HTTP_CLI = ("http", "https", "xh")
_LDAP = (
    "ldapsearch",
    "ldapmodify",
    "ldapadd",
    "ldapdelete",
    "ldapwhoami",
    "ldapcompare",
    "ldapmodrdn",
    "ldappasswd",
)
_LONG_JOINS = "space equals control"
_CUES: Final = (
    _Cue(
        "flag",
        ("--password", "--passwd", "--token", "--secret", "--api-key", "--apikey"),
        "primary",
        _LONG_JOINS,
    ),
    _Cue(
        "flag",
        (
            "--api_key",
            "--auth",
            "--secret-string",
            "--passphrase",
            "--pass",
            "--pwd",
            "--credentials",
        ),
        "scalar",
        _LONG_JOINS,
    ),
    _Cue(
        "flag",
        (
            "--bearer",
            "--client-secret",
            "--access-token",
            "--auth-token",
            "--api-token",
            "--private-key",
        ),
        "extended",
        _LONG_JOINS,
    ),
    _Cue("flag", ("--cookie",), "cookie", _LONG_JOINS),
    _Cue("flag", ("--_authToken", "--_auth", "--_password"), "npm", _LONG_JOINS, case="exact"),
    _Cue(
        "terminal",
        (
            "password",
            "passwd",
            "passphrase",
            "pass",
            "pwd",
            "key",
            "apikey",
            "token",
            "secret",
            "credentials",
            "auth",
        ),
        "scalar",
        _LONG_JOINS,
    ),
    _Cue(
        "npm", ("_authToken", "_auth", "_password"), "assignment", "space equals", "words", "exact"
    ),
    _Cue("flag", ("-p", "-P"), "broad", "space glued", "words", "exact"),
    _Cue("flag", ("-p",), "password", "glued", "all", "exact", ("mysql",)),
    _Cue("flag", ("-p",), "password", "space glued", "all", "exact", ("sshpass",)),
    _Cue("flag", ("-p",), "password", "space glued", "all", "exact", ("docker",), ("login",)),
    _Cue("flag", ("-a",), "password", "space glued", "all", "exact", ("redis-cli",)),
    _Cue("flag", ("-a",), "login", "space glued", "all", "exact", _HTTP_CLI),
    _Cue(
        "flag",
        ("-u", "--user", "--proxy-user"),
        "login",
        "space equals glued",
        "words",
        "exact",
        _HTTP_CLIENTS,
    ),
    _Cue("flag", ("-N",), "password", "space glued", "words", "exact", ("ssh-keygen",)),
    _Cue("flag", ("-w",), "password", "space glued", "words", "exact", _LDAP),
    _Cue(
        "flag",
        ("--body", "-b"),
        "body",
        "space equals glued",
        "words",
        "exact",
        ("gh",),
        ("secret",),
    ),
    _Cue(
        "flag",
        ("--value",),
        "parameter",
        "space equals",
        "words",
        "exact",
        ("aws",),
        ("ssm", "put-parameter"),
    ),
    _Cue("flag", ("-pass", "-passin", "-passout"), "source", "space", "argv", "exact"),
    _Cue("flag", ("--from-literal",), "pair", "space equals", "words", "exact"),
    _Cue(
        "flag",
        ("-H", "--header", "--proxy-header"),
        "header",
        "space equals glued",
        "argv",
        "exact",
    ),
    _Cue("scheme", ("digest",), "parameters", "space"),
    _Cue("scheme", ("aws4-hmac-sha256",), "parameters", "space", "authorization"),
    _Cue("scheme", ("basic",), "basic", "space"),
    _Cue("scheme", ("token", "negotiate"), "token", "space"),
    _Cue("scheme", ("ntlm",), "token", "space", "authorization"),
    _Cue("scheme", ("bearer",), "other", "space"),
    _Cue("scheme", ("signature",), "other", "space", "authorization"),
    _Cue("header", ("authorization",), "scheme", "colon equals comma"),
    _Cue("header", ("proxy-authorization",), "scheme", "colon equals comma", "request"),
    _Cue("header", ("x-api-key",), "api", "colon"),
    _Cue(
        "header",
        (
            "api-key",
            "x-goog-api-key",
            "ocp-apim-subscription-key",
            "dd-api-key",
            "anthropic-api-key",
        ),
        "api",
        "colon",
        "request",
    ),
    _Cue("header", ("cookie", "set-cookie"), "pairs", "colon"),
    _Cue(
        "header",
        ("token", "key", "secret", "password", "passwd", "credential"),
        "suffix",
        "colon",
        "header",
    ),
    _Cue(
        "assignment",
        ("password", "passwd", "passphrase", "pwd", "api_key", "apikey"),
        "scalar",
        "equals colon",
    ),
    _Cue("assignment", ("token", "secret"), "strict", "equals colon"),
    _Cue("assignment", ("key",), "structural", "equals colon"),
    _Cue("assignment", ("PASS",), "environment", "equals"),
    _Cue("assignment", ("AUTH", "CREDENTIALS", "SALT"), "environment-suffix", "equals"),
    _Cue(
        "assignment",
        (
            "client-key-data",
            "AccountKey",
            "SharedAccessKey",
            "SecretKey",
            "AccessKey",
            "privateKey",
        ),
        "cloud",
        "equals colon",
        case="exact",
    ),
    _Cue("assignment", ("private_key",), "file", "equals colon", case="exact"),
    _Cue("assignment", ("auth", "_auth"), "login", "equals colon", case="exact"),
    _Cue("assignment", ("secretAccessKey", "SecretAccessKey"), "aws", "json", case="exact"),
    _Cue(
        "assignment",
        ("extraheader", "password", "passwd", "token", "secret", "apikey", "api-key"),
        "dotted",
        "equals",
        "words",
    ),
)


def _names(kind: str, *values: str) -> tuple[str, ...]:
    return tuple(
        name
        for row in _CUES
        if row.kind == kind and (not values or row.value in values)
        for name in row.names
    )


def _alternatives(names: Iterable[str]) -> str:
    return "(?:" + "|".join(map(re.escape, sorted(names, key=len, reverse=True))) + ")"


def _pattern(kind: str, *values: str) -> str:
    return _alternatives(_names(kind, *values))


def _scheme_pattern(*names: str) -> str:
    # Digest and Basic select different value grammars before the replacer runs.
    # Match only the scheme's spellings here so delimiters and source offsets survive.
    folded = {"s": "|%C5%BF", "i": "|%C4%B[01]", "k": "|%E2%84%AA"}

    def letter(ch: str) -> str:
        upper = f"|%{ord(ch.upper()):02X}" if ch.isalpha() else ""
        return f"(?:{ch}|%{ord(ch):02X}{upper}{folded.get(ch, '')})"

    return "(?i:" + "|".join("".join(map(letter, name)) for name in names) + ")"


_AUTH_PARAMS: Final = _scheme_pattern(*_names("scheme", "parameters"))
_AUTH_BASIC: Final = _scheme_pattern(*_names("scheme", "basic"))
_AUTH_OTHER_TOKENS: Final = _scheme_pattern(*_names("scheme", "token"))
_AUTH_OTHER: Final = _scheme_pattern(*_names("scheme", "other"))
_AUTH_SCHEME: Final = rf"(?:{_AUTH_BASIC}|{_AUTH_OTHER_TOKENS}|{_AUTH_OTHER}|{_AUTH_PARAMS})"
_AUTH_HEADERS = _pattern("header", "scheme")
_AUTH_NAME: Final = rf"(?:(?<![\w-])|(?<=-H))(?i:{_AUTH_HEADERS})[\"']?"
_AUTH_PARAMETER: Final = (
    r"[A-Za-z][\w-]*[ \t]*=[ \t]*"
    rf"(?:(?(authparams){_AUTH_QUOTED_VALUE}|{_AUTH_CLOSED_QUOTED_VALUE})|[^\s,\"'`)}}]+)"
)


def _authorization_pattern(*, extended: bool) -> str:
    # Keep the original scan independent. A scheme-like word may already
    # be hidden as a bare credential, or start another standalone match.
    opening = r"""(?P<authquote>["'])?"""
    closing = ""
    word = r"(?i:[a-z][a-z0-9!#$%&'*+.^_`|~-]*)"
    if extended:
        opening = r"""(?:(?P<kindquote>["'])|(?P<authquote>["']))?"""
        closing = r"(?(kindquote)(?P=kindquote))"
        word = r"[\w!#$%&'*+.^`|~-]+"
    return (
        rf"{_AUTH_NAME}[ \t]*(?:[:=]|,){_AUTH_SPACE}*"
        rf"{opening}(?P<authkind>(?P<authparams>{_AUTH_PARAMS})"
        rf"|(?P<authbasic>{_AUTH_BASIC})|{_AUTH_OTHER_TOKENS}|{_AUTH_OTHER}"
        rf"|{word}){closing}(?P<authspace>{_AUTH_SPACE}+)"
        r"(?P<authval>(?(authquote)"
        r"(?:(?!(?P=authquote))[^\\\r\n]|\\(?:[^\r\n]|(?=[\r\n]|$)))+"
        r"(?:(?=(?P=authquote))|(?=[\r\n])|$)"
        # Basic padding can look like a parameter assignment. Let the token
        # branch stop at a semicolon before an ordinary word. At the
        # 16-character credential floor keep the longer parameter mask.
        r"|(?:(?(authbasic)(?![A-Za-z0-9+/]+={1,2};[A-Za-z]{0,15}(?=\s|$)))"
        rf"(?:{_AUTH_PARAMETER})(?:{_AUTH_SPACE}*,{_AUTH_SPACE}*(?:{_AUTH_PARAMETER}))*"
        rf"|{_AUTH_QUOTED_VALUE}"
        r"|\{[^{}\s]*\}|[^\s\"'`,;&)}]+)))"
    )


_FLAG_NAME = rf"(?i:{_pattern('flag', 'primary')})"
_ASSIGN_SUFFIXES = _names("assignment", "scalar", "strict")
_ASSIGN_NAMES = _alternatives((*_ASSIGN_SUFFIXES, *_names("assignment", "structural")))


_ENCODED_AUTH: Final = (
    rf"(?<![\w-])(?i:{_AUTH_HEADERS}%3a)(?i:%20|\+)*"
    # Leave %20 for the separator and stop at the next encoded colon.
    # Otherwise every header can rescan all later headers as one scheme.
    rf"(?P<encodedkind>{_AUTH_SCHEME}|"
    r"(?:[\w!#$&*.^`|~-]|%(?!20|3[aA])[a-fA-F0-9]{2})+)"
    r"(?i:%20|\+)+"
    r"(?P<encodedval>[^\s\"'`,;&)]+)"
)
_ENCODED_HEADER = re.compile(rf"(?P<authencoded>{_ENCODED_AUTH})")

_SECRET_SHAPES: Final = (
    # `sk-ant-api03-`, `sk-ant-oat01-`, `sk-ant-ort01-` are the three variants in
    # the store; the shared prefix is matched rather than the three, so the
    # fourth is covered before anyone notices it exists.
    ("anthropic", 7, True, r"sk-ant-[A-Za-z0-9_-]{16,110}"),  # 89 in 35 files
    # Both Langfuse key kinds carry a UUID-shaped body. Keep the kind visible,
    # before the generic `sk-` shape can consume a secret key's more specific prefix.
    ("langfuse", 6, True, r"(?:sk|pk)-lf-[0-9a-fA-F-]{36}"),
    # 32, not the 20 an OpenAI key's body needs. 20 was measured and rejected:
    # it alters 25 further genuine prompts, and every one is a hyphenated
    # identifier that merely opens a token with `sk-`.
    #
    # OpenRouter's explicit `sk-or-v1-` plus lowercase hex qualifies even when
    # glued; ordinary lowercase identifiers with version digits do not.
    ("openai", 3, True, r"sk-[A-Za-z0-9_-]{32,180}"),  # 99 in 14 files
    # Stripe's secret and restricted keys. `pk_live_` is deliberately absent: a
    # publishable key is published on purpose.
    ("stripe", 8, True, r"(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{20,120}"),  # 74 in 19 files
    ("aws", 4, True, r"(?:AKIA|ASIA)[0-9A-Z]{16}"),  # 246 in 50 files
    # The other half of the AWS pair, which the marker beside `AKIA…REDACTED`
    # used to imply was covered and was not. A bare 40-character base64 run is
    # not distinguishable from a hash, a diff or a path segment, so this one is
    # cued instead of shaped: the key name has to sit in front of it. It keeps
    # the cue and the separator rather than a fixed count of leading characters,
    # which is what `_SECRET_KEEP_TO_BODY` exists for.
    (
        "aws_secret",  # 0 values; 431 cue mentions in 202 files (2026-08-27)
        0,
        False,
        (
            r"(?:aws_secret_access_key|AWS_SECRET_ACCESS_KEY|[sS]ecretAccessKey)"
            r"[\"']?\s{0,4}[:=]\s{0,4}[\"']?"
            r"[A-Za-z0-9/+=]{40}(?![A-Za-z0-9/+=])"
        ),
    ),
    ("github", 4, True, r"gh[pousr]_[A-Za-z0-9]{36,255}"),  # 57 in 17 files
    # Zero in the store, and on the list anyway: `github_pat_` is the format
    # GitHub issues today and `ghp_` above is the one it replaced. A filter that
    # covers only the legacy spelling of a token still in circulation is the
    # false confidence this whole change exists to avoid.
    ("github_fine", 11, True, r"github_pat_[A-Za-z0-9_]{40,96}"),  # 0
    ("gitlab", 6, True, r"glpat-[A-Za-z0-9_-]{20,64}"),  # 16 in 3 files
    ("npm", 4, True, r"npm_[A-Za-z0-9]{36}"),  # 12 in 4 files
    # Linear's personal API key. Found by the same sweep that found `xapp-`:
    # 25 full-length occurrences across 16 files already inside the collector's
    # own glob, none of which reached a published head, which is the state
    # `github_pat_` was in the day before one did. 67 further lines carry the
    # bare prefix with nothing of the right length behind it.
    ("linear", 8, True, r"lin_api_[A-Za-z0-9]{40,64}"),  # 25 in 16 files (2026-08-27)
    # `xapp-` is the app-level token beside the four `xox` bot and user ones. It
    # was found by sweeping past the candidate list, which is the only reason it
    # is here: nothing about `xox` would have suggested it.
    ("slack", 5, True, r"(?:xox[baprs]|xapp)-[A-Za-z0-9-]{15,96}"),  # 22 in 3 files
    ("posthog", 4, True, r"phc_[A-Za-z0-9]{32,64}"),  # 507 in 343 files
    # Zero values, and 45 mentions of the bare prefix across 22 files — a
    # guidance list naming the shape, never a key of the right length behind it.
    # Kept for the reason `github_fine` is: absence today is not a contract.
    ("google", 4, True, r"AIza[A-Za-z0-9_-]{35}"),  # 0
    # Three base64url segments, not one. A lone `eyJ…` run is base64 for `{"` and
    # turns up in any pasted payload; the two dots are what make it a token.
    # 1,024 and 4,096 are a JOSE header and a claim set with room to spare; the
    # signature half of RS512 is 342 characters.
    (
        "jwt",  # 852 in 126 files
        3,
        True,
        r"eyJ[A-Za-z0-9_-]{8,1024}\.[A-Za-z0-9_-]{8,4096}\.[A-Za-z0-9_-]{8,1024}",
    ),
    # The body is swallowed with the header, because redacting the header alone
    # leaves the key on the row one line further down.
    #
    # The body is base64 runs separated by whitespace, not a class holding the
    # separator: `safe_text` substitutes a space for every line break BEFORE the
    # filter runs, so a class of `[A-Za-z0-9+/=\r\n]` could not match one
    # character of a body on the path that publishes it, and the whole key went
    # out beside the header. Allowing a bare space into the class instead was
    # what the first spelling of this rejected, because it swallows the sentence
    # after a header that names the format and carries no key — which is all
    # 1,058 of the local occurrences. The 16-character minimum per run is the
    # distinction: a PEM line is 64 characters and an English word is not.
    #
    # The separator admits a tab and runs to 40 characters, not 4. A block pasted
    # inside a fenced example or a YAML value keeps its indent after the line
    # break becomes a space, so at an indent of 4 the run chain broke after the
    # header and 6 body lines published behind the marker: 468 characters, on
    # both the `safe_text` and `redact_clip` paths. Widening the separator is
    # behaviour-neutral on the real store rather than a trade: over 1,140 PEM
    # matches in 61 files, 0 matched spans grow and 0 extra characters are
    # swallowed. The 16-character run minimum is what still does the
    # false-positive work, so the wider gap costs nothing to the sentence after a
    # header that names the format and carries no key.
    (
        "pem",  # 1,058 in 46 files, every one header-only
        11,
        False,
        (
            r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----"
            r"(?:[ \t\r\n]{0,40}[A-Za-z0-9+/=]{16,76}){0,200}"
            r"(?:[ \t\r\n]{0,40}[A-Za-z0-9+/=]{1,15}(?=[ \t\r\n]{0,40}-----END))?"
            r"(?:[ \t\r\n]{0,40}-----END[^\n]*-----)?"
        ),
    ),
    # The username goes with the password. It is not itself a secret, but half a
    # pair is still a name someone can try, and `://…REDACTED@host` keeps the
    # host, which is the part that identifies the line.
    # The username half is `*` and not `+`: `redis://:password@host` is the form
    # Redis documents, and with `+` all 24 characters of the password published
    # unmarked on all seven schemes tried.
    #
    # Two ends, not one. `(?=@)` alone means a clip that lands between the
    # password and the `@` kills the match and publishes what it cut to — 6, 11
    # and 12 password characters at three measured clip points, with no marker,
    # and 2 corpus records sit at the 80-character title cap. The `$` arm
    # catches those, and `(?![0-9]+$)` is what keeps it from eating a bare
    # `host:port` that ends the line: the dashboard's own `http://127.0.0.1:4553`
    # is the false positive that would have cost the most instruction lines here.
    (
        "urlcred",  # 1,572 in 251 files
        3,
        False,
        r"://[^\s/:@]*:(?:[^\s/@]+(?=@)|(?![0-9]+$)[^\s/@]+$)",
    ),
    # gcloud's OAuth access token, which `gcloud auth print-access-token` writes
    # alone on a line. The `c.` second segment of the newer format carries dots,
    # so the body admits them. The vendor documents no maximum: 1,024 is a bound
    # chosen to be wider than any token seen, not a measured length.
    ("gcloud", 5, True, r"ya29\.[A-Za-z0-9_.-]{20,1024}"),
    # Secrets Manager's `get-secret-value` prints the secret as one JSON string,
    # which is itself JSON, so its quotes arrive escaped: the body is a run of
    # plain characters or backslash pairs, and a cued shape stopping at the first
    # `\"` published every key after it. Name and quote stay, only the value goes.
    # A Python repr spells the value in single quotes, so either quote opens it.
    # Unbounded, because a bound is a cliff: past it the closing quote falls
    # outside the window and the whole secret was returned (4,096, then 65,536;
    # review, 2026-10-27). The run is linear: its two alternatives cannot both
    # match a character, and a match always ends at the quote, the line or the text.
    (
        "secretstring",
        0,
        False,
        (
            r"(?i:\bsecretstring)[\"']?\s*:\s*(?P<ssq>[\"'])"
            r"(?P<ssval>(?:(?!(?P=ssq))[^\\\n]|\\.)+)(?:(?P=ssq)|(?=\n)|$)"
        ),
    ),
    # A `.netrc` entry: `machine <host>` or `default`, then `login <user>` and
    # `password <value>`. The login is what separates it from prose, so a
    # `machine` or `default` followed straight by `password` is taken only when
    # the value has a digit or a capital in it ("machine learning password
    # manager" and "default password reset" are sentences). A quoted value is
    # taken whole.
    (
        "netrc",
        0,
        False,
        (
            r"(?<![\w-])(?:machine\s+\S+|default)\s+"
            r"(?:login\s+\S+\s+password\s+|password\s+(?=[\"']?\S*[0-9A-Z]))"
            r"(?P<netrcval>\"[^\"\n]{1,512}\"|'[^'\n]{1,512}'|\S{1,512})"
        ),
    ),
    # A pre-signed URL's signature is the credential: whoever holds the URL holds
    # the access until it expires. Only inside a query string (`?` or `&` in
    # front, or the HTML and JSON spellings of `&`), because `sig=` and
    # `signature=` are also ordinary code and prose. The value has to look like a
    # signature: a digit, a base64 or percent character, or both cases of letter.
    # `sig=overview` and `sig=handler_function_name` are words.
    (
        "querysig",
        0,
        False,
        (
            r"(?:(?<=[?&])|(?<=&amp;)|(?<=\\u0026))"
            r"(?i:x-amz-signature|x-amz-security-token|x-goog-signature|signature|sig)"
            # Flat lookaheads, one condition each: nesting one bounded run inside
            # another cost about 2048 * 2048 steps per `sig=`, so repeated starts
            # stalled on 10,000 characters (review, 2026-10-27). `?` ends a value, so
            # one start's scan never runs on through the next `?sig=`.
            r"=(?P<sigval>(?:(?=[^\s&#?\"'<>]{0,2048}[0-9%+/])"
            r"|(?=[^\s&#?\"'<>]{0,2048}[A-Z])(?=[^\s&#?\"'<>]{0,2048}[a-z]))"
            r"[^\s&#?\"'<>]{6,2048})"
        ),
    ),
    # Every Authorization scheme, including future ones. A quote before the
    # scheme encloses the whole value (JSON, YAML and assignments); escaped
    # quotes stay inside it. Unquoted parameter lists and quoted token values
    # have their own ends, so a following sentence or line is kept.
    (
        "authorization",
        0,
        False,
        _authorization_pattern(extended=False),
    ),
    # A header may carry a token without naming its scheme. The replacer still
    # requires a credential shape, so `authorization: required for all routes` stays.
    (
        "authbare",
        0,
        False,
        (
            rf"{_AUTH_NAME}[ \t]*[:=]{_AUTH_SPACE}*[\"']?"
            r"(?!\\[ \t])(?P<authbareval>[^\s\"'`,;&)]+)"
        ),
    ),
    ("authencoded", 0, False, _ENCODED_AUTH),
    # These schemes directly name a token, so code wrappers and escaped JSON
    # need no header grammar. The replacer checks the token alphabet and either
    # a digit/symbol or mixed-case base64 at a value end, keeping prose readable.
    (
        "authscheme",
        0,
        False,
        (
            rf"(?<![\w-])(?P<schemeheader>{_AUTH_NAME}\s*[:=](?:\\[ \t]|\s)*[\"']?)?"
            rf"(?P<schemeword>{_AUTH_BASIC}|{_AUTH_OTHER_TOKENS})\s+"
            r"(?P<schemeval>[A-Za-z0-9._~+/=-]{8,})"
        ),
    ),
    # A credential with no shape of its own, known only by the cue in front of
    # it: an `Authorization: Bearer` value, a `--password` flag, or a name such
    # as `password`, `DB_PASSWORD`, `PGPASSWORD`, `GITHUB_API_TOKEN` or
    # `OPENAI_API_KEY` before `=` or `:`. Added when the agent's own messages
    # began reaching a reading model (review, 2026-10-03), because an agent
    # repeats what it read. Cued like `aws_secret`, so the cue and its separator
    # stay and only the value goes, a quoted value whole. The pattern finds a
    # candidate and `_cued_value_is_secret` decides: code that names a value
    # rather than holding one (`None`, `$VAR`, `os.environ[...]`, `next_token()`)
    # is left alone, and so is prose (`bearer auth`, `secret=staging`).
    (
        "cued",
        0,
        False,
        (
            r"(?:(?P<cueauth>(?i:\bauthorization)[\"']?\s*[:=]\s*[\"']?(?i:bearer)\s+)"
            r"|(?P<cuebearer>(?i:\bbearer)\s+)"
            rf"|(?P<cueflag>(?<![\w-]){_FLAG_NAME}(?:=|\s+))"
            r"|(?P<cuename>(?<![A-Za-z0-9_])[A-Za-z0-9_]*"
            rf"(?i:{_ASSIGN_NAMES}))"
            r"[\"']?\s*(?P<cuesep>[=:])\s*)"
            r"(?:(?P<cueq>[\"'])(?P<cuedquoted>[^\"'\n]{1,512})(?P=cueq)"
            r"|(?P<cuedvalue>[^\s\"'`,;&)]{1,512}))"
        ),
    ),
)

_SECRET_RE: Final = re.compile(
    "|".join(f"(?P<{name}>{pattern})" for name, _, _, pattern in _SECRET_SHAPES)
)
_SECRET_KEEP: Final = {name: keep for name, keep, _, _ in _SECRET_SHAPES}
_SECRET_ANCHORED: Final = frozenset(name for name, _, anchored, _ in _SECRET_SHAPES if anchored)
# Try prefixed shapes without the cued-name branch, which rescanned 512
# characters at every hidden separator on a run of incomplete prefixes.
# A failed prefix still tries the full grammar when a cue delimiter is present.
_PREFIX_SECRET_RE: Final = re.compile(
    "|".join(
        f"(?P<{name}>{pattern})"
        for name, _, anchored, pattern in _SECRET_SHAPES
        if anchored or name == "pem"
    )
)
# Prefixes have bounded bodies; their openers may overlap. PEM keeps its
# ordinary non-overlapping stream: reparsing its unbounded closing line at each
# nested header cost 16.7 CPU seconds on 2.30 MB of repeated headers.
_OVERLAP_PREFIX_RE: Final = re.compile(
    "|".join(f"(?P<{name}>{pattern})" for name, _, anchored, pattern in _SECRET_SHAPES if anchored)
)
# Header alternatives share precedence: the bare-header fallback must not
# reinterpret a scheme that the complete header grammar has already admitted.
_CAPPED_CONTEXT_NAMES: Final = frozenset({"aws_secret", "netrc", "querysig", "cued"})
_AUTH_SECRET_NAMES: Final = frozenset({"authorization", "authbare", "authencoded", "authscheme"})
_EXTRA_AUTH_RE: Final = re.compile(rf"(?P<authorization>{_authorization_pattern(extended=True)})")
_OVERLAP_CONTEXT_RES: Final = (
    _EXTRA_AUTH_RE,
    re.compile(
        "|".join(
            f"(?P<{name}>{pattern})"
            for name, _, _, pattern in _SECRET_SHAPES
            if name in _AUTH_SECRET_NAMES
        )
    ),
    *(
        re.compile(f"(?P<{name}>{pattern})")
        for name, _, anchored, pattern in _SECRET_SHAPES
        if not anchored and name not in _AUTH_SECRET_NAMES
    ),
)
_TOKEN_CHARS: Final = frozenset(string.ascii_letters + string.digits + "_-")

# A cued shape keeps everything but the last N characters of its match, because
# what names the kind is the cue in front of the value rather than a fixed count
# of leading characters. `aws_secret_access_key = …REDACTED` says which
# credential to go and rotate; `…REDACTED` alone says nothing and takes the
# words of the instruction with it.
_SECRET_KEEP_TO_BODY: Final = {"aws_secret": 40}

# The shapes whose value is a named group inside the match: the words around it
# stay and only the group becomes the marker.
_SECRET_VALUE_GROUP: Final = {
    "secretstring": "ssval",
    "netrc": "netrcval",
    "querysig": "sigval",
    "authorization": "authval",
    "authbare": "authbareval",
    "authencoded": "encodedval",
    "authscheme": "schemeval",
}

# Keep aliases with their bodies. The opener index, gate and clip allowance
# all derive from this inventory. Bounds describe candidates, not issuance.
_VENDOR_BODIES = {
    prefix: re.compile(body)
    for prefixes, body in (
        ("hf_ gsk_ xai- r8_ pplx-", r"[A-Za-z0-9_-]{20,192}"),
        ("key-", r"[A-Za-z0-9]{20,64}"),
        ("pypi-", r"[A-Za-z0-9_-]{32,2048}={0,2}"),
        ("dckr_pat_ GOCSPX- whsec_", r"[A-Za-z0-9_-]{20,128}"),
        ("1//", r"[A-Za-z0-9._~-]{32,512}"),
        ("SG.", r"[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}"),
        ("xoxe- xoxe.xoxb- xoxe.xoxp-", r"[A-Za-z0-9_-]{16,256}"),
        (
            "glrt- glrtr- gldt- glptt- glcbt- glft- glimt- glsoat- glagent- gloas- glwt-",
            r"[A-Za-z0-9_-]{16,128}",
        ),
        ("sbp_ sb_secret_", r"[A-Za-z0-9_-]{20,128}"),
        ("hvs. hvb. hvr.", r"[A-Za-z0-9._-]{16,1024}"),
        ("AGE-SECRET-KEY-1", r"[A-Z0-9]{58}"),
        ("dop_v1_ doo_v1_ dor_v1_", r"[A-Za-z0-9]{64}"),
        ("shpat_ shpca_ shppa_ shpss_", r"[A-Za-z0-9]{32}"),
        ("ATATT3xFfGF0 sntrys_ sntryu_ nfp_", r"[A-Za-z0-9_+=/-]{24,512}"),
        ("FlyV1 fm2_", r"[A-Za-z0-9_+=/,-]{24,2048}"),
        ("tskey-auth- tskey-api- tskey-client-", r"[A-Za-z0-9_-]{20,128}"),
    )
    for prefix in prefixes.split()
}
_VENDOR_OPENER = re.compile("|".join(map(re.escape, _VENDOR_BODIES)))
_AMBIGUOUS_VENDOR = frozenset({"hf_", "key-", "gsk_", "r8_", "xai-", "pplx-", "1//"})
_BOT_TOKEN = re.compile(r"(?<![0-9])([0-9]{7,12}:)[A-Za-z0-9_-]{35}")


# The longest prefix any shape keeps in front of the marker, which is what the
# bound in `redact_clip` has to be able to step over.
_LEGACY_MAX_KEEP: Final = max(_SECRET_KEEP.values())
_SECRET_MAX_KEEP: Final = max(_LEGACY_MAX_KEEP, *map(len, _VENDOR_BODIES))
_VENDOR_END = re.compile(r"(?:" + _VENDOR_OPENER.pattern + r"|[0-9]{7,12}:)\Z")

# These baseline length exceptions must bypass all new glued-body gates, even
# for lowercase bodies. Long Anthropic candidates already qualified at 90.
_SECRET_UNAMBIGUOUS: Final = {
    "anthropic": 90,
    "aws": 20,
    "github_fine": 51,
    "linear": 48,
    "gcloud": 25,
}
# A distinctive complete shape is evidence without a case-mixture quota. The
# other prefix families collide with ordinary words and need character evidence.
_SECRET_DISTINCTIVE: Final = frozenset(
    {"langfuse", "github", "gitlab", "npm", "posthog", "google", "jwt"}
)
_SECRET_CHARACTER_EVIDENCE: Final = re.compile(r"[A-Z0-9]")
# Version digits are common in identifiers too. An optional trailing delimiter
# keeps a capped candidate from evading this safeguard at a segment boundary.
_OPENAI_GLUED_IDENTIFIER: Final = re.compile(r"[a-z][a-z0-9]*(?:[-_][a-z][a-z0-9]*)+[-_]?")
_OPENROUTER_BODY: Final = re.compile(r"or-v1-[0-9a-f]{64}")

# The literal every shape opens with, checked before the alternation
# runs. Short rows use the same hints grouped by first character.
# `str.__contains__` is a C substring search and the alternation is not,
# and nearly all published text carries none of these: on a 140-character line
# the gated path adds 1.8 us to `safe_text` where the bare substitution adds
# 21.5 us, and on a 2,000-character observer blob 28 us against 302 us
# (measured before the `cued` shape widened the hints; `safe_text` has today's).
#
# An optimization in front of a security filter is a way to ship a shape
# switched off, so `RedactSecretsTest` asserts every alternative is still
# reachable through it.
#
# The five GitHub prefixes are spelled out rather than gated on `gh`, which
# appears inside "highlight" and "tonight" and put ordinary English on the slow
# path. `://` is absent for the same reason: alone it sends every prompt that
# mentions a URL through the alternation for nothing. It is paired below with a
# colon somewhere after it — what both halves of `urlcred` need, and what an
# ordinary `https://host/path` does not have. `@` alone is not enough, because
# the `@` is exactly what a clip at the title cap removes.
#
# The first group is also the literal a prefixed shape OPENS with, which is what
# `_inline_secret_matches` tries a match from after a removed span.
_LEGACY_OPENERS: Final = (
    "sk-",
    "pk-lf-",
    "sk_",
    "rk_",
    "AKIA",
    "ASIA",
    "ghp_",
    "gho_",
    "ghu_",
    "ghs_",
    "ghr_",
    "github_pat_",
    "glpat-",
    "npm_",
    "lin_api_",
    "xox",
    "xapp-",
    "phc_",
    "AIza",
    "eyJ",
    "-----BEGIN ",
    "ya29.",
)
_SECRET_OPENER_RE: Final = re.compile(
    "(?=" + "|".join(re.escape(value) for value in _LEGACY_OPENERS) + ")"
)
_SECRET_OPENERS: Final = (*_LEGACY_OPENERS, *_VENDOR_BODIES)
_SECRET_HINTS: Final = (
    *_SECRET_OPENERS,
    "secret_access_key",
    "SECRET_ACCESS_KEY",
    "secretAccessKey",
    "SecretAccessKey",
)
_SECRET_CUE_HINTS: Final = (
    "sig=",
    "signature=",
    *_names("header", "scheme", "pairs"),
    *_names("scheme"),
    *(name[2:].lower() for name in _names("flag", "scalar", "extended", "npm")),
    "auth",
    "pass",
    "-b",
    "_salt",
    "_credentials",
    "hooks.slack.com/",
    "discord.com/",
    "discordapp.com/",
    *_ASSIGN_SUFFIXES,
    *_names("assignment", "structural"),
)

# A whole PASS assignment can have a one-character value.
_SECRET_MIN_CHARS: Final = 6

# Transparent HTML formatting, rather than arbitrary <user>/<password> envelopes.
# Quoted attributes may contain >; the disjoint alternatives keep the scan linear.
_INLINE_MARKUP_START_RE: Final = re.compile(
    r"</?(?:a|abbr|b|code|del|em|i|ins|kbd|mark|s|samp|small|span|strong|sub|sup|time|u|var|wbr)"
    r"(?=[\s/>])",
    re.IGNORECASE,
)
_INLINE_MARKUP_RE: Final = re.compile(
    _INLINE_MARKUP_START_RE.pattern + r"(?:[^<>\"']|\"[^\"]*\"|'[^']*')*>",
    re.IGNORECASE,
)
# A role can look back once per candidate. Its local work bound is independent
# of the single document scan.
_ROLE_LOOKBACK_CHARS: Final = 16_384
# The slice a match is tried on from just after a removed span, and the one it is tried
# again on when a match reaches that slice's end: longer than a JWT's three 4,096-character
# segments, the longest prefixed shape.
_CUT_MATCH_CHARS: Final = 512
_CUT_MATCH_LONGEST: Final = 16_384
# Characters that render as nothing, removed from the second view so a credential they
# were struck through matches there. Every format character (Unicode category Cf, the same
# list in Unicode 15.0 and 17.0; `HiddenCharactersInsideACredentialTest` holds it to the
# running Python's database), the variation selectors, the combining grapheme joiner and
# the Mongolian selectors and Khmer inherent vowels, the unassigned default-ignorable ranges,
# and every C0 and C1 control but tab, LF, VT, FF and CR. ZWNJ and
# ZWJ are here too: only a matched span changes, so the words they sit inside keep them.
# Tabs and line breaks stay in the view, as real spaces do, because they separate words.
_HIDDEN_CHARS_RE: Final = re.compile(
    "[\\x00-\\x08\\x0e-\\x1f\\x7f-\\x9f\\xad\\u034f\\u0600-\\u0605\\u061c\\u06dd\\u070f"
    "\\u0890\\u0891\\u08e2\\u17b4\\u17b5\\u180b-\\u180f\\u200b-\\u200f\\u202a-\\u202e\\u2060-\\u2065"
    "\\u2066-\\u206f\\ufe00-\\ufe0f\\ufeff\\ufff0-\\ufffb\\U000110bd\\U000110cd"
    "\\U00013430-\\U0001343f\\U0001bca0-\\U0001bca3\\U0001d173-\\U0001d17a"
    "\\U000e0000-\\U000e0fff]+"
)


def _printable_ascii(text: str) -> bool:
    """Whether `text` can hold none of `_UNSAFE_CHARS` or `_HIDDEN_CHARS_RE`.

    Two C loops in front of a character-class scan that costs about 20 ns a
    character: without them `safe_text` measured 92 -> 152 us on a 2,000-character
    blob, and nearly every published string is printable ASCII. With them it
    measured 80 us (2026-11-14, one loaded laptop, `timeit`). Text that does
    carry a hidden character pays for the second view: a 140-character line with
    emoji joiners measured 9 -> 25 us.
    """
    return text.isascii() and text.isprintable()


# What a `cued` value is when it names a value rather than holding one: code
# that reads a credential from somewhere else, or a literal that is not one.
_CODE_VALUE_RE: Final = re.compile(
    r"^(?:none|null|nil|true|false|undefined|\$.*|self\..*|os\..*|process\.env.*"
    r"|[A-Za-z_][\w.]*\(.*)$",
    re.IGNORECASE,
)
# A value that looks like a credential rather than a word: long, or holding a
# digit or a symbol a word does not. What `bearer`, a `:` and the `secret` and
# `token` cues need, because each also opens ordinary prose and config.
_CREDENTIAL_LIKE_RE: Final = re.compile(r"^(?:\S{16,}|\S*[0-9._~+/!@#%^*&=-]\S*)$")
# The name suffixes that mask any value after `=`; `secret` and `token` need a
# credential-like value, and a bare `key` needs a name before it (`STRIPE_KEY`),
# because "the key: value" and "sort_key=name" are prose and config.
_CUE_STRICT: Final = _names("assignment", "strict")
# These roles describe lookup and schema identifiers, including namespaced ones.
# Uppercase assignments keep their prior protection even for these roles.
_STRUCTURAL_KEY_ROLES: Final = frozenset({"sort", "primary", "foreign", "cache", "partition"})
_KEY_ASSIGNMENT_NAME_RE: Final = re.compile(
    r"(?<![A-Za-z0-9_])(?P<cuename>[A-Za-z0-9_]*_(?i:key))[\"']?\s*[=:]"
)


_AUTH_CREDENTIAL_WORD: Final = re.compile(r"(?=[A-Za-z0-9._~+/=-]*[0-9+/=])[A-Za-z0-9._~+/=-]{12,}")
_AUTH_PLACEHOLDER: Final = re.compile(r"(?:<[^<>]*>|\{[^{}]*\}|\.{3,})$")
_BEARER_TOKEN_PLACEHOLDER: Final = re.compile(r"<token>|%3[Cc]token%3[Ee]")
_BASIC_BASE64: Final = re.compile(r"(?=[^a-z]*[a-z])(?=.[^A-Z]*[A-Z])[A-Za-z0-9+/]{8,}={0,2}")
_AUTH_TOKEN_SCHEMES: Final = frozenset(_names("scheme", "basic", "token"))
# These are instructions about Basic rather than literal header values. With an
# explicit Basic header, even a tiny, otherwise shapeless value is a credential.
_BASIC_PROSE: Final = frozenset(
    {
        "auth",
        "authentication",
        "header",
        "and",
        "both",
        "default",
        "base",
        "none",
        "test",
        "yes",
        "user",
    }
)
# Match at the value's end without slicing the remaining text on each candidate.
_ODD_BREAK: Final = r"\v\f\x1c-\x1e\x85\u2028\u2029"
_BREAK_CHARS: Final = rf"\n\r{_ODD_BREAK}"
_MASK_PROSE_LINE_BREAK: Final = re.compile(rf"[{_BREAK_CHARS}]")
_AUTH_VALUE_END: Final = re.compile(rf"[ \t]*(?=$|[{_BREAK_CHARS}`),;}}<\]&]|\\?[\"'])")
_BASIC_WRAPPED_PAD: Final = re.compile(
    rf"(?i:(?<=%3d)([ \t{_BREAK_CHARS}]+)%3d)(?=$|[\s`),;}}<\]&\"'])"
)
_BASIC_TOKEN_END: Final = re.compile(r"([A-Za-z0-9+/=]+)\]")
_CURL_HEADER_FLAG: Final = re.compile(
    r"(?:^|\s)(?:-H[ \t]*|--(?:proxy-)?header(?:=|[ \t]+))[\"']?$"
)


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
    credential_like = bool(_CREDENTIAL_LIKE_RE.match(value)) and len(value) >= 3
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
        return len(value) >= 16 and credential_like
    raw_name = match.group("cuename") or ""
    name = _credential_name_lower(raw_name)
    bare_key = name.endswith("key") and not re.search(r"(?i:api_?key)$", raw_name)
    if bare_key and (
        not name.endswith("_key")
        or (not raw_name.isupper() and _structural_key_role_start(match) is not None)
    ):
        return False
    if name.endswith("pwd") and value.startswith(("/", "~", ".")):
        # The shell's working directory, `PWD=/home/…`, not a password.
        return False
    if quoted is not None:
        return True
    # Preserve the model's earlier mask even where spacing or markup keeps
    # the assignment out of the word scan. Only the page gains the exemption.
    strict_name = raw_name.lower() if prose else name
    if match.group("cuesep") == ":" or strict_name.endswith(_CUE_STRICT):
        return credential_like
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


class _SecretSpan(NamedTuple):
    first: int
    last: int
    head: str
    tail: str
    body_first: int
    body_last: int
    contextual: bool = False


def _secret_span(first: int, last: int, marked: str, *, contextual: bool = False) -> _SecretSpan:
    head = marked[: marked.index(_SECRET_MARKER)]
    tail = marked[marked.rindex(_SECRET_MARKER) + len(_SECRET_MARKER) :]
    return _SecretSpan(first, last, head, tail, first + len(head), last - len(tail), contextual)


# Keep wrapped headers separate so a new match cannot consume an existing
# same-line cue. A Digest parameter list supplies its own evidence.
_SINGLE_BREAK = re.compile(rf"\r\n|[{_BREAK_CHARS}]")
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


# An unfinished quote can enclose another cue. Scan from each flag, leaving
# the original complete-value recognizer free to find those inner matches.
_FLAG_CONTROL = (
    r"[\x00-\x08\x0e-\x1f\x7f-\x9f\u00ad\u034f\u061c\u180e\u200b-\u200f"
    r"\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]"
)
_FLAG_CONTROL_JOIN = rf"={_FLAG_CONTROL}++|{_FLAG_CONTROL}++(?:={_FLAG_CONTROL}*+)?"
_FLAG_SEPARATOR = rf"(?:(?P<control>{_FLAG_CONTROL_JOIN})|=)"
# Only admit short flags here with a hidden join. Ordinary -p arguments
# depend on the program (including pytest's plugin options).
_JOINED_FLAG = rf"(?:{_FLAG_NAME}|-p(?==?{_FLAG_CONTROL}))"
# Tabs and ordinary newlines alone carry no more evidence than a space.
_SHORT_GAP = rf"(?:[\t{_BREAK_CHARS}]|{_FLAG_CONTROL})"
_SHORT_BREAK = (
    rf"-p(?:=[\t{_BREAK_CHARS}]++|[\t{_BREAK_CHARS}]++="
    rf"|[\t\r\n]*+(?:[{_ODD_BREAK}]|{_FLAG_CONTROL}){_SHORT_GAP}*+=?)"
)
_FLAG_START = re.compile(
    rf"(?<![\w-])(?:(?P<short>{_SHORT_BREAK})|{_JOINED_FLAG}(?:{_FLAG_SEPARATOR}|\s+))"
)
_FLAG_ARGUMENT = re.compile(rf"{_JOINED_FLAG}(?:{_FLAG_SEPARATOR}(?P<value>.*))?")
_FLAG_INVISIBLE = re.compile(rf"(?<![\w-])({_JOINED_FLAG})(?:{_FLAG_CONTROL_JOIN})")
# A slash command also reads tags as spaces. Masking the tag alone
# before that reading would leave the flag's actual argument visible.
_FLAG_TAGS = re.compile(r"(?:</?[a-z][a-z0-9_-]*/?>[ \t]*+)++", re.IGNORECASE)
_FLAG_COMMA = re.compile(r",[ \t]*")
_FLAG_BARE = re.compile(r"""[^\s"'\x60,;&)]++""")


# Keep the original alternation and command cursor independent. In particular,
# consuming --password as the value of --passwd must not expose the next word.
_PRIMARY_FLAGS = frozenset(_names("flag", "primary"))
_LONG_FLAGS = tuple(row for row in _CUES if row.kind == "flag" and row.joins == _LONG_JOINS)
_NEW_NAMES = "|".join(
    ("(?i:" + _alternatives(row.names) + ")" if row.case == "fold" else _alternatives(row.names))
    for row in _LONG_FLAGS
    if row.value != "primary"
)
COMPOUND_CREDENTIAL_FLAG: Final = (
    r"(?i:--(?!(?:no|ask|prompt)[-_])"
    r"(?!(?:(?:sort|partition|primary|cache|public|foreign|group-by)-key|two-pass)(?![\w-]))"
    rf"(?:[a-z0-9]+[-_])+{_pattern('terminal')})"
)
_ADDITIONAL_FLAG = rf"(?:{_NEW_NAMES}|{COMPOUND_CREDENTIAL_FLAG})"
_FLAG_JOIN = rf"(?:(?:{_FLAG_CONTROL_JOIN})[ \t]*+|=|[^\S{_BREAK_CHARS}]++)"
_FLAG_HINT = re.compile(
    _alternatives((*_names("terminal"), *(name[2:] for row in _LONG_FLAGS for name in row.names))),
    re.IGNORECASE,
)
_ADDITIONAL_START = re.compile(rf"(?<![\w-]){_ADDITIONAL_FLAG}{_FLAG_JOIN}")
_WORD_FLAG = re.compile(rf"(?:{_FLAG_NAME}|{_ADDITIONAL_FLAG})(?:{_FLAG_JOIN}|$)")
_NEW_VALUE = re.compile(rf"""(?:"[^"{_BREAK_CHARS}]*+|'[^'{_BREAK_CHARS}]*+|[^\s"'\x60,;&)]+)""")
_CONTROL_SUFFIX = re.compile(rf"{_FLAG_CONTROL}++")
_LOGIN_RULES = {
    program: row
    for row in _CUES
    if row.kind == "flag" and row.programs and row.surfaces == "all"
    for program in row.programs
}
_LOGIN_FLAGS = tuple(sorted({name for row in _LOGIN_RULES.values() for name in row.names}))
_COMMAND_TOKEN = re.compile(
    rf"""[;|&{_BREAK_CHARS}]|(?:[^\s;|&'"]++|"[^"{_BREAK_CHARS}]*+"?|'[^'{_BREAK_CHARS}]*+'?)++"""
)
_COMMAND_ENDS = frozenset(";|&\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029")


_DOCKER_GLOBAL_VALUES = frozenset({"--config", "--context", "-c", "--host", "-H"})
_DOCKER_RUN_VALUES = frozenset({"--name", "--env", "-e", "--user", "-u", "-p", "--publish", "-w"})


def _login_program(words: list[str]) -> tuple[str, int]:
    start = _program(words, login=True)
    # An operand named after a client is not itself a command. Accept
    # explicit introductions, stopping at the first option.
    if start < len(words) and os.path.basename(words[start]) not in _LOGIN_RULES:
        while start < len(words) and not words[start].startswith("-"):
            if words[start].lower() in ("run", "use"):
                start += 1
                break
            start += 1
    if start >= len(words):
        return "", len(words)
    program = os.path.basename(words[start])
    at = start + 1
    if program == "docker":
        at = _after_options(words, at, _DOCKER_GLOBAL_VALUES)
        if at < len(words) and words[at] in ("exec", "run"):
            # Skip the container or image before considering its child.
            start = _after_options(words, at + 1, _DOCKER_RUN_VALUES) + 1
            if start >= len(words):
                return "", len(words)
            program = os.path.basename(words[start])
            at = start + 1
    return program, at


def _login_values(words: list[str]) -> Iterator[tuple[int, int]]:
    program, at = _login_program(words)
    row = _LOGIN_RULES.get(program)
    if row is None:
        return
    if row.subcommand:
        if tuple(words[at : at + len(row.subcommand)]) != row.subcommand:
            return
        at += len(row.subcommand)
    skip = False
    for index in range(at, len(words)):
        word = words[index]
        if skip:
            skip = False
            continue
        if program == "sshpass":
            if not word.startswith("-"):
                break
            if word in ("-f", "-d", "-P"):
                skip = True
                continue
        if word == "--":
            break
        if word[:2] not in row.names:
            continue
        target = index
        offset = 2
        if len(word) == 2 or _CONTROL_SUFFIX.fullmatch(word, 2):
            if "space" not in row.joins or index + 1 == len(words):
                continue
            target += 1
            skip = program == "sshpass"
            offset = 0
        elif "glued" not in row.joins:
            continue
        value = words[target]
        if row.value == "login":
            colon = value.find(":", offset)
            if colon < 0:
                continue
            offset = colon + 1
        if offset < len(value):
            yield target, offset


def _command_spans(text: str) -> Iterator[_SecretSpan]:
    if (
        "-" not in text
        or not any(flag in text for flag in _LOGIN_FLAGS)
        or not any(name in text for name in _LOGIN_RULES)
    ):
        return
    words: list[str] = []
    offsets: list[int] = []

    def segment() -> Iterator[_SecretSpan]:
        for index, offset in _login_values(words):
            first = offsets[index] + offset
            last = offsets[index] + len(words[index])
            if text[first] in "'\"":
                first += 1
            if first < last:
                yield _secret_span(first, last, _SECRET_MARKER, contextual=True)

    for token in _COMMAND_TOKEN.finditer(text):
        if token[0] in _COMMAND_ENDS:
            yield from segment()
            words.clear()
            offsets.clear()
        else:
            word = token[0].strip("'\"")
            words.append(word)
            offsets.append(token.start() + len(token[0]) - len(token[0].lstrip("'\"")))
    yield from segment()


def _additional_matches(text: str) -> Iterator[_SecretSpan]:
    yield from _command_spans(text)
    if "--" not in text or not _FLAG_HINT.search(text):
        return
    through = 0
    for flag in _ADDITIONAL_START.finditer(text):
        if flag.end() < through:
            continue
        value = _NEW_VALUE.match(text, flag.end())
        if not value:
            continue
        first, last = value.span()
        first += int(text[first] in "'\"")
        # Keep runs of control-joined flags linear even for a rejected value.
        through = last
        if first < last and not _CODE_VALUE_RE.match(text[first:last]):
            yield _secret_span(
                flag.start(), last, text[flag.start() : first] + _SECRET_MARKER, contextual=True
            )


def _add_word_masks(words: list[str], masked: list[str], inner: list[tuple[str, str]]) -> None:
    def hide(index: int, offset: int) -> None:
        word = words[index]
        value = word[offset:]
        if not value:
            return
        bare = value.strip("'\"")
        if (
            bare
            and bare != value
            and (offset or not (index and words[index - 1] in _PRIMARY_FLAGS))
        ):
            inner.append((bare, _SECRET_MARKER))
        if bare.startswith("="):
            inner.append((bare[1:], _SECRET_MARKER))
        if ":" in bare:
            inner.append((bare.partition(":")[2], _SECRET_MARKER))
        # A pasted word keeps its shell quotes. Keep the original echo
        # candidates as well as the inner operand a shell would pass.
        operand = value.removeprefix("=")
        if control := _CONTROL_SUFFIX.match(operand):
            operand = operand[control.end() :]
        operand = operand.strip("'\"")
        if operand and operand not in (value, bare, bare.removeprefix("=")):
            inner.append((operand, _SECRET_MARKER))
        if masked[index] == word[:offset] + _SECRET_MARKER:
            return
        if masked[index] != word:
            inner.append((value, _SECRET_MARKER))
            inner.append((word, masked[index]))
            offset = min(offset, len(os.path.commonprefix([word, masked[index]])))
        masked[index] = word[:offset] + _SECRET_MARKER

    for index, word in enumerate(words):
        start = int(word.startswith(("'--", '"--')))
        if not word.startswith("--", start) or not (flag := _WORD_FLAG.match(word, start)):
            continue
        if flag.end() < len(word):
            hide(index, flag.end())
        elif index + 1 < len(words) and not word.endswith("="):
            hide(index + 1, 0)
    if not any(word.startswith(_LOGIN_FLAGS) for word in words):
        return
    start = 0
    for end in range(len(words) + 1):
        if end == len(words) or words[end] in _COMMAND_ENDS or words[end] in ("&&", "||"):
            for index, offset in _login_values(words[start:end]):
                hide(start + index, offset)
            start = end + 1


def _flag_fallbacks(text: str, source_slice: Callable[[int, int], str] | None) -> list[_SecretSpan]:
    found = []
    bare_end = 0
    for flag in _FLAG_START.finditer(text):
        control = flag["control"] or flag["short"]
        start = flag.end()
        while start < len(text) and text[start] in " \t":
            start += 1
        comma = _FLAG_COMMA.match(text, start)
        first = comma.end() if comma else start
        if first == len(text):
            continue
        # A row may have flattened the break into the space after the comma.
        if (
            comma
            and source_slice
            and _MASK_PROSE_LINE_BREAK.search(source_slice(flag.end() + 1, first))
        ):
            continue
        tags = _FLAG_TAGS.match(text, first) if control else None
        # The tag itself can be the value. Probe just one character so
        # repeated flags cannot rescan a shared run of bare text.
        if (
            tags
            and (end := tags.end()) < len(text)
            and (text[end] in "'\"" or _FLAG_BARE.match(text, end, end + 1))
        ):
            first = end
        else:
            tags = None
        quote = text[first]
        if quote in "'\"":
            first += 1
            last = first
            # Two starts with the same opening quote cannot scan past
            # one another. At most one scan per quote kind visits a byte.
            while last < len(text) and text[last] != quote:
                if _MASK_PROSE_LINE_BREAK.match(text, last):
                    break
                # safe_text has already flattened line breaks to spaces.
                if (
                    source_slice
                    and text[last] == " "
                    and _MASK_PROSE_LINE_BREAK.search(source_slice(last, last + 1))
                ):
                    break
                last += 1
            if (
                not comma
                and text.startswith(quote, last)
                and last - first <= 512
                and not re.search(r"['\"]", text[first:last])
                and not control
            ):
                continue
        elif (
            (comma or control)
            and first >= bare_end
            and (bare := _FLAG_BARE.match(text, first, first + 512))
        ):
            # Keep rejected references bounded. Repeated flags joined by
            # controls can all point into the same run.
            last = bare.end()
        else:
            continue
        if last > first and not _CODE_VALUE_RE.match(text[first:last].strip().strip("'\"")):
            if quote not in "'\"":
                if control and last == first + 512 and (tail := _FLAG_BARE.match(text, last)):
                    last = tail.end()
                # A capped comma match can end inside another flag's value.
                # Only a control match covers the whole remaining run.
                if control:
                    bare_end = last
            body = tags.start() if tags else first
            found.append(
                _secret_span(
                    flag.start(), last, text[flag.start() : body] + _SECRET_MARKER, contextual=True
                )
            )
    return found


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


_COMMENT_START_RE: Final = re.compile(r"<!|<\?|</(?=[\t\n\f\r ])")
_COMMENT_END_RE: Final = re.compile(r"--!?>")


def _element_spans(text: str) -> Iterator[tuple[int, int]]:
    """Resolve every possible element start, including ones inside broken tags.

    At each suffix, remember the end reachable outside quotes and inside each
    quote kind. Crossing a quote backwards swaps two answers. This avoids
    searching the same suffix again from every unsuccessful opening bracket.
    """
    first = _INLINE_MARKUP_START_RE.search(text)
    if first is None:
        return
    ends: list[tuple[int, int]] = []
    outside = single = double = -1
    for at in range(len(text) - 1, first.start() - 1, -1):
        ch = text[at]
        if ch == ">":
            outside = at + 1
        elif ch == "<":
            if outside != -1 and _INLINE_MARKUP_START_RE.match(text, at):
                ends.append((at, outside))
            outside = -1
        elif ch == "'":
            outside, single = single, outside
        elif ch == '"':
            outside, double = double, outside
    yield from reversed(ends)


def _markup_spans(text: str) -> list[tuple[int, int]]:
    """Supported element tags and closed HTML comments, in document order.

    A comment opener in a quoted attribute belongs to the tag; a tag opener
    in a comment belongs to the comment. Cached lookaheads and non-nesting
    comments keep even repeated unclosed openers linear. An unclosed comment
    stays literal, as before, without hiding a later supported tag.
    """
    spans: list[tuple[int, int]] = []
    pos = 0
    elements = _element_spans(text)
    tag = next(elements, None)
    opener = _COMMENT_START_RE.search(text)
    while True:
        while tag is not None and tag[0] < pos:
            tag = next(elements, None)
        if opener is not None and opener.start() < pos:
            opener = _COMMENT_START_RE.search(text, pos)
        if opener is not None and (tag is None or opener.start() < tag[0]):
            first = opener.start()
            if text.startswith("<!--", first):
                body = first + 4
                if text.startswith(">", body):
                    last = body + 1
                elif text.startswith("->", body):
                    last = body + 2
                else:
                    close = _COMMENT_END_RE.search(text, body)
                    last = close.end() if close is not None else -1
            else:
                close_at = text.find(">", opener.end())
                last = close_at + 1 if close_at != -1 else -1
            if last == -1:
                opener = None
                continue
            spans.append((first, last))
            pos = last
        elif tag is not None:
            spans.append(tag)
            pos = tag[1]
        else:
            return spans


# See docs/design-redaction.md#matching-and-offsets. Only edits need entries.
# Unchanged characters between two entries share a single displacement.
class _CueOffsets:
    def __init__(self) -> None:
        self.starts = array("I")
        self.ends = array("I")
        self.left = array("I")
        self.right = array("I")
        self.cursor = 0

    def index(self, at: int) -> int:
        # Most projections move forward. Independent recognizers can restart
        # anywhere, so bound a seek even after a very long overlapping match.
        i = self.cursor
        if i and self.starts[i - 1] > at:
            i = bisect_right(self.starts, at, 0, i)
        elif i < len(self.starts) and self.starts[i] <= at:
            i += 1
            if i < len(self.starts) and self.starts[i] <= at:
                i = bisect_right(self.starts, at, i)
        self.cursor = i
        return i - 1

    def source(self, at: int, *, end: bool) -> int:
        i = self.index(at)
        if i < 0:
            return at + end
        if at < self.ends[i]:
            return self.right[i] if end else self.left[i]
        return at - self.ends[i] + self.right[i] + end


class _CueView:
    def __init__(self, text: str) -> None:
        self.text = self.raw = text
        self.letters: str | None = None
        self.layers: list[_CueOffsets] = []
        self.removed = array("I")
        self.tails: dict[int, int] = {}

    def interval(self, first: int, last: int) -> tuple[int, int]:
        """Enclosing source interval for a nonempty match."""
        for layer in reversed(self.layers):
            first = layer.source(first, end=False)
            last = layer.source(last - 1, end=True)
        return first, last

    def __call__(self, first: int, last: int) -> str:
        if last <= first or first >= len(self.text):
            return ""
        start, end = self.interval(first, min(len(self.text), last))
        return self.raw[start:end]

    def before_fold(self, first: int, last: int) -> str:
        if self.letters is None:
            return self.text[first:last]
        layer = self.layers[-1]
        return self.letters[layer.source(first, end=False) : layer.source(last - 1, end=True)]

    def escaped_delimiter(self, at: int) -> bool:
        if not _OPERAND_END.match(self.text, at):
            return False
        raw = self(at, at + 1)
        return raw == r"\"" or _CUE_ENCODED.match(raw) is not None

    def compound_operand(self, start: int, end: int) -> bool:
        # The digits in an entity or percent escape do not distinguish
        # ordinary lower-case words from a credential. Inspect only a
        # bounded candidate, retaining the mask on longer or mixed data.
        last = self.operand_end(end)
        if last - start > 512:
            return True
        return not re.fullmatch(
            r"[a-z]{1,15}(?:[,]|(?:[ \u00a0][a-z]{1,15})+\.?)", self.text[start:last]
        )

    def operand_end(self, end: int) -> int:
        # Multiple overlapping cues may end at different escapes in one
        # operand. Resolve each suffix once, including rejected candidates.
        pending = []
        while self.escaped_delimiter(end):
            if end in self.tails:
                end = self.tails[end]
                break
            pending.append(end)
            stop = _OPERAND_END.search(self.text, end + 1)
            end = stop.start() if stop else len(self.text)
        for at in pending:
            self.tails[at] = end
        return end

    def events(self) -> Iterator[tuple[int, int]]:
        for i in range(0, len(self.removed), 2):
            yield self.removed[i], self.removed[i + 1]

    def replace(self, edits: Iterable[tuple[int, int, str]], *, events: bool = False) -> None:
        offsets = _CueOffsets()
        parts = []
        cursor = length = 0
        for first, last, replacement in edits:
            if events:
                self.removed.extend(self.interval(first, last))
            parts.append(self.text[cursor:first])
            parts.append(replacement)
            length += first - cursor
            offsets.starts.append(length)
            length += len(replacement)
            offsets.ends.append(length)
            offsets.left.append(first)
            offsets.right.append(last)
            cursor = last
        if parts:
            parts.append(self.text[cursor:])
            self.text = "".join(parts)
            self.layers.append(offsets)


_CUE_ESCAPE = re.compile(
    r"(?P<percent>%[0-9a-fA-F]{2})"
    r"|&(?P<entity>#[0-9]{1,10}|#[xX][a-fA-F0-9]{1,8}|[a-zA-Z][a-zA-Z0-9]{0,31});"
    r'|\\(?P<escape>["\\/bfnrt]|u[0-9a-fA-F]{4})'
)
_JSON_SHORT = dict(zip('"\\/bfnrt', '"\\/\b\f\n\r\t', strict=True))


def _percent_scalar(text: str, at: int) -> tuple[int, str] | None:
    byte = int(text[at + 1 : at + 3], 16)
    if byte < 128:
        return at + 3, chr(byte)
    if not 194 <= byte <= 244:
        return None
    size = 2 if byte < 224 else 3 if byte < 240 else 4
    end = at + size * 3
    if not re.fullmatch(r"(?:%[a-fA-F0-9]{2})+", text[at:end]) or end > len(text):
        return None
    try:
        value = bytes.fromhex(text[at:end].replace("%", "")).decode("utf-8")
    except ValueError:
        return None
    return end, value


def _reference(name: str) -> str | None:
    if not name.startswith("#"):
        return html5.get(name + ";")
    digits = name[1:]
    point = int(digits[1:], 16) if digits[0] in "xX" else int(digits)
    if not point or point > 0x10FFFF or 0xD800 <= point <= 0xDFFF:
        return None
    return chr(point)


def _cue_escapes(text: str) -> Iterator[tuple[int, int, str]]:
    consumed = 0
    for match in _CUE_ESCAPE.finditer(text):
        first, last = match.span()
        if first < consumed:
            continue
        if match["percent"]:
            scalar = _percent_scalar(text, first)
            if scalar is None:
                continue
            last, value = scalar
        elif match["entity"]:
            reference = _reference(match["entity"])
            if reference is None:
                continue
            value = reference
        elif match["escape"] in _JSON_SHORT:
            value = _JSON_SHORT[match["escape"]]
        else:
            point = int(match["escape"][1:], 16)
            if 0xD800 <= point <= 0xDFFF:
                low = _CUE_ESCAPE.match(text, last)
                if point >= 0xDC00 or not low or not low[0].startswith("\\u"):
                    continue
                tail = int(low["escape"][1:], 16)
                if not 0xDC00 <= tail <= 0xDFFF:
                    continue
                point = 0x10000 + ((point - 0xD800) << 10) + tail - 0xDC00
                last = low.end()
            value = chr(point)
        consumed = last
        yield first, last, value


_CUE_GAP = re.compile(
    rf"\r\n|[{_BREAK_CHARS}]|[\u115f\u1160\u3164\uffa0]|{_HIDDEN_CHARS_RE.pattern[:-1]}"
)
_CUE_UNICODE = re.compile(r"[^\x00-\x7f]")


def _cue_gaps(text: str, tags: bool) -> Iterator[tuple[int, int, str]]:
    cursor = 0
    spans = _markup_spans(text) if tags and "<" in text else []
    for first, last in itertools.chain(spans, [(len(text), len(text))]):
        for gap in _CUE_GAP.finditer(text, cursor, first):
            yield *gap.span(), "\n" if _SINGLE_BREAK.fullmatch(gap[0]) else ""
        if first < last:
            yield first, last, ""
        cursor = last


def _compose_cue(cluster: str) -> str:
    # Python canonically orders by insertion. Bucket a long sequence first
    # so alternating high and low combining classes cannot square the work.
    if len(cluster) > 64:
        ordered: list[str] = []
        marks: dict[int, list[str]] = {}
        for letter in cluster:
            for part in unicodedata.normalize("NFKD", letter):
                rank = unicodedata.combining(part)
                if rank:
                    marks.setdefault(rank, []).append(part)
                else:
                    for key in sorted(marks):
                        ordered.extend(marks[key])
                    marks.clear()
                    ordered.append(part)
        for key in sorted(marks):
            ordered.extend(marks[key])
        cluster = "".join(ordered)
    return (
        unicodedata.normalize("NFKC", cluster)
        .replace("\u0130", "i")
        .replace("\u0131", "i")
        .casefold()
    )


def _cue_folds(text: str) -> Iterator[tuple[int, int, str]]:
    # ASCII case stays available to value admission. Cue patterns already
    # compare ASCII without case. A following mark can compose with ASCII.
    cursor = 0
    while match := _CUE_UNICODE.search(text, cursor):
        first = match.start()
        if first > cursor and unicodedata.combining(unicodedata.normalize("NFKD", match[0])[0]):
            first -= 1
        cursor = match.end()
        while cursor < len(text) and not text[cursor].isascii():
            ch = text[cursor]
            if not unicodedata.combining(unicodedata.normalize("NFKD", ch)[0]):
                # Hangul and some vowel signs compose across class-zero
                # boundaries. Only compare a bounded pair at such a cut.
                pair = text[max(first, cursor - 2) : cursor]
                if unicodedata.normalize("NFKC", pair + ch) == unicodedata.normalize(
                    "NFKC", pair
                ) + unicodedata.normalize("NFKC", ch):
                    break
            cursor += 1
        cluster = text[first:cursor]
        folded = _compose_cue(cluster)
        if cluster != folded or len(cluster) > 1:
            yield first, cursor, folded


def _cue_view(raw: str, *, tags: bool = True) -> _CueView:
    view = _CueView(raw)
    if _printable_ascii(raw) and not any(c in raw for c in "%&\\<"):
        return view
    for _ in range(2):
        if not any(c in view.text for c in "%&\\"):
            break
        view.replace(_cue_escapes(view.text))
    view.replace(_cue_gaps(view.text, tags), events=True)
    if not view.text.isascii():
        letters = view.text
        view.replace(_cue_folds(view.text))
        if letters is not view.text:
            view.letters = letters
    return view


# The existing inline pass already sees the common control-only inputs.
# Avoid building a map for every C1 in a large log with no new spelling.
_CUE_TRIGGER = re.compile(r"[^\x00-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]")
# Short JSON quotes by themselves only change string framing. Existing
# quoted-field admission reads that framing directly from the source.
_CUE_ENCODED = re.compile(r"%[0-9a-fA-F]{2}|\\(?:u[0-9a-fA-F]{4}|[btnrf])|&(?:#|[a-zA-Z])")
_FORM_SEPARATOR = re.compile(rf"{_AUTH_NAME}:([ +]*+)[\w.-]++([ +]++)")
_OPERAND_END = re.compile(r"""[\s"'\x60,;&)}<]""")


# Zero-width admission leaves each inner opener eligible even if an outer
# candidate fails, reaches its cap or shares the same end.
_LEX_OPEN = re.compile(
    rf"(?=(?P<flag>(?<![\w-])(?:{_FLAG_NAME}|{_ADDITIONAL_FLAG}|-p))"
    rf"|(?P<assignment>(?<![\w])(?i:{_alternatives(_ASSIGN_SUFFIXES)})[\"']?[ \t]*+[=:][ \t]*+)"
    rf"|(?P<prefix>{_alternatives(_LEGACY_OPENERS)}))"
)
_LEX_JOIN = re.compile(r"[ \t\n=,]++")
_LEX_STOP = re.compile(r"""[\s"'\x60,;&)|]""")
_ODD_JOIN = re.compile(rf"[{_ODD_BREAK}]")
_LEX_QUOTE_END = {q: re.compile("[" + q + "\n]") for q in "'\""}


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


def _joined_start(
    view: _CueView,
    candidate: re.Match[str],
    found: list[_SecretSpan],
    inner: list[tuple[str, str]] | None,
) -> int | None:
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
    if not gap or re.match(r"= +,", gap):
        return None
    syntax = text[at:first]
    hidden = gap != syntax and bool(
        _HIDDEN_CHARS_RE.search(gap) or re.search("[\\u115f\\u1160\\u3164\\uffa0]", gap)
    )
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
    if gap == ", <b>" and re.match(r"[^<>\s]+</b>(?:\s|$)", raw[right : right + 256]):
        return None
    if "<" in gap:
        # An angle word may itself be the operand, including when
        # punctuation rather than whitespace follows it.
        for start, end in _markup_spans(gap):
            found.append(_secret_span(left + start, left + end, _SECRET_MARKER, contextual=True))
            if inner is not None:
                inner.append((gap[start + 1 : end - 1], _SECRET_MARKER))
        if not hidden:
            return None
    if inner is not None and (bracket := re.compile(r"<([^<>\s]++)>").match(text, first)):
        inner.append((view(*bracket.span(1)), _SECRET_MARKER))
    while hidden and (tag := _ANGLE_WORD.match(text, first)):
        start, end = view.interval(*tag.span())
        found.append(_secret_span(start, end, _SECRET_MARKER, contextual=True))
        if inner is not None:
            inner.append((raw[start + 1 : end - 1], _SECRET_MARKER))
        if tag[0].lower().startswith("<your-") or tag[0].lower() in ("<your_token>", "<token>"):
            return None
        first = tag.end()
        after = _LEX_JOIN.match(text, first)
        if after:
            first = after.end()
    if first >= len(text) or ("\n" in syntax and "," in syntax and not hidden):
        return None
    return first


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
        for i, (_, start) in enumerate(starts):
            stop = end
            if i + 1 < len(starts):
                stop = starts[i + 1][0]
                if stop > start and view.text[stop - 1] in ",/":
                    stop -= 1
            if start >= stop:
                continue
            source = view(start, stop)
            decoded = view.before_fold(start, stop)
            inner.append((source, _SECRET_MARKER))
            if decoded != source:
                inner.append((decoded, _SECRET_MARKER))
            if " " in source:
                inner.extend((word, _SECRET_MARKER) for word in source.split())


def _lex(view: _CueView, inner: list[tuple[str, str]] | None) -> list[_SecretSpan]:
    text = view.text
    found: list[_SecretSpan] = []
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
        first = start
        if text[first] in "'\"":
            stop = _LEX_QUOTE_END[text[first]].search(text, first + 1)
            if stop is None or text[stop.start()] == "\n":
                continue
            first += 1
            last = stop.start()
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
        if last <= first or _CODE_VALUE_RE.match(
            text[first : min(first + 512, last)].strip().strip("'\"")
        ):
            continue
        runs.setdefault(last, []).append((candidate.start(), first))
    _join_echoes(view, runs, found, inner)
    return found


def _cue_matches(
    text: str,
    *,
    legacy_only: bool = False,
    inner: list[tuple[str, str]] | None = None,
    joined: list[_SecretSpan] | None = None,
    aliases: list[tuple[str, str]] | None = None,
) -> list[_SecretSpan]:
    encoded = ("%" in text or "\\" in text or "&" in text) and _CUE_ENCODED.search(text)
    transformed = encoded or (not text.isascii() and _CUE_TRIGGER.search(text))
    if not transformed and "--" not in text and "-p" not in text:
        return []
    view = _cue_view(text)
    found: list[_SecretSpan] = []
    if not legacy_only:
        if joined is None:
            found.extend(_lex(view, inner))
            aliases = inner
        else:
            joined.extend(_lex(view, aliases))
    if not transformed or view.text == text:
        return found
    found.extend(_discover_cues(view, inner, aliases))
    # A tag can hold a second cue which the visible stream never sees.
    # Their interiors are disjoint, so each is inspected at most once.
    for first, last in view.events():
        if text[first] == "<":
            attribute = _cue_view(text[first:last], tags=False)
            found.extend(
                _secret_span(
                    first + s.body_first, first + s.body_last, _SECRET_MARKER, contextual=True
                )
                for s in _discover_cues(attribute, inner, aliases)
            )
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
    if not mixed_form and not _new_cue(view):
        return []
    matches = _secret_matches(plain, source_slice=view) if _needs_secret_scan(plain) else []
    matches.extend(_additional_matches(plain))
    matches.extend(_curl_secret_matches(plain, source_slice=view))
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


def _view(text: str, spans: list[tuple[int, int]]) -> tuple[str, list[int], list[int]]:
    """`text` without `spans`, the view offsets where something was removed, and the count
    removed before each, which is what `bisect` maps a view offset back with."""
    spans.sort()
    parts: list[str] = []
    cuts: list[int] = []
    removed: list[int] = []
    cursor = length = 0
    for first, last in spans:
        # A hidden run inside a tag or a comment is already gone. A run cannot hold `<` or `>`,
        # so it is either wholly inside one or wholly outside: nothing here overlaps partly.
        if last <= cursor:
            continue
        part = text[cursor:first]
        parts.append(part)
        length += len(part)
        # Touching spans share one cut, which `bisect` needs strictly increasing.
        if cuts and cuts[-1] == length:
            removed[-1] = last - length
        else:
            cuts.append(length)
            removed.append(last - length)
        cursor = last
    parts.append(text[cursor:])
    return "".join(parts), cuts, removed


def _after_view_cut(cuts: list[int], removed: list[int], at: int) -> int:
    cut = bisect_right(cuts, at)
    return at + (removed[cut - 1] if cut else 0)


def _before_view_cut(cuts: list[int], removed: list[int], at: int) -> int:
    cut = bisect_left(cuts, at)
    return at + (removed[cut - 1] if cut else 0)


def _trim_secret_context(text: str, span: _SecretSpan) -> _SecretSpan:
    # Raw, unchanged cues need no replacement. Leaving them in a match merges
    # disjoint masked values in its head, such as NAME=Basic followed by a token.
    # Prefix overlaps still coalesce the whole opener when another capped body
    # swallowed part of it; trimming that head left a dangling partial prefix.
    if not span.contextual:
        return span
    head_same = span.body_first - span.first == len(span.head) and text.startswith(
        span.head, span.first, span.body_first
    )
    tail_same = span.last - span.body_last == len(span.tail) and text.startswith(
        span.tail, span.body_last, span.last
    )
    return _SecretSpan(
        span.body_first if head_same else span.first,
        span.body_last if tail_same else span.last,
        "" if head_same else span.head,
        "" if tail_same else span.tail,
        span.body_first,
        span.body_last,
        span.contextual,
    )


def _marked_parts(
    text: str, found: list[_SecretSpan], *, marker: str = _SECRET_MARKER
) -> Iterator[tuple[str, int, int]]:
    """Rendered pieces and the original interval each represents."""
    found = [_trim_secret_context(text, span) for span in found]
    found.sort(key=lambda span: (span.first, span.last))
    # Track the outermost masked body coordinates, not copies of the preserved
    # text. A cue name or authorization tail can be unbounded; comparing its
    # unchanged words at every nested key made aggregate merge work quadratic.
    merged: list[tuple[int, int, _SecretSpan, _SecretSpan]] = []
    for span in found:
        if merged and span.first < merged[-1][1]:
            first, last, left, right = merged[-1]
            if span.body_first < left.body_first:
                left = span
            if span.body_last > right.body_last:
                right = span
            merged[-1] = (first, max(last, span.last), left, right)
        else:
            merged.append((span.first, span.last, span, span))
    cursor = 0
    for _, last, left, right in merged:
        yield text[cursor : left.first], cursor, left.first
        yield left.head, left.first, left.body_first
        yield marker, left.body_first, right.body_last
        yield right.tail, right.body_last, right.last
        yield text[right.last : last], right.last, last
        cursor = last
    yield text[cursor:], cursor, len(text)


def _write_marked(text: str, found: list[_SecretSpan]) -> str:
    """Replace overlapping matches without restoring a body from another match's head or tail."""
    if not found:
        return text
    return "".join(part for part, _, _ in _marked_parts(text, found))


def _marked_view(
    text: str, found: list[_SecretSpan], *, marker: str = _SECRET_MARKER
) -> tuple[
    str, Callable[[list[_SecretSpan]], list[_SecretSpan]], Callable[[int, int], tuple[int, int]]
]:
    # Earlier masks can remove a quote or whitespace that blocked a later
    # recognizer. A bounded derived pass supplements the original-input passes;
    # mapping its bodies back means it can only withhold more source text.
    parts: list[str] = []
    starts: list[int] = []
    sources: list[tuple[int, int, bool]] = []
    length = 0
    for part, first, last in _marked_parts(text, found, marker=marker):
        if part:
            starts.append(length)
            sources.append(
                (first, last, last - first == len(part) and text.startswith(part, first))
            )
            parts.append(part)
            length += len(part)

    def source_interval(first: int, last: int) -> tuple[int, int]:
        left = bisect_right(starts, first) - 1
        right = bisect_left(starts, last) - 1
        if left < 0 or right < 0:
            return first, last
        source_first, _, copied = sources[left]
        if copied:
            source_first += first - starts[left]
        right_first, source_last, copied = sources[right]
        if copied:
            source_last = right_first + last - starts[right]
        return source_first, source_last

    def project(matches: list[_SecretSpan]) -> list[_SecretSpan]:
        mapped = []
        for span in matches:
            if not starts or span.body_last <= span.body_first:
                continue
            first, last = source_interval(span.body_first, span.body_last)
            mapped.append(_secret_span(first, last, _SECRET_MARKER, contextual=True))
        return mapped

    return "".join(parts), project, source_interval


def _ordered_secret_spans(found: list[_SecretSpan]) -> list[_SecretSpan]:
    # The supplemental command view also needs left-to-right recognition: an
    # inner independent match can otherwise swallow the executable which the
    # enclosing assignment's earlier match left visible. All matches still
    # participate in the final source union.
    ordered = []
    end = 0
    for span in sorted(found, key=lambda span: span.first):
        if span.first >= end:
            ordered.append(span)
            end = span.last
    return ordered


# The scanner finds element boundaries, but cannot establish the extent of
# every value across nested attributes, comments and unknown cues.
_LONG_MARKUP_THRESHOLD: Final = 16_384


def _withhold_markup(text: str) -> bool:
    return (
        len(text) > _LONG_MARKUP_THRESHOLD
        and "<" in text
        and _INLINE_MARKUP_START_RE.search(text) is not None
    )


def _inline_secret_matches(
    text: str,
    *,
    source_slice: Callable[[int, int], str] | None = None,
    prose: bool = False,
    pasted: list[_SecretSpan] | None = None,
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
    if tags and _withhold_markup(text):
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
            for match in _secret_matches(plain, source_slice=from_source, prose=prose, pasted=extra)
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
_CURL_EXAMPLES: Final = frozenset({"admin:", "user:password", "USER:PASS"})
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


class _Recognition:
    def __init__(self, text: str, *, earlier: bool = False) -> None:
        self.text = text
        self.inner: list[tuple[str, str]] = []
        self.mapped: list[_SecretSpan] = []
        self.earlier: _Recognition | None = None
        if not earlier:
            joined: list[_SecretSpan] = []
            aliases: list[tuple[str, str]] = []
            mapped = _cue_matches(text, inner=self.inner, joined=joined, aliases=aliases)
            # A new mask can erase the next cue. Keep independent word and
            # row caches only where the two paths can actually diverge.
            if joined or aliases:
                self.earlier = _Recognition(text, earlier=True)
                self.earlier.mapped = mapped
                self.earlier.inner = self.inner
            self.mapped = joined + mapped
            self.inner = aliases + self.inner
        self.words: dict[
            tuple[tuple[str, ...], bool, bool], tuple[list[str], list[tuple[str, str]]]
        ] = {}
        self.rows: dict[bool, str] = {}

    @cached_property
    def core(self) -> list[_SecretSpan]:
        return _redaction_spans(self.text)

    @cached_property
    def additional(self) -> list[_SecretSpan]:
        return list(_additional_matches(self.text))

    def bodies(self, *, expanded: bool = True) -> list[_SecretSpan]:
        return [*self.core, *self.mapped, *(self.additional if expanded else ())]


def _recognize(text: str) -> _Recognition:
    return _Recognition(text)


class Redactions:
    """One request only. Raw words, offsets and echo forms never enter a shared cache."""

    def __init__(self, parent: Redactions | None = None) -> None:
        self.inputs: dict[str, _Recognition] = {} if parent is None else parent.inputs
        self.prior = parent is not None
        self.has_joins = False

    @cached_property
    def earlier(self) -> Redactions:
        return Redactions(self)

    def read(self, text: str) -> _Recognition:
        if text not in self.inputs:
            self.inputs[text] = _recognize(text)
        result = self.inputs[text]
        if result.earlier is not None:
            self.has_joins = True
            if self.prior:
                return result.earlier
        return result


# An ASCII line without command, markup or escape syntax has only
# the ordinary shape scan left. Prose also admits positional arguments.
_PLAIN_LINE = re.compile(r"[a-zA-Z0-9 .,_/!?]*+")


def _plain_line(text: str) -> bool:
    return len(text) <= 256 and bool(_PLAIN_LINE.fullmatch(text)) and not _needs_secret_scan(text)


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
    `aggregate._redact_published_text`, which calls this directly over the
    assembled rows and owns the list of them.
    """
    # Stop before the per-role lookbacks. Keep the full scan in secret_values:
    # other fields may echo a value from inside the withheld message.
    if _withhold_markup(text):
        return _SECRET_MARKER
    if results is None and _plain_line(text):
        return text
    return _write_marked(text, (results or Redactions()).read(text).bodies())


def _mask_intervals(source: str, shown: str) -> list[_SecretSpan]:
    # A scrub replaces source intervals with markers. Repeated text can make
    # their locations ambiguous. Take the earliest start and latest end of
    # each gap, with one forward scan in each direction.
    def ends(text: str, parts: list[str]) -> list[int]:
        cursor = 0
        result = []
        for part in parts[:-1]:
            at = text.find(part, cursor)
            if at < 0:
                return []
            cursor = at + len(part)
            result.append(cursor)
        return result

    pieces = shown.split(_SECRET_MARKER)
    starts = ends(source, pieces)
    stops = ends(source[::-1], [piece[::-1] for piece in reversed(pieces)])
    if not starts or len(starts) != len(stops):
        return [_secret_span(0, len(source), _SECRET_MARKER)]
    return [
        _secret_span(first, len(source) - back, _SECRET_MARKER)
        for first, back in zip(starts, reversed(stops), strict=True)
        if first < len(source) - back
    ]


def redact_output(
    text: str,
    scrubbed: str,
    *,
    expanded: bool = True,
    results: Redactions | None = None,
    earlier: str | None = None,
    tail_limit: int | None = None,
) -> str:
    """An echo can itself be the only label for another value."""
    results = results or Redactions()
    shown = _output(text, scrubbed, results, expanded)
    old = scrubbed if earlier is None else earlier
    if shown == _SECRET_MARKER or (text == scrubbed == old and tail_limit is None):
        return shown
    prior = _output(text, old, results.earlier, expanded)
    if prior == shown:
        return shown
    # Shortening a later value can pull previously clipped text into
    # the output. Treat the old cut as another withheld source interval.
    if tail_limit is not None and len(prior) > tail_limit:
        prior = _SECRET_MARKER + prior[-tail_limit:]
    if prior == text:
        return shown
    if prior == _SECRET_MARKER or shown == text:
        return prior
    return _write_marked(text, _mask_intervals(text, prior) + _mask_intervals(text, shown))


def _output(text: str, scrubbed: str, results: Redactions, expanded: bool) -> str:
    if _withhold_markup(text) or _withhold_markup(scrubbed):
        return _SECRET_MARKER
    shown = _write_marked(scrubbed, results.read(scrubbed).bodies(expanded=expanded))
    if text == scrubbed:
        return shown
    found = results.read(text).bodies(expanded=expanded)
    if not found or shown == _SECRET_MARKER:
        return shown
    return _write_marked(text, [*found, *_mask_intervals(text, shown)])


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
        return redact_clip(line, limit, results=results)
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
) -> list[_SecretSpan]:
    # Primary recognizers read the same input. Publishing a marker between them
    # can destroy a later cue, command opener, or overlapping credential prefix.
    # A new file or request mask can erase a cue in the marked view.
    # Project its old matches first, then union the new spans at source offsets.
    pasted: list[_SecretSpan] = []
    inline = _inline_secret_matches(text, source_slice=source_slice, prose=prose, pasted=pasted)
    derive = bool(inline or pasted)
    found = list(inline)
    found.extend(_curl_secret_matches(text, source_slice=source_slice))
    if _needs_secret_scan(text):
        found.extend(_secret_matches(text, source_slice=source_slice, prose=prose, pasted=pasted))
    if derive:
        view, project, source_interval = _marked_view(text, found)

        def derived_source(first: int, last: int) -> str:
            first, last = source_interval(first, last)
            return text[first:last] if source_slice is None else source_slice(first, last)

        derived = (
            _secret_matches(view, source_slice=derived_source, prose=prose)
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
    return _clip_marked(redact_secrets(text, results=results), limit)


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


# The command-line forms `redact_secrets` cannot recognise because the value has
# no shape: a short password is just a word. Masked by FORM instead, for the
# check lines item 5 of the ruling `mask_words` cites asks for, widened on
# review (2026-09-24) to the flags below. These named forms and no others:
# SECURITY.md says so. Over-masking is the accepted direction: `-p` is also
# `mkdir -p`, and losing that word costs a reader nothing. The one shown form
# is pytest's `-p no:<plugin>` (see `_PYTEST_PLUGIN_OFF`).
MASK_FLAGS: Final = frozenset(
    (*_names("flag", "primary", "scalar", "extended", "npm", "broad"), *_names("npm"))
)
# Keep the previous word cursor and equals forms intact. A new flag can
# hide another flag or a URL that supplies a shorter value for the echo.
_CURSOR_FLAGS = MASK_FLAGS.difference(_names("flag", "extended"), {"--passwd"})
_CURSOR_LONG = _alternatives(
    name for name in _CURSOR_FLAGS if name.startswith("--") and not name.startswith("--_")
)
_NPM_SECRET_KEY_ENDS: Final = tuple(":" + name for name in _names("npm"))
_MASK_PASS_PREFIX: Final = (re.compile(r"^(['\"]?pass:).+$", re.DOTALL),)
# The two header names the ruling named. They mask as a bare word anywhere, which
# is what the check line has always done, and they are the only ones the prose
# path reads: a sentence that says "the Set-Cookie: header" or "password:" is not
# carrying a credential.
_MASK_HEADER_NARROW: Final = _alternatives(
    name
    for row in _CUES
    if row.kind == "header" and row.value in ("scheme", "api") and row.surfaces == "all"
    for name in row.names
)
# The wider set: the cookie and the vendor spellings a request carries
# (`DD-API-KEY`, `X-Vault-Token`, `Private-Token`, `Ocp-Apim-Subscription-Key`).
# Read only where a header is expected, after `-H`, `--header` or `extraheader=`,
# because `Cookie:` and `password:` are also ordinary words in a command or a
# sentence (`grep -n 'Authorization:' server.log` names no value).
_MASK_HEADER_WIDE: Final = (
    rf"(?:{_pattern('header', 'scheme', 'pairs')}|[\w-]*{_pattern('header', 'suffix')})"
)
_MASK_HEADER_FLAGS: Final = frozenset(_names("flag", "header"))
_MASK_HEADER_OPENERS: Final = _alternatives(
    name + ("=" if name.startswith("--") else "") for name in _MASK_HEADER_FLAGS
)
_MASK_ASSIGNMENT_NAME: Final = r"['\"]?[A-Za-z_][A-Za-z0-9_]*="
_MASK_WORD_FORMS: Final = (
    re.compile(rf"^(['\"]?{_CURSOR_LONG}=).+$", re.DOTALL),
    # `--from-literal=key=value`: kubectl's pair, the key stays.
    re.compile(rf"^(['\"]?{_pattern('flag', 'pair')}=[^=]*=).+$", re.DOTALL),
    # npm's `//registry/:_authToken=value`, `:_auth=` and `:_password=`, the bare `_auth=value`
    # and the flag spelling `--_auth=value`.
    re.compile(rf"^(['\"]?[^\s=]*{_pattern('npm')}=).+$", re.DOTALL),
    # `-pvalue` and `-Pvalue`.
    re.compile(rf"^(['\"]?{_pattern('flag', 'broad')}).+$", re.DOTALL),
    # `NAME=value`: `PGPASSWORD=...`, `--env TOKEN=...`.
    re.compile(rf"^({_MASK_ASSIGNMENT_NAME}).+$", re.DOTALL),
    # `Authorization: ...` and `X-Api-Key: ...` header values.
    re.compile(
        rf"^(['\"]?{_MASK_HEADER_NARROW}\s*:\s*)(?=[^\s'\"]|['\"][^'\"]).+$",
        re.IGNORECASE | re.DOTALL,
    ),
    # `--cookie=value`, joined.
    re.compile(rf"^(['\"]?{_pattern('flag', 'cookie')}=).+$", re.DOTALL),
)
# The forms read only where a header is expected: the word after a header flag,
# a header flag with its value joined (`--header='Cookie: a=b'`, `-H'X-Token: v'`),
# and a git `extraheader` config key in any dotted spelling.
_MASK_HEADER_VALUE_FORMS: Final = (
    re.compile(rf"^(['\"]?{_MASK_HEADER_WIDE}\s*:\s*).+$", re.IGNORECASE | re.DOTALL),
    re.compile(
        rf"^({_MASK_HEADER_OPENERS}['\"]?{_MASK_HEADER_WIDE}\s*:\s*).+$", re.IGNORECASE | re.DOTALL
    ),
    re.compile(
        rf"^(['\"]?[^\s=]*extraheader=['\"]?{_MASK_HEADER_WIDE}\s*:\s*).+$",
        re.IGNORECASE | re.DOTALL,
    ),
)
_PROSE_AUTH_END = re.compile(rf"{_AUTH_NAME}:$")
# A header name that ends its word, with the value in the words after it, as an
# unquoted `-H Authorization: Bearer ...` or a split `extraheader=AUTHORIZATION:`
# leaves it.
_MASK_HEADER_ALONE: Final = re.compile(
    rf"^['\"]?(?:{_MASK_HEADER_OPENERS}['\"]?|[^\s=]*extraheader=['\"]?)?{_MASK_HEADER_WIDE}\s*:$",
    re.IGNORECASE,
)
# Segments exclude `.` so a run of dots cannot split many ways (exponential
# backtracking on `Loading.....`). A dotted config key (`http.extraheader=`,
# `credential.helper=`) whose last component names a credential. It starts with a
# letter, so `--max-tokens=4096`, `--password-file=/x` and `--secrets-dir=...` are
# flags and not keys. A `-D` or `--` prefix is allowed because the key must hold
# a dot: `-Dspring.datasource.password=` and `--spring.datasource.password=` are
# JVM and Spring properties, and no dot-free flag reaches this pattern.
_MASK_DOTTED_KEY: Final = re.compile(
    r"^(['\"]?(?:-D|--)?[A-Za-z][\w-]*(?:\.[^\s=.]+)+=).+$", re.DOTALL
)
_MASK_DOTTED_CREDENTIAL: Final = re.compile(_pattern("assignment", "dotted") + "$", re.IGNORECASE)
# `user:password@host`, scheme optional, the password running to the LAST `@`
# in the word so one holding `/`, `@` or whitespace is masked whole: a quoted
# password with a space in it stopped `\S*` short of the `@` (DRC-4703).
# The lookbehind starts a try only at the head of a run of user characters: without it every
# offset of a long word rescanned the rest of the run, measured at 0.4 s for an 8,000-character
# word and quadratic beyond that.
_MASK_USERINFO: Final = re.compile(
    r"((?<![^\s:/@'\"])(?:[A-Za-z][A-Za-z0-9+.-]*://)?[^\s:/@'\"]+:).*@", re.DOTALL
)

# `user:password` flags, owned by the HTTP clients that take them. `-u` is also
# `git push -u origin` and `docker run -u 1000:1000`, which name no credential,
# so the flag is a password only for the program that owns it.
_MASK_HTTP_PROGRAMS: Final = frozenset(_HTTP_CLIENTS)
_MASK_USER_FLAGS: Final = frozenset(name for name in _names("flag", "login") if name != "-a")
_MASK_HTTPIE_PROGRAMS: Final = frozenset(_HTTP_CLI)
# curl takes `-u` inside a cluster of short flags (`-sSu`, `-fsSLu`).
_MASK_CURL_USER_CLUSTER: Final = re.compile(r"^-[A-Za-z]*u$")
_CURL_JOINED_USER_FLAG: Final = re.compile(r"^(?:--user=|-u)")
_MASK_COOKIE_FLAGS: Final = frozenset(_names("flag", "cookie"))
# Joined spellings of the same flags, for the HTTP clients only.
_USER_LONG = _alternatives(name for name in _MASK_USER_FLAGS if name.startswith("--"))
_MASK_HTTP_WORD_FORMS: Final = (
    # `--user=name:value`; the user name stays.
    re.compile(
        rf"^(['\"]?{_USER_LONG}=[^:]*:).+$",
        re.DOTALL,
    ),
    # `-ualice:value`, curl's joined form.
    re.compile(r"^(-u[^\s:]+:).+$", re.DOTALL),
)
# Flags that are a password only for the command that owns them: `redis-cli -a`
# is a password and `ls -a` is not.
_MASK_COMMAND_FLAGS: Final = {
    program: frozenset(row.names)
    for row in _CUES
    if row.kind == "flag" and row.value == "password" and "-p" not in row.names
    for program in row.programs
}
_MASK_COMMAND_WORD_FORMS: Final = {
    program: (re.compile(rf"^({_alternatives(sorted(flags))}).+$", re.DOTALL),)
    for program, flags in _MASK_COMMAND_FLAGS.items()
}
# `gh secret set NAME --body VALUE`: the body is a secret only under `gh secret`, since
# `gh pr create --body` is a sentence a reader wants to see.
_GH_BODY = next(row for row in _CUES if row.value == "body")
_MASK_GH_SECRET_FLAGS: Final = frozenset(_GH_BODY.names)
_BODY_LONG = _alternatives(name + "=" for name in _GH_BODY.names if name.startswith("--"))
_BODY_SHORT = _alternatives(name for name in _GH_BODY.names if len(name) == 2)
_MASK_GH_SECRET_FORM: Final = re.compile(
    rf"^({_BODY_LONG}|{_BODY_SHORT}=?).+$",
    re.DOTALL,
)
# `aws ssm put-parameter --value V`: `--value` is a secret only under that subcommand, since
# `aws cloudwatch put-metric-data --value 1` is a number a reader wants to see.
_AWS_PARAMETER = next(row for row in _CUES if row.value == "parameter")
_MASK_AWS_VALUE_FLAGS: Final = frozenset(_AWS_PARAMETER.names)
_MASK_AWS_VALUE_FORM: Final = re.compile(
    rf"^({_alternatives(_AWS_PARAMETER.names)}=).+$", re.DOTALL
)
# The openssl flags that take a `pass:value` source.
_MASK_PASS_FLAGS: Final = frozenset(_names("flag", "source"))
# The flags that take a pair, `--from-literal key=value`: the key stays and the value goes.
_MASK_PAIR_FLAGS: Final = frozenset(_names("flag", "pair"))
# Status labels have no program context. Only the short options in these groups
# also take a bare value in the same word, without an equals sign or colon.
_MASK_VALUE_FLAGS: Final = MASK_FLAGS.union(*_MASK_COMMAND_FLAGS.values(), _MASK_GH_SECRET_FLAGS)
JOINED_CREDENTIAL_FLAGS: Final = frozenset(
    flag for flag in _MASK_VALUE_FLAGS if len(flag) == 2 and flag.startswith("-")
)
CREDENTIAL_FLAGS: Final = (
    _MASK_VALUE_FLAGS
    | _MASK_COOKIE_FLAGS
    | _MASK_USER_FLAGS
    | _MASK_AWS_VALUE_FLAGS
    | _MASK_PASS_FLAGS
    | _MASK_PAIR_FLAGS
)
_DIGEST_PUBLIC_FIELDS: Final = frozenset(
    {
        "realm",
        "uri",
        "domain",
        "stale",
        "charset",
        "userhash",
        "qop",
        "nc",
        "algorithm",
    }
)
# A username still takes the normal assignment mask, without also
# scrubbing the unquoted name from every line of output.
_DIGEST_ASSIGNMENT_ONLY: Final = _DIGEST_PUBLIC_FIELDS | {"username"}
_MASK_AUTH_WORDS: Final = frozenset(
    name for row in _CUES if row.kind == "scheme" and row.surfaces == "all" for name in row.names
)
# The words a command may open with before the program itself, each with the
# flags that take a value of their own (`sudo -u bob`, `env -u NAME`).
_MASK_WRAPPERS: Final = {
    "builtin": {},
    "env": {"--unset": 1, "-u": 1, "-S": 1, "-C": 1, "-P": 1},
    "command": {},
    "time": {"-f": 1, "-o": 1},
    "exec": {},
    "nohup": {},
    "rtk": {},
}
# `uv run`, `pnpm exec` and the like: the program follows the second word.
_MASK_RUNNERS: Final = {
    "uv": "run",
    "uvx": "",
    "npx": "",
    "bunx": "",
    "pipx": "run",
    "pnpm": "exec",
    "npm": "exec",
    "poetry": "run",
    "pipenv": "run",
}
# A container runner takes a target before the program, with flags of its own.
# The program is the first word that is one this module knows.
_MASK_CONTAINER_RUNNERS: Final = frozenset({"docker", "podman", "kubectl", "nerdctl"})
_MASK_KNOWN_PROGRAMS: Final = (
    _MASK_HTTP_PROGRAMS | frozenset({"redis-cli", "vault", "aws", "cargo"}) | _MASK_HTTPIE_PROGRAMS
)
# The flags of the two positional-credential programs that take a value, so the
# value is not read as the name or the token.
_MASK_ARG_FLAGS: Final = {
    "vault": frozenset(
        {"-address", "-namespace", "-method", "-path", "-format", "-ca-cert", "-ca-path", "-mount"}
    ),
    "aws": frozenset(
        {
            "--profile",
            "--region",
            "--endpoint-url",
            "--output",
            "--query",
            "--ca-bundle",
            "--color",
            "--cli-read-timeout",
            "--cli-connect-timeout",
            "--cli-binary-format",
        }
    ),
    "cargo": frozenset(
        {"--registry", "--color", "--config", "--manifest-path", "--message-format"}
    ),
}
_MASK_CONFIG_SECRET: Final = re.compile(
    _alternatives(
        name
        for name in _names("assignment", "dotted", "structural")
        if name not in ("extraheader", "apikey", "api-key")
    ),
    re.IGNORECASE,
)


# Commands whose own exit status is always 0, or whose result is not the command's own: a pass of
# one proves nothing. `export`, `unset` and `set` only change the shell, `eval` runs text this
# reading cannot see, and `tee` exits 0 whatever the program feeding it did.
ALWAYS_ZERO_WORDS: Final = frozenset(
    {"true", ":", "printf", "echo", "export", "unset", "set", "eval", "tee"}
)
LAUNCH_WRAPPERS: Final = frozenset({"command", "builtin", "nohup", "exec", "time"})
_DIGITS: Final = re.compile(r"[0-9]+")


ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_DURATION_RE = re.compile(r"^(?:\d+(?:\.\d*)?|\.\d+)[smhd]?$")
_WRAPPER_PAIRS = (["uv", "run"], ["poetry", "run"], ["pipenv", "run"], ["pnpm", "exec"])
_UV_VALUE_OPTIONS = frozenset(
    {"--with", "--with-requirements", "--python", "-p", "--project", "--directory", "--extra",
     "--group", "--package", "--env-file", "--index"}
)  # fmt: skip


# Programs that run another command: a listed `nice true` is judged as `true`. Each with the
# options that take a value of their own.
_LISTED_WRAPPERS: dict[str, frozenset[str]] = {
    "nice": frozenset({"-n", "--adjustment"}),
    "ionice": frozenset({"-c", "-n", "-p", "-P", "-u"}),
    "sudo": frozenset({"-u", "-g", "-h", "-p", "-C", "-D", "-R", "-T", "-U"}),
    "xargs": frozenset({"-n", "-I", "-P", "-d", "-L", "-s", "-E", "-a"}),
}


_RUNNER_VALUE_OPTIONS = {
    "uv": _UV_VALUE_OPTIONS,
    "npx": frozenset({"-p", "--package"}),
    "bunx": frozenset({"-p", "--package"}),
}
_TIMEOUT_VALUE_OPTIONS = frozenset({"-s", "-k", "--signal", "--kill-after"})


def _after_options(words: list[str], at: int, takes_value: frozenset[str]) -> int:
    while at < len(words) and words[at].startswith("-"):
        if words[at] == "--":
            return at + 1
        at += 2 if words[at] in takes_value else 1
    return at


def _after_timeout(words: list[str], at: int) -> int:
    at = _after_options(words, at, _TIMEOUT_VALUE_OPTIONS)
    return at + 1 if at < len(words) and _DURATION_RE.match(words[at]) else at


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


def _program(words: list[str], *, login: bool = False) -> int:
    """The index of the program a segment runs, past assignments and wrappers.

    The hook this owner runs rewrites ordinary commands to `rtk <cmd>`, so the
    recorded command carries the prefix; `uv run`, `pnpm exec` and a container's
    `exec` are looked through the same way, and `sudo -u bob` skips the user name.
    """
    index, count = 0, len(words)
    while index < count:
        word = words[index]
        base = os.path.basename(word)
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", word):
            index += 1
        elif base == "timeout":
            index = _after_timeout(words, index + 1)
        elif base in _LISTED_WRAPPERS:
            index = _after_options(words, index + 1, _LISTED_WRAPPERS[base])
        elif base in _MASK_WRAPPERS:
            arity = _MASK_WRAPPERS[base]
            index += 1
            if base == "rtk" and index < count and words[index] in ("proxy", "bypass"):
                index += 1
            while index < count and words[index].startswith("-"):
                index += 1 + arity.get(words[index], 0)
        elif base in _MASK_RUNNERS:
            index += 1
            subword = _MASK_RUNNERS[base]
            if subword and index < count and words[index] == subword:
                index += 1
            index = _after_options(words, index, _RUNNER_VALUE_OPTIONS.get(base, frozenset()))
        elif login and base in _LOGIN_RULES:
            # A docker login username can itself name a known inner program.
            return index
        elif base in _MASK_CONTAINER_RUNNERS:
            for inner in range(index + 1, count):
                if os.path.basename(words[inner]) in _MASK_KNOWN_PROGRAMS:
                    return inner
            return index
        else:
            return index
    return count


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


def _plain_words(words: list[str], at: int, program: str, *, skip_assignments: bool) -> list[int]:
    """The indexes of the words after `at` that are neither a flag nor a flag's value."""
    arg_flags = _MASK_ARG_FLAGS.get(program, frozenset())
    found: list[int] = []
    index = at + 1
    while index < len(words):
        word = words[index]
        if word.startswith("-"):
            index += 2 if word in arg_flags else 1
            continue
        if not (skip_assignments and "=" in word):
            found.append(index)
        index += 1
    return found


def _positional_credential(words: list[str], start: int, program: str) -> int:
    """The index of a credential a program takes by position, or -1.

    `vault login <token>` and `aws configure set <name> <value>`, read past the
    flags that take a value of their own, so `--profile p` is not the name.
    """
    plain = _plain_words(words, start, program, skip_assignments=program != "aws")
    if program == "vault" and plain[:1] and words[plain[0]] == "login":
        return plain[1] if len(plain) > 1 else -1
    if program == "cargo" and plain[:1] and words[plain[0]] == "login":
        return plain[1] if len(plain) > 1 else -1
    if program == "aws" and [words[i] for i in plain[:2]] == ["configure", "set"]:
        # plain[2] is the name and plain[3] its value.
        name = words[plain[2]] if len(plain) > 2 else ""
        if name and _MASK_CONFIG_SECRET.search(name) and len(plain) > 3:
            return plain[3]
    return -1


# `pytest -p no:cacheprovider` names a plugin to disable; nothing else after
# `-p` is shown, since `-p hunter2` reads the same as `-p myplugin`.
_PYTEST_PLUGIN_OFF: Final = re.compile(r"no:[A-Za-z_][A-Za-z0-9_.]*")


def _unquote_curl_word(word: str) -> str:
    return word[1:-1] if len(word) > 1 and word[0] in "'\"" and word[-1] == word[0] else word


def _curl_word_example(word: str, *, joined: bool = False) -> bool:
    if word[-1:] in {";", "`"}:
        word = word[:-1]
    word = _unquote_curl_word(word)
    if joined:
        flag = _CURL_JOINED_USER_FLAG.match(word)
        return flag is not None and _unquote_curl_word(word[flag.end() :]) in _CURL_EXAMPLES
    return word in _CURL_EXAMPLES


def mask_words(
    words: list[str],
    *,
    prose: bool = False,
    pytest: bool = False,
    source_unchanged: Callable[[int], bool] | None = None,
    expanded: bool = True,
    results: Redactions | None = None,
) -> list[str]:
    """Each word of a command with every value a named form carries replaced.

    Per word, before the words are joined and re-quoted, so a quoted value with
    whitespace in it is masked whole (review, 2026-09-24). A named flag masks
    the word after it, except that a pytest runner's `-p no:<name>` is shown.
    `prose` leaves out header-flag parsing because a person's sentences can
    name flags. An identified HTTP client still supplies a cue for `-u`.
    [DEC-23](docs/design-reading-a-session.md#dec-23-a-claude-code-sessions-record-of-its-checks-may-show-the-work)
    """
    if not prose and source_unchanged is None:
        return _command_masks(words, results, pytest=pytest, expanded=expanded)[0]
    return _mask_words(
        words, prose=prose, pytest=pytest, source_unchanged=source_unchanged, expanded=expanded
    )[0]


def _command_masks(
    words: list[str],
    results: Redactions | None,
    *,
    pytest: bool = False,
    expanded: bool = True,
    echo: bool = False,
) -> tuple[list[str], list[tuple[str, str]]]:
    result = (results or Redactions()).read(" ".join(words))
    # Word boundaries need their own key. An armoured argument hides
    # public metadata on display but registers only body runs for echo.
    key = (tuple(words), pytest, echo and "-----BEGIN " in result.text)
    if key not in result.words:
        result.words[key] = _mask_words(
            words, pytest=pytest, expanded=False, echo=echo, result=result
        )
    shown, aliases = result.words[key]
    masked, inner = shown.copy(), aliases.copy()
    if expanded:
        _add_word_masks(words, masked, inner)
    return masked, inner


def _header_echo_forms(word: str, first: int, last: int) -> Iterable[str]:
    # A command can echo the final period on either side of the closing quote.
    bare = word[first:last].strip("'\"")
    if word.startswith(".", last):
        bare += "."
    return dict.fromkeys((bare, bare.rstrip(".")))


def _mask_words(  # noqa: PLR0915 - one branch per masked form, read in one pass
    words: list[str],
    *,
    prose: bool = False,
    pytest: bool = False,
    source_unchanged: Callable[[int], bool] | None = None,
    line_starts: set[int] | None = None,
    echo: bool = False,
    expanded: bool = True,
    result: _Recognition | None = None,
) -> tuple[list[str], list[tuple[str, str]]]:
    start = _program(words)
    program = os.path.basename(words[start]) if start < len(words) else ""
    if program.lower() == "curl" and "://" not in words[start]:
        program = "curl"
    flags = _CURSOR_FLAGS | _MASK_COMMAND_FLAGS.get(program, frozenset())
    http = program in _MASK_HTTP_PROGRAMS
    curl_prose = prose and program == "curl"
    curl_examples = (
        curl_prose
        and "://" not in words[start]
        and (source_unchanged is None or source_unchanged(start))
    )
    user_flags = _MASK_USER_FLAGS | {"-a"} if program in _MASK_HTTPIE_PROGRAMS else _MASK_USER_FLAGS
    word_forms = _MASK_WORD_FORMS + (_MASK_HTTP_WORD_FORMS if http else ())
    word_forms += _MASK_COMMAND_WORD_FORMS.get(program, ())
    if not prose and (program == "openssl" or _MASK_PASS_FLAGS.intersection(words)):
        word_forms += _MASK_PASS_PREFIX
    if program in _GH_BODY.programs and _GH_BODY.subcommand[0] in words[start + 1 :]:
        flags |= _MASK_GH_SECRET_FLAGS
        word_forms += (_MASK_GH_SECRET_FORM,)
    if program in _AWS_PARAMETER.programs:
        subcommand = [words[i] for i in _plain_words(words, start, program, skip_assignments=False)]
        if tuple(subcommand[:2]) == _AWS_PARAMETER.subcommand:
            flags |= _MASK_AWS_VALUE_FLAGS
            word_forms += (_MASK_AWS_VALUE_FORM,)
    positional = _positional_credential(words, start, program)
    digest_starts: list[int] = []
    header_values: list[int] = []
    extra_values: list[int] = []
    masked: list[str] = []
    mask_next = header_owed = scheme_next = plugin_flag = pair_next = False
    user_flag = ""
    for index, word in enumerate(words):
        header_here = not prose and index > 0 and words[index - 1] in _MASK_HEADER_FLAGS
        if (
            not prose
            and (auth_name := _PROSE_AUTH_END.search(word))
            and not _is_header_word(word, header_here)
            and index + 2 < len(words)
        ):
            # A copied sentence loses the break in argv. Reuse the wrapped
            # value check with enough context for "Read 2 files".
            candidate = (
                word + " " + words[index + 1] + "\n" + " ".join(words[index + 2 : index + 5])
            )
            header = _WRAPPED_SCHEME.match(candidate, auth_name.start())
            if header and _wrapped_value_is_secret(header, None, split=True):
                header_values.append(index + 2)
                extra_values.append(index + 2)
        if header_owed:
            # A cookie or API key may itself spell an escaped scheme.
            authorization = bool(re.search(r"(?i:authorization)\s*:$", words[index - 1]))
            if scheme_next and _auth_scheme(word, decode=authorization) in _MASK_AUTH_WORDS:
                if authorization and index + 1 < len(words):
                    if _auth_scheme(word) == "digest":
                        digest_starts.append(index + 1)
                    else:
                        header_values.append(index + 1)
                masked.append(word)
                scheme_next = False
                continue
            if (
                scheme_next
                and authorization
                and index + 1 < len(words)
                and (
                    _has_non_ascii_letter(word)
                    or (
                        _HEADER_SCHEME_WORD.fullmatch(word.strip("'\""))
                        and _unknown_scheme_argument(words, index)
                    )
                    or _auth_scheme(word).strip("'\"") in _MASK_AUTH_WORDS
                )
            ):
                # Keep the old mask on the scheme too. The following word
                # can itself be a flag whose argument still needs masking.
                if _auth_scheme(word).strip("'\"") == "digest":
                    digest_starts.append(index + 1)
                    key, equals, _ = words[index + 1].partition("=")
                    if not equals or key.lower() not in _DIGEST_PUBLIC_FIELDS:
                        extra_values.append(index + 1)
                else:
                    header_values.append(index + 1)
                    extra_values.append(index + 1)
            masked.append(_SECRET_MARKER)
            header_owed = scheme_next = False
            continue
        if mask_next:
            shown = plugin_flag and _PYTEST_PLUGIN_OFF.fullmatch(word)
            masked.append(word if shown else _SECRET_MARKER)
            mask_next = False
            continue
        if pair_next:
            pair_next = False
            key, equals, _value = word.partition("=")
            masked.append(key + equals + _SECRET_MARKER if equals else _SECRET_MARKER)
            continue
        if user_flag:
            example = (
                curl_examples
                and user_flag != "--proxy-user"
                and _curl_word_example(word)
                and (
                    source_unchanged is None
                    or (source_unchanged(index - 1) and source_unchanged(index))
                )
            )
            user_flag = ""
            user, colon, rest = word.partition(":")
            if colon:
                if example:
                    masked.append(word)
                else:
                    head = "" if curl_prose and not _unquote_curl_word(rest) else user + colon
                    masked.append(head + _SECRET_MARKER)
                continue
        if index == positional:
            masked.append(_SECRET_MARKER)
            continue
        if word in _MASK_PAIR_FLAGS:
            masked.append(word)
            pair_next = True
            continue
        if word in flags or word in _MASK_COOKIE_FLAGS or word.endswith(_NPM_SECRET_KEY_ENDS):
            masked.append(word)
            mask_next = True
            plugin_flag = pytest and word == "-p"
            continue
        if pytest and word.startswith("-p") and _PYTEST_PLUGIN_OFF.fullmatch(word[2:]):
            masked.append(word)
            continue
        if http and (
            word in user_flags or (program == "curl" and _MASK_CURL_USER_CLUSTER.match(word))
        ):
            masked.append(word)
            user_flag = word
            continue
        if not prose and _MASK_HEADER_ALONE.match(word) and _is_header_word(word, header_here):
            masked.append(word)
            header_owed = scheme_next = True
            continue
        if (
            curl_examples
            and _curl_word_example(word, joined=True)
            and (source_unchanged is None or source_unchanged(index))
        ):
            # The fallback must keep literal examples, even if a shell delimiter
            # or quote made the whitespace word longer than the example itself.
            masked.append(word)
        else:
            masked.append(_mask_one_word(word, word_forms, header_here=header_here, prose=prose))
    # Output may echo just the password inside a URL or flag, even when
    # the split header requires us to hide the entire argument.
    inner: list[tuple[str, str]] = []
    for at in header_values:
        word = words[at]
        forms = _header_echo_forms(word, 0, len(word.rstrip(",;).")))
        inner.extend((form, _SECRET_MARKER) for form in forms if form != word)
    # A comma may occupy the entire argument. Keep the original mask
    # and process the following word normally in case it too is a flag.
    for index, word in enumerate(words):
        if not prose and "%" in word:
            for match in _ENCODED_HEADER.finditer(word):
                if _mark_secret(match) is not None:
                    inner.append((match["encodedval"], _SECRET_MARKER))
                    extra_values.append(index)
        flag = _FLAG_ARGUMENT.fullmatch(word)
        if not prose:
            if _MASK_PROSE_LINE_BREAK.search(word):
                for first, last in _wrapped_values(word):
                    extra_values.append(index)
                    forms = _header_echo_forms(word, first, last)
                    inner.extend((form, _SECRET_MARKER) for form in forms)
            # split() loses the distinction between a space and a control.
            # A separate quote, comma or equals can still be absent in the echo.
            if word in ("-p", "-p=") and index + 1 < len(words):
                if word == "-p=":
                    extra_values.append(index + 1)
                value = words[index + 1]
                bare = value.removeprefix("=").lstrip(",").strip("'\"")
                if bare != value:
                    inner.append((bare, _SECRET_MARKER))
            # An outer flag may hide the whole argument, but the command
            # can echo just the value of a second flag inside it.
            embedded = (flag["value"] or "") if flag else word
            if "--" in embedded or "-p" in embedded:
                for span in _flag_fallbacks(embedded, None):
                    inner.append((embedded[span.body_first : span.body_last], _SECRET_MARKER))
                    extra_values.append(index)
        if not flag:
            continue
        if flag["control"]:
            extra_values.append(index)
        empty_join = flag["control"] and (not flag["value"] or _FLAG_TAGS.fullmatch(flag["value"]))
        if empty_join and flag["value"]:
            inner.append((flag["value"], _SECRET_MARKER))
        separate = flag["value"] is None or bool(empty_join)
        at = index + separate
        if at >= len(words):
            continue
        if empty_join:
            extra_values.append(at)
        value = words[at] if separate else flag["value"]
        if value == "," and at + 1 < len(words):
            value = words[at + 1]
            if prose and ((line_starts and at + 1 in line_starts) or _CODE_VALUE_RE.match(value)):
                continue
            extra_values.append(at + 1)
        if (flag["control"] and not separate) or value.startswith((",", "'", '"')):
            bare = value.lstrip(",").strip("'\"")
            if bare:
                inner.append((bare, _SECRET_MARKER))
    # Shell output can repeat a Digest parameter without the assignment or quotes.
    for first in digest_starts:
        for at in range(first, len(words)):
            if "=" not in words[at]:
                break
            key = words[at].partition("=")[0]
            if key.lower() in _DIGEST_PUBLIC_FIELDS:
                masked[at] = key + "=" + _SECRET_MARKER
            for field in words[at].split(","):
                name, _, parameter = field.partition("=")
                # Keep the public negotiation fields out of echo scrubbing.
                # Extensions can hold a nonce under a name we have never seen.
                if parameter and name.strip().lower() not in _DIGEST_ASSIGNMENT_ONLY:
                    extra_values.append(at)
                    inner.append((parameter.strip("'\""), _SECRET_MARKER))
            if not words[at].endswith(","):
                break
    for index in extra_values:
        if masked[index] != words[index] and masked[index] != _SECRET_MARKER:
            inner.append((words[index], masked[index]))
        masked[index] = _SECRET_MARKER
    if not prose:
        _pasted_words(words, masked, inner, echo=echo, result=result or _recognize(" ".join(words)))
        if expanded:
            _add_word_masks(words, masked, inner)
    return masked, inner


_AWS_PAIR = re.compile(
    "|".join(
        f"(?P<{name}>{pattern})"
        for name, _, _, pattern in _SECRET_SHAPES
        if name in {"aws", "aws_secret"}
    )
)


def _word_bodies(
    result: _Recognition, words: list[str], masked: list[str], inner: list[tuple[str, str]]
) -> list[_SecretSpan]:
    added = result.mapped
    aliases = result.inner
    if added:
        # A whole-word mask already registers the word. Keep its original
        # echo and avoid adding the same alias for an empty control join.
        covered = {
            word for word, shown in zip(words, masked, strict=True) if shown == _SECRET_MARKER
        }
        inner.extend(pair for pair in aliases if pair[0] not in covered)
        offsets = itertools.accumulate((len(w) + 1 for w in words), initial=0)
        complete = {
            (start, start + len(word))
            for start, word, shown in zip(offsets, words, masked, strict=False)
            if shown == _SECRET_MARKER
        }
        added = [s for s in added if (s.body_first, s.body_last) not in complete]
    return added


def _pasted_words(
    words: list[str],
    masked: list[str],
    inner: list[tuple[str, str]],
    *,
    echo: bool,
    result: _Recognition,
) -> None:
    # Keep argv boundaries. A quoted document may be one argument, or a
    # pasted command may have been split at every space before we see it.
    text = result.text
    found = list(_file_matches(text))
    found.extend(_request_matches(text))
    found.extend(_vendor_matches(text))
    if (
        "AKIA" in text
        or "ASIA" in text
        or "ccessKey" in text
        or "ACCESS_KEY" in text
        or "access_key" in text
    ):
        for match in _AWS_PAIR.finditer(text):
            keep = 4 if match.lastgroup == "aws" else len(match[0]) - 40
            found.append(_secret_span(*match.span(), match[0][:keep] + _SECRET_MARKER))
    if not _printable_ascii(text) or "<" in text:
        removed_spans = _markup_spans(text) if "<" in text else []
        removed_spans.extend(run.span() for run in _HIDDEN_CHARS_RE.finditer(text))
        if removed_spans:
            plain, cuts, removed = _view(text, removed_spans)
            for item in _vendor_matches(plain):
                first = _after_view_cut(cuts, removed, item.body_first)
                last = _before_view_cut(cuts, removed, item.body_last)
                found.append(_secret_span(first, last, _SECRET_MARKER))
                inner.append((plain[item.body_first : item.body_last], _SECRET_MARKER))
    added = _word_bodies(result, words, masked, inner)
    if not found and not added:
        return
    starts = list(itertools.accumulate((len(w) + 1 for w in words), initial=0))
    # A pasted value may swallow the scheme that the joined line needs
    # to recognize the rest of an authorization field.
    if found and "authorization" in text.lower():
        found.extend(span for span in _redaction_spans(text, joined_words=True) if span.contextual)
    found.extend(added)
    changes: dict[int, list[_SecretSpan]] = {}
    for span in found:
        first, last = span.body_first, span.body_last
        value = text[first:last]
        inner.append((value, _SECRET_MARKER))
        if value.startswith(("services/", "api/")):
            path, _, query = value.partition("?")
            components = (
                path.split("/")[1:]
                if path.startswith("services/")
                else path.partition("/webhooks/")[2].split("/")
            )
            components.extend(field.partition("=")[2] for field in query.split("&"))
            inner.extend((part, _SECRET_MARKER) for part in components if len(part) >= 6)
        if text.startswith("-----BEGIN ", span.first):
            body = re.sub(r"\\[rn]", " ", value.partition("-----")[2].partition("-----")[0])
            inner.extend(
                (line[0], _SECRET_MARKER)
                for line in re.finditer(r"[A-Za-z0-9+/=]{16,}|[A-Za-z0-9+/=]{1,15}(?=\s*$)", body)
            )
            # The projected words also include public metadata. Register
            # body runs above and keep only prior word masks for echoes.
            if echo:
                continue
        for i in range(bisect_right(starts, first) - 1, bisect_left(starts, last)):
            left = max(0, first - starts[i])
            right = min(len(words[i]), last - starts[i])
            if left < right:
                changes.setdefault(i, []).append(_secret_span(left, right, _SECRET_MARKER))
    for i, spans in changes.items():
        if words[i] != masked[i]:
            # An enclosing flag or assignment can already hide more.
            inner.append((words[i], masked[i]))
            start = len(os.path.commonprefix([words[i], masked[i]]))
            spans.append(_secret_span(start, len(words[i]), _SECRET_MARKER))
        masked[i] = _write_marked(words[i], spans)


def _is_header_word(word: str, header_here: bool) -> bool:
    """Whether a word sits where a header is expected: after a header flag, joined
    to one, or carried by an `extraheader` key."""
    return (
        header_here
        or word.startswith(("--header=", "--proxy-header=", "-H"))
        or "extraheader=" in word
    )


def _mask_one_word(
    word: str, word_forms: tuple[re.Pattern[str], ...], *, header_here: bool, prose: bool
) -> str:
    """One word with the first named form it matches masked, and a userinfo password."""
    formed = word
    if not prose and _is_header_word(word, header_here):
        match = next((m for p in _MASK_HEADER_VALUE_FORMS if (m := p.match(word))), None)
        if match is not None:
            return match.group(1) + _SECRET_MARKER
    match = next((m for p in word_forms if (m := p.match(word))), None)
    if match is not None:
        formed = match.group(1) + _SECRET_MARKER
    else:
        dotted = _MASK_DOTTED_KEY.match(word)
        if dotted is not None and _MASK_DOTTED_CREDENTIAL.search(dotted.group(1).rstrip("=")):
            formed = dotted.group(1) + _SECRET_MARKER
    return _mask_userinfo(formed)


def _mask_userinfo(word: str) -> str:
    """`user:password@host` with the password masked, in time linear in the word.

    Only the text up to the last `@` can hold a password, and a match inside it always reaches
    that `@`, so the search never rescans the rest of the word once per colon.
    """
    last = word.rfind("@")
    if last < 0:
        return word
    head = _MASK_USERINFO.sub(lambda m: m.group(1) + _SECRET_MARKER + "@", word[: last + 1])
    return head + word[last + 1 :]


# A header name standing as its own word in prose, with the value in the words
# after it, and the schemes whose next word is the credential itself.
_MASK_HEADER_WORD: Final = re.compile(
    rf"^['\"]?(?:{_AUTH_HEADERS}|{_MASK_HEADER_NARROW})\s*:(.*)$", re.IGNORECASE | re.DOTALL
)
_MASK_AUTH_SCHEMES: Final = _MASK_AUTH_WORDS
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
    for span in itertools.chain(result.additional, result.mapped):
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

        for span in results.read(source).mapped:
            first, last = compact(span.body_first), compact(span.body_last)
            if first < last:
                found.append(_secret_span(first, last, _SECRET_MARKER, contextual=True))


def _prose_controls(text: str) -> str:
    if _printable_ascii(text):
        return text
    return "".join(
        " " if unicodedata.category(ch) == "Cc" and ch not in _LINE_BREAKS else ch for ch in text
    )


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
    raw_context = context if raw_view == text else _prose_controls(raw_view)
    if raw_context not in (view, context):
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
    prior = " ".join(_write_marked(context, found).split()) if direction else ""
    found.extend(wraps)
    earlier = found.copy() if prior else []
    _prose_joins(
        results, original if results.prior else source, original, invisible, removed, found
    )
    rendered = " ".join(_write_marked(context, found).split())
    if prior and results.prior:
        return _direction_masks(prior, rendered, results) if prior != rendered else prior
    if prior:
        _prose_joins(results.earlier, original, original, invisible, removed, earlier)
        old = " ".join(_write_marked(context, earlier).split())
        rendered = _direction_paths(prior, old, rendered, results)
    if preserve_layout_if_unmasked and rendered and rendered == " ".join(context.split()):
        return _FLAG_INVISIBLE.sub(r"\1 ", source) if original != source else original
    return rendered


def _direction_paths(prior: str, old: str, rendered: str, results: Redactions) -> str:
    shown = _direction_masks(prior, rendered, results) if prior != rendered else prior
    if old == rendered and not results.read(prior).earlier and not results.read(old).earlier:
        return shown
    previous = _direction_masks(prior, old, results.earlier) if prior != old else prior
    if previous == shown:
        return shown
    # An intervening tag can disappear before the row sees the flag.
    # Finish both earlier row passes while their evidence still exists.
    for _ in range(2):
        previous = " ".join(
            safe_text(
                previous, 2 * len(previous) + 64, expanded=False, results=results.earlier
            ).split()
        )
    if previous in (prior, shown):
        return shown
    if shown == prior:
        return previous
    return _write_marked(prior, _mask_intervals(prior, previous) + _mask_intervals(prior, shown))


def _direction_masks(prior: str, rendered: str, results: Redactions) -> str:
    # A mapped operand may swallow a header before direction_review
    # collapses the lines. Its first cleanup can itself reveal another
    # value, so project both cleanups onto the earlier collapsed text.
    initial = results.read(prior).core.copy()
    once, project, _ = _marked_view(prior, initial)
    if once != prior:
        initial.extend(project(results.read(once).core))
    shown = redact_output(prior, rendered, expanded=False, results=results)
    return _write_marked(prior, initial + _mask_intervals(prior, shown)) if initial else shown


def _prose_userinfo_matches(context: str) -> list[_SecretSpan]:
    found = []
    for match in _MASK_QUOTED_USERINFO.finditer(context):
        first = match.start() + len(match.group(1)) + len(match.group(2))
        found.append(_secret_span(first, match.end() - 1, _SECRET_MARKER))
    return found


def _prose_wraps(
    token_lines: list[list[tuple[int, int, str]]],
    found: list[_SecretSpan],
    wraps: list[_SecretSpan],
) -> None:
    # Over the lines with words, so a blank line between the halves is no gap.
    for above, below in itertools.pairwise([line for line in token_lines if line]):
        if above and below and not _MASK_HEADER_ALONE.fullmatch(above[-1][2]):
            joined = above[-1][2] + below[0][2]
            if _redaction_spans(joined, joined_words=True):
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
    _prose_wraps(token_lines, found, wraps)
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
                            masked_next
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


class EchoValues(list[str]):
    def __init__(self, values: list[str], earlier: list[str]) -> None:
        super().__init__(values)
        self.earlier = earlier
        self.extend(set(earlier).difference(values))


def masked_values(words: list[str], *, results: Redactions | None = None) -> EchoValues:
    results = results or Redactions()
    values = _echo_values(words, results)
    if results.read(" ".join(words)).earlier:
        return EchoValues(values, _echo_values(words, results.earlier))
    return EchoValues(values, values)


def _echo_values(words: list[str], results: Redactions) -> list[str]:
    """The raw text `mask_words` replaced in each word, so a caller can remove
    the same values from output that echoes the command.

    A `NAME=secret` value (a cookie, `session=abc`) also reports the part after
    each `=`, because an agent quotes the bare secret and not the pair.
    """
    found = []
    shown, inner = _command_masks(words, results, echo=True)
    for word, masked in itertools.chain(zip(words, shown, strict=True), inner):
        if word == masked:
            continue
        start = len(os.path.commonprefix([word, masked]))
        rest, masked_rest = word[start:], masked[start:]
        if masked_rest.endswith(SECRET_MARKER):
            end = 0
        else:
            end = len(os.path.commonprefix([rest[::-1], masked_rest[::-1]]))
        found.append(rest[: len(rest) - end])
    values = [value for value in found if value]
    for value in list(values):
        for chunk in value.split(";"):
            name, equals, bare = chunk.strip().partition("=")
            if equals and re.fullmatch(r"[\w.-]+", name) and bare.strip("="):
                values.append(bare.strip())
    return values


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


def _row(result: _Recognition, *, expanded: bool) -> str:
    original = result.text
    if _printable_ascii(original) or _UNSAFE_CHARS.search(original) is None:
        return _write_marked(original, result.bodies(expanded=expanded))
    breaks = [
        (match.start() + 1, match.end())
        for match in _UNSAFE_BREAKS.finditer(original)
        if match.end() - match.start() > 1
    ]
    text, cuts, removed = _view(original, breaks) if breaks else (original, [], [])
    text = _UNSAFE_BREAKS.sub(" ", text)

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
            for span in result.mapped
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
        additional.extend(result.mapped)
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
