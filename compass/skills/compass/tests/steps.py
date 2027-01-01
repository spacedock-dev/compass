"""Count the work a call does, so a scaling test need not time it.

A step is one jump or function entry of Python in the calling thread. Only the ratio between
two sizes is compared, because the count itself differs between Python versions. Work done inside
one C call (a regex that backtracks, a `str.find`) is one step whatever it reads, which is why each
area keeps a timed check that runs nightly, and why `Scanned` counts the characters searched.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import unittest
    from collections.abc import Callable

# GitHub sets the event name itself, so the nightly run needs no switch in the workflow.
NIGHTLY = (
    os.environ.get("GITHUB_EVENT_NAME") == "schedule"
    or os.environ.get("COMPASS_TIMED_TESTS") == "1"
)
# A tracer slows Python calls far more than the C they wrap, so a time under one measures the tracer.
TIMED = NIGHTLY and sys.gettrace() is None and "coverage" not in sys.modules

# Twice the input may take this many times the steps. Linear work measures 2.0; the planted
# quadratics measure 2.7 and up at the sizes the tests use (measured 2027-01-02).
GROWTH = 2.5
# Not coverage's id, so the count is the same in a coverage run.
_TOOL = 4


def count(call: Callable[[], object]) -> int:
    """Run `call` and return how many steps of Python it took."""
    monitoring = sys.monitoring
    thread = threading.get_ident()
    taken = 0

    def step(_code: Any, _at: Any, _to: Any = None) -> None:
        nonlocal taken
        if threading.get_ident() == thread:
            taken += 1

    # No line events: each turn of a loop already shows as a jump or a function entry, and counting
    # every line made the counted run 2.5 times as slow.
    kinds = (
        monitoring.events.JUMP,
        monitoring.events.PY_START,
        monitoring.events.PY_RESUME,
    )
    monitoring.use_tool_id(_TOOL, "compass-steps")
    try:
        for kind in kinds:
            monitoring.register_callback(_TOOL, kind, step)
        monitoring.set_events(_TOOL, kinds[0] | kinds[1] | kinds[2])
        call()
    finally:
        monitoring.set_events(_TOOL, monitoring.events.NO_EVENTS)
        for kind in kinds:
            monitoring.register_callback(_TOOL, kind, None)
        monitoring.free_tool_id(_TOOL)
    return taken


class Scanned(str):
    """A text that adds up how far its searches read, for a rescan that stays inside C."""

    __slots__ = ("read",)

    def __init__(self, _text: str) -> None:
        self.read = 0

    def find(self, sub: str, start: Any = 0, end: Any = None) -> int:
        found = super().find(sub, start, end)
        last = len(self) if end is None else end
        self.read += max(0, (last if found < 0 else found + len(sub)) - (start or 0))
        return found


def linear(
    case: unittest.TestCase,
    make: Callable[[int], Any],
    run: Callable[[Any], Any],
    *,
    small: int,
    big: int,
    check: Callable[[Any, Any], None] | None = None,
    seconds: float | None = None,
) -> None:
    """Twice the input takes about twice the work, counted on every run and timed nightly.

    `make` builds the input for a size outside what is measured, and `check` reads the input and
    the answer at every size run. The nightly half runs at `big` because the counts miss work done
    inside one C call, which only shows as time at a size where it dominates.
    """
    counted = []
    for size in (small, 2 * small):
        given = make(size)
        answer: list[Any] = []
        taken = count(lambda: answer.append(run(given)))  # noqa: B023 - called at once
        counted.append(taken + getattr(given, "read", 0))
        if check is not None:
            check(given, answer[0])
    case.assertLess(counted[1], GROWTH * counted[0], f"steps at {small} and {2 * small}: {counted}")
    if not TIMED:
        return
    elapsed = []
    for size in (big, 2 * big):
        given = make(size)
        started = time.process_time()
        shown = run(given)
        elapsed.append(time.process_time() - started)
        if check is not None:
            check(given, shown)
    case.assertLess(elapsed[1], 3 * elapsed[0] + 0.1, elapsed)
    if seconds is not None:
        case.assertLess(elapsed[1], seconds)


def repeat(unit: str, lead: str = "", tail: str = "") -> Callable[[int], str]:
    """A maker of about `size` characters of `unit`, bound here so a loop can call it."""
    return lambda size: lead + unit * (size // len(unit)) + tail


def sample(every: int, few: int) -> int:
    """How many cases a randomized comparison runs: `few` on each change, `every` one nightly."""
    return every if NIGHTLY else few
