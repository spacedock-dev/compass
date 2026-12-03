"""Git's reftable format, read only far enough to learn what `HEAD` and a branch hold.

A repository made with `git init --ref-format=reftable` keeps its refs, `HEAD` among them, in
binary tables under its Git directory, and leaves `HEAD` itself naming `.invalid`. The Plan page's
branch join needs the one ref, so this looks `HEAD` up in every table `tables.list` names, reading
each as far as Git's own lookup reads it and one block further, and the newest table that holds a
`HEAD` record decides. It follows Git's description of the format
(Documentation/technical/reftable.adoc) and, where that is silent, Git's lookup in `reftable/`; see
[the reftable decision](../../../../docs/design-plan-tracker-links.md#reading-reftable-2026-12-03).

Bytes only, no file access and no runtime imports: `io.py` reads the files under its guards and
passes them in. Every length and offset is checked against the bytes it points into, every loop
is bounded by them, and anything this read cannot place answers None rather than a guess.
"""

from __future__ import annotations

import bisect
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
_REF, _INDEX = ord("r"), ord("i")
# The block types Git knows: a ref, log, obj or index block. Git refuses a table where it
# expects a block and finds another byte.
_BLOCK_TYPES = frozenset(b"rgoi")
# Work one read of a stack may do, counted as the bytes of every name it builds plus a flat
# charge per record. Prefix compression lets each record rebuild a name as long as the one
# before it, so a hostile 4 MB table could otherwise build terabytes of names; and a record of a
# few bytes still costs a microsecond or so. Reading `HEAD` from tables Git wrote takes a few
# blocks: about a hundred kilobytes, or a whole table only when its block size spans the table.
_WORK_BUDGET = 16 * 1024 * 1024
_RECORD_COST = 128
# Git names a table `0x<min>-0x<max>-<random>.ref`. Anything else that could leave the folder,
# such as `..` or a slash, or that Git would not have written, is not a table name.
_TABLE_NAME = re.compile(r"[0-9A-Za-z][0-9A-Za-z._-]{0,254}")


class Head(NamedTuple):
    """What a ref holds: a symbolic ref's full target, or None for an object (detached)."""

    target: bytes | None


class Ref(NamedTuple):
    """A named ref across a stack: whether any table gives it a value, and that value."""

    exists: bool
    # A symbolic ref's full target, None for an object or for a ref nothing holds.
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


def head(tables: Sequence[bytes], hash_len: int) -> Head | None:
    """What `HEAD` holds across a stack of tables, oldest first, or None when this cannot tell.

    `hash_len` is the repository's object name length (20 for SHA-1, 32 for SHA-256): Git
    refuses a table of another hash. Git's merged read looks `HEAD` up in every table and fails
    if any of them fails, and its newest record wins. So every table is read, and a deletion
    there, no record at all, a stack over the cap, tables out of update-index order or of another
    hash, or any table this read cannot place, is None.
    """
    stack = Stack.read(tables, hash_len)
    return None if stack is None else stack.head()


def ref(tables: Sequence[bytes], hash_len: int, name: bytes) -> Ref | None:
    """What the ref `name` holds across a stack, or None when this cannot tell (`Stack.ref`)."""
    stack = Stack.read(tables, hash_len)
    return None if stack is None else stack.ref(name)


class Stack:
    """A stack of tables, oldest first, read for as many lookups as its reader makes.

    Each lookup reads every table as Git's own lookup reads it, and the newest record wins. A
    table's ref blocks are read in order, once: a later lookup starts where the earlier ones
    stopped, and for a block they already read, reads that one block again for its record. So a
    chain of symbolic branches, or several checkouts of one repository, scan the blocks once.
    Reading on through the blocks spends one work budget for the stack; what a lookup reads
    again, and the ref index it checks, spend one budget of its own.
    """

    def __init__(self, tables: list[_Table]) -> None:
        self._scans = [_Scan(table) for table in tables]
        self._budget = _Budget()

    @classmethod
    def read(cls, tables: Sequence[bytes], hash_len: int) -> Stack | None:
        """The stack of `tables`, or None for one this read cannot place (see `head`)."""
        if not tables or len(tables) > MAX_TABLES:
            return None
        try:
            parsed = [_Table(data) for data in tables]
            _check_stack(parsed, hash_len)
        except _MalformedError:
            return None
        return cls(parsed)

    def head(self) -> Head | None:
        """What `HEAD` holds, or None for a deletion, no record, or a table this cannot place."""
        found = self._newest(_HEAD)
        return None if found is None else found.value

    def ref(self, name: bytes) -> Ref | None:
        """What the ref `name` holds, or None when this cannot tell.

        A ref no table holds, or whose newest record is a deletion, does not exist, which is an
        answer; a table this read cannot place is None. A name that sorts past every ref of a
        table with a ref index runs off that index, and Git reports that table as not holding
        it, as this read does.
        """
        found = self._newest(name)
        if found is None:
            return None
        if found.value is None:
            return Ref(False, None)
        return Ref(True, found.value.target)

    def _newest(self, want: bytes) -> _Record | None:
        """The newest table's record for `want` (a deletion is a record of None), None if unread."""
        lookup = _Budget()
        try:
            records = [scan.find(want, self._budget, lookup) for scan in self._scans]
        except _MalformedError:
            return None
        for found in reversed(records):
            if found is not None:
                return found
        return _NO_RECORD


class _Record(NamedTuple):
    # None for a deletion.
    value: Head | None


# No table holds the name. `head` reads that as None, as it does a deletion.
_NO_RECORD = _Record(None)


class _Budget:
    """The work left for one read of a stack; past it, the stack is one this read cannot place."""

    def __init__(self) -> None:
        self.left = _WORK_BUDGET

    def spend(self, name: bytes) -> None:
        self.left -= len(name) + _RECORD_COST
        if self.left < 0:
            raise _MalformedError


def _check_stack(tables: list[_Table], hash_len: int) -> None:
    """Git writes each table above the last one's update index, all with the repository's hash.

    Git itself orders by stack position, so a stack whose update indexes disagree with it is one
    this read does not choose between.
    """
    if any(table.hash_len != hash_len for table in tables):
        raise _MalformedError
    for older, newer in itertools.pairwise(tables):
        if newer.low <= older.high:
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
    # The obj field packs the obj position above a 5-bit abbreviation length, which Git
    # refuses as 0 when there are obj blocks.
    if fields[1] >> 5 and not fields[1] & 0x1F:
        raise _MalformedError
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


class _Block(NamedTuple):
    end: int
    # The block's record for the name wanted, if it holds one.
    found: _Record | None
    # The block's last name.
    last: bytes
    # Whether a name in the block sorts at or past the name wanted.
    reached: bool


class _Scan:
    """How far one table's ref blocks have been read: where each block starts, its last name."""

    def __init__(self, table: _Table) -> None:
        self.table = table
        self.starts: list[int] = []
        self.lasts: list[bytes] = []
        # Where the next block to read starts; None once the ref blocks end.
        self.next: int | None = 0 if table.ref_end > table.header_len else None
        # A block that could not be read stops every later read past it.
        self.stuck = False

    def find(self, want: bytes, shared: _Budget, lookup: _Budget) -> _Record | None:
        """The table's record for `want`, or None when the table holds none.

        Refs are sorted (`HEAD` before every `refs/` name), so the scan reads the ref blocks in
        order up to the first block that reaches a name at or past `want`, and then the block
        after it: Git's lookup peeks at that block's first name, and reads on into it for the
        record after `want`. A table with a ref index must send Git's lookup to the same
        block, or run off the index when no block reaches `want`. Each block read is checked
        whole.
        """
        table = self.table
        if self.next is None and not self.starts:
            # An empty or log-only table: Git reads no refs from it.
            return None
        index = bisect.bisect_left(self.lasts, want)
        if index < len(self.lasts):
            prior = self.lasts[index - 1] if index else b""
            found = table.ref_block(self.starts[index], prior, want, lookup).found
        else:
            while True:
                if self.next is None:
                    if table.index_root and table.index_seek(want, lookup) is not None:
                        # Every name sorts before `want`, so Git's indexed lookup runs off the
                        # top of the index and reports the table does not hold it. An index
                        # that sends it to a block disagrees with the blocks.
                        raise _MalformedError
                    return None
                block = self._read_on(want, shared)
                if block.reached:
                    found = block.found
                    break
            index = len(self.lasts) - 1
        if index + 1 == len(self.lasts) and self.next is not None:
            self._read_on(want, shared)
        if table.index_root and table.index_seek(want, lookup) != self.starts[index]:
            raise _MalformedError
        return found

    def _read_on(self, want: bytes, budget: _Budget) -> _Block:
        """Read the next ref block, whose names must all sort after the last block's."""
        pos = self.next
        if self.stuck or pos is None:
            raise _MalformedError
        try:
            block = self.table.ref_block(pos, self.lasts[-1] if self.lasts else b"", want, budget)
            following = self.table.next_block(pos, block.end, _REF)
        except _MalformedError:
            self.stuck = True
            raise
        self.starts.append(pos)
        self.lasts.append(block.last)
        self.next = following
        return block


class _Table:
    """One table's header, footer and section bounds, checked before any record is read."""

    def __init__(self, data: bytes) -> None:
        header, footer_start = _sealed_header(data)
        hash_name = header[24:28] if header[4] == 2 else b"sha1"
        if hash_name not in _HASHES:
            raise _MalformedError
        self.data = data
        self.header_len = len(header)
        self.footer_start = footer_start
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
        self.index_root = fields[0]
        self.index_end = min((start for start in fields[1:] if start), default=footer_start)
        if footer_start > self.header_len and data[self.header_len] == ord("g"):
            # A log-only table, as Git takes one whose first block is a log block: Git writes
            # its footer's log position as 0 or as that block's. It holds no refs.
            if any(fields[:3]) or fields[3] not in {0, self.header_len}:
                raise _MalformedError
            self.ref_end = self.header_len

    def next_block(self, pos: int, block_end: int, kind: int) -> int | None:
        """Where Git reads the block after the one at `pos`, or None where its `kind` ends.

        Git steps a whole block size from a padded block's start, or to the block's end when
        the table is unaligned or a non-NUL byte follows the block. The NUL padding must be all
        NUL here. Past the last block, or at a block of another type, the section ends; a byte
        that is no block type is a table Git refuses.
        """
        data = self.data
        following = block_end
        if self.block_size and block_end < pos + self.block_size and not data[block_end]:
            following = pos + self.block_size
            if any(data[block_end : min(following, self.footer_start)]):
                raise _MalformedError
        if following >= self.footer_start:
            return None
        if data[following] not in _BLOCK_TYPES:
            raise _MalformedError
        if data[following] != kind:
            return None
        return following

    def index_seek(self, want: bytes, budget: _Budget) -> int | None:
        """The ref block Git's indexed lookup for `want` lands in, reading each index block whole.

        Git scans the top level from the root the footer names, moving on while the next index
        block's first key is at or before `want`; then, level by level, takes the first record
        whose key (the last name in the block it points to) is at or past `want`, until that
        record points to a ref block. A name past every key of the last top-level block runs off
        the index, which Git reports as a table that does not hold it: None. Each level sits
        before the one above it, so a pointer that does not go back is a table this read cannot
        place.
        """
        pos = self.index_root
        end, records = self._index_block(pos, budget)
        last_top = False
        while True:
            following = self.next_block(pos, end, _INDEX)
            if following is None:
                last_top = True
                break
            following_end, following_records = self._index_block(following, budget)
            if following_records[0][0] > want:
                break
            pos, end, records = following, following_end, following_records
        top = True
        while True:
            target = next((offset for key, offset in records if key >= want), None)
            if target is None and top and last_top:
                return None
            top = False
            if target is None or target >= pos:
                raise _MalformedError
            kind = self.data[self.header_len if target == 0 else target]
            if kind == _REF:
                return target
            # Any other block is no index block, which `_index_block` refuses.
            pos = target
            _, records = self._index_block(pos, budget)

    def _index_block(self, pos: int, budget: _Budget) -> tuple[int, list[tuple[bytes, int]]]:
        """An index block read whole: its end and its records, each a last name and an offset."""
        data = self.data
        block_end, cursor, records_end, restarts = self._restart_points(pos, _INDEX, self.index_end)
        waiting = iter(restarts)
        restart = next(waiting, None)
        name = b""
        records: list[tuple[bytes, int]] = []
        while cursor < records_end:
            if restart is not None and restart < cursor:
                raise _MalformedError
            at_restart = restart == cursor
            if at_restart:
                restart = next(waiting, None)
            prefix, cursor = _varint(data, cursor, records_end)
            packed, cursor = _varint(data, cursor, records_end)
            suffix_len = packed >> 3
            if packed & 0x7 or prefix > len(name) or (at_restart and prefix):
                raise _MalformedError
            if cursor + suffix_len > records_end:
                raise _MalformedError
            key = name[:prefix] + data[cursor : cursor + suffix_len]
            budget.spend(key)
            if key <= name:
                raise _MalformedError
            name = key
            cursor += suffix_len
            offset, cursor = _varint(data, cursor, records_end)
            records.append((key, offset))
        if cursor != records_end or restart is not None:
            raise _MalformedError
        return block_end, records

    def ref_block(self, pos: int, prior: bytes, want: bytes, budget: _Budget) -> _Block:
        """Read the ref block at `pos`, whose names must all sort after `prior`."""
        block_end, cursor, records_end, restarts = self._restart_points(pos, _REF, self.ref_end)
        found: _Record | None = None
        reached = False
        name = b""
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
            budget.spend(name)
            if name <= prior:
                raise _MalformedError
            prior = name
            if name == want:
                found = record
            reached = reached or name >= want
        if cursor != records_end or restart is not None:
            raise _MalformedError
        return _Block(block_end, found, prior, reached)

    def _restart_points(self, pos: int, kind: int, bound: int) -> tuple[int, int, int, list[int]]:
        """A block's end, where its records start and end, and its restart points.

        The first block shares its start with the file header, and its length and restart
        offsets count from the start of the file; the first restart point is the first record.
        """
        data = self.data
        start = self.header_len if pos == 0 else pos
        if start + 4 > bound or data[start] != kind:
            raise _MalformedError
        block_end = pos + _uint(data, start + 1, 3)
        records_start = start + 4
        if block_end > bound or (self.block_size and block_end - pos > self.block_size):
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
