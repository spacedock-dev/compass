"""Credential cue inventory, shapes and spelling patterns."""

from __future__ import annotations

import re
import string
from typing import TYPE_CHECKING, Final, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Iterable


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
# Services that name their own key header, from a sweep of 22. Other names ending in key
# stay readable in a message, where `primary-key: users` is ordinary text.
_SERVICE_HEADERS = (
    "x-auth-key",
    "x-functions-key",
    "x-master-key",
    "x-secret-key",
    "x-n8n-api-key",
    "x-consumer-key",
    "x-rapidapi-key",
    "x-registry-auth",
    "fastly-key",
    "x-honeycomb-team",
)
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
        _SERVICE_HEADERS,
        "api",
        "colon",
        # Not "all": that mask takes the whole next word, and with it the name of a
        # header joined to the value.
        "request",
    ),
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
            "ACCOUNTKEY",
            "SHAREDACCESSKEY",
            "ACCESSKEY",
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


_SCALAR_ASSIGNMENT: Final = (
    r"(?P<cuename>(?<![A-Za-z0-9_])[A-Za-z0-9_]*"
    rf"(?i:{_ASSIGN_NAMES}))"
    r"[\"']?\s*(?P<cuesep>[=:])\s*"
)

# These roles describe lookup and schema identifiers, including namespaced ones.
# Uppercase assignments keep their prior protection even for these roles.
_STRUCTURAL_KEY_ROLES: Final = frozenset({"sort", "primary", "foreign", "cache", "partition"})
# The scalar pass checks the original spelling. A lookup cannot swallow
# the next header, so it must not start a supplemental wrap either.
_CUE_ASSIGNMENT: Final = (
    r"(?<![A-Za-z0-9_])"
    r"(?!(?=[A-Za-z0-9_]*[a-z])(?:[A-Za-z0-9_]*_)?"
    rf"(?i:{_alternatives(sorted(_STRUCTURAL_KEY_ROLES))}_key)(?![A-Za-z0-9_]))"
    rf"{_SCALAR_ASSIGNMENT}"
)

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
            r"[\"']?\s*+[:=]\s*+[\"']?"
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
            rf"|{_SCALAR_ASSIGNMENT})"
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
    # Every other key header holds "key" or "auth", which are hints below.
    *(name for name in _names("header", "api") if "key" not in name and "auth" not in name),
    *_names("scheme"),
    *(name[2:].lower() for name in _names("flag", "scalar", "extended", "npm")),
    "auth",
    "pass",
    "-b",
    "curl",
    "_salt",
    "_credentials",
    "hooks.slack.com",
    "discord.com",
    "discordapp.com",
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
_MASK_AUTH_WORDS: Final = frozenset(
    name for row in _CUES if row.kind == "scheme" and row.surfaces == "all" for name in row.names
)
_MASK_AUTH_SCHEMES: Final = _MASK_AUTH_WORDS
