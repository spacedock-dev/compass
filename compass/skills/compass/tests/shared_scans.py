"""Scan a text once while several surfaces render it.

Every surface reads the whole text again with the same few functions, which is most of the time a
long message takes. Inside `shared_scans()` a repeated call with the same arguments gets the first
answer, so each surface still runs all of its own code on the whole text.

Never use it around a check that counts or times work: it hides exactly the repeats such a check
is there to find.
"""

from __future__ import annotations

import contextlib
import copy
import importlib
import pkgutil
from typing import TYPE_CHECKING, Any

from compass_runtime import redaction
from compass_runtime.redaction import recognition, view

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

# Each one reads its arguments and nothing else, apart from the settings beside it in its module.
# `_withhold_markup` and `_markup_spans` cost as much and stay out: the first decides whether a
# surface hides the whole message, so each surface has to reach that decision itself.
_SCANS: tuple[Callable[..., Any], ...] = (
    recognition._redaction_spans,
    recognition._long_markup_matches,
    view._cue_view,
)
# Every name the package's modules call them by.
_PLACES = [
    (module, name, value)
    for module in (
        importlib.import_module(f"{redaction.__name__}.{found.name}")
        for found in pkgutil.iter_modules(redaction.__path__)
    )
    for name, value in vars(module).items()
    if callable(value) and value in _SCANS
]


def _own(answer: Any) -> Any:
    """A copy for one caller, because callers add to a list and a view remembers where it read."""
    if isinstance(answer, list):
        return answer.copy()
    if isinstance(answer, view._CueView):
        mine = copy.copy(answer)
        mine.layers = [copy.copy(layer) for layer in answer.layers]
        mine.removed = answer.removed[:]
        mine.tails = {}
        return mine
    return answer


def _once(scan: Callable[..., Any]) -> Callable[..., Any]:
    answers: dict[Any, Any] = {}

    def read(text: str, **options: Any) -> Any:
        # A caller that maps offsets itself can answer differently for the same text.
        if options.get("source_slice") is not None:
            return scan(text, **options)
        key = (text, *sorted(options.items()))
        if key not in answers:
            answers[key] = scan(text, **options)
        return _own(answers[key])

    return read


@contextlib.contextmanager
def shared_scans() -> Iterator[None]:
    """Share the scans until the block ends. A scan a test has already replaced is left alone."""
    shared = {scan: _once(scan) for scan in _SCANS}
    places = [place for place in _PLACES if getattr(place[0], place[1]) is place[2]]
    for module, name, scan in places:
        setattr(module, name, shared[scan])
    try:
        yield
    finally:
        for module, name, scan in places:
            setattr(module, name, scan)
