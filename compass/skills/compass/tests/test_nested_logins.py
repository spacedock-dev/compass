"""A login inside another command's quoted option, with its own quote left open.

Compass reads such a password with everything after it. The output repeats the password alone.
Values are made here, and a failure never prints one."""

from __future__ import annotations

import itertools
import random
import re
import shlex
import unittest
from typing import TYPE_CHECKING, Any
from unittest import mock

from compass_runtime import (
    check_results,
    reading_ledger,
    reading_maps,
    reading_prompt,
    reading_records,
    reading_verdict,
    reading_wording,
    shell_calls,
    value_scrub,
)
from compass_runtime.redaction import patterns, rows
from compass_runtime.redaction.words import EchoValues, mask_words, masked_values

from .redaction_compositions import visible
from .shared_scans import shared_scans
from .test_reading import entry as ledger_entry
from .test_reading import reply

if TYPE_CHECKING:
    from collections.abc import Callable

LIMIT = check_results.TOOL_REPORT_TAIL_CHARS
MARK = patterns.SECRET_MARKER
# Long enough that a header rule with no name to go by reads a key.
KEY = 28
LOGIN = 'redis-cli x "redis-cli -a \'{}"'
# Each command, and whether it is one `sh -c` script or split into words.
SIX = {
    "a client's statement": ('redis-cli -e"mysql -u me -a \'{}" x', True),
    "a client's host": ('redis-cli --host="http GET x -a \'{}" x', True),
    "an operand": (LOGIN + " && ls", True),
    "the other quotes": ("mysql --init-command='redis-cli -a \"{}' && ls", True),
    "split words": ('sshpass --opt="redis-cli -p \'{}\\" x', False),
    "split words, escaped": ('sshpass -p\\"http --host=redis-cli -p \'{}\\" x', False),
}
AFTER_THE_QUOTE = {
    "a bracket": (f"({LOGIN}) && ls", True),
    "a substitution's bracket": (f"echo $({LOGIN}) && ls", True),
    "an ampersand": (LOGIN + "& ls", True),
    "a pipe": (LOGIN + "| cat", True),
    "a semicolon": (LOGIN + "; ls", True),
    "a full stop": (LOGIN[:-1] + '." && ls', True),
    "a redirect in": (LOGIN + "< in.txt", True),
    "a redirect out": (LOGIN + "> out.txt", True),
    "a backtick": (f"echo `{LOGIN}` && ls", True),
}
LATER = " && echo 'hi'"
EARLIER = {
    "a later quote": (LOGIN + LATER, True),
    "the option twice": (f"{LOGIN} && {LOGIN} && ls", True),
    "the option twice, and a later quote": (f"{LOGIN} && {LOGIN}{LATER}", True),
    "an earlier echo": (f"echo {{}} && {LOGIN} && ls", True),
    "an earlier quoted echo": (f"echo '{{}}' && {LOGIN} && ls", True),
    "an earlier echo, and a later quote": (f"echo {{}} && {LOGIN}{LATER}", True),
    "an escaped quote before it": (f'echo \\" && {LOGIN} && ls', True),
    "an escaped quote before it, and a later quote": (f'echo \\" && {LOGIN}{LATER}', True),
    "a long option before it": (
        f'redis-cli x "redis-cli --note={"n" * 1100} -a \'{{}}"{LATER}',
        True,
    ),
    "a long line before it": (f"echo {'n' * 1100} && {LOGIN}{LATER}", True),
    "a redirect in, and a later quote": (f"{LOGIN}< in.txt{LATER}", True),
    "a redirect out, and a later quote": (f"{LOGIN}> out.txt{LATER}", True),
    "a backtick, and a later quote": (f"echo `{LOGIN}`{LATER}", True),
}
NAMED = SIX | AFTER_THE_QUOTE | EARLIER
# Scrambled quotes, where counting the newly hidden part would move the output cut back.
SCRAMBLED = (
    "redis-cli x \"mysql -a -p\\\"{}\"' sh -c -h redis-cli -a 'docker login -p\\\"{} && echo 'hi' && ls && ",
    (
        "env mysql x \"docker login -p'--host=\"sh -c -a '{} ; ' x sshpass -p\\\"redis-cli -px "
        '\'redis-cli -p "{} ; \n$ mysql -h mysql -a -a \\\'{} && ls" && echo "\n'
    ),
    (
        "docker exec c -p \"-a \\'{} redis-cli; http -a me:'$ mysql -h mysql -h {}\\\"\n"
        "docker login -e \"--host=sh -c --host=sudo -E redis-cli --host={} http ' && "
    ),
    "mysql -a \\'sh -c -p\\\"x '{} && echo 'hi' && redis-cli -p'-u me sshpass -p{} && echo 'hi' && ",
)

# Every other kind of value a command can hide: the older list, the header list, the list of the
# last header step, and a nested login of its own.
HELD = {
    "assignment": "CREDS='{}' ./deploy",
    "typed login": "sshpass -p'{}' ssh host",
    "flag": "vault login --token='{}'",
    "service header": "curl -H 'X-Honeycomb-Team: {}' example.org",
    "key header": "curl -H 'X-Api-Key: {}' example.org",
    "vault header": "curl -H 'X-Vault-Token: {}' example.org",
    "cookie": "curl -H 'Cookie: {}=' example.org",
    "digest": "curl -H 'Proxy-Authorization: Digest nc=1, response=\"{}\"' example.org",
    "setting": "curl -H 'Authorization: {} region=west' example.org",
    "nested": 'redis-cli -e"mysql -u me -a \'{}" x',
}
NESTS = (LOGIN + " && ls", SIX["the other quotes"][0], LOGIN + LATER)
JOINS = (",-p", ":-p", "=-p", "~", "!", "@", " ")
# The login, then the other value. A is what both hold.
WAYS = {
    "login at the end": ("{A}", "{B}{j}{A}"),
    "login at the start": ("{A}", "{A}{j}{B}"),
    "login in the middle": ("{A}", "{B}{j}{A}{j}{C}"),
    "login at both ends": ("{A}", "{A}{j}{B}{j}{A}"),
    "other at the end": ("{B}{j}{A}", "{A}"),
    "other at the start": ("{A}{j}{B}", "{A}"),
    "login ends in it": ("{B}{j}{A}", "{A}{j}{C}"),
    "login starts in it": ("{A}{j}{C}", "{B}{j}{A}"),
}
# A cookie whose label is encoded, which only the last header step reads.
ENCODED_COOKIES = ("Cookie%3A ", "Cookie%253A ", "Cookie&#58; ", "Cookie\\u003a ")
# The login, and what the output prints after the label. {K} is a key no list holds.
BESIDE_A_COOKIE = {
    "the cookie and its =": ("{A}=", "{A}=\n{K}"),
    "the cookie and an encoded =": ("{A}%3D", "{A}%3D\n{K}"),
    "the cookie and its comma": ("{A},", "{A}, {B}= {K}"),
    # The output tail shows this key without the login as well.
    "the second cookie": ("{A}=", "{B};\n{A}=\n{K}"),
}
# Eleven shares no factor with any axis, so the cases taken hold every pair of kind, join and way.
CROSSED = list(itertools.product(NESTS, HELD, JOINS, WAYS))[::11]


def maker(seed: str) -> Callable[..., str]:
    """Made values with a digit inside: with one only at the end, a header rule reads a word."""
    choose = random.Random(seed)
    letters = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ"

    def value(length: int = 14) -> str:
        made = choose.choices(letters, k=length)
        made[length // 2] = choose.choice("23456789")
        return "".join(made)

    return value


def words_of(raw: str, *, script: bool) -> list[str]:
    return ["sh", "-c", raw] if script else raw.split()


def called(command: str) -> value_scrub.MaskedValues:
    """The values a session keeps from one command it ran."""
    values = shell_calls._ShellCall(0.0, "", {"command": command}).masked_values
    return value_scrub.joined_values([values])  # type: ignore[list-item]


def without(values: value_scrub.MaskedValues, login: str) -> value_scrub.MaskedValues:
    """What was searched for before Compass read this login by itself, whichever list holds it."""
    older = (values, values.added, values.late)
    return value_scrub.MaskedValues(*(kept - {login} for kept in older))


def inside_ssh(raw: str) -> str:
    """Quoted once more for another shell, as a session runs it."""
    return "ssh h " + shlex.quote(raw)


def explained(said: str, known: value_scrub.MaskedValues, cap: int = 300) -> str:
    """The explanation a person reads beside a departure, cut to `cap`."""
    criterion = reading_verdict.resolve(
        reply(reading_wording.RESULT_DEPARTURE, goal_cites=(1,), goal_detail=said),
        reading_records.Selection((ledger_entry(),)),
        goal="deploy",
        lines=(),
        detail_cap_chars=cap,
        masked_values=known,
        line_cap_chars=800,
    )[reading_records.CONSTRAINT_GOAL]
    return str(criterion["detail"])


def shown_for(said: str, known: value_scrub.MaskedValues) -> dict[str, str]:
    """Every place a text that repeats a command's value is read against it."""
    return {
        "tail": check_results._scrubbed_tail(said, known),
        "echo": value_scrub.scrub_values(said, known),
        "verdict": explained(said, known),
        "steps": reading_maps._detail(said, known, scrub_partial=False)[0],
    }


def prompt_row(said: str, known: value_scrub.MaskedValues) -> str:
    """The row a model is sent for a check that printed `said`."""
    tail = reading_ledger._tail_field(check_results._scrubbed_tail(said, known))
    row: Any = {**ledger_entry(), "tail": tail}
    return reading_prompt._menu_row(1, row)


class NestedLoginTest(unittest.TestCase):
    def test_a_reader_never_sees_a_nested_login_where_output_repeats_it(self) -> None:
        for name, (command, script) in NAMED.items():
            make = maker(name)
            for length in range(6, 24):
                value = make(length)
                raw = command.replace("{}", value)
                words = words_of(raw, script=script)
                held = masked_values(words)
                ran = called(inside_ssh(raw))
                said = f"value {value} ok"
                shown = {
                    "echo": value_scrub.scrub_values(said, held),
                    "tail": check_results._scrubbed_tail(said, held),
                    "whole": check_results._scrubbed_tail(raw + "\n" + value, held),
                    "session echo": value_scrub.scrub_values(said, ran),
                    "session tail": check_results._scrubbed_tail(said, ran),
                }
                if not name.startswith("an earlier"):  # Those type it in the open as well.
                    shown["command"] = " ".join(mask_words(words))
                for surface, text in shown.items():
                    with self.subTest(command=name, length=length, surface=surface):
                        self.assertFalse(visible(text, value))
                        self.assertTrue(MARK in text)
                        if surface not in {"command", "whole"}:
                            self.assertTrue(text == f"value {MARK} ok")

    def test_a_reader_never_sees_a_hidden_value_again_because_a_nested_login_is_hidden(
        self,
    ) -> None:
        for number, (nest, kind, join, way) in enumerate(CROSSED):
            make = maker(str(number))
            parts = {name: make(KEY) for name in "ABC"}
            login, held = (form.format(j=join, **parts) for form in WAYS[way])
            ran = called(inside_ssh(nest.replace("{}", login)))
            other = called(HELD[kind].replace("{}", held))
            older = value_scrub.MaskedValues(other, other.added, other.late)
            known = value_scrub.joined_values((without(ran, login), older))
            both = value_scrub.joined_values((ran, other))
            longest = max(login, held, key=len)
            if way in ("login ends in it", "login starts in it"):
                longest = "{B}{j}{A}{j}{C}".format(j=join, **parts)
            for said in (
                f"It used {longest} then {login} and {held}.",
                f"X-Auth-Key: {longest}-x",
                f"It ran -p{longest}-x and me:{longest}@host",
            ):
                before, after = shown_for(said, known), shown_for(said, both)
                for surface, part in itertools.product(after, parts):
                    if visible(after[surface], parts[part]):
                        with self.subTest(kind=kind, join=join, way=way, on=surface, part=part):
                            self.assertTrue(visible(before[surface], parts[part]))

    def test_a_reader_never_sees_a_nested_login_beside_any_other_hidden_value(self) -> None:
        for number, (nest, kind, join, way) in enumerate(CROSSED):
            make = maker(f"beside {number}")
            parts = {name: make(KEY) for name in "ABC"}
            login, held = (form.format(j=join, **parts) for form in WAYS[way])
            both = value_scrub.joined_values(
                (
                    called(inside_ssh(nest.replace("{}", login))),
                    called(HELD[kind].replace("{}", held)),
                )
            )
            for surface, text in shown_for(f"It had {login} there.", both).items():
                if surface == "steps" and join == "=-p":
                    continue  # The steps are masked as prose first, which takes the end alone.
                with self.subTest(kind=kind, join=join, way=way, surface=surface):
                    self.assertFalse(visible(text, parts["A"]))

    def test_a_reader_never_sees_what_the_header_list_hid_because_logins_are_searched_for_too(
        self,
    ) -> None:
        choose = random.Random(2033)
        make = maker("lists")
        glue = ("-p", ",-p", ":", "-", "~", "@", "!", " ", "'", "/", ".", "\\n", "\x1b[1m")
        for number in range(1500):
            pieces = [make(7) for _ in range(4)]
            for at in (1, 2, 3):
                pieces[at] = choose.choice(glue) + pieces[at]

            def part(pieces: list[str] = pieces) -> str:
                first = choose.randrange(4)
                return "".join(pieces[first : choose.randrange(first, 4) + 1])

            late, nested = {part()}, {part(), part()}
            said = "".join(
                choose.choice(("", " ", "-p", "me:", "x", "(")) + part() + choose.choice(glue)
                for _ in range(3)
            )
            for prose in (False, True):
                before = value_scrub._base_scrub(said, late, prose=prose).text
                after = value_scrub.late_scrub(said, late, nested, prose=prose).text
                for piece in pieces:
                    if visible(after, piece[-7:]):
                        with self.subTest(number=number, prose=prose):
                            self.assertTrue(visible(before, piece[-7:]))

    def test_a_reader_never_sees_a_header_value_again_because_a_login_starts_with_it(self) -> None:
        # Searched for in one list, the longer value after `-p` ends inside a word, matches nothing,
        # and takes the header's value with it.
        for argument, join in itertools.product(
            ("'Cookie: {}='", "'X-Vault-Token: {}'", "'Authorization: {} region=west'"), "!~,"
        ):
            make = maker(argument + join)
            sent, rest = make(KEY), make(KEY)
            login = NESTS[0].replace("{}", sent + join + rest)
            known = called(
                f"curl -H {argument.replace('{}', sent)} example.org; {inside_ssh(login)}"
            )
            for surface, text in shown_for(f"It ran -p{sent}{join}{rest}-x here", known).items():
                with self.subTest(argument=argument, join=join, surface=surface):
                    self.assertFalse(visible(text, sent))

    def test_a_reader_never_sees_the_rest_of_a_nested_login_that_holds_another(self) -> None:
        for number, (join, said) in enumerate(
            itertools.product((",-p", ":-p", "=-p", "~", "!"), ("It had {} there.", "me:{}@host"))
        ):
            make = maker(f"both {number}")
            inner, rest = make(), make()
            for login in (rest + join + inner, inner + join + rest):
                known = value_scrub.joined_values(
                    called(inside_ssh(NESTS[0].replace("{}", value))) for value in (inner, login)
                )
                text = check_results._scrubbed_tail(said.format(login), known)
                with self.subTest(join=join, said=said, inner_first=login.startswith(inner)):
                    self.assertFalse(visible(text, inner) or visible(text, rest))

    def test_a_reader_never_sees_a_nested_login_that_ran_in_a_substitution(self) -> None:
        for wrapper in ("echo $({})", "echo `{}`", "cat <({})", "echo $(echo $({}))"):
            value = maker(wrapper)()
            known = called(wrapper.format(inside_ssh(NESTS[0].replace("{}", value))))
            for surface, text in shown_for(f"It had {value} there.", known).items():
                with self.subTest(wrapper=wrapper, surface=surface):
                    self.assertFalse(visible(text, value))

    def test_a_reader_never_sees_the_end_of_a_nested_login_the_output_cut_falls_inside(
        self,
    ) -> None:
        make = maker("cut")
        for sizes in ((17,), (9, 8), (5, 12), (12, 5)):
            value = " ".join(make(size) for size in sizes)
            command = NESTS[0].replace("{}", value)
            known = masked_values(["sh", "-c", command])
            for lead, left in itertools.product(("older ", command + "\n"), range(1, len(value))):
                rest = " " + "x" * (LIMIT - left - 1)
                shown = check_results._scrubbed_tail(lead + value + rest, known)
                with self.subTest(sizes=sizes, left=left, repeated=lead != "older "):
                    # Two characters are enough to tell a piece of it from the filler.
                    pieces = {value[i : i + 2] for i in range(len(value) - left, len(value) - 1)}
                    self.assertFalse(any(p in shown for p in pieces if " " not in p))
                    self.assertTrue(shown.endswith(rest[-200:]))

    def test_a_reader_never_sees_the_key_after_a_cookie_because_a_login_repeats_the_cookie(
        self,
    ) -> None:
        # The header step finds the key by the `=` after the cookie it hid, and a mask of the
        # login takes that `=` as well.
        for label, (shape, (login, printed)) in itertools.product(
            ENCODED_COOKIES, BESIDE_A_COOKIE.items()
        ):
            make = maker(label + shape)
            parts = {"A": make(43), "B": make(20), "K": make(32)}
            ran = called(inside_ssh(NESTS[0].replace("{}", login.format(**parts))))
            for lead in ("ok line\n", "ok line\n" * 40):
                shown = shown_for(lead + label + printed.format(**parts), ran)
                del shown["echo"]  # Only the command's own values are taken out there.
                if shape == "the second cookie":
                    del shown["tail"]
                for surface, text in shown.items():
                    with self.subTest(label=label, shape=shape, surface=surface):
                        self.assertFalse(visible(text, parts["K"]))
                        self.assertFalse(visible(text, parts["A"]))

    def test_a_reader_never_sees_the_key_after_a_header_value_because_a_login_repeats_the_value(
        self,
    ) -> None:
        # No header rule reads `!` in a cookie, so only the list the command filled hides it there.
        for label, pad in itertools.product(("Cookie: ", *ENCODED_COOKIES), ("=", "%3D")):
            make = maker(label + pad)
            value, key = make(12) + "!" + make(KEY), make(32)
            known = called(
                f"curl -H 'Proxy-Authorization: Digest nc=1, response=\"{value}\"' example.org; "
                + inside_ssh(NESTS[0].replace("{}", value + pad))
            )
            self.assertTrue(value in known.late and value + pad in known.nested)
            text = check_results._scrubbed_tail(f"ok line\n{label}{value}{pad}\n{key}", known)
            with self.subTest(label=label, pad=pad):
                self.assertFalse(visible(text, key) or visible(text, value))

    def test_a_model_is_never_sent_the_rest_of_a_value_a_cut_output_names_beside_a_login(
        self,
    ) -> None:
        # The tail shows `Authorization: <login> <rest>`, and the prompt hides the rest as its value.
        shown = 0
        for glue, name, join in itertools.product(
            ("x-", "x_"), ("Authorization: ", "Basic ", "Cookie: "), (" ", ",", "~", "=")
        ):
            make = maker(glue + name + join)
            login, rest = make(12), make(20)
            known = called(inside_ssh(NESTS[0].replace("{}", login)))
            end = (f"{name}{login}{join}{rest}\n" + "ok " * LIMIT)[:LIMIT]
            said = "ok " * 90 + glue + end
            before, after = (
                reading_ledger._tail_field(check_results._scrubbed_tail(said, values))
                for values in (without(known, login), known)
            )
            shown += visible(before, rest)
            with self.subTest(glue=glue, name=name, join=join):
                self.assertFalse(visible(after, login))
                self.assertFalse(visible(after, rest) and not visible(before, rest))
        self.assertLess(shown, 24)

    def test_a_model_is_never_sent_the_word_below_a_cookie_because_a_login_repeats_the_cookie(
        self,
    ) -> None:
        # The prompt reads the lines as one, and takes the word for the cookie's value.
        for label in ENCODED_COOKIES:
            cookie = maker("word " + label)(43) + "="
            known = called(inside_ssh(NESTS[0].replace("{}", cookie)))
            said = f"ok line\n{label}{cookie}\nready to ship"
            for values in (without(known, cookie), known):
                sent = reading_ledger._tail_field(check_results._scrubbed_tail(said, values))
                with self.subTest(label=label, held=values is known):
                    self.assertFalse(visible(sent, "ready"))
                    self.assertIn("to ship", sent)

    def test_a_model_is_never_sent_the_key_below_a_cookie_that_ends_in_a_mark(self) -> None:
        # The prompt joins the lines, reads them twice and takes the key for part of the cookie.
        for label, end in (("Cookie: ", ";"), ("Cookie%3A ", "=")):
            make = maker("ends in a mark " + label)
            for _ in range(20):
                login, key = make(12) + end, make(20)
                said = f"{label}{login}\n{key}\n"
                known = called(inside_ssh(NESTS[0].replace("{}", login)))
                for values in (without(known, login), known):
                    with self.subTest(label=label, held=values is known):
                        self.assertFalse(visible(prompt_row(said, values), key))

    def test_a_model_is_sent_no_more_of_an_output_because_a_login_is_hidden(self) -> None:
        labels = (
            "Cookie: ",
            "Cookie%3A ",
            "Set-Cookie%3A ",
            "Authorization%3A ",
            "X-Vault-Token: ",
        )
        ends = ("=", ";", ",", "%3D", "==", "")
        breaks = ("\n", "\r\n", "\n\n", "\n ", " ", " \u00b7 ", "\u2028", "\x1b[0m\n")
        hidden = 0
        for label, end, split, (first, second) in itertools.product(
            labels, ends, breaks, ((12, 20), (20, 12))
        ):
            make = maker(f"grid {label}{end}{split}{first}")
            value, key = make(first), make(second)
            said = f"ok line\n{label}{value}{end}{split}{key}\nready to ship"
            for login in (value + end, value):
                known = called(inside_ssh(NESTS[0].replace("{}", login)))
                before, after = (prompt_row(said, v) for v in (without(known, login), known))
                hidden += not visible(before, key)
                with self.subTest(label=label, end=end, split=split, login=login == value):
                    # With `==` an older rule takes one `=`, so the login is not found whole.
                    for part in (key, value):
                        self.assertFalse(visible(after, part) and not visible(before, part))
                    self.assertIn("to ship", after)
        self.assertGreater(hidden, 200)

    def test_a_model_is_sent_none_of_an_output_when_the_prompt_joins_a_word_it_has_to_hide(
        self,
    ) -> None:
        # The prompt drops the hidden character, so the name it hides is nowhere in the tail.
        make = maker("joined")
        login, key = make(12) + "=", make(20)
        said = f"ok line\nCookie%3A {login}\npri\x07mary_key={key} and done"
        known = called(inside_ssh(NESTS[0].replace("{}", login)))
        before, after = (prompt_row(said, v) for v in (without(known, login), known))
        self.assertFalse(visible(before, "primary_key") or visible(before, key))
        self.assertFalse(visible(after, "primary_key") or visible(after, key))
        self.assertEqual(MARK, check_results._scrubbed_tail(said, known))

    def test_a_reader_still_sees_the_words_around_the_one_a_prompt_hides(self) -> None:
        # `sent` stands in for the prompt: it hides `ready` only while the older answer is whole.
        def sent(tail: str) -> str:
            return re.sub(r"\bready\b", MARK, tail) if "older" in tail else tail

        for said, nested, held in (
            (
                "older k=ready already readying",
                "{} k=ready already readying",
                "{} k={} already readying",
            ),
            ("older ready!", "{}ready!", "{}{}!"),
        ):
            shown = rows.HEADERS.cover_tail(
                said, LIMIT, said, said, nested=nested.replace("{}", MARK), read=sent
            )
            with self.subTest(said=said):
                self.assertEqual(held.replace("{}", MARK), shown)

    def test_a_stored_answer_read_again_never_shows_the_value_beside_a_login(self) -> None:
        # The login is the first word after the header's name, and the value goes with that word.
        for end in ("", ","):
            make = maker("stored" + end)
            login, rest = make(12), make(20)
            known = called(inside_ssh(NESTS[0].replace("{}", login + end)))
            said = f"It ran Authorization%3A {login} {rest} to ship"
            for values in (without(known, login + end), known):
                stored = value_scrub.finished(said, said, values).text
                with self.subTest(end=end, held=values is known):
                    self.assertFalse(visible(rows.safe_text(stored, 800), rest))

    def test_a_reader_never_sees_the_key_after_a_cookie_only_a_login_hides(self) -> None:
        for label in ("Cookie: ", *ENCODED_COOKIES):
            make = maker("only " + label)
            login, key = make(12) + "!" + make(12), make(32)
            known = called(inside_ssh(NESTS[0].replace("{}", login)))
            text = check_results._scrubbed_tail(f"ok line\n{label}{login}=\n{key}", known)
            with self.subTest(label=label):
                self.assertFalse(visible(text, key) or visible(text, login))

    def test_a_reader_never_sees_the_rest_of_a_cookie_the_output_cut_stands_before(self) -> None:
        # The cut makes a name of `xxCookie:`, so the cookie is found only once the output is cut.
        make = maker("named by the cut")
        login, rest = make(12), make(12)
        end = f"Cookie: {login}~{rest}=\n" + "ok " * LIMIT
        text = check_results._scrubbed_tail(
            "ok " * 90 + "xx" + end[:LIMIT], called(inside_ssh(NESTS[0].replace("{}", login)))
        )
        self.assertFalse(visible(text, rest) or visible(text, login))
        self.assertTrue(text.endswith(end[:LIMIT][-90:]))

    def test_a_reader_never_sees_the_end_of_a_long_nested_login_the_output_ends_at(self) -> None:
        for sizes, lead, after in itertools.product(
            ((9, LIMIT + 1), (9, LIMIT + 15), (9, 900), (LIMIT + 5, LIMIT + 5), (LIMIT + 5, 900)),
            ("", "ok " * 80),
            ("", "\n", " ok"),
        ):
            make = maker(f"long {sizes}")
            value = " ".join(make(size) for size in sizes)
            script = inside_ssh(NESTS[0].replace("{}", value))
            # A call's own values cut the output before the logins are searched for.
            for whose, known in (
                ("call", shell_calls._ShellCall(0.0, "", {"command": script}).masked_values),
                ("session", called(script)),
            ):
                shown = check_results._scrubbed_tail(lead + value + after, known)
                with self.subTest(sizes=sizes, lead=bool(lead), after=after, whose=whose):
                    self.assertFalse(any(visible(shown, word) for word in value.split()))
                    self.assertTrue(shown.endswith(MARK + after))

    def test_a_reader_still_sees_output_whose_label_compass_spells_its_own_way(self) -> None:
        # `toke<b>n=` is written `token=`, so the answer's masks have no place in the output. The
        # output is not cut, and starts with a mark because it repeats text Compass wrote.
        make = maker("label")
        key, login = make(32), make()
        known = called(inside_ssh(NESTS[0].replace("{}", login)))
        shown = check_results._scrubbed_tail(
            f"{MARK} opened\ntoke<b>n={key}\nused {login} and it passed", known
        )
        self.assertEqual(f"{MARK} opened\ntoken={MARK}\nused {MARK} and it passed", shown)

    def test_a_reader_never_sees_a_nested_login_in_the_path_a_command_wrote(self) -> None:
        value = maker("redirect")()
        script = inside_ssh(NESTS[0].replace("{}", value))
        for path, published in ((f"/repo/out-{value}.txt", None), ("/repo/out.txt", "out.txt")):
            call = shell_calls._ShellCall(
                0.0, "", {"command": f"{script} && ruff check a.py > {path}"}
            )
            written = {
                call.written_path(path, at, "/repo", "/repo") for at in range(len(call.parts))
            }
            with self.subTest(names_the_login=published is None):
                self.assertTrue(written == {published})

    def test_a_reader_gets_the_same_output_when_a_scrub_with_nothing_to_find_stops_early(
        self,
    ) -> None:
        choose = random.Random(4)
        make = maker("early")
        letters = "abXY12'\"\\ -_./@+!:,\x1b[1m\x9b" + MARK[0]
        every_stand_in = "".join(value_scrub._SCRUB_STAND_INS)
        heavy = "x" * (value_scrub.SCRUB_SPELLING_MASS_MAX // 2)

        def word() -> str:
            return "".join(choose.choices(letters, k=choose.randrange(3, 9)))

        stopped = withheld = 0
        for number in range(1200):
            values = [" ".join(word() for _ in range(choose.randrange(1, 4))) for _ in range(2)]
            values += [MARK[:5]] * (number % 40 == 0) + [heavy] * (number % 300 == 1)
            pieces = [choose.choice((*values, word(), make(), MARK))[:40] for _ in range(4)]
            text = choose.choice(("", " ", "-p", "me:", "\x1b[1m")).join(pieces)
            text += every_stand_in * (number % 60 == 2)
            for prose, whole in itertools.product((False, True), repeat=2):
                early = value_scrub._base_scrub(text, values, prose=prose, whole=whole)
                with mock.patch.object(value_scrub, "_LOOKED_FOR_FIRST", -1):
                    full = value_scrub._base_scrub(text, values, prose=prose, whole=whole)
                stopped += early.text == text
                withheld += not early.complete
                with self.subTest(number=number, prose=prose, whole=whole):
                    self.assertTrue(early == full)
        self.assertGreater(min(stopped, withheld), 0)

    def test_a_reader_never_sees_older_output_because_a_nested_login_is_hidden(self) -> None:
        # Each older character is different, so any that shows counts once.
        older = "".join(chr(0x4E00 + i) for i in range(2 * LIMIT))
        commands = [command for command, _ in NAMED.values()]
        found = 0
        for number, command in enumerate((*commands, *SCRAMBLED)):
            make = maker(f"older {number}")
            for size, script in itertools.product((4, 5, 8, 20), (True, False)):
                first, *rest = command.split("{}")
                raw = first + "".join(make(size) + part for part in rest)
                known = masked_values(words_of(raw, script=script))
                before = EchoValues(list(known), known.earlier)
                before.added, before.late = known.added, known.late
                found += len(known.nested)
                for pad in (0, 29, 58):
                    output = older + raw + "\n" + "x" * pad
                    with shared_scans():
                        shown = set(check_results._scrubbed_tail(output, known))
                        cut = set(check_results._scrubbed_tail(output, before))
                    with self.subTest(number=number, size=size, script=script, pad=pad):
                        self.assertFalse(shown & set(older) - cut)
        self.assertGreater(found, 0)

    def test_a_reader_never_sees_a_small_word_more_because_a_nested_login_holds_it(self) -> None:
        # A prompt lets its own small words show, and only the older values decide which.
        prompt = f"agy -p 'Fake88x With with From from {maker('prompt')()}'"
        for word, other in itertools.product(("With", "with", "From"), ("", "Fake77x")):
            for form in ("{0}", "{0} {1}", "{1} {0}", "{1}{0}"):
                login = form.format(word, other).strip()
                ran = called(inside_ssh(NESTS[0].replace("{}", login)))
                known = value_scrub.joined_values((called(prompt), ran))
                before = value_scrub.joined_values((called(prompt), without(ran, login)))
                for said in (
                    f"It had {login} here.",
                    f"It ran mysql -p{login} first.",
                    f"It typed {login.replace(' ', chr(10))} and {word} too.",
                    f"It used me:{login}@host.",
                ):
                    for cap in (300, *range(8, 28, 3)):
                        shown = explained(said, known, cap)
                        held = explained(said, before, cap)
                        with self.subTest(login=login, said=said, cap=cap):
                            # The same answer with more of it masked, and nothing put back.
                            pieces = map(re.escape, shown.split(MARK))
                            self.assertRegex(held, "(?s)^" + ".*".join(pieces) + "$")
        # A password that is the word itself is not shown, though a prompt holds it as well.
        for word in ("With", "From"):
            known = value_scrub.joined_values(
                (called(prompt), called(inside_ssh(NESTS[0].replace("{}", word))))
            )
            with self.subTest(word=word):
                self.assertEqual(f"It had {MARK} here.", explained(f"It had {word} here.", known))

    def test_a_reader_still_sees_ordinary_words_beside_a_login(self) -> None:
        for command, said in (
            # The quote inside belongs to the password, so its first word is not one of its own.
            ("redis-cli -a 'pass\" word77'", "pass it on"),
            ("say \"hi\n- redis-cli -a 'pass\" word77'", "pass it on"),
            ("redis-cli x \"redis-cli -a 'word77'\" && run tests", "run tests"),
            # No quote of its own, so it has not run past one.
            ('-ptests"', "tests pass"),
            # An apostrophe, and the possessive of an option.
            ('echo "don\'t use mysql -p here" && ls', "use it here"),
            ('git commit -m "mysql -p\'s prompt is gone" && ls', "prompt is gone"),
            ('grep -e "redis-cli -a README.md" notes', "notes ready"),
            # An escaped quote inside a password that closes its own is part of the password.
            ('redis-cli x "redis-cli -a \'Release\\" word77\' ping" && ls', "The Release is out"),
            # Three characters are too short to search for.
            (NESTS[0].replace("{}", "abc"), "abc ready"),
        ):
            known = masked_values(["sh", "-c", command])
            with self.subTest(command=command):
                self.assertEqual(said, value_scrub.scrub_values(said, known))
                self.assertEqual(said, check_results._scrubbed_tail(said, known))

    def test_a_reader_never_sees_a_nested_login_in_output_another_command_printed_first(
        self,
    ) -> None:
        value = maker("cached")()
        known = masked_values(["sh", "-c", NESTS[0].replace("{}", value)])
        text = f"value {value} ok"
        # The older values alone leave it readable. That answer must not be reused.
        self.assertTrue(value in check_results._scrubbed_tail(text, EchoValues(list(known), [])))
        self.assertFalse(value in check_results._scrubbed_tail(text, known))

    def test_a_reader_gets_no_output_when_a_nested_login_was_not_searched_for(self) -> None:
        value = maker("unfinished")(40)
        known = masked_values(["sh", "-c", NESTS[0].replace("{}", value)])
        only = value_scrub.MaskedValues(nested=[value])
        # Room for nothing: the list of nested logins alone is over it.
        with mock.patch.object(value_scrub, "SCRUB_SPELLING_MASS_MAX", 8):
            self.assertEqual(check_results.TAIL_WITHHELD, check_results._scrubbed_tail("ok", known))
            self.assertEqual(check_results.TAIL_WITHHELD, check_results._scrubbed_tail("ok", only))
            self.assertFalse(value_scrub.scrub("ok", only).complete)
            self.assertFalse(value_scrub.finished("ok", "ok", only).complete)


if __name__ == "__main__":
    unittest.main()
