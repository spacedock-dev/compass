"""The counter the scaling tests rest on: what fails it, what it counts and when it times."""

from __future__ import annotations

import re
import threading
import types
import unittest
from typing import TYPE_CHECKING, Any
from unittest import mock

from . import steps

if TYPE_CHECKING:
    from collections.abc import Callable

SEARCHED = types.ModuleType("searched")
SEARCHED.OPENER = re.compile(r"<[^>]*$")  # type: ignore[attr-defined]


def turns(n: int) -> None:
    while n > 0:
        n -= 1


def built_on_first_use() -> Callable[[int], None]:
    built: list[bool] = []

    def run(n: int) -> None:
        if not built:
            built.append(True)
            turns(50_000)
        turns(n * n // 20)

    return run


class CounterTest(unittest.TestCase):
    def test_a_contributor_sees_slow_or_wrong_work_fail(self) -> None:
        def read_again(n: int) -> None:
            for at in range(0, n, 8):
                SEARCHED.OPENER.search("<" * n, at)

        def read_once(n: int) -> None:
            SEARCHED.OPENER.search("<" * n)

        def right(_: int, answer: Any) -> None:
            self.assertIsNone(answer)

        def wrong(_: int, answer: Any) -> None:
            self.assertEqual("masked", answer)

        for name, run, check, fails in (
            ("linear", turns, right, False),
            ("quadratic", lambda n: turns(n * n // 20), right, True),
            ("quadratic behind a first-use cost", built_on_first_use(), right, True),
            ("a wrong answer", turns, wrong, True),
            ("one search inside C", read_once, right, False),
            ("a search inside C read again", read_again, right, True),
        ):
            with self.subTest(name=name):
                try:
                    steps.linear(
                        self,
                        lambda size: size,
                        run,
                        small=400,
                        check=check,
                        watch=(SEARCHED,),
                    )
                    failed = False
                except AssertionError:
                    failed = True
                self.assertEqual(fails, failed)

    def test_a_contributor_gets_only_the_calling_thread_s_work(self) -> None:
        self.assertAlmostEqual(100, steps.count(lambda: turns(100)), delta=5)
        self.assertAlmostEqual(200, steps.count(lambda: turns(200)), delta=5)

        def elsewhere() -> None:
            other = threading.Thread(target=turns, args=(100_000,))
            other.start()
            other.join()

        self.assertLess(steps.count(elsewhere), 1_000)
        with self.assertRaises(ZeroDivisionError):
            steps.count(lambda: 1 // 0)
        # A tool still held after the error would refuse this count.
        self.assertGreater(steps.count(lambda: turns(100)), 0)
        text = steps.Scanned("abcdefgh")
        self.assertEqual((2, -1), (text.find("c"), text.find("z", 4)))
        self.assertEqual(3 + 4, text.read)

    def test_a_contributor_s_large_size_is_timed_only_nightly(self) -> None:
        for timed, sizes in ((False, {10, 20, 30, 50}), (True, {10, 20, 30, 50, 100, 200})):
            with self.subTest(timed=timed):
                made: list[int] = []

                def make(size: int) -> int:
                    made.append(size)  # noqa: B023
                    return size

                with mock.patch.object(steps, "TIMED", timed):
                    steps.linear(
                        self,
                        make,
                        turns,
                        small=10,
                        big=100,
                        once=50,
                        check=lambda _, answer: self.assertIsNone(answer),
                    )
                self.assertEqual(sizes, set(made))
