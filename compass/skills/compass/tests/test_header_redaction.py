"""Request headers a reader pastes. Values are made here and a failure never prints one."""

from __future__ import annotations

import itertools
import random
import string
import unittest
from typing import TYPE_CHECKING
from unittest import mock

from compass_runtime import (
    board_rows,
    check_results,
    history,
    project_context,
    shell_calls,
    shell_checks,
    shell_lexer,
    value_scrub,
    work_evidence,
)
from compass_runtime.annotation_prompts import direction_review
from compass_runtime.redaction import header_masks, prose, rows
from compass_runtime.redaction import words as redaction_words
from compass_runtime.redaction.words import mask_words

from . import redaction_compositions as compositions
from . import steps
from .redaction_surfaces import SURFACES, render
from .shared_scans import shared_scans

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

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
    with shared_scans():
        yield from render(raw, echo).items()
        yield "argument", " ".join(redaction_words.mask_words(["cmd", raw]))
        known = redaction_words.masked_values(["cmd", raw])
        yield "argument echo", value_scrub.scrub_values("echo " + echo, known)


def holds(shown: str, value: str) -> bool:
    return any(value[i : i + 5] in shown for i in range(len(value) - 4))


class HeaderCase(unittest.TestCase):
    def private(
        self, raw: str, *values: str, surfaces: str = "", echo: str = "", **case: str
    ) -> None:
        for surface, shown in answers(raw, echo or values[0]):
            if surfaces and surface not in surfaces.split():
                continue
            for part, value in enumerate(values):
                with self.subTest(surface=surface, part=part, **case):
                    self.assertFalse(holds(shown, value))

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
            for surface, shown in answers(raw, value):
                if surface in ("page", "model", "direction"):
                    with self.subTest(surface=surface, name=dash + name):
                        self.assertTrue("The end is" in shown)
                        self.assertFalse(holds(shown, value))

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
    """A wrapped key can be lowercase words and slashes, so a path under one may be part of it."""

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
            held = parts if "{2}" in form else parts[:2]
            self.private(raw, *held, echo=echo, name=name, gap=gap, form=form)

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


EVERY = "page clip row model direction output words echo"
# A paste, its values, the one an added mask once brought into view, and where that showed.
NEIGHBOURS: tuple[tuple[str, tuple[Callable[[], str], ...], int, str], ...] = (
    ("X-Auth-Key:{}\nCookie: id=\n{}", (made, made), 1, "direction"),
    ("X-Auth-Key:{}\nX-Goog-Api-Key:\n{}", (made, lambda: made(9)), 1, "direction"),
    ("X-Auth-Key:{}\nAuthorization:\n{}", (made, lambda: word() + word()), 1, "direction"),
    ("-Cookie:id={}\nSet-Cookie: id=\n{}", (made, made), 1, "direction"),
    ("-X-Api-Key:{}==\nCookie: id=\n{}", (made, made), 1, "direction"),
    ("-Authorization:{}\nCookie: id=\n{}", (lambda: word().upper(), made), 1, "direction"),
    ("Authorization:\n{}\nProxy-Authorization:\n{}", (made, lambda: made(9)), 1, "direction"),
    ("X-Auth-Key:$KEY&X-Api-Key:{}", (made,), 0, EVERY),
    ("|X-Auth-Key:$KEY|X-Api-Key:{}|", (made,), 0, "page clip row model direction output words"),
    ("X-Consumer-Key:{}(X-Goog-Api-Key:{}", (lambda: "k" + made(11), made), 1, "page row words"),
    ('X-Auth-Key:"X-Api-Key":{}', (made,), 0, EVERY),
    ("X-Auth-Key:{}&X-Api-Key:{}", (made, made), 1, "echo repeat own script"),
    ("X-Api-Key:\n\n{} X-N8N-API-KEY:{}", (made, lambda: made(9)), 0, "model"),
    ('X-Api-Key: "{}"', (lambda: made(16) + "&redis-cli",), 0, "page clip row model output"),
    (
        "Authorization: {}\nProxy-Authorization: {}",
        (lambda: (word() + word())[:20], made),
        1,
        "title",
    ),
    ("-X-Api-Key:\ncurl -u me:{} https://example.org", (made,), 0, "title"),
    ("X-Auth-Key:\ncurl -u me:{} https://example.org", (made,), 0, "title"),
    ("X-Auth-Key: {}&--password {}", (made, lambda: made(9)), 1, "title"),
    ("-Authorization:{}&--password={}", (word, word), 0, "title"),
    ("X-Api-Key:\n{}|Authorization: {}'r .", (word, lambda: word().upper()), 1, "direction"),
    (
        "Authorization:\n{}&#44;Authorization: {}'r .",
        (word, lambda: word().upper()),
        1,
        "direction",
    ),
)


class OlderMasksStayTest(HeaderCase):
    """A header's mask goes on after every older one, so nothing an older one hid comes back."""

    def test_a_reader_never_sees_an_older_value_because_a_header_beside_it_was_hidden(self) -> None:
        for (raw, makers, at, where), _ in itertools.product(NEIGHBOURS, range(4)):
            values = [make() for make in makers]
            shown = compositions.answers("text", raw.format(*values), values)
            for surface in where.split():
                with self.subTest(form=raw, surface=surface):
                    self.assertFalse(compositions.visible(shown[surface], values[at]))

    def test_a_reader_never_sees_a_value_when_a_filtered_page_becomes_a_stored_row(self) -> None:
        # The page leaves a lone word under a header in view. The row, on one line, hides it, and
        # needs the name before it to be a cue of its own.
        for first, join in itertools.product(
            ("X-Auth-Key:{}", "X-Auth-Key: id={}", "-X-Api-Key: {}", "-Authorization:{}"),
            ("&", "|", "<b>"),
        ):
            value = word()
            raw = f"{first.format(made())}{join}X-Api-Key:\n {value}"
            for page in (rows.redact_secrets(raw), check_results._scrubbed_tail(raw, [])):
                with self.subTest(first=first, join=join):
                    self.assertFalse(value in rows.safe_text(page, 4096))

    def test_a_reader_still_sees_the_ordinary_line_a_header_name_ends_above(self) -> None:
        for raw in (
            "X-Api-Key:\n  (required)",
            "Authorization:\n  **required**",
            "X-Api-Key:\n  # the team key",
            "X-Api-Key:\n  Schl\u00fcssel fehlt",
            "X-Api-Key:\n  user@example.org",
            "X-Api-Key:\n  docs/setup.md",
            "X-Auth-Key:\nRelease2025",
            "Missing X-Api-Key:\nscripts/run_tests.py passes",
            "Missing Authorization:\nsrc/components.tsx is missing",
            "Missing X-Api-Key:\nfix/redaction-service-and-folded-headers",
            "Authorization:\nDigest\nstatus=200, elapsed=14ms",
        ):
            self.readable(raw, raw, surfaces="page clip output")

    def test_a_reader_still_sees_a_path_below_a_service_key(self) -> None:
        for path in (*PATHS, "src/components/Button2.tsx", "docs/ReleaseNotes2025.md"):
            raw = f"X-Auth-Key: {made()}\n{path} is ready"
            self.readable(raw, path, surfaces="page clip row model direction output")

    def test_a_reader_never_sees_a_header_value_the_output_prints_again(self) -> None:
        for form, name in itertools.product(
            (
                "http example.org {}:{}",
                "git log $(http example.org {}:{})",
                'git log "$(echo {}: {})"',
                "sh -c 'echo {}: {}'",
            ),
            ("X-Auth-Key", "-X-Api-Key"),
        ):
            value = made()
            call = shell_calls._ShellCall(0.0, "", {"command": form.format(name, value)})
            shown = check_results._scrubbed_tail(f"+ {value}\nok", call.masked_values)
            with self.subTest(form=form, name=name):
                self.assertFalse(value in shown)

    def test_a_reader_never_sees_a_value_in_a_shape_only_its_header_gives_away(self) -> None:
        for name in ("X-Auth-Key", "X-Registry-Auth", "-X-Api-Key"):
            mixed = "".join(
                random.choice(LETTERS[:52]) + random.choice("23456789") for _ in "123456"
            )
            long, coded, ending = (
                word().title() + word() + "7",
                word()[:8] + "7",
                word()[:6] + "7==",
            )
            for raw, value, surfaces in (
                (f"{name}:\n{mixed}", mixed, EVERY),
                (f"{name}:\n{long}", long, EVERY),
                (f"{name}:\n  {coded}\nHost: x", coded, EVERY),
                (f"{name}: {made()}\n{ending}", ending, "page clip row model direction output"),
                (f"{name}: Bearer {coded[:8]}", coded[:8], EVERY),
            ):
                self.private(raw, value, surfaces=surfaces, name=name, size=str(len(raw)))
        coded = word()[:8] + "7"
        self.private(f"-Authorization:\nCustom {coded}", coded, surfaces="page clip output")
        for scheme, name in itertools.product(("Bearer", "Basic"), AUTH_HEADERS):
            login = word()
            raw = f"-{name}:\n{scheme} {login}"
            self.private(raw, login, surfaces="page clip output", scheme=scheme, name=name)
        # A prompt is one line, where the break that set the value apart is gone.
        self.private(f"X-Api-Key:\n  {coded}\nHost: x", coded, surfaces="model")

    def test_a_reader_still_sees_ordinary_text_around_a_header_and_its_value(self) -> None:
        key = made()
        for raw, phrase, surfaces in (
            (f"X-Auth-Key: {key}\n9f8e7d6c5b4a is the commit", "9f8e7d6c5b4a", "page row model"),
            *(
                (f"X-Auth-Key: {key}{join}{setting}", setting, "page row model")
                for join in (" ", "\n")
                for setting in ("region= west", "maxSize= 3", "Region=")
            ),
            *(
                (f"X-Auth-Key: {key} {name}={quote}west{quote}", f"{name}=", "page clip row")
                for quote in ('"', "'")
                for name in ("region", "size2", "connectionTimeout2", "x=")
            ),
            ("X-Auth-Key:\n  Release2025 is out", "Release2025", "page clip row model direction"),
            ("X-Auth-Key:\n7f3e9c1 is the commit", "7f3e9c1", "page clip row model direction"),
            ("X-Auth-Key:\n  node20\nnext", "node20", "page clip row model direction"),
            ("X-Auth-Key:\nserver2024's logs", "server2024", "page clip row model direction"),
            # The start of a value is an ordinary word where another mask stands before it.
            (
                f"X-Auth-Key: summary7f3a9c1e and password={key} summary of it",
                "summary of it",
                "page clip row model direction",
            ),
            ("my-X-Auth-Key: reference", "reference", EVERY),
            *(
                (f"{start}{path} is read first", path, "page clip row model direction output")
                for start in ("X-Auth-Key:\n", f"X-Auth-Key: {key}\n")
                for path in ("~/.compass/compass-plan.json", "~/.zshrc")
            ),
            ("Cookie:\nflavour=mint", "flavour=mint", "page clip output"),
            (
                f"X-Auth-Key:{key}|X-Consumer-Key: header",
                "X-Consumer-Key: header",
                "page model words",
            ),
            ("X-Api-Key:\nid=1", "X-Api-Key: id=", "model"),
            (f'Authorization: "{key}. and then it ran', "and then it ran", "words"),
        ):
            self.readable(raw, phrase, surfaces=surfaces)
        words = ["curl", "--header=X-Honeycomb-Team: $KEY"]
        self.assertEqual(words, mask_words(words))

    def test_a_reader_never_sees_a_file_a_check_wrote_that_is_named_for_a_header_value(
        self,
    ) -> None:
        for name in ("X-Auth-Key", "-X-Api-Key"):
            value = made()
            command = f"http example.org {name}:{value}; pytest > out-{value}.txt"
            call = shell_calls._ShellCall(0.0, "/work", {"command": command})
            with self.subTest(name=name):
                self.assertIsNone(call.written_path(f"out-{value}.txt", 1, "/work"))
                self.assertIsNotNone(call.written_path("out-run.txt", 1, "/work"))

    def test_a_reader_never_sees_a_value_another_call_printed_as_plain_text(self) -> None:
        # The same output under another command, which gives the value away, is read again.
        value = made()
        text = f"+ {value}\nok"
        for command, seen in (
            ("make build", True),
            (f"http example.org X-Auth-Key:{value}", False),
        ):
            call = shell_calls._ShellCall(0.0, "", {"command": command})
            self.assertEqual(seen, value in check_results._scrubbed_tail(text, call.masked_values))

    def test_a_reader_gets_each_answer_covered_once_after_every_older_reading(self) -> None:
        # A mask laid inside an older reading could take the cue the rest of it needs.
        value = made()
        long = f"sshpass -p {made()} X-Auth-Key: {value} " + "ordinary words " * 200
        launchers = "sudo env nice nohup time env nice nohup time"
        answers: tuple[tuple[str, Callable[[], str]], ...] = (
            ("page", lambda: rows.redact_secrets(f"X-Auth-Key: {value}")),
            ("row", lambda: rows.safe_text(f"X-Auth-Key: {value}", 4096)),
            ("model", lambda: prose.mask_prose(f"X-Auth-Key: {value}")),
            ("direction", lambda: direction_review(f"X-Auth-Key: {value}", 4096)[0]),
            ("long direction", lambda: direction_review(long, 4096)[0]),
            ("words", lambda: " ".join(mask_words(["cmd", f"X-Auth-Key:{value}"]))),
            ("title", lambda: shell_lexer._command_line(["cmd", "X-Auth-Key:", f"{value} -v x"])),
            (
                "long title",
                lambda: (
                    shell_checks._call_parts(f"{launchers} http X-Auth-Key:{value}")[
                        0
                    ].overflow_title
                ),
            ),
        )
        for name, answer in answers:
            covered = header_masks.HeaderMasks._added
            with (
                self.subTest(answer=name),
                mock.patch.object(
                    header_masks.HeaderMasks, "_added", autospec=True, side_effect=covered
                ) as calls,
            ):
                self.assertFalse(value in answer())
                # The save check then reads the finished direction twice.
                self.assertEqual(3 if name == "direction" else 1, calls.call_count)

    def test_a_reader_still_sees_the_line_under_a_header_after_a_login_in_a_direction(self) -> None:
        # The review reads a login's line again as one line, where these look like the value.
        for name, line in itertools.product(SERVICE_HEADERS, ("reference, then", "documentation")):
            value = made()
            shown = direction_review(f"sshpass -p {value} {name}:\n {line} go", 4096)[0]
            with self.subTest(name=name, line=line):
                self.assertFalse(value in shown)
                self.assertIn(line, shown)

    def test_a_reader_never_sees_a_service_key_in_a_saved_label_or_a_selector(self) -> None:
        for name in SERVICE_HEADERS:
            # A digit inside it: letters with digits only at the end can be a folder's name.
            value = made(15) + made(17)
            for label in (f"team {name}: {value}", f"team {name}<b>:</b> {value}"):
                for shown in (
                    rows.redact_project_label(label),
                    history._text(label, project=True),
                    history._text(label),
                    ":".join(project_context.masked_focus(("claude", label))),
                    ":".join(project_context.masked_focus((name, value))),
                    ":".join(project_context.masked_focus((label, "one"))),
                ):
                    with self.subTest(name=name, tagged="<b>" in label):
                        self.assertFalse(value in shown)

    def test_a_reader_never_sees_a_value_the_output_cut_left_without_its_header(self) -> None:
        for name in ("X-Auth-Key", "-X-Api-Key"):
            value = made(40)
            rest = "\n" + "ordinary words " * (check_results.TOOL_REPORT_TAIL_CHARS // 15)
            rest = rest[: check_results.TOOL_REPORT_TAIL_CHARS - 24]
            for shown in (
                check_results._scrubbed_tail(f"{name}: {value}{rest}", []),
                work_evidence._pi_status({"content": f"{name}: {value}{rest}"})["tail"],
            ):
                with self.subTest(name=name):
                    self.assertFalse(compositions.visible(shown, value))
                    self.assertTrue(shown.endswith(rest[-200:]))

    def test_a_reader_never_sees_a_key_in_a_title_that_no_longer_names_its_header(self) -> None:
        # The command's words still name it, so the title is covered from them.
        for form in ("Authorization: Bearer X-Auth-Key: {}", "-Proxy-Authorization: {}"):
            with self.subTest(form=form):
                key = made(20)
                words = tuple(form.format(key).split())
                line = shell_lexer._command_line(list(words), words)
                self.assertFalse(compositions.visible(line, key))

    def test_a_reader_never_sees_a_key_whose_header_the_output_cut_uncovers(self) -> None:
        # Glued to other letters it is no header, and the kept end starts just after them.
        size = check_results.TOOL_REPORT_TAIL_CHARS
        for header in ("X-Consumer-Key: ", "Fastly-Key: ", "X-Auth-Key: "):
            with self.subTest(header=header):
                key = made(20)
                end = (header + key + "\n" + "ordinary words " * size)[: size - 1] + "."
                tail = check_results._scrubbed_tail("my" + end, frozenset())
                self.assertFalse(compositions.visible(tail, key))
                self.assertTrue("ordinary words" in tail)

    def test_a_reader_still_sees_a_folder_named_like_a_dashed_header(self) -> None:
        for name in KEY_HEADERS:
            for folder in ("reference", "tutorial"):
                label = f"docs/team -{name}: {folder}"
                row = {"project": label, "project_key": label, "project_name": label}
                board_rows._redact_published_text([row])
                with self.subTest(name=name, folder=folder):
                    self.assertEqual({label}, set(row.values()))
        for name in SERVICE_HEADERS:
            value = made()
            row = {"project": f"team {name}: {value}", "last_prompt": f"-Api-Key: {value}"}
            board_rows._redact_published_text([row])
            with self.subTest(name=name):
                self.assertFalse(value in "".join(row.values()))

    def test_a_reader_of_several_sessions_keeps_every_header_value_hidden(self) -> None:
        one, two, three = made(), made(), made()
        groups = (value_scrub.MaskedValues([one], [two]), frozenset({three}))
        joined = value_scrub.joined_values(groups)
        shown = value_scrub.scrub_values(f"{one} {two} {three}", joined)
        self.assertFalse(one in shown or two in shown or three in shown)

    def test_a_reader_never_sees_a_key_after_an_unusual_colon(self) -> None:
        # Every character the filter reads as a colon, and each way to encode one.
        for colon in ("\u2a74", "\ufe13", "\ufe55", "\uff1a", "%3A", "&#58;", "\\u003a"):
            value = made()
            raw = f"X-Auth-Key{colon} {value}"
            for shown in (rows.redact_secrets(raw), prose.mask_prose(raw)):
                with self.subTest(colon=ascii(colon)):
                    self.assertFalse(value in shown)

    def test_a_reader_has_an_example_for_every_service_header(self) -> None:
        self.assertEqual(tuple(map(str.lower, SERVICE_HEADERS)), header_masks.SERVICE_HEADERS)


# Anchored on a short opening: a miss by any other pattern counts as a read to the end.
QUICK_MISSES = (
    header_masks._PHRASE,
    header_masks._COVERED_NAME,
    header_masks._ARGUMENT_FLAG,
    header_masks._SETTING,
    header_masks._PADDED,
    header_masks._KEY_CHARS,
)


class HeaderTimeTest(unittest.TestCase):
    # Steps on every run; process CPU for long runs of header names and separators nightly.
    REAL_TIME_TESTS = steps.TIMED

    def test_a_reader_can_open_a_long_run_of_headers_promptly(self) -> None:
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
            for clean in (rows.redact_secrets, prose.mask_prose, lambda t: mask_words(t.split())):
                with self.subTest(unit=unit.replace(value, "{}")):
                    steps.linear(
                        self,
                        steps.repeat(unit, start, " key"),
                        clean,
                        small=2_000,
                        big=50_000,
                        watch=(header_masks,),
                        quick=QUICK_MISSES,
                        # A path run is one word with no header: its count does not grow.
                        growth=steps.FLAT
                        if unit == "src/app/" and clean is not prose.mask_prose
                        else steps.GROWTH,
                        # Linear measured under 1 s for the slowest; quadratic is minutes.
                        seconds=4.0,
                    )


if __name__ == "__main__":
    unittest.main()
