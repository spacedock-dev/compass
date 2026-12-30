"""Command words and the values to withhold from their echoes."""

from __future__ import annotations

import itertools
import json
import os
import re
from bisect import bisect_left, bisect_right
from typing import TYPE_CHECKING

from .flags import (
    _AWS_PARAMETER,
    _CURSOR_FLAGS,
    _DIGEST_ASSIGNMENT_ONLY,
    _DIGEST_PUBLIC_FIELDS,
    _FLAG_ARGUMENT,
    _FLAG_TAGS,
    _GH_BODY,
    _MASK_AWS_VALUE_FLAGS,
    _MASK_AWS_VALUE_FORM,
    _MASK_COMMAND_FLAGS,
    _MASK_COMMAND_WORD_FORMS,
    _MASK_COOKIE_FLAGS,
    _MASK_CURL_USER_CLUSTER,
    _MASK_DOTTED_CREDENTIAL,
    _MASK_DOTTED_KEY,
    _MASK_GH_SECRET_FLAGS,
    _MASK_GH_SECRET_FORM,
    _MASK_HEADER_ALONE,
    _MASK_HEADER_FLAGS,
    _MASK_HEADER_VALUE_FORMS,
    _MASK_HTTP_WORD_FORMS,
    _MASK_PAIR_FLAGS,
    _MASK_PASS_FLAGS,
    _MASK_PASS_PREFIX,
    _MASK_USER_FLAGS,
    _MASK_USERINFO,
    _MASK_WORD_FORMS,
    _NPM_SECRET_KEY_ENDS,
    _PROSE_AUTH_END,
    _PYTEST_PLUGIN_OFF,
    _add_word_masks,
    _curl_word_example,
    _flag_fallbacks,
    _plain_words,
    _positional_credential,
    _unquote_curl_word,
)
from .headers import (
    _HEADER_SCHEME_WORD,
    _WRAPPED_SCHEME,
    _auth_scheme,
    _has_non_ascii_letter,
    _mark_secret,
    _unknown_scheme_argument,
    _wrapped_value_is_secret,
    _wrapped_values,
)
from .logins import _LOGIN_START, _open_quote_logins
from .patterns import (
    _CODE_VALUE_RE,
    _ENCODED_HEADER,
    _HIDDEN_CHARS_RE,
    _MASK_AUTH_WORDS,
    _MASK_PROSE_LINE_BREAK,
    _SECRET_MARKER,
    _SECRET_SHAPES,
    SECRET_MARKER,
    _printable_ascii,
)
from .programs import _MASK_HTTP_PROGRAMS, _MASK_HTTPIE_PROGRAMS, _program
from .recognition import (
    Redactions,
    _Recognition,
    _recognize,
    _redaction_spans,
)
from .recognizers import (
    _KEY_CONTINUATION,
    _PUBLIC_ENDPOINT,
    _file_matches,
    _request_matches,
    _secret_matches,
    _vendor_matches,
)
from .rows import HEADERS
from .spans import (
    _after_view_cut,
    _before_view_cut,
    _mask_intervals,
    _secret_span,
    _SecretSpan,
    _view,
    _write_marked,
)
from .view import _cue_view, _markup_spans

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable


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
    return HEADERS.cover_words(
        _base_words(
            words,
            prose=prose,
            pytest=pytest,
            source_unchanged=source_unchanged,
            expanded=expanded,
            results=results,
        ),
        words,
    )


def _base_words(
    words: list[str],
    *,
    prose: bool = False,
    pytest: bool = False,
    source_unchanged: Callable[[int], bool] | None = None,
    expanded: bool = True,
    results: Redactions | None = None,
) -> list[str]:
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
    launched: bool = True,
) -> tuple[list[str], list[tuple[str, str]]]:
    result = (results or Redactions()).read(" ".join(words))
    if not launched:
        result = result.counted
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
        if results and results.prior:
            _add_word_masks(words, masked, inner, earlier=True)
            return masked, inner
        additional = list(result.additional)
        # Only an actual grep invocation with a filename establishes
        # a literal search. A flattened prefix may hide a second command.
        if not (
            len(words) == 4
            and words[:3] == ["grep", "redis-cli", "-a"]
            and re.fullmatch(r"[A-Z]{2,12}\.[a-z]{1,4}", words[3])
        ):
            additional.extend(result.split)
        if additional:
            _project_words(result.text, words, masked, inner, additional)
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


def _whole_masks(words: list[str], masked: list[str]) -> set[tuple[int, int]]:
    offsets = itertools.accumulate((len(w) + 1 for w in words), initial=0)
    return {
        (start, start + len(word))
        for start, word, shown in zip(offsets, words, masked, strict=False)
        if shown == _SECRET_MARKER
    }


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
        complete = _whole_masks(words, masked)
        added = [s for s in added if (s.body_first, s.body_last) not in complete]
    return added


_ROUTE_PART = re.compile(r"[\w-]++", re.ASCII)


def _pasted_echoes(value: str, *, earlier: bool) -> Iterable[tuple[str, str]]:
    if "\\" in value:
        decoded = value
        for _ in range(2):
            try:
                decoded = json.loads('"' + decoded + '"')
            except ValueError:
                break
            yield (decoded, _SECRET_MARKER)
    if r"\"" in value:
        yield (value.replace(r"\"", '"'), _SECRET_MARKER)
    if r"\/" in value:
        yield (value.replace(r"\\/", "/").replace(r"\/", "/"), _SECRET_MARKER)
    if not earlier and "?" in value and value.lower().startswith(("http://", "https://")):
        # A whole endpoint is hidden when its query is not the public
        # one. An echo can repeat just a query value, so register each.
        query = value.partition("?")[2]
        for field in query.split("&"):
            if len(part := field.partition("=")[2]) >= 6:
                yield (part, _SECRET_MARKER)
    if not value.lower().startswith(("services/", "api/")):
        return
    aliases = [value, value.rstrip(".,")]
    if not earlier:
        plain = _cue_view(value).text
        aliases.extend((value.rstrip(".,)"), plain.rstrip(".,"), plain.rstrip(".,)")))
    for alias in dict.fromkeys(aliases):
        if alias != value:
            yield (alias, _SECRET_MARKER)
        path, _, query = alias.partition("?")
        components = (
            path.split("/")[1:]
            if path.lower().startswith("services/")
            else re.split("/webhooks/", path, maxsplit=1, flags=re.IGNORECASE)[-1].split("/")
        )
        components.extend(field.partition("=")[2] for field in query.split("&"))
        if not earlier:
            # Any closing mark can follow the route. Its own parts are plain
            # words, which can themselves end in a hyphen or underscore.
            parts = [run[0] for part in components if (run := _ROUTE_PART.match(part))]
            components += parts + [part.rstrip("_-") for part in parts]
        yield from ((part, _SECRET_MARKER) for part in components if len(part) >= 6)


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
    found = list(_pasted_matches(text))
    if not _printable_ascii(text) or "<" in text:
        removed_spans = _markup_spans(text) if "<" in text else []
        removed_spans.extend(run.span() for run in _HIDDEN_CHARS_RE.finditer(text))
        if removed_spans:
            plain, cuts, removed = _view(text, removed_spans)
            # Adding an alias can erase the cue for a neighbouring value
            # in output. Keep the earlier scrub's vendor-only reading.
            matches = _vendor_matches(plain) if result.is_earlier else _secret_matches(plain)
            complete = _whole_masks(words, masked)
            for item in matches:
                first = _after_view_cut(cuts, removed, item.body_first)
                last = _before_view_cut(cuts, removed, item.body_last)
                if (first, last) in complete and text[first:last] == plain[
                    item.body_first : item.body_last
                ]:
                    continue
                found.append(_secret_span(first, last, _SECRET_MARKER))
                inner.append((plain[item.body_first : item.body_last], _SECRET_MARKER))
    added = _word_bodies(result, words, masked, inner)
    if not found and not added:
        return
    if found and "authorization" in text.lower():
        found.extend(span for span in _redaction_spans(text, joined_words=True) if span.contextual)
    found.extend(added)
    _project_words(text, words, masked, inner, found, echo=echo, earlier=result.is_earlier)


_OWED = re.compile(r"(?:-[^\s=,]*+)?(?:,?=|=,)")


def _owed_argument(words: list[str], i: int, left: int) -> bool:
    """Whether a mask at this offset covers the start of a flag's argument, so
    a line break in the word is still inside the quotes a shell removed."""
    if left:
        return words[i].startswith(("--", "-p"))
    return i > 0 and _OWED.fullmatch(words[i - 1]) is not None


def _pasted_matches(text: str) -> Iterable[_SecretSpan]:
    yield from _file_matches(text)
    yield from _request_matches(text)
    yield from _vendor_matches(text)
    if (
        "AKIA" in text
        or "ASIA" in text
        or "ccessKey" in text
        or "ACCESS_KEY" in text
        or "access_key" in text
    ):
        for match in _AWS_PAIR.finditer(text):
            keep = 4 if match.lastgroup == "aws" else len(match[0]) - 40
            yield _secret_span(*match.span(), match[0][:keep] + _SECRET_MARKER)


def _project_words(
    text: str,
    words: list[str],
    masked: list[str],
    inner: list[tuple[str, str]],
    found: list[_SecretSpan],
    *,
    echo: bool = False,
    earlier: bool = False,
) -> None:
    starts = list(itertools.accumulate((len(w) + 1 for w in words), initial=0))
    changes: dict[int, list[_SecretSpan]] = {}
    for span in found:
        first, last = span.body_first, span.body_last
        value = text[first:last]
        if value.endswith("=") and value[0].isspace() and _KEY_CONTINUATION.match(text, first):
            # Only the new reading knows padded wraps. Keep the old cut
            # even if the output repeats just the unpadded final part.
            if earlier:
                continue
            inner.append((value.rsplit(None, 1)[-1].rstrip("="), _SECRET_MARKER))
        inner.append((value, _SECRET_MARKER))
        inner.extend(_pasted_echoes(value, earlier=earlier))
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
                # The shell removed quotes. A newline inside a single
                # operand after a split equals is part of that operand.
                if (
                    right < len(words[i])
                    and (
                        words[i][right] in " \t"
                        or (
                            not earlier
                            and _MASK_PROSE_LINE_BREAK.match(words[i], right)
                            and _owed_argument(words, i, left)
                        )
                    )
                    and (not left or words[i].startswith(("--", "-p", ",", "=")))
                    and not words[i].startswith("-----BEGIN ")
                ):
                    right = len(words[i])
                changes.setdefault(i, []).append(_secret_span(left, right, _SECRET_MARKER))
    for i, spans in changes.items():
        if words[i] != masked[i]:
            # An enclosing flag or assignment can already hide more.
            inner.append((words[i], masked[i]))
            if _structured_word(words[i]) == masked[i]:
                # Keep the per-word evidence even when an earlier cue
                # consumed this field in the joined command.
                masked[i] = _write_marked(words[i], spans + _mask_intervals(words[i], masked[i]))
                continue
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


_MAPPING_HEAD = re.compile(r"""(?i)(?:cookies|headers)=\{["']?[\w.-]++["']?:$""")
# Check the remainder after masking. A second, unrecognized value
# in the same argument must still get the enclosing assignment mask.
_MASKED_PAIRS = rf"(?:[\w.!-]++={_SECRET_MARKER};?\s*+)++"
_MASKED_MAPPING = re.compile(
    rf"""(?i)(?:cookies|headers)=\{{(?:\s*+["'][\w.-]++["']:\s*+["']"""
    rf"""(?:{_SECRET_MARKER}|{_MASKED_PAIRS})["']\s*+,?)++"""
    r"""(?:\s*+["']Accept["']:\s*+["'][\w./+-]++["'])?\}"""
)
_CONNECTION = re.compile(
    rf"(?i)(?:(?:[\w-]++={_SECRET_MARKER}|Endpoint=(?-i:{_PUBLIC_ENDPOINT.pattern})(?=;|$)"
    rf"|(?:Endpoint|Region|AccountName)=[\w.:/-]++)(?:;|$))++"
)


def _structured_word(word: str) -> str | None:
    if _MAPPING_HEAD.fullmatch(word):
        return word
    if word.startswith(("headers={", "cookies={")):
        masked = _write_marked(word, list(_request_matches(word)))
        if _MASKED_MAPPING.fullmatch(masked):
            return masked
    if ";" in word and "key=" in word.lower():
        masked = _write_marked(word, list(_file_matches(word)))
        if _SECRET_MARKER in masked and _CONNECTION.fullmatch(masked):
            return masked
    return None


def _mask_one_word(
    word: str, word_forms: tuple[re.Pattern[str], ...], *, header_here: bool, prose: bool
) -> str:
    """One word with the first named form it matches masked, and a userinfo password."""
    if "=" in word and (structured := _structured_word(word)) is not None:
        return structured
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


class EchoValues(list[str]):
    # Request header values, searched for after the rest. The older search and the cut it decides
    # then run as if these were not here.
    added: frozenset[str] = frozenset()
    # Those only the last header step knows, in a list searched for apart from both.
    late: frozenset[str] = frozenset()
    # Logins cut where the option around them closes, in one of their own.
    nested: frozenset[str] = frozenset()

    def __init__(self, values: list[str], earlier: list[str]) -> None:
        super().__init__(values)
        self.earlier = earlier
        self.extend(set(earlier).difference(values))


def masked_values(words: list[str], *, results: Redactions | None = None) -> EchoValues:
    results = results or Redactions()
    values = _base_values(words, results=results)
    values.added = frozenset(HEADERS.values(words).difference(values))
    values.late = frozenset(HEADERS.late_values(words).difference(values, values.added))
    result = results.read(" ".join(words))
    nested = set(_open_quote_logins(result.text, [*result.additional, *result.split]))
    values.nested = frozenset(nested.difference(values, values.added, values.late))
    return values


def _base_values(words: list[str], *, results: Redactions | None = None) -> EchoValues:
    results = results or Redactions()
    values = _echo_values(words, results)
    result = results.read(" ".join(words))
    earlier = []
    if result.counted is not result:
        # A value shorter than the marker lengthens the output it is hidden in.
        # The cutoff still counts that when a wider mask now covers the value.
        wider = set(values).difference(_echo_values(words, results, launched=False))
        earlier = [
            value
            for value in values
            if value not in wider
            and len(value) < len(_SECRET_MARKER)
            and any(value in longer for longer in wider)
        ]
    if (
        result.earlier
        or any(word.endswith("=") for word in words)
        or ("-" in result.text and _LOGIN_START.search(result.text))
    ):
        return EchoValues(values, _echo_values(words, results.earlier) + earlier)
    return EchoValues(values, values)


def _echo_values(words: list[str], results: Redactions, *, launched: bool = True) -> list[str]:
    """The raw text `mask_words` replaced in each word, so a caller can remove
    the same values from output that echoes the command.

    A `NAME=secret` value (a cookie, `session=abc`) also reports the part after
    each `=`, because an agent quotes the bare secret and not the pair.
    """
    found = []
    shown, inner = _command_masks(words, results, echo=True, launched=launched)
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
    values = list(dict.fromkeys(value for value in found if value))
    for value in list(values):
        for chunk in value.split(";"):
            name, equals, bare = chunk.strip().partition("=")
            if equals and re.fullmatch(r"[\w.-]+", name) and bare.strip("="):
                values.append(bare.strip())
    return values
