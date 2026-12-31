"""Remove known masked values from other text, or withhold the text when it cannot finish."""

from __future__ import annotations

import heapq
import itertools
import random
import re
import shlex
import string
import sys
from functools import lru_cache
from itertools import chain
from typing import TYPE_CHECKING, Any, Final, NamedTuple, Protocol, Self

from .redaction import rows
from .redaction.patterns import _MASK_AUTH_WORDS, _SECRET_MARKER
from .redaction.spans import _mask_intervals, _write_marked

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator


# Shorter pieces of a masked value are not scrubbed from text: a two-letter piece
# would wipe ordinary output, and the check line masks it anyway.
SCRUB_MIN_CHARS: Final = 4

# Words that name no credential even when a command line masked them: an
# environment literal (`CI=true`, `NODE_ENV=production`), a branch, an auth scheme.
_EXPLANATION_WORDS: Final = frozenset(
    {"true", "false", "none", "null", "test", "dev", "prod", "production", "main", "master"}
    | _MASK_AUTH_WORDS
)

# Grammar, never a word someone picks for a passphrase, so one alone says nothing about the
# prompt or passphrase it came from. As typed mid-sentence and opening one, and no other casing.
# docs/design-redaction.md#small-words-in-an-explanation
_SMALL_WORDS: Final = frozenset(
    form
    for word in ("with", "from", "this", "that", "have", "into")
    for form in (word, word.capitalize())
)


class MaskedValues(frozenset[str]):
    """The values a call or a session masked. `added` holds those of request headers, which are
    searched for after the rest, so the older search runs as if they were not here. `late` holds
    those only the last header step knows, for the same reason. `nested` holds the logins whose own
    quote was left open, each cut where the option around it closes."""

    added: frozenset[str]
    late: frozenset[str]
    nested: frozenset[str]

    def __new__(
        cls,
        values: Iterable[str] = (),
        added: Iterable[str] = (),
        late: Iterable[str] = (),
        nested: Iterable[str] = (),
    ) -> Self:
        masked = super().__new__(cls, values)
        masked.added = frozenset(added)
        masked.late = frozenset(late)
        masked.nested = frozenset(nested)
        return masked


def joined_values(groups: Iterable[frozenset[str]]) -> MaskedValues:
    groups = list(groups)
    return MaskedValues(
        chain.from_iterable(groups),
        chain.from_iterable(getattr(group, "added", ()) for group in groups),
        chain.from_iterable(getattr(group, "late", ()) for group in groups),
        chain.from_iterable(getattr(group, "nested", ()) for group in groups),
    )


def explanation_values(values: Iterable[str]) -> MaskedValues:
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
    return MaskedValues(
        _credentials(values),
        _credentials(getattr(values, "added", ())),
        _credentials(getattr(values, "late", ())),
        _credentials(getattr(values, "nested", ())),
    )


def _credentials(values: Iterable[str]) -> set[str]:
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


def explanation_small_words(values: Iterable[str]) -> frozenset[str]:
    """The small words an explanation may show though a masked value holds them.

    Only a word inside a longer value that `explanation_values` keeps whole. It is left out where it
    can be the credential: a value of its own, quoted or not, the first word of a value (a nested
    command's value runs on past its password), or the word after an auth scheme. It is also left
    out where every other word of the value is listed or too short to search for, because then
    nothing else would stay masked.
    """
    inside: set[str] = set()
    alone: set[str] = set()
    for value in values:
        pieces = [piece.strip("'\"") for piece in value.split()]
        if any(len(piece) >= SCRUB_MIN_CHARS and piece not in _SMALL_WORDS for piece in pieces):
            for before, piece in itertools.pairwise(["", *pieces]):
                credential = not before or before.lower() in _MASK_AUTH_WORDS
                (alone if credential else inside).add(piece)
        else:
            alone.update(pieces)
    return _SMALL_WORDS & inside - alone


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

    Values that carry an `added`, a `late` or a `nested` list are searched for first, then `added`
    on what is left, then the last two together (`late_scrub`). A caller that filters the answer
    again calls `_base_scrub`, and `finished` on its own answer.
    """
    found = _base_scrub(text, values, prose=prose)
    if (added := getattr(values, "added", ())) and found.complete:
        found = _base_scrub(found.text, added, prose=prose)
    late, nested = getattr(values, "late", ()), getattr(values, "nested", ())
    if (late or nested) and found.complete:
        found = late_scrub(found.text, late, nested, prose=prose)
    return found


# No other value can start inside one of these, so no pass takes only a part of it.
_ONE_WORD: Final = re.compile(r"[A-Za-z0-9_./@+\-]*+")


def late_scrub(
    text: str, late: Iterable[str], nested: Iterable[str], *, prose: bool = False
) -> Scrubbed:
    """`text` without the last header values and without the nested logins. Each list is searched
    for in the same text and both answers hide. In one list a login that starts with a header's
    value could stop that value from being found
    ([why](docs/design-redaction.md#nested-logins-have-a-list-of-their-own))."""
    parts = [value for value in nested if not _ONE_WORD.fullmatch(value)]
    return joined(
        text,
        _base_scrub(text, late, prose=prose),
        _base_scrub(text, nested, prose=prose),
        # A login can hold a shorter one, so the first pass can leave part of it.
        _base_scrub(text, nested if parts else (), prose=prose, whole=True),
    )


def joined(text: str, *answers: Scrubbed) -> Scrubbed:
    """What any of these scrubs of `text` hides, hidden."""
    if not all(answer.complete for answer in answers):
        return _SCRUB_WITHHELD
    shown = dict.fromkeys(answer.text for answer in answers if answer.text != text)
    if len(shown) < 2:
        return Scrubbed(next(iter(shown), text), complete=True)
    masks = [mask for answer in shown for mask in _mask_intervals(text, answer)]
    return Scrubbed(_write_marked(text, masks), complete=True)


def finished(shown: str, source: str, values: Iterable[str], *, prose: bool = False) -> Scrubbed:
    """`shown`, which every older filter has read, with what the last step hides covered: the
    `added`, `late` and `nested` lists of `values`, and the values `source` names a header for."""
    echoed = _base_scrub(shown, getattr(values, "added", ()), prose=prose)
    late = _base_scrub(shown, getattr(values, "late", ()), prose=prose)
    # Apart, because a login's mask can take what the header step finds a value by.
    nested = late_scrub(shown, (), getattr(values, "nested", ()), prose=prose)
    if not (echoed.complete and late.complete and nested.complete):
        return _SCRUB_WITHHELD
    covered = rows.HEADERS.cover(
        shown, source, echoed=echoed.text, late=late.text, nested=nested.text
    )
    return Scrubbed(covered, complete=True)


def _base_scrub(
    text: str,
    values: Iterable[str],
    *,
    prose: bool = False,
    skip: frozenset[str] = frozenset(),
    whole: bool = False,
) -> Scrubbed:
    """`scrub` of one list, without those that come after it.

    With `whole`, each value is only looked for as it stands. The other passes take a short value
    after `-p` or before `@` first, and a longer one around it then no longer matches.

    A word in `skip` is not searched for on its own. That can show more than the word: a passphrase
    typed without its spaces is found as a run of its words, and the run breaks where one is
    missing. The caller compares the result with a scrub that skips nothing.
    """
    spellings = set().union(*map(_spellings, values)).difference(*map(_spellings, skip))
    if not spellings:
        return Scrubbed(text, complete=True)
    if (
        sum(map(len, spellings)) > SCRUB_SPELLING_MASS_MAX
        or (patterns := _scrub_patterns(tuple(sorted(spellings)), prose)) is None
    ):
        return _SCRUB_WITHHELD
    free = itertools.islice(
        (char for char in _SCRUB_STAND_INS if char not in text and char not in patterns.chars), 2
    )
    stand_ins = tuple(free)
    if len(stand_ins) < 2:
        return _SCRUB_WITHHELD
    hold, separator = stand_ins
    # Every pass starts from a spelling, and nothing before them adds one. After the checks above,
    # so a text they withhold is still withheld.
    if len(spellings) <= _LOOKED_FOR_FIRST and not any(word in text for word in spellings):
        return Scrubbed(text, complete=True)
    if not patterns.reads_marker:
        text = text.replace(_SECRET_MARKER, hold)
    if ("\x1b" in text or "\x9b" in text) and not patterns.chars & {"\x1b", "\x9b"}:
        text = _separate_escapes(text, patterns.bind(text)[0], patterns.longest, separator)
    for _ in range(_SCRUB_PASSES):
        scrubbed = (
            _mask_singles(text, patterns.single_starts, patterns.bind(text)[1], hold)
            if whole
            else _scrub_pass(text, patterns, hold)
        )
        if scrubbed == text:
            return Scrubbed(
                text.replace(hold, _SECRET_MARKER).replace(separator, ""), complete=True
            )
        text = scrubbed
    return _SCRUB_WITHHELD


# Looking for this many takes up to half as long as the passes do, in text that nearly matches them.
# When one is found that time is lost.
_LOOKED_FOR_FIRST: Final = 64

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
