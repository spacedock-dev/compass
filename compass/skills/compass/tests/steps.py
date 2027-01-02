"""Count the work a call does, so a scaling test need not time it.

A step is one jump or function entry of Python in the calling thread. Only the ratio between
two sizes is compared, because the count itself differs between Python versions. Work done inside
C (a regex that backtracks, a `str.find`, a slice or other copy) is not counted at all, which is
why each area keeps a timed check that runs nightly. Where a search is what would grow, `Scanned`
and `watching` add up how far it was asked to look.
"""

from __future__ import annotations

import contextlib
import os
import re
import sys
import threading
import time
import types
from typing import TYPE_CHECKING, Any
from unittest import mock

if TYPE_CHECKING:
    import unittest
    from collections.abc import Callable, Iterator, Sequence

# GitHub sets the event name itself, so the nightly run needs no switch in the workflow.
NIGHTLY = (
    os.environ.get("GITHUB_EVENT_NAME") == "schedule"
    or os.environ.get("COMPASS_TIMED_TESTS") == "1"
)
# A tracer slows Python calls far more than the C they wrap, so a time under one measures the tracer.
TIMED = NIGHTLY and sys.gettrace() is None and "coverage" not in sys.modules

# Twice the input may take this many times the steps. The highest of 180 linear cases measured
# 2.03 on Python 3.12 and 3.15 (2027-01-02), so a quadratic part a ninth of the linear one shows.
GROWTH = 2.2
# For a case whose count does not grow with the input, where 2.2 leaves a quadratic room to hide.
FLAT = 1.5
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
    """A text that adds up how far its searches read, for a rescan that stays inside C.

    Only `find` is counted, from a start of None or zero upwards: the positions the callers use.
    A negative start or end is not turned into an index and gives a wrong count.
    """

    __slots__ = ("read",)

    def __init__(self, _text: str) -> None:
        self.read = 0

    def find(self, sub: str, start: Any = 0, end: Any = None) -> int:
        found = super().find(sub, start, end)
        last = len(self) if end is None else end
        self.read += max(0, (last if found < 0 else found + len(sub)) - (start or 0))
        return found


class _Watched:
    """A compiled pattern that adds up how far each search was asked to look."""

    def __init__(
        self, real: re.Pattern[str], reach: list[int], quick: Sequence[re.Pattern[str]]
    ) -> None:
        self._real = real
        self._reach = reach
        self._quick = real in quick

    def __getattr__(self, name: str) -> Any:
        method = getattr(self._real, name)
        if name in ("sub", "subn"):

            def replaced(repl: Any, text: str, *args: Any, **kwargs: Any) -> Any:
                self._reach[0] += len(text)
                return method(repl, text, *args, **kwargs)

            return replaced
        if name not in ("search", "match", "fullmatch", "finditer", "findall", "split"):
            return method

        def looked(text: str, *args: int) -> Any:
            found = method(text, *args)
            start = args[0] if args and name != "split" else 0
            end = args[1] if len(args) > 1 and name != "split" else len(text)
            # A match says where it stopped. A miss, or an iterator, may read to the end.
            if name in ("search", "match", "fullmatch") and found is not None:
                end = found.end()
            elif self._quick and name in ("match", "fullmatch"):
                end = start
            self._reach[0] += max(0, min(end, len(text)) - start)
            return found

        return looked


@contextlib.contextmanager
def watching(
    modules: Sequence[types.ModuleType], quick: Sequence[re.Pattern[str]] = ()
) -> Iterator[list[int]]:
    """Add up how far every pattern `modules` searches with is asked to look.

    That covers their module-level patterns, tuples of them, and any pattern they compile while
    watched. A default argument bound to a pattern before this is not covered. An anchored match
    that fails is charged to the end of the text, because the regex engine does not say how far
    it got; `quick` names the patterns read and known to give up within a few characters.
    """
    reach = [0]

    def wrap(value: Any) -> Any:
        if isinstance(value, re.Pattern):
            return _Watched(value, reach, quick)
        return tuple(map(wrap, value)) if isinstance(value, tuple) else value

    proxy = types.SimpleNamespace(**vars(re))
    proxy.compile = lambda *args: wrap(re.compile(*args))
    for name in ("search", "match", "fullmatch", "finditer", "findall", "split"):
        setattr(
            proxy,
            name,
            lambda pattern, text, flags=0, name=name: getattr(
                wrap(re.compile(pattern, flags)), name
            )(text),
        )
    with contextlib.ExitStack() as patched:
        for module in modules:
            for name, value in list(vars(module).items()):
                if value is re:
                    patched.enter_context(mock.patch.object(module, name, proxy))
                elif isinstance(value, re.Pattern) or (
                    type(value) is tuple and any(isinstance(item, re.Pattern) for item in value)
                ):
                    patched.enter_context(mock.patch.object(module, name, wrap(value)))
        yield reach


def linear(  # noqa: PLR0913 - each argument is one setting of one check
    case: unittest.TestCase,
    make: Callable[[int], Any],
    run: Callable[[Any], Any],
    *,
    small: int,
    big: int | None = None,
    once: int | None = None,
    check: Callable[[Any, Any], None] | None = None,
    seconds: float | None = None,
    growth: float = GROWTH,
    watch: Sequence[types.ModuleType] = (),
    quick: Sequence[re.Pattern[str]] = (),
) -> None:
    """Twice the input takes about twice the work, counted on every run and timed nightly.

    `make` builds the input for a size outside what is measured, and `check` reads the input and
    the answer at every size run. The nightly half runs at `big` because the counts miss work done
    inside C, which only shows as time at a size where it dominates. `once` is a size read one time on
    every run and only checked, for a mask that long text alone can lose. `watch` names modules
    whose searches must not be asked to look much further than `growth` times as far.
    """
    # First-use work (a pattern built and cached) would swell the smaller count and hide growth.
    # A third size, because the runtime caches answers by input: a warmed input counts as free.
    run(make(3 * small))
    counted, looked = [], []
    for size in (small, 2 * small):
        given = make(size)
        answer: list[Any] = []
        # One run for both figures: a second run of the same input is answered from a cache.
        with watching(watch, quick) as reach:
            taken = count(lambda: answer.append(run(given)))  # noqa: B023 - called at once
        counted.append(taken + getattr(given, "read", 0))
        looked.append(reach[0])
        if check is not None:
            check(given, answer[0])
    case.assertLess(counted[1], growth * counted[0], f"steps at {small} and {2 * small}: {counted}")
    # Never `FLAT`: a search distance grows with the input even where the steps do not. The slack
    # lets a handful of searches over a tiny input through.
    case.assertLess(looked[1], GROWTH * looked[0] + 1_000, f"searched: {looked}")
    if once is not None and check is not None and not (TIMED and once == big):
        given = make(once)
        check(given, run(given))
    if not TIMED or big is None:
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
