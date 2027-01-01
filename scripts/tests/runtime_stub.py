"""A fixed runtime source digest, for study tests that bind it and never pin its value.

The real one hashes every runtime module, so a test that computes it depends on files no import
reaches, and `--study false` would leave it out of changes that can fail it. One test computes it
over the real tree and runs on every change:
`test_score_abstention.TheProtocolDigestHashesEveryFileTheSecurityTextLivesIn`.
"""

from __future__ import annotations

import unittest
from typing import TYPE_CHECKING
from unittest import mock

import analyze_campaign

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any


def stub_runtime_digest(add_cleanup: Callable[..., Any] = unittest.addModuleCleanup) -> None:
    patch = mock.patch.object(analyze_campaign, "runtime_source_digest", return_value="e" * 64)
    patch.start()
    add_cleanup(patch.stop)
