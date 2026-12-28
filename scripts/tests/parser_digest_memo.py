"""Memoize only the AST rendering used by the two study parsers in tests.

On 2026-12-17, computing parser stamps took 333 of the 389 seconds in eight study
modules. Keying a whole stamp by walking the tree first meant a file replaced
before parsing could leave the replacement's stamp under the original bytes.
The real parsers still select and read their files on every call.

Do not install where a test counts parses (codex_parser_stamp).
"""

from __future__ import annotations

import sys
from functools import lru_cache
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import mark_abstention as marker

# Room for every stamped file twice (the two parsers pass different arguments) and fixture edits.
# Below that they read in one order each and evict every entry before its next use.
cached_ast = lru_cache(maxsize=256)(marker.parser_ast)
_patch = mock.patch.object(marker, "parser_ast", cached_ast)


def install() -> None:
    """Share the cache between the two parsers until tearDownModule."""
    _patch.start()


def uninstall() -> None:
    """Restore uncached parsing."""
    _patch.stop()
