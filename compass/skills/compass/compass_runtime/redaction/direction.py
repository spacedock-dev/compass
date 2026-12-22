"""Projection of direction review masks across row cleanups."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .output import redact_output
from .rows import safe_text
from .spans import (
    _marked_view,
    _mask_intervals,
    _write_marked,
)

if TYPE_CHECKING:
    from .recognition import Redactions


def _direction_paths(prior: str, old: str, rendered: str, results: Redactions) -> str:
    shown = _direction_masks(prior, rendered, results) if prior != rendered else prior
    if old == rendered and not results.read(prior).earlier and not results.read(old).earlier:
        return shown
    previous = _direction_masks(prior, old, results.earlier) if prior != old else prior
    if previous == shown:
        return shown
    # An intervening tag can disappear before the row sees the flag.
    # Finish both earlier row passes while their evidence still exists.
    for _ in range(2):
        previous = " ".join(
            safe_text(
                previous, 2 * len(previous) + 64, expanded=False, results=results.earlier
            ).split()
        )
    if previous in (prior, shown):
        return shown
    if shown == prior:
        return previous
    return _write_marked(prior, _mask_intervals(prior, previous) + _mask_intervals(prior, shown))


def _direction_masks(prior: str, rendered: str, results: Redactions) -> str:
    # A mapped operand may swallow a header before direction_review
    # collapses the lines. Its first cleanup can itself reveal another
    # value, so project both cleanups onto the earlier collapsed text.
    initial = results.read(prior).core.copy()
    once, project, _ = _marked_view(prior, initial)
    if once != prior:
        initial.extend(project(results.read(once).core))
    shown = redact_output(prior, rendered, expanded=False, results=results)
    return _write_marked(prior, initial + _mask_intervals(prior, shown)) if initial else shown
