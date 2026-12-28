"""Request headers a reader pastes. Values are made here and a failure never prints one."""

from __future__ import annotations

import itertools
import random
import string
import sys
import time
import unittest
from typing import TYPE_CHECKING

from compass_runtime import check_results, shell_lexer, value_scrub
from compass_runtime.annotation_prompts import direction_review
from compass_runtime.redaction import prose, rows
from compass_runtime.redaction import words as redaction_words
from compass_runtime.redaction.words import mask_words

from . import redaction_compositions as compositions
from .redaction_surfaces import SURFACES, render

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
KEY_HEADERS = (
    "X-Api-Key",
    "Api-Key",
    "X-Goog-Api-Key",
    "Ocp-Apim-Subscription-Key",
    "DD-API-KEY",
    "Anthropic-Api-Key",
    *SERVICE_HEADERS,
)
AUTH_HEADERS = ("Authorization", "Proxy-Authorization")
COOKIE_HEADERS = ("Cookie", "Set-Cookie")
DIGEST = 'Digest nc=1, response="{}"'
STARTS = ("", "-", "--")
FOLDS = (" ", "\n ", "\n\t", "\r\n ", "\r\n")
PATHS = ("src/app/report.md", "/usr/local/bin/tool", "compass_runtime/redaction/output.py")
LETTERS = string.ascii_letters + string.digits


def made(length: int = 32, extra: str = "") -> str:
    """A new value on each call. The digit keeps it from ever reading as a word."""
    return "".join(random.choices(LETTERS + extra, k=length - 1)) + "7"


def word() -> str:
    """A made value with nothing but letters, which no rule can tell from a word."""
    return "".join(random.choices(string.ascii_lowercase, k=14))


def answers(raw: str, echo: str) -> Iterator[tuple[str, str]]:
    """Every published surface, and the text as one quoted argument of a command."""
    yield from render(raw, echo).items()
    yield "argument", " ".join(redaction_words.mask_words(["cmd", raw]))
    known = redaction_words.masked_values(["cmd", raw])
    yield "argument echo", value_scrub.scrub_values("echo " + echo, known)


class HeaderCase(unittest.TestCase):
    def private(
        self, raw: str, value: str, *, surfaces: str = "", echo: str = "", **case: str
    ) -> None:
        for surface, shown in answers(raw, echo or value):
            if surfaces and surface not in surfaces.split():
                continue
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
            value = word()
            shown = direction_review(f"{name}: {made()}<b>Cookie: id=\r\n{value}", 4096)[0]
            with self.subTest(name=name):
                self.assertFalse(value in shown)

    def test_a_reader_never_sees_a_short_key_whose_header_name_another_key_ran_into(self) -> None:
        for name, join, after, gap in itertools.product(
            KEY_HEADERS, ("<b>", "&", "|", "(", "\u200b"), ("X-Api-Key", "Fastly-Key"), (" ", "\n ")
        ):
            value = made(9)
            raw = f"{name}: {made()}{join}{after}:{gap}{value}"
            # Without a zero-width space the name is part of the value before it in a prompt.
            surfaces = "page clip row output words echo" if join == "\u200b" else ""
            self.private(raw, value, surfaces=surfaces, name=name, join=join, after=after, gap=gap)

    def test_a_reader_never_sees_a_value_beside_a_service_header_in_a_prompt(self) -> None:
        for name in SERVICE_HEADERS:
            letters, short = word().upper(), made(9)
            folded = f"{name}: {made()}\r\n Proxy-Authorization:\r\n Custom {short}&#44;Never"
            for raw, value, surfaces in (
                (f"Authorization: {letters}&{name}: {made(9)}", letters, "model direction"),
                (f"{name}:\n{short}'AccountKey={made()}", short, "model direction"),
                (f"\"{name}:\n{short}'AccountKey={made()}", short, "model direction"),
                (folded, short, "direction"),
            ):
                self.private(raw, value, surfaces=surfaces, name=name)

    def test_a_reader_never_sees_a_login_typed_after_a_key_and_an_ampersand(self) -> None:
        for name, client in itertools.product(SERVICE_HEADERS, ("curl", "http", "redis-cli")):
            for start, join in itertools.product(("", "-"), ("&", "&&", "|")):
                flag = "-u me:" if client == "curl" else "-a me:" if client == "http" else "-a "
                value = made(12)
                words = ["cmd", *f"{start}{name}: {made()}{join}{client} {flag}{value}".split()]
                with self.subTest(name=name, client=client, join=join, start=start):
                    self.assertFalse(value in shell_lexer._command_line(words, tuple(words)))

    def test_a_reader_never_sees_output_from_before_the_cut_because_a_key_was_hidden(self) -> None:
        for header in (*(f"{name}: " for name in SERVICE_HEADERS), "-Cookie: id=", "Api-Key:\n "):
            older = word()
            rest = f"\n{header}{made(200)}\n"
            rest += "ordinary words " * (check_results.TOOL_REPORT_TAIL_CHARS // 15)
            rest = rest[: check_results.TOOL_REPORT_TAIL_CHARS]
            with self.subTest(header=header):
                self.assertFalse(older in check_results._scrubbed_tail(older + rest, []))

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


class HeaderLayoutTest(HeaderCase):
    def test_a_reader_never_sees_a_header_value_behind_a_dash_or_on_the_folded_line(self) -> None:
        names = (*KEY_HEADERS, *AUTH_HEADERS, *COOKIE_HEADERS)
        for name, start, fold in itertools.product(names, STARTS, FOLDS):
            value = made()
            body = f"id={value}" if name in COOKIE_HEADERS else value
            for before, after in (("", ""), ("Sent ", "\nthen it failed"), ("a: b\n", "\nHost: x")):
                raw = f"{before}{start}{name}:{fold}{body}{after}"
                case = {"name": start + name, "fold": repr(fold), "after": repr(after)}
                self.private(raw, value, **case)

    def test_a_reader_never_sees_a_value_a_word_or_a_setting_could_be_mistaken_for(self) -> None:
        for start, fold in itertools.product(STARTS, FOLDS[1:4]):
            value = made()
            self.private(f"{start}Authorization:{fold}{value} region=west", value, start=start)
            value = word()
            for name in COOKIE_HEADERS:
                self.private(f"{start}{name}:{fold}id={value}", value, name=start + name)
        for start in ("-", "--"):
            for name in KEY_HEADERS:
                value = word()
                self.private(f"{start}{name}: {value}", value, name=start + name)
            for name, scheme in itertools.product(
                AUTH_HEADERS, ("Custom {}", "Basic {}", "Bearer {}", DIGEST)
            ):
                value = made()
                raw = f"{start}{name}: {scheme.format(value)}"
                # An echo of one Digest field is a gap of its own, with or without the dash.
                seen = " ".join(SURFACES[:-1]) if scheme is DIGEST else ""
                self.private(raw, value, surfaces=seen, name=start + name, scheme=scheme)

    def test_a_reader_never_sees_the_value_of_a_header_joined_to_a_hidden_one(self) -> None:
        for fold in FOLDS:
            value = word()
            raw = f"-Authorization:{fold}Basic%0D%0ACookie: id=\n{value}"
            with self.subTest(fold=repr(fold)):
                self.assertFalse(value in direction_review(raw, 4096)[0])
        value = made()
        raw = f'-Authorization: Basic {made()}%20password="maple {value}\r\n docker exec c sh -c '
        raw += f'"mysql -h mysql -p{made()}"'
        self.assertFalse(value in direction_review(raw, 4096)[0])
        value = word()[:6] + "85"
        raw = f"-X-Api-Key: maple742815\r\n {word()[:5]} with the usual -Authorization: header"
        raw += f"&-Authorization: Basic\n{value}"
        # The other label surfaces show this one with or without the dash.
        self.assertFalse(value in compositions.answers("project", raw, ())["saved"])

    def test_a_reader_never_sees_a_word_a_command_title_hid_beside_a_visible_header(self) -> None:
        for header in ("-Authorization: Bearer", " Authorization:"):
            value = made(16)
            raw = f"password=\"maple {value}&#44;secret='{made(16)}'{header} {made(16)}"
            shown = compositions.answers("text", raw, (value,))["title"]
            with self.subTest(header=header):
                self.assertFalse(value in shown)

    def test_a_reader_never_sees_a_password_after_an_option_joined_to_a_hidden_path(self) -> None:
        for dash, path, option in itertools.product(
            ("-", "--"), PATHS, ("--password ", "--token ", "--api-key ")
        ):
            value = made(16)
            raw = f"{dash}X-Api-Key: {made()}\r\n{path}&{option}{value}"
            shown = compositions.answers("text", raw, (value,))["title"]
            with self.subTest(dash=dash, path=path, option=option):
                self.assertFalse(value in shown)

    def test_a_reader_still_sees_a_message_that_repeats_a_dashed_header_name(self) -> None:
        # Each reading of the copy frees one more name, so reading it again until it settles
        # went as deep as the paste was long.
        for dash, name in itertools.product(("-", "--"), COOKIE_HEADERS):
            value = made()
            raw = f"The end is {dash}{name}:" + f"{dash}{name}:" * 1500 + f"\n{name}: id={value}"
            self.readable(raw, "The end is", surfaces="page model direction", name=dash + name)
            self.private(raw, value, surfaces="page model direction", name=dash + name)

    def test_a_reader_still_sees_a_placeholder_where_a_value_would_be(self) -> None:
        for name, start, fold, held in itertools.product(
            (*KEY_HEADERS, *AUTH_HEADERS), STARTS, FOLDS, ("$API_KEY", "<value>", "{value}", "...")
        ):
            raw = f"{start}{name}:{fold}{held}"
            self.readable(raw, held, surfaces="page clip output", name=start + name, held=held)
        for start, name in itertools.product(("-", "--"), KEY_HEADERS):
            raw = f"{start}{name}:\n  users"
            self.readable(raw, "users", surfaces="page clip row output", name=start + name)

    def test_a_reader_still_sees_the_ordinary_line_under_a_header_name(self) -> None:
        # A row and a split command lose the break, and some of these were hidden there before.
        kept = "page clip model output"
        for name, fold in itertools.product((*KEY_HEADERS, *AUTH_HEADERS, *COOKIE_HEADERS), FOLDS):
            if fold == " ":
                continue
            for line in (
                "Every request needs a login.",
                "accept or decline",
                "type: string",
                "description: the key",
                "- one item",
                "1. Open the console",
                "required",
                "https://example.org/docs",
                "src/app/report.md is ready",
                "2026-10-05 release notes",
                "apiKey",
                "Host: example.org",
            ):
                raw = f"{name}:{fold}{line}"
                surfaces = kept
                if name in ("X-Api-Key", *AUTH_HEADERS):
                    surfaces = "page clip output"
                self.readable(raw, line, surfaces=surfaces, name=name, fold=repr(fold))

    def test_a_reader_still_sees_ordinary_words_after_a_dashed_header_name(self) -> None:
        for start, name in itertools.product(("-", "--"), (*KEY_HEADERS, *AUTH_HEADERS)):
            # One quoted argument that starts `-Proxy-Authorization:` was hidden whole before.
            seen = " ".join(SURFACES)
            for words in ("required", "required for all routes", "the key from the console"):
                raw = f"{start}{name}: {words}"
                self.readable(raw, words, surfaces=seen, name=start + name)
            for fold in FOLDS[1:]:
                raw = f"{start}{name}:{fold}type: string"
                self.readable(
                    raw, "type: string", surfaces=seen, name=start + name, fold=repr(fold)
                )
        for start, name in itertools.product(("-", "--"), COOKIE_HEADERS):
            self.readable(f"{start}{name}: chocolate chip", "chocolate chip", name=start + name)
        raw = "grep -n Authorization: server.log"
        self.readable(raw, "server.log", surfaces="words echo")


class PathAfterKeyTest(HeaderCase):
    """A file path on its own line is not the rest of the key above it."""

    def test_a_reader_still_sees_a_file_path_on_the_line_after_a_key(self) -> None:
        for name, path, gap, rest in itertools.product(
            KEY_HEADERS, PATHS, ("\n", "\r\n"), ("", " is ready", "\nIt is ready.")
        ):
            value = made()
            raw = f"{name}: {value}{gap}{path}{rest}"
            self.readable(raw, path, surfaces=" ".join(SURFACES), name=name, gap=gap, rest=rest)
            self.private(raw, value, name=name, path=path, gap=gap, rest=rest)

    def test_a_reader_still_sees_the_path_however_the_key_was_laid_out(self) -> None:
        for form, path in itertools.product(
            ("-X-Api-Key: {}", "--X-Api-Key: {}", "X-Api-Key:\n {}", "X-Api-Key:\n{}", "{}"), PATHS
        ):
            value = made()
            key = form.format(value) if form != "{}" else f"curl -H 'X-Api-Key: {value}'"
            self.readable(f"{key}\n{path} is ready", path, surfaces=" ".join(SURFACES), form=form)
            # Split into words, an apostrophe or a far start leaves the header's line unknown.
            for before in ("It's sent as below.", "We ran it again. " * 40):
                raw = f"{before}\n{key}\n{path} is ready"
                self.readable(raw, path, surfaces="page clip row model direction output", form=form)
                self.private(raw, value, form=form, path=path)

    def test_a_reader_still_sees_a_path_between_a_key_and_an_authorization_header(self) -> None:
        for path in (*PATHS, "/usr/bin/tool"):
            value, token = made(), made()
            raw = f"X-Api-Key: {value}\n{path}\nAuthorization: Bearer {token}"
            # Split into words it could be the end of the key, so a command keeps it hidden.
            self.readable(raw, path, surfaces="page clip row model direction output")
            self.private(raw, value, path=path)
            self.private(raw, token, path=path)

    def test_a_reader_never_sees_the_rest_of_a_wrapped_key_that_has_slashes(self) -> None:
        for name, gap, form in itertools.product(
            KEY_HEADERS,
            ("\n", "\r\n", "\n ", "\r\n\t"),
            (
                "{0}/{1}/{2}",
                "/{0}/{1}/{2}",
                "{0}/{1}/{2}.md",
                "src/app/{0}{1}{2}",
                "src/app/{0}{1}.md",
                "{0}/{1}/{2},",
                "{0}/{1}/{2}'",
                '{0}/{1}/{2}"',
                "{0}/{1}/{2}==",
                "{0}/{1}/{2} is ready",
            ),
        ):
            parts = made(9), made(9), made(9)
            wrapped = form.format(*parts)
            raw = f"{name}: {made()}{gap}{wrapped}"
            echo = wrapped.partition(" ")[0].rstrip("'\",")
            for part in parts if "{2}" in form else parts[:2]:
                self.private(raw, part, echo=echo, name=name, gap=gap, form=form)

    def test_a_reader_never_sees_the_rest_of_a_wrapped_key_made_only_of_capitals(self) -> None:
        for gap, form in itertools.product(
            ("\n", "\r\n"), ("{0}/{1}/{2}", "/usr/local/{0}{1}{2}.txt", "docs/{0}/{1}/{2} is ready")
        ):
            parts = [word().upper()[:9] for _ in range(3)]
            wrapped = form.format(*parts)
            raw = f"X-Api-Key: {made()}{gap}{wrapped}"
            for part in parts:
                self.private(raw, part, echo=wrapped.partition(" ")[0], gap=gap, form=form)

    def test_a_reader_never_sees_a_path_that_may_be_part_of_the_key(self) -> None:
        path = "/usr/local/bin/tool"
        for raw in (
            f"X-Api-Key: {made()}\n {path} is ready",
            f"X-Api-Key: {made()}\n\t{path}",
            f"X-Api-Key: {made()}\n\u00a0{path} is ready",
            f"X-Api-Key: {made()} {path} is ready",
            f"X-Api-Key: '{made()}\n{path} is ready'",
            f"X-Api-Key: {made()}\n'{path}'",
            f"X-Api-Key: {made()}\n{path}\n {made(9)}",
            f"X-Api-Key: {made()}\n{path}, then",
            f"X-Api-Key: {made()}\n{path}{made(9)} is ready",
            f"X-Api-Key: {made()}\n{path}\n{made(9)}\nAuthorization: Bearer {made()}",
        ):
            self.private(raw, path[1:], surfaces="page clip row model direction output")

    def test_a_reader_never_sees_a_word_after_a_folded_value_in_a_direction(self) -> None:
        for name, fold in itertools.product(AUTH_HEADERS, ("\n ", "\r\n\t")):
            letters = word()
            raw = f"{name}:{fold}eE\n-{letters}"
            self.private(raw, letters, surfaces="direction", name=name, fold=fold)

    def test_a_reader_never_sees_a_path_a_split_command_may_have_cut_from_a_key(self) -> None:
        path = "usr/local/bin/tool"
        for after in ("next", made(9), f"next {made(9)}", "wilQ=="):
            words = ["cmd", "X-Api-Key:", made(), path, *after.split()]
            with self.subTest(words=len(words)):
                self.assertFalse(path in " ".join(mask_words(words)))
                known = redaction_words.masked_values(words)
                self.assertFalse(path in value_scrub.scrub_values(f"echo {path}", known))


class HeaderTimeTest(unittest.TestCase):
    # Measures process CPU time for long runs of header names and joined separators.
    REAL_TIME_TESTS = True

    def test_a_reader_can_open_a_long_run_of_headers_promptly(self) -> None:
        if sys.gettrace() is not None or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        value = made(16)
        for start, unit in (
            ("", f"-X-Api-Key: {value} "),
            ("", f"X-Api-Key:\n {value}\n"),
            ("", f"-Authorization: {value} "),
            ("", "Cookie:\n id="),
            ("-Authorization: ", "&#44;"),
            ("-X-Api-Key: ", "%20"),
            ("X-Api-Key:\n ", "src/app/"),
            ("X-Auth-Key: ", "a<b>X-Api-Key:"),
            ("", "X-Auth-Key: a<b>X-Api-Key: "),
            (f"X-Api-Key: {value}\n", "src/app/"),
            ("", f"X-Api-Key: {value}\nsrc/app/report.md is ready\n"),
            ("Authorization:\n ", "a."),
        ):
            text = start + unit * (100_000 // len(unit)) + " key"
            for clean in (rows.redact_secrets, prose.mask_prose, lambda t: mask_words(t.split())):
                with self.subTest(unit=unit.replace(value, "{}")):
                    started = time.process_time()
                    clean(text)
                    # Linear measured under 1 s for the slowest; quadratic is minutes.
                    self.assertLess(time.process_time() - started, 4.0)


if __name__ == "__main__":
    unittest.main()
