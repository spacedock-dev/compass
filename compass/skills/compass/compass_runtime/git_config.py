"""A small reading of Git's config grammar, shared by the Plan page's two config readers.

Both `plan/sources.py` (does a config reach another file?) and `plan_checkouts.py` (which `origin`
does a checkout name?) need the same answer to "where does a line, a header and a value begin and
end".
Two readers of one grammar drifted apart once: a line-by-line reader took the next line of a
continued value (a trailing backslash) for a header of its own. No runtime imports, so either
side can use it.
"""

from __future__ import annotations

from typing import NamedTuple

_INCLUDE_SECTIONS = frozenset({b"include", b"includeif"})
# Git's `isspace` is these three and the newline: a vertical tab or form feed is an ordinary
# byte to it, refused at a line's start and kept at a value's edge.
_SPACE = b" \t\r"


class ConfigItem(NamedTuple):
    """One header or one key of a config, in the order Git reads them.

    `section` is the header's name in lower case, dots kept (`remote.origin` is one name, as Git
    reads the older spelling). `subsection` is the quoted part, unescaped and in its own case, or
    None. A header has no `key`. `value` is None for a key written without `=`; otherwise it is
    the value as written with its continuations joined and outer whitespace removed, quotes and
    comments untouched, so a caller that accepts only a plain value refuses the rest.
    `inline` is True for a key on the same line as the header before it, which Git reads and
    the Plan page's callers treat as a form they do not parse.
    """

    section: bytes
    subsection: bytes | None
    key: bytes | None
    value: bytes | None
    inline: bool


def _name_end(data: bytes, index: int, extra: bytes) -> int:
    while index < len(data) and (data[index : index + 1].isalnum() or data[index] in extra):
        index += 1
    return index


def _subsection_end(data: bytes, index: int) -> int | None:
    """The index after `"name"]`, starting at the opening quote."""
    if data[index : index + 1] != b'"':
        return None
    index += 1
    while index < len(data) and data[index] != ord('"'):
        # Git reads a NUL here, escaped or not, as part of a name and then cuts the name short at
        # it: `[remote "origin.url\<NUL>"]` makes its keys `remote.origin.url`.
        if data[index] == 0 or data[index : index + 2] == b"\\\x00":
            return None
        index += 2 if data[index] == ord("\\") else 1
        if index > len(data) or b"\n" in data[index - 2 : index]:
            return None
    return index + 2 if data[index : index + 2] == b'"]' else None


def _unescape(raw: bytes) -> bytes:
    """A subsection's text: Git keeps the character after a backslash."""
    out = bytearray()
    index = 0
    while index < len(raw):
        if raw[index] == ord("\\") and index + 1 < len(raw):
            index += 1
        out.append(raw[index])
        index += 1
    return bytes(out)


def _config_header(
    data: bytes, index: int, *, lenient: bool
) -> tuple[bytes, bytes | None, int] | None:
    """The section name and subsection of a header starting after "[", and the index after "]"."""
    end = _name_end(data, index, b"-.")
    name = data[index:end].lower()
    if not name:
        return None
    if data[end : end + 1] == b"]":
        return name, None, end + 1
    # Git skips any run of these, a lone carriage return included, before the quote.
    blank = {b" ", b"\t", b"\r"} if lenient else {b" ", b"\t"}
    if data[end : end + 1] not in blank:
        return None
    while data[end : end + 1] in blank:
        end += 1
    close = _subsection_end(data, end)
    return None if close is None else (name, _unescape(data[end + 1 : close - 2]), close)


def _value_end(data: bytes, index: int) -> int | None:
    """The index after a value that starts after "=", following Git's quotes and escapes."""
    quoted = comment = False
    while index < len(data):
        char = data[index : index + 1]
        index += 1
        if char == b"\n":
            return None if quoted else index
        if comment:
            continue
        if char == b"\\":
            # Git accepts only these escapes; a backslash at a line end continues the value.
            if data[index : index + 1] not in {b"", b"\n", b"t", b"b", b"n", b'"', b"\\"}:
                return None
            index += 1
        elif char == b'"':
            quoted = not quoted
        comment = comment or (not quoted and char in {b"#", b";"})
    return None if quoted else index


def _join(raw: bytes) -> bytes:
    """A value with its continuations joined as Git joins them.

    A backslash left over afterwards is an escape or an unfinished continuation, and a caller
    that wants a plain value refuses it.
    """
    return raw.strip(_SPACE + b"\n").replace(b"\\\n", b"")


def _entry(data: bytes, index: int) -> tuple[bytes, bytes | None, int] | None:
    """A key (starting at its first letter) with its value, and the index after both."""
    start = index
    index = _name_end(data, index, b"-")
    key = data[start:index].lower()
    while data[index : index + 1] in {b" ", b"\t"}:
        index += 1
    if data[index : index + 1] in {b"", b"\n"}:
        return key, None, index
    if data[index : index + 1] != b"=":
        return None
    end = _value_end(data, index + 1)
    return None if end is None else (key, _join(data[index + 1 : end]), end)


def config_items(data: bytes, *, lenient: bool = True) -> tuple[ConfigItem, ...] | None:
    """Every header and key of a config, or None when Git's grammar would reject the file.

    Comments, quoted values and line continuations are honoured, so a continued line that
    begins with "[" is part of its value and not a header. A None is never "no entries": a caller
    that cannot read the file must say it cannot tell. A NUL byte is read where Git accepts one,
    in a comment or a value (which keeps it), and refused anywhere else. A lone carriage return
    between a header's section and subsection is read as Git reads it, unless `lenient` is False,
    which is the narrower reading that `config_reaches_outside` has always taken.
    """
    data = data.removeprefix(b"\xef\xbb\xbf").replace(b"\r\n", b"\n")
    items: list[ConfigItem] = []
    section, subsection = b"", None
    index, comment, inline = 0, False, False
    while index < len(data):
        char = data[index : index + 1]
        if char == b"\n" or comment or char in {b"#", b";"} or char in _SPACE:
            comment = char != b"\n" and (comment or char in {b"#", b";"})
            if char == b"\n":
                inline = False
            index += 1
            continue
        if char == b"[":
            header = _config_header(data, index + 1, lenient=lenient)
            if header is None:
                return None
            section, subsection, index = header
            items.append(ConfigItem(section, subsection, None, None, inline=False))
            inline = True
            continue
        entry = _entry(data, index) if char.isalpha() else None
        if entry is None:
            return None
        key, value, index = entry
        items.append(ConfigItem(section, subsection, key, value, inline=inline))
        inline = False
    return tuple(items)


def includes_in(items: tuple[ConfigItem, ...], *, dotted: bool = True) -> bool:
    """True when a parsed config has a header that Git could read as an include.

    Git follows `[include]` and `[includeIf "<condition>"]` and no dotted spelling of either:
    `[include.path]` is a section of its own, and a dotted name cannot hold the `:` that every
    `includeIf` condition needs. With `dotted` (the default) those spellings count too, which is
    the answer for refusing a source; a caller that wants Git's own answer passes False.
    """
    return any(
        item.key is None
        and item.section.split(b".")[0] in _INCLUDE_SECTIONS
        and (dotted or b"." not in item.section)
        for item in items
    )


def config_reaches_outside(data: bytes) -> bool:
    """True when Git could include another file, or when this reading of it is unsure.

    Anything the grammar would reject counts as an include, because Git would refuse it too, and
    so does a NUL byte anywhere: this answer guards the plan source refusal, where refusing on
    doubt is intended, so it stays at its widest while `config_items` reads what Git accepts.
    """
    items = config_items(data, lenient=False)
    return items is None or b"\0" in data or includes_in(items)


# What Git's `check_refname_component` refuses in any refname, and the one extra byte a refspec
# pattern may hold once.
_REFNAME_REFUSED = frozenset(b" ~^:?[\\\x7f") | frozenset(range(0x20))
# Characters that would end a value or start a comment, which this read does not unquote.
_UNQUOTED_ONLY = frozenset(b'"#;\\')
# Git's `git_parse_maybe_bool` words, the integers 0 and 1 and the empty value. Anything else is
# counted as refused: Git dies on it, except that it also takes any other integer, which this
# read leaves unknown on purpose because no Git command writes one.
_BOOLEAN_WORDS = frozenset({b"", b"true", b"false", b"yes", b"no", b"on", b"off", b"0", b"1"})
_OID_LENGTHS = (40, 64)
# The `remote.<name>.*` keys Git reads as booleans when a fetch loads its remotes, measured
# against git 2.56.1 with each key of `git help config` set to `maybe`.
_REMOTE_BOOLEANS = frozenset(
    {b"mirror", b"prune", b"prunetags", b"promisor", b"skipdefaultupdate", b"skipfetchall"}
)


def _refname_clear(name: bytes, *, pattern: bool) -> bool:
    """True when `check_refname_format(name, ALLOW_ONELEVEL [| REFSPEC_PATTERN])` accepts it.

    Anything this cannot place with confidence is refused, never accepted.
    """
    if not name or name == b"@" or name.endswith((b".", b"/")) or b"@{" in name:
        return False
    stars = 0
    for component in name.split(b"/"):
        if not component or component.startswith(b".") or component.endswith(b".lock"):
            return False
        if b".." in component or _REFNAME_REFUSED.intersection(component):
            return False
        stars += component.count(b"*")
    return stars == 0 or (pattern and stars == 1)


def refspec_clear(value: bytes, *, push: bool) -> bool:
    """True when Git's `parse_refspec` accepts `value`; False for anything it might not.

    Git refuses a remote's whole configuration, with a fatal error, when any `fetch` or `push`
    refspec is invalid, so a False here says Git may fetch from nowhere. This follows
    `refspec.c`, with `check_refname_format` for each side. It is stricter than Git on purpose:
    a quote, a comment character and a backslash are not unquoted, a negative push is refused,
    and each counts as not clear.
    """
    if _UNQUOTED_ONLY.intersection(value):
        return False
    if value.startswith(b"^"):
        # A negative refspec is one refname (a pattern may hold a star); Git reads a name of a
        # commit id's length as an id and refuses it.
        name = value[1:]
        return not push and len(name) not in _OID_LENGTHS and _refname_clear(name, pattern=True)
    if value.startswith(b"+"):
        value = value[1:]
    source, colon, destination = value.rpartition(b":")
    if not colon:
        source, destination = destination, b""
    # A pattern has a star on both sides or on neither (a star on the destination alone fails
    # the name check below); only a fetch needs the colon.
    star = b"*" in source
    if star and ((not colon and not push) or (colon and b"*" not in destination)):
        return False
    if not colon:
        # A fetch with no source means HEAD; a push with none is not a refspec.
        return (source == b"" and not push) or _source_clear(source, pattern=star)
    if push:
        # `:` alone is the matching push; a destination is never empty otherwise.
        return (not source and not destination) or (
            (not source or _source_clear(source, pattern=star))
            and _refname_clear(destination, pattern=star)
        )
    # An empty fetch destination means "do not store"; a name must be one.
    return (not source or _source_clear(source, pattern=star)) and (
        not destination or _refname_clear(destination, pattern=star)
    )


def _source_clear(source: bytes, *, pattern: bool) -> bool:
    return source == b"@" or _refname_clear(source, pattern=pattern)


def remote_config_clear(items: tuple[ConfigItem, ...]) -> bool:
    """False when Git might die loading a remote from these items, so it would fetch from none.

    Git validates every remote it reads, not only the one asked for: an invalid `fetch` or `push`
    refspec, a boolean key that is not one, or a key written with no `=` (several of which crash
    Git outright) in any `[remote "<name>"]`, or `remote.pushdefault` with no value, stops
    `git fetch origin` before it starts. A True here is "nothing in these items does that".
    """
    for item in items:
        if item.key is None or item.section != b"remote":
            continue
        if item.value is None:
            return False
        if item.subsection is None:
            continue
        if item.key in {b"fetch", b"push"}:
            if not refspec_clear(item.value, push=item.key == b"push"):
                return False
        elif item.key in _REMOTE_BOOLEANS and item.value.lower() not in _BOOLEAN_WORDS:
            return False
    return True
