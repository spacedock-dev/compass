"""Output tails after command echo removal."""

from __future__ import annotations

from .flags import _additional_matches
from .patterns import _SECRET_MARKER
from .recognition import Redactions
from .recognizers import _API_HEADER, _CLOUD_FIELD, _KEY_CONTINUATION, _OPAQUE_ARGUMENT
from .spans import (
    _mask_intervals,
    _secret_span,
    _SecretSpan,
    _withhold_markup,
    _write_marked,
)


def _wrapped_key(text: str) -> bool:
    # Both passes share the header recognizers. A single long scalar
    # already shrank in the earlier output and must keep its public label.
    return any(
        _KEY_CONTINUATION.match(text, header.end()) or _OPAQUE_ARGUMENT.match(text, header.end())
        for header in _API_HEADER.finditer(text)
    ) or any(_KEY_CONTINUATION.match(text, field.end()) for field in _CLOUD_FIELD.finditer(text))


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
    if (
        tail_limit is not None
        and len(text) > tail_limit
        and len(shown) < len(text)
        and (old != scrubbed or _wrapped_key(text) or (text != scrubbed and _wrapped_key(scrubbed)))
    ):
        # Both scans can shorten a wrapped header. Keep the source
        # boundary even when the two renderings agree.
        cut = _secret_span(0, len(text) - tail_limit, _SECRET_MARKER)
        if prior == shown and text == scrubbed:
            return _write_marked(text, [cut, *results.read(text).bodies(expanded=expanded)])
        shown = _write_marked(text, [cut, *_mask_intervals(text, shown)])
    if prior == shown:
        return shown
    # Shortening a later value can pull previously clipped text into
    # the output. Treat the old cut as another withheld source interval.
    if tail_limit is not None and len(prior) > tail_limit:
        prior = _SECRET_MARKER + prior[-tail_limit:]
    if prior == text:
        return shown
    if prior == _SECRET_MARKER or shown == text:
        return prior
    return _write_marked(text, _mask_intervals(text, prior) + _mask_intervals(text, shown))


def _output(text: str, scrubbed: str, results: Redactions, expanded: bool) -> str:
    if _withhold_markup(text) or _withhold_markup(scrubbed):
        return _SECRET_MARKER

    def bodies(source: str) -> list[_SecretSpan]:
        result = results.read(source)
        if results.prior and expanded:
            return [*result.bodies(expanded=False), *_additional_matches(source, pasted=False)]
        return result.bodies(expanded=expanded)

    shown = _write_marked(scrubbed, bodies(scrubbed))
    if text == scrubbed:
        return shown
    found = bodies(text)
    if not found or shown == _SECRET_MARKER:
        return shown
    return _write_marked(text, [*found, *_mask_intervals(text, shown)])
