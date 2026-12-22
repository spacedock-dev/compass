"""Output tails after command echo removal."""

from __future__ import annotations

from .patterns import _SECRET_MARKER
from .recognition import Redactions
from .spans import (
    _marked_view,
    _mask_intervals,
    _secret_span,
    _withhold_markup,
    _write_marked,
)


def redact_output(
    text: str,
    scrubbed: str,
    *,
    expanded: bool = True,
    results: Redactions | None = None,
    earlier: str | None = None,
    tail_limit: int | None = None,
) -> str:
    """An echo can itself be the only label for another value."""
    results = results or Redactions()
    shown = _output(text, scrubbed, results, expanded)
    old = scrubbed if earlier is None else earlier
    if shown == _SECRET_MARKER or (text == scrubbed == old and tail_limit is None):
        return shown
    prior = _output(text, old, results.earlier, expanded)
    if prior == shown:
        return shown
    if text == scrubbed == old and tail_limit is not None:
        return _source_tail(text, results, expanded, shown, prior, tail_limit)
    # Shortening a later value can pull previously clipped text into
    # the output. Treat the old cut as another withheld source interval.
    if tail_limit is not None and len(prior) > tail_limit:
        prior = _SECRET_MARKER + prior[-tail_limit:]
    if prior == text:
        return shown
    if prior == _SECRET_MARKER or shown == text:
        return prior
    return _write_marked(text, _mask_intervals(text, prior) + _mask_intervals(text, shown))


def _source_tail(
    text: str, results: Redactions, expanded: bool, shown: str, prior: str, tail_limit: int
) -> str:
    current = results.read(text)
    previous = results.earlier.read(text).bodies(expanded=expanded)
    # Keep the command pass's refusal when its edits cannot be
    # projected. An independent assignment must not undo that refusal.
    if current.commands:
        command = _write_marked(text, previous + current.commands)
        if command != prior:
            clipped = _SECRET_MARKER + prior[-tail_limit:] if len(prior) > tail_limit else prior
            if clipped != text:
                return _write_marked(
                    text,
                    current.bodies(expanded=expanded)
                    + _mask_intervals(text, clipped)
                    + _mask_intervals(text, command),
                )
    if len(prior) <= tail_limit:
        return shown
    # A formatted label can differ from its source. Recover the cut
    # from the actual rendering, including any partial replacement.
    _, _, interval = _marked_view(text, previous)
    _, cut = interval(0, len(prior) - tail_limit)
    return _write_marked(
        text, [_secret_span(0, cut, _SECRET_MARKER), *current.bodies(expanded=expanded)]
    )


def _output(text: str, scrubbed: str, results: Redactions, expanded: bool) -> str:
    if _withhold_markup(text) or _withhold_markup(scrubbed):
        return _SECRET_MARKER
    shown = _write_marked(scrubbed, results.read(scrubbed).bodies(expanded=expanded))
    if text == scrubbed:
        return shown
    found = results.read(text).bodies(expanded=expanded)
    if not found or shown == _SECRET_MARKER:
        return shown
    return _write_marked(text, [*found, *_mask_intervals(text, shown)])
