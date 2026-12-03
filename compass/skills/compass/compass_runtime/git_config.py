"""A small reading of Git's config grammar, shared by the Plan page's two config readers.

Both `plan/sources.py` (does a config reach another file?) and `io.py` (which `origin` does a
checkout name?) need the same answer to "where does a line, a header and a value begin and end".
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
