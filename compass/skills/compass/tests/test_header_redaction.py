"""Request headers a reader pastes. Values are made here and a failure never prints one."""

from __future__ import annotations

import itertools
import random
import string
import unittest
from typing import TYPE_CHECKING

from compass_runtime import check_results, value_scrub
from compass_runtime.annotation_prompts import direction_review
from compass_runtime.redaction import words as redaction_words

from .redaction_surfaces import render

if TYPE_CHECKING:
    from collections.abc import Iterator

SERVICE_HEADERS = (
    "X-Auth-Key",
    "X-Functions-Key",
    "X-Master-Key",
    "X-Secret-Key",
    "X-N8N-API-KEY",
    "X-Consumer-Key",
    "X-RapidAPI-Key",
    "X-Registry-Auth",
    "Fastly-Key",
    "X-Honeycomb-Team",
)
LETTERS = string.ascii_letters + string.digits


def made(length: int = 32, extra: str = "") -> str:
    """A new value on each call. The digit keeps it from ever reading as a word."""
    return "".join(random.choices(LETTERS + extra, k=length - 1)) + "7"


def answers(raw: str, echo: str) -> Iterator[tuple[str, str]]:
    """Every published surface, and the text as one quoted argument of a command."""
    yield from render(raw, echo).items()
    yield "argument", " ".join(redaction_words.mask_words(["cmd", raw]))
    known = redaction_words.masked_values(["cmd", raw])
    yield "argument echo", value_scrub.scrub_values("echo " + echo, known)


class HeaderCase(unittest.TestCase):
    def private(self, raw: str, value: str, **case: str) -> None:
        for surface, shown in answers(raw, value):
            with self.subTest(surface=surface, **case):
                self.assertFalse(any(value[i : i + 5] in shown for i in range(len(value) - 4)))

    def readable(self, raw: str, *phrases: str, surfaces: str = "", **case: str) -> None:
        for phrase in phrases:
            for surface, shown in answers(raw, phrase):
                if not surfaces or surface in surfaces.split():
                    with self.subTest(surface=surface, phrase=phrase, **case):
                        self.assertTrue(phrase in shown)


class ServiceHeaderTest(HeaderCase):
    def test_a_reader_never_sees_a_key_in_a_service_header(self) -> None:
        for name in (n for k in SERVICE_HEADERS for n in (k, k.lower(), k.upper())):
            for form in (
                "{}: {}",
                "curl -H '{}: {}' https://example.org/x",
                'curl -H "{}: {}"',
                "curl -H {}: {} https://example.org/x",
                "curl -H'{}: {}'",
                "curl --header='{}: {}'",
                'curl --header "{}:{}"',
                "sh -c \"curl -H '{}: {}' https://example.org/x\"",
                '{{"{}": "{}"}}',
                "{}%3A%20{}",
            ):
                value = made()
                self.private(form.format(name, value), value, name=name, form=form)

    def test_a_reader_never_sees_the_end_of_a_joined_header_argument(self) -> None:
        for name, flag in itertools.product(SERVICE_HEADERS, ("--header=", "-H")):
            first, last = made(), made(9)
            words = ["curl", f"{flag}{name}: {first} {last}"]
            shown = " ".join(redaction_words.mask_words(words))
            with self.subTest(name=name, flag=flag):
                self.assertFalse(first in shown or last in shown)

    def test_a_reader_never_sees_a_value_whose_header_name_a_service_key_ran_into(self) -> None:
        for name in SERVICE_HEADERS:
            word = "".join(random.choices(string.ascii_lowercase, k=14))
            shown = direction_review(f"{name}: {made()}<b>Cookie: id=\r\n{word}", 4096)[0]
            with self.subTest(name=name):
                self.assertFalse(word in shown)

    def test_a_reader_never_sees_output_from_before_the_cut_because_a_key_was_hidden(self) -> None:
        for name in SERVICE_HEADERS:
            word = "".join(random.choices(string.ascii_lowercase, k=14))
            rest = f"\n{name}: {made(200)}\n"
            rest += "ordinary words " * (check_results.TOOL_REPORT_TAIL_CHARS // 15)
            rest = rest[: check_results.TOOL_REPORT_TAIL_CHARS]
            with self.subTest(name=name):
                self.assertFalse(word in check_results._scrubbed_tail(word + rest, []))

    def test_a_reader_still_sees_a_service_header_named_without_a_value(self) -> None:
        for name in SERVICE_HEADERS:
            for raw in (
                f"Send {name} with each request.",
                f"The {name} header is required.",
                f"Rename `{name}` in the client, then deploy.",
            ):
                self.readable(raw, raw, name=name)
        for raw in ("X-Auth-Email: someone", "primary-key: users", "X-Session-Id: abc"):
            self.readable(raw, raw)


if __name__ == "__main__":
    unittest.main()
