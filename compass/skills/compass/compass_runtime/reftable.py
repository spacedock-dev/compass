"""Git's reftable format, read only far enough to learn what `HEAD` names.

A repository made with `git init --ref-format=reftable` keeps its refs, `HEAD` among them, in
binary tables under its Git directory, and leaves `HEAD` itself naming `.invalid`. The Plan page's
branch join needs the one ref, so this reads the tables `tables.list` names, newest first, and
stops at the first that holds a `HEAD` record. It follows Git's own description of the format
(Documentation/technical/reftable.adoc); see
[the reftable decision](../../../../docs/design-plan-tracker-links.md#reading-reftable-2026-12-03).

Bytes only, no file access and no runtime imports: `io.py` reads the files under its guards and
passes them in. Every length and offset is checked against the bytes it points into, every loop
is bounded by them, and anything this read cannot place answers None rather than a guess.
"""

from __future__ import annotations

import itertools
import re
import zlib
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Sequence

# Git compacts its stack geometrically, so a stack of this many tables is not one Git keeps.
MAX_TABLES = 64
_MAGIC = b"REFT"
# Per version: header and footer lengths. Version 2 appends a hash name to the header.
_HEADER = {1: 24, 2: 28}
_FOOTER = {1: 68, 2: 72}
_HASHES = {b"sha1": 20, b"s256": 32}
# Git's ofs-delta varint carries seven bits a byte, so ten bytes cover 64 bits.
_VARINT_BYTES = 10
_UINT64 = (1 << 64) - 1
_HEAD = b"HEAD"
# Git names a table `0x<min>-0x<max>-<random>.ref`. Anything else that could leave the folder,
# such as `..` or a slash, or that Git would not have written, is not a table name.
_TABLE_NAME = re.compile(r"[0-9A-Za-z][0-9A-Za-z._-]{0,254}")


class Head(NamedTuple):
    """What `HEAD` holds: a symbolic ref's full target, or None for an object (detached)."""

    target: bytes | None


class _MalformedError(ValueError):
    """A table this read cannot place with confidence."""


def table_names(listing: bytes) -> tuple[str, ...] | None:
    """The tables a `tables.list` names, oldest first, or None for a name that is not plain.

    Git skips empty lines and reads each other line as a file in the reftable folder.
    """
    names: list[str] = []
    for line in listing.split(b"\n"):
        if not line:
            continue
        try:
            name = line.decode("ascii")
        except UnicodeDecodeError:
            return None
        if not _TABLE_NAME.fullmatch(name) or len(names) >= MAX_TABLES:
            return None
        names.append(name)
    return tuple(names)


def head(tables: Sequence[bytes]) -> Head | None:
    """What `HEAD` holds across a stack of tables, oldest first, or None when this cannot tell.

    The newest table with a `HEAD` record decides, as in Git's merged read. A deletion there, no
    record at all, a stack over the cap, tables out of update-index order or of different hashes,
    or any table this read cannot place, is None.
    """
    if not tables or len(tables) > MAX_TABLES:
        return None
    try:
        parsed = [_Table(data) for data in tables]
        _check_stack(parsed)
        for table in reversed(parsed):
            found = table.head()
            if found is not None:
                return found.value
    except _MalformedError:
        return None
    return None


class _Record(NamedTuple):
    # None for a deletion.
    value: Head | None


def _check_stack(tables: list[_Table]) -> None:
    """Git writes each table above the last one's update index, all with the repository's hash.

    Git itself orders by stack position, so a stack whose update indexes disagree with it is one
    this read does not choose between.
    """
    for older, newer in itertools.pairwise(tables):
        if newer.low <= older.high or newer.hash_len != older.hash_len:
            raise _MalformedError


def _uint(data: bytes, start: int, size: int) -> int:
    if start < 0 or start + size > len(data):
        raise _MalformedError
    return int.from_bytes(data[start : start + size], "big")


def _varint(data: bytes, pos: int, end: int) -> tuple[int, int]:
    """Git's ofs-delta varint at `pos`, never reading at or past `end`."""
    if pos >= end:
        raise _MalformedError
    byte = data[pos]
    value = byte & 0x7F
    pos += 1
    for _ in range(_VARINT_BYTES - 1):
        if not byte & 0x80:
            break
        if pos >= end:
            raise _MalformedError
        byte = data[pos]
        value = ((value + 1) << 7) | (byte & 0x7F)
        pos += 1
    else:
        if byte & 0x80:
            raise _MalformedError
    if value > _UINT64:
        raise _MalformedError
    return value, pos


def _sealed_header(data: bytes) -> tuple[bytes, int]:
    """A table's header and where its footer starts, once the footer vouches for the header.

    The footer repeats the header and seals both with a CRC-32 of everything before the CRC.
    """
    if len(data) < _HEADER[1] or data[:4] != _MAGIC or data[4] not in _HEADER:
        raise _MalformedError
    header_len, footer_len = _HEADER[data[4]], _FOOTER[data[4]]
    if len(data) < header_len + footer_len:
        raise _MalformedError
    footer_start = len(data) - footer_len
    footer = data[footer_start:]
    if footer[:header_len] != data[:header_len]:
        raise _MalformedError
    if zlib.crc32(footer[:-4]) != _uint(footer, footer_len - 4, 4):
        raise _MalformedError
    return data[:header_len], footer_start


def _section_starts(data: bytes, header_len: int, footer_start: int) -> list[int]:
    """Where the ref index, obj blocks, obj index, log blocks and log index start, 0 if absent.

    Git writes them in that order after the ref blocks; every index is an `i` block, obj
    blocks are `o` and log blocks `g`.
    """
    fields = [_uint(data, footer_start + header_len + 8 * index, 8) for index in range(5)]
    # The obj field packs the obj position above a 5-bit abbreviation length.
    fields[1] >>= 5
    starts = [start for start in fields if start]
    if any(start < header_len or start >= footer_start for start in starts):
        raise _MalformedError
    if starts != sorted(set(starts)):
        raise _MalformedError
    for start, kind in zip(fields, b"ioigi", strict=True):
        if start and data[start] != kind:
            raise _MalformedError
    return fields


class _Table:
    """One table's header, footer and section bounds, checked before any record is read."""

    def __init__(self, data: bytes) -> None:
        header, footer_start = _sealed_header(data)
        hash_name = header[24:28] if header[4] == 2 else b"sha1"
        if hash_name not in _HASHES:
            raise _MalformedError
        self.data = data
        self.header_len = len(header)
        self.hash_len = _HASHES[hash_name]
        self.block_size = _uint(header, 5, 3)
        self.low = _uint(header, 8, 8)
        self.high = _uint(header, 16, 8)
        if self.low > self.high:
            raise _MalformedError
        fields = _section_starts(data, self.header_len, footer_start)
        # The ref blocks run from the first block to the first section after them. A
        # multi-level ref index writes its lower levels before the root the footer names.
        self.ref_end = min((start for start in fields if start), default=footer_start)
        self.indexed = bool(fields[0])
        if footer_start > self.header_len and data[self.header_len] == ord("g"):
            # A log-only table, as Git takes one whose first block is a log block: Git writes
            # its footer's log position as 0 or as that block's. It holds no refs.
            if any(fields[:3]) or fields[3] not in {0, self.header_len}:
                raise _MalformedError
            self.ref_end = self.header_len

    def head(self) -> _Record | None:
        """The table's `HEAD` record, or None when the table holds none.

        Refs are sorted, and `HEAD` sorts before every `refs/` name, so a linear scan stops at
        the end of the first block that reaches a name at or past it. Each block it reads is
        checked whole.
        """
        if self.ref_end <= self.header_len:
            # An empty or log-only table.
            return None
        pos = 0
        prior = b""
        while pos < self.ref_end:
            if pos and self.indexed and self.data[pos] == ord("i"):
                return None
            block_end, found, prior, past = self._ref_block(pos, prior)
            if found is not None:
                return found
            if past:
                return None
            pos = self._next_block(pos, block_end)
        return None

    def _next_block(self, pos: int, block_end: int) -> int:
        """Where the block after the one at `pos` begins, past any NUL padding."""
        if not self.block_size:
            return block_end
        aligned = min(pos + self.block_size, self.ref_end)
        if any(self.data[block_end:aligned]):
            raise _MalformedError
        return aligned

    def _ref_block(self, pos: int, prior: bytes) -> tuple[int, _Record | None, bytes, bool]:
        """Read the ref block at `pos`: where it ends, its `HEAD` record, its last name, and
        whether a name in it sorts at or past `HEAD`.
        """
        block_end, records_start, records_end, restarts = self._restart_points(pos)
        found: _Record | None = None
        past = False
        name = b""
        cursor = records_start
        waiting = iter(restarts)
        restart = next(waiting, None)
        while cursor < records_end:
            # Every restart point is a record start, whose name is not prefix compressed.
            if restart is not None and restart < cursor:
                raise _MalformedError
            at_restart = restart == cursor
            if at_restart:
                restart = next(waiting, None)
            name, record, cursor = self._ref_record(cursor, records_end, name, at_restart)
            if name <= prior:
                raise _MalformedError
            prior = name
            if name == _HEAD:
                found = record
            past = past or name >= _HEAD
        if cursor != records_end or restart is not None:
            raise _MalformedError
        return block_end, found, prior, past

    def _restart_points(self, pos: int) -> tuple[int, int, int, list[int]]:
        """A ref block's end, where its records start and end, and its restart points.

        The first block shares its start with the file header, and its length and restart
        offsets count from the start of the file; the first restart point is the first record.
        """
        data = self.data
        start = self.header_len if pos == 0 else pos
        if start + 4 > self.ref_end or data[start] != ord("r"):
            raise _MalformedError
        block_end = pos + _uint(data, start + 1, 3)
        records_start = start + 4
        if block_end > self.ref_end or (self.block_size and block_end - pos > self.block_size):
            raise _MalformedError
        if block_end < records_start + 2:
            raise _MalformedError
        count = _uint(data, block_end - 2, 2)
        records_end = block_end - 2 - 3 * count
        if not count or records_end <= records_start:
            raise _MalformedError
        restarts = [pos + _uint(data, records_end + 3 * index, 3) for index in range(count)]
        if restarts[0] != records_start:
            raise _MalformedError
        if any(later <= earlier for earlier, later in itertools.pairwise(restarts)):
            raise _MalformedError
        return block_end, records_start, records_end, restarts

    def _ref_record(
        self, pos: int, end: int, previous: bytes, restart: bool
    ) -> tuple[bytes, _Record, int]:
        data = self.data
        prefix, pos = _varint(data, pos, end)
        packed, pos = _varint(data, pos, end)
        suffix_len, value_type = packed >> 3, packed & 0x7
        if prefix > len(previous) or (restart and prefix):
            raise _MalformedError
        if pos + suffix_len > end:
            raise _MalformedError
        name = previous[:prefix] + data[pos : pos + suffix_len]
        pos += suffix_len
        delta, pos = _varint(data, pos, end)
        if delta > self.high - self.low:
            raise _MalformedError
        if value_type == 0:
            return name, _Record(None), pos
        if value_type in (1, 2):
            pos += value_type * self.hash_len
            if pos > end:
                raise _MalformedError
            return name, _Record(Head(None)), pos
        if value_type == 3:
            target_len, pos = _varint(data, pos, end)
            if pos + target_len > end:
                raise _MalformedError
            return name, _Record(Head(data[pos : pos + target_len])), pos + target_len
        # Types 4 to 7 are reserved.
        raise _MalformedError
