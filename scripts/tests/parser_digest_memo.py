"""The two parser digests, computed once per state of the sources they read.

`mark_abstention.parser_digest()` and `codex_case_sources.parser_digest()` parse runtime modules
into an AST dump: 0.3 s and 0.5 s a call. Freezing, marking and scoring call them for every case,
and in the modules that install this they were most of the time. Counted serially on 2026-12-17:
333 s of the 389 s that eight marker, Codex and levels modules took went to production digest
calls. Those tests exercise what a stamp gates, not how the stamp is computed; the digests' own
tests call the real functions with nothing installed.

The memo calls the real function whenever the sources could give a different answer: its key is
the bytes of every Python file under the marker's `_SKILL/compass_runtime`, both scripts' own bytes,
and the globals that choose the files. A named file outside that walk bypasses the memo. A test that
edits a runtime copy, points `_SKILL` elsewhere or narrows `_PARSER_FILES` gets a fresh digest. A
test that patches `parser_digest` itself gets its patch, which wins while it is active.

Do not install it where a test traces the reads a digest makes (`codex_parser_stamp`): a cached
answer reads nothing.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import codex_case_sources as sources
import mark_abstention as marker

if TYPE_CHECKING:
    from collections.abc import Callable

_REAL = {marker: marker.parser_digest, sources: sources.parser_digest}
_ANSWERS: dict[tuple[str, str], str] = {}
_patches: list[Any] = []


def _sources_key() -> str | None:
    # A substituted marker can point the Codex digest at a separate tree.
    if vars(sources)["marker"] is not marker:
        return None
    digest = hashlib.sha256()
    runtime = Path(marker._SKILL, "compass_runtime")
    digest.update(repr((str(runtime), tuple(marker._PARSER_FILES))).encode())
    digest.update(repr(sorted(vars(sources)["COMPATIBLE_PARSER_STAMPS"].items())).encode())
    paths: set[Path] = set()

    # rglob skips linked directories. The parser opens named files through them.
    def unreadable(error: OSError) -> None:
        raise error

    for directory, _, files in runtime.walk(on_error=unreadable):
        for name in files:
            path = directory / name
            if path.is_symlink():
                return None
            if name.endswith(".py"):
                paths.add(path)
    if any(runtime / name not in paths for name in marker._PARSER_FILES):
        return None
    paths.update((Path(sources.__file__), Path(marker.__file__)))
    for path in sorted(paths):
        digest.update(str(path).encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


def _memo(name: str, real: Callable[[], str]) -> Callable[[], str]:

    def parser_digest() -> str:
        try:
            state = _sources_key()
        except OSError:
            return real()
        if state is None:
            return real()
        key = (name, state)
        if key not in _ANSWERS:
            _ANSWERS[key] = real()
        return _ANSWERS[key]

    return parser_digest


def install() -> None:
    """Replace both digests with their memo until `uninstall`; for setUpModule."""
    for module, real in _REAL.items():
        patch = mock.patch.object(module, "parser_digest", _memo(module.__name__, real))
        patch.start()
        _patches.append(patch)


def uninstall() -> None:
    """Put the real digests back; for tearDownModule."""
    while _patches:
        _patches.pop().stop()
