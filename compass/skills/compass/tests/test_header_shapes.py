"""Header values with no name, no scheme word or an unusual header, and a Codex answer's lines.

Values are made here, and a failure never prints one."""

from __future__ import annotations

import itertools
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from compass_runtime import (
    check_results,
    codex_transcripts,
    semantic_history,
    sessions,
    shell_calls,
    value_scrub,
)
from compass_runtime.redaction import header_masks, prose, rows
from compass_runtime.redaction.words import mask_words, masked_values

from . import redaction_compositions as compositions
from . import steps
from .support import make_config
from .test_header_redaction import HeaderCase, made
from .test_header_redaction import word as made_word

SHAPES = {
    "a cookie with no name": "Cookie: {}=",
    "a key where the scheme belongs": "Authorization: {} region=west",
    "a Vault token": "X-Vault-Token: {}",
    "a later Digest field": 'Proxy-Authorization: Digest nc=1, response="{}"',
    "a field under joined headers": "--Set-Cookie:: --X-Auth-Key:\n-Proxy-Authorization:id={}",
}
# One shell word for each shape, as a command holds it.
ARGUMENTS = (
    "'Cookie: {}='",
    "'Authorization: {} region=west'",
    "'X-Vault-Token: {}'",
    "'Proxy-Authorization: Digest nc=1, response=\"{}\"'",
)


def key() -> str:
    """A digit inside it: letters with digits only at the end can read as a word and a year."""
    return made(15) + made(17)


def codex_answer(*blocks: str) -> str | None:
    """The last answer a Codex session's row shows, from its transcript."""
    payload = {
        "type": "message",
        "role": "assistant",
        "phase": "final_answer",
        "content": [{"type": "output_text", "text": text} for text in blocks],
    }
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "rollout.jsonl"
        path.write_text(json.dumps({"type": "response_item", "payload": payload}) + "\n")
        shown: str | None = codex_transcripts.analyze_codex_transcript(make_config(), str(path))[
            "last_output"
        ]
        return shown


class HeaderShapeTest(HeaderCase):
    def test_a_reader_never_sees_a_value_in_one_of_these_header_shapes(self) -> None:
        for shape, form in SHAPES.items():
            for _ in range(3):
                value = key()
                self.private(form.format(value), value, shape=shape)

    def test_a_reader_never_sees_the_value_however_the_header_is_spelled(self) -> None:
        for form in (
            "Set-Cookie: {}=",
            "Cookie: {}==",
            "Cookie: theme=dark; {}=",
            "Cookie: theme,{}=",
            'Cookie: "{}="',
            "cookie:{}=",
            "Cookie%3A%20{}%3D",
            "Proxy-Authorization: {} region=west",
            "AUTHORIZATION: {} region=west, zone=2",
            "x-vault-token:{}",
            "X-VAULT-TOKEN: {}",
            '{{"X-Vault-Token": "{}"}}',
            "X-Vault-Token%3A%20{}",
            "X-Vault-Token:\n  {}",
            "-X-Vault-Token: {}",
            'Authorization: Digest nc=1, qop=auth, response="{}", opaque=1',
            "Authorization: Digest nc=1, response={}",
            "authorization: nc=1, response='{}'",
            "`Cookie: {}=`",
            "Sent `Set-Cookie: {}==`.",
            "Cookie: {}=.",
            "Cookie: {}=!",
            "Cookie: {}=:",
            "*Cookie: {}=*",
            "Cookie%3A%20{}%3D`",
        ):
            value = key()
            self.private(form.format(value), value, form=form)

    def test_a_reader_never_sees_the_value_when_the_output_prints_it_again(self) -> None:
        for argument, form in itertools.product(
            ARGUMENTS,
            (
                "curl -H {} https://example.org/x",
                "git log $(curl -H {} example.org)",
                "make build && curl --header {} example.org | jq .",
            ),
        ):
            value = key()
            command = form.format(argument.format(value))
            call = shell_calls._ShellCall(0.0, "/work", {"command": command})
            shown = check_results._scrubbed_tail(f"+ {value}\nok", call.masked_values)
            with self.subTest(argument=argument, form=form):
                self.assertFalse(value in shown)
                self.assertTrue(shown.endswith("ok"))
                self.assertIsNone(call.written_path(f"out-{value}.txt", 1, "/work"))

    def test_a_reader_never_sees_a_value_a_command_in_a_command_sent(self) -> None:
        # The line around it holds the words of a `Vault` header too, but not of these two.
        for argument, form in itertools.product(
            (ARGUMENTS[0], ARGUMENTS[3]),
            (
                "git log $(echo $(curl -H {} example.org))",
                'git log "$(cat <(curl -H {} example.org))"',
                "sh -c 'make test' $(curl -H {} example.org)",
                "TOKEN=$(curl -H {} example.org) bash -c 'make test'",
            ),
        ):
            value = key()
            command = form.format(argument.format(value))
            call = shell_calls._ShellCall(0.0, "/work", {"command": command})
            shown = check_results._scrubbed_tail(f"+ {value}\nok", call.masked_values)
            with self.subTest(argument=argument, form=form):
                self.assertFalse(value in shown)
                self.assertTrue(shown.endswith("ok"))

    def test_a_reader_never_sees_the_rest_of_a_header_value_that_starts_with_a_sent_one(
        self,
    ) -> None:
        # The new mask went on first, and the longer value was then not found again as a whole.
        for argument, name, join in itertools.product(
            (ARGUMENTS[0], ARGUMENTS[3]),
            ("X-Auth-Key: ", "X-Api-Key:\n", "Authorization:\n"),
            "~%=!",
        ):
            first, rest = key(), key()
            command = f"curl -H {argument.format(first)} example.org"
            call = shell_calls._ShellCall(0.0, "/work", {"command": command})
            whole = first + join + rest
            shown = check_results._scrubbed_tail(
                f"{name}{whole}\nthen {whole} ok", call.masked_values
            )
            with self.subTest(argument=argument, name=name, join=join):
                self.assertFalse(compositions.visible(shown, first))
                self.assertFalse(compositions.visible(shown, rest))
                self.assertTrue(shown.endswith(" ok"))

    def test_a_reader_is_told_when_the_values_of_the_last_step_were_not_all_searched(self) -> None:
        values = check_results._CallValues()
        values.late = {key()}
        with mock.patch.object(value_scrub, "SCRUB_SPELLING_MASS_MAX", 8):
            self.assertEqual(
                check_results.TAIL_WITHHELD, check_results._scrubbed_tail("ready", values)
            )
            known = value_scrub.MaskedValues(late=values.late)
            self.assertFalse(value_scrub.finished("ready", "ready", known).complete)

    def test_a_reader_never_sees_the_end_of_a_longer_value_that_starts_with_a_token(self) -> None:
        # Searched for in one list, the token is found first and the rest of the long one stays.
        for longer in ("X-Auth-Key:", "--password="):
            token, rest = key(), key()
            words = ["http", f"{longer}{token}.{rest}", f"X-Vault-Token:{token}"]
            shown = value_scrub.scrub_values(f"sent {token}.{rest} ok", masked_values(words))
            with self.subTest(longer=longer):
                self.assertFalse(token in shown or rest in shown)
                self.assertTrue(shown.endswith(" ok"))

    def test_a_reader_of_several_sessions_never_sees_a_token_one_of_them_sent(self) -> None:
        token = key()
        joined = value_scrub.joined_values(
            [
                value_scrub.MaskedValues(
                    late=masked_values(["http", f"X-Vault-Token:{token}"]).late
                ),
                frozenset({key()}),
            ]
        )
        for values in (joined, value_scrub.explanation_values(joined)):
            self.assertFalse(token in value_scrub.scrub_values(f"echo {token}", values))
            self.assertFalse(token in value_scrub.finished(f"echo {token}", "echo", values).text)

    def test_a_reader_never_sees_a_token_that_an_unrelated_call_printed_first(self) -> None:
        # The first call's shown output is kept, and is the wrong answer for the second.
        token = key()
        text = f"+ {token}\nok"
        for command, seen in (("make build", True), (f"http x X-Vault-Token:{token}", False)):
            call = shell_calls._ShellCall(0.0, "", {"command": command})
            shown = check_results._scrubbed_tail(text, call.masked_values)
            self.assertEqual(seen, token in shown)

    def test_a_reader_keeps_every_older_search_as_it_was(self) -> None:
        # A new, shorter value in an older list could be found first inside a longer one.
        token = key()
        values = masked_values(["http", f"X-Auth-Key:{token}.{key()}", f"X-Vault-Token:{token}"])
        self.assertFalse(token in values or token in values.added)
        self.assertTrue(token in values.late)

    def test_a_reader_never_sees_a_value_a_stored_page_hid_when_it_was_read_again(self) -> None:
        # The new mask takes the header's value, which was the cue for the line below it.
        for form in ("Cookie: {}=\n id=x%2D{}", "Cookie: {}=\n id=x,{}%3D"):
            value = key()
            page = rows.redact_secrets(form.format(key(), value))
            for shown in (rows.safe_text(page, 4096), prose.mask_prose(page)):
                with self.subTest(form=form):
                    self.assertFalse(compositions.visible(shown, value))

    def test_a_reader_never_sees_a_word_a_row_hid_below_a_cookie(self) -> None:
        # On one line the word below reads as the value of the name in the cookie. The page shows
        # it, and a row or a result made from that page did not.
        for form in (
            "Cookie: {}=\n{} ok",
            "Cookie: theme=dark; {}=\r\n{} ok",
            "Cookie%3A%20{}%3D\n{} ok",
        ):
            below = made_word()
            raw = form.format(key(), below)
            page = rows.redact_secrets(raw)
            session = {"harness": "codex", "sid": "s", "last_activity": 5.0, "state": "done"}
            result = semantic_history._final_output_events(
                [session | {"last_output": codex_answer(raw)}]
            )
            with self.subTest(form=form):
                self.assertTrue(below in page)
                if "%" not in form:  # The base shows this one on every row.
                    self.assertFalse(below in rows.safe_text(page, 4096))
                    self.assertFalse(below in result[0]["summary"])

    def test_a_reader_never_sees_a_bare_key_on_the_line_below_a_cookie(self) -> None:
        for form in ("Cookie: {}=\n{} ok", "Cookie: {}=\r\n {}", "Set-Cookie: {}=\n{}"):
            value = key()
            raw = form.format(key(), value)
            self.private(raw, value, surfaces="page clip row model output", form=form)
            self.assertFalse(compositions.visible(codex_answer(raw) or "", value))

    def test_a_reader_never_sees_what_a_row_hid_further_after_a_cookie(self) -> None:
        # On one line the quote that closes the cookie opens a value, and other headers are in it.
        # Without a quote, the row reads less in the joined line than the page's own reading does.
        for form in (
            '{{"Cookie": "{}="}} ok\nCookie: b={}\nid={}"',
            "Cookie: {}=\"\n'maple' {}\nid={}\"",
            "Cookie: {}=%20;\n\nid=x%2D{}:",
        ):
            values = [key() for _ in range(form.count("{}"))]
            page = rows.redact_secrets(form.format(*values))
            with self.subTest(form=form):
                self.assertFalse(compositions.visible(rows.safe_text(page, 4096), values[-1]))

    def test_a_reader_never_sees_the_end_of_a_token_the_output_cut_left(self) -> None:
        size = check_results.TOOL_REPORT_TAIL_CHARS
        for form in ("X-Vault-Token: {}", 'Authorization: Digest nc=1, response="{}"'):
            value = key()
            rest = ("\n" + "ordinary words " * size)[: size - 12]
            shown = check_results._scrubbed_tail(form.format(value) + rest, [])
            with self.subTest(form=form):
                self.assertFalse(compositions.visible(shown, value))
                self.assertTrue(shown.endswith(rest[-200:]))

    def test_a_reader_still_sees_ordinary_words_beside_these_headers(self) -> None:
        for raw, phrase in (
            ("Cookie: chocolate chip", "chocolate chip"),
            ("The Cookie: header is optional", "header is optional"),
            ("Set `X-Vault-Token:` before the call", "` before the call"),
            ("X-Vault-Token: required for every call", "required for every call"),
            ("X-Vault-Token: $VAULT_TOKEN", "$VAULT_TOKEN"),
            ("X-Vault-Token: <token>", "<token>"),
            ("| X-Vault-Token: | the login for Vault |", "the login for Vault"),
            ("X-Vault-Token:\n  required\nnext", "required"),
            ("X-Vault-Token: s3 bucket name", "bucket name"),
            ("-X-Vault-Token:\r\n\tdocumentation", "documentation"),
            ("Authorization: required by=design", "required"),
        ):
            self.readable(raw, phrase, surfaces="page clip row model direction output")

    def test_a_reader_still_sees_the_name_of_a_cookie_that_looks_like_a_key(self) -> None:
        # An older mask stands after this name too, as it does after a lone value in backticks.
        for form in ("Cookie: {}={}", "Cookie: {}=.{}", "Cookie: a=b; {}={}; Path=/"):
            name, value = key(), key()
            raw = form.format(name, value)
            self.readable(raw, name, surfaces="page clip row output", form=form)
            self.private(raw, value, surfaces="page clip row output", form=form)

    def test_a_reader_still_sees_the_next_line_after_a_hidden_value(self) -> None:
        for form, phrase in (
            ("Cookie: {}=\nHost: example.org", "Host: example.org"),
            ("X-Vault-Token: {}\nHost: example.org", "Host: example.org"),
            ("X-Vault-Token: {}\nthe build passed", "the build passed"),
            ("Cookie: {}=\nthe build passed", "the build passed"),
            ("Cookie: theme=dark; {}=\nretry the call", "retry the call"),
            ("Cookie: {}=\n-p 8080", "-p 8080"),
            ("Cookie: {}=\n--verbose", "--verbose"),
            ("cookie: {}=\nhost: example.org", "host: example.org"),
            ("curl -H 'Cookie: {}='\nNext: open the request", "Next: open the request"),
            ('{{"Cookie": "{}="}} ok\nCookie: b=maple\nretry the call"', "retry the call"),
            ("Cookie: {}=\"\nsay 'maple' and\nretry the call\"", "retry the call"),
            *(
                (f"Cookie: {{}}=\n{name}{made()}", name)
                for name in ("X-Auth-Key: ", "Cookie: id=", "X-Vault-Token%3A%20")
            ),
        ):
            value = key()
            raw = form.format(value)
            self.readable(raw, phrase, surfaces="page clip output", form=form)
            self.private(raw, value, form=form)
            self.assertTrue(phrase in (codex_answer(raw) or ""))
            self.assertFalse("\u2026\u2026" in rows.safe_text(raw, 4096))

    def test_a_reader_still_sees_a_plain_field_of_a_login_the_output_prints_again(self) -> None:
        for raw, words in (
            ("Authorization: SharedKeyLite region=west", ("region", "west")),
            (
                "Authorization: Digest nc=1, qop=auth, algorithm=SHA-256, realm=ReleaseNotes",
                ("auth", "SHA-256", "ReleaseNotes"),
            ),
            (
                "Proxy-Authorization: Digest username=maple, realm=west, uri=/v2/status",
                ("maple", "west", "/v2/status"),
            ),
            ("Authorization: region=west, zone=documentation", ("documentation",)),
            (f'Authorization: Digest realm="{(realm := key())}"', (realm,)),
            ("X-Vault-Token: $VAULT_TOKEN", ("VAULT_TOKEN",)),
            ("Cookie: chocolate=", ("chocolate",)),
        ):
            values = masked_values(["curl", "-H", raw])
            for word in words:
                with self.subTest(raw=raw.replace(realm, "{}")):
                    self.assertTrue(value_scrub.scrub_values(f"say {word}", values).endswith(word))

    def test_a_reader_never_sees_a_value_below_a_header_quoted_in_another(self) -> None:
        # The quoted header's name is the cue for the line under it.
        value = key()
        raw = f"-Authorization: id='Authorization=maple742815=\r\n {value} end'\nX-Vault-Token: {key()}"
        page = rows.redact_secrets(raw)
        self.assertFalse(compositions.visible(prose.mask_prose(page), value))


class CodexAnswerTest(unittest.TestCase):
    """The answer a Codex session's row shows is filtered as one text."""

    def test_a_reader_never_sees_a_key_on_the_line_below_its_header(self) -> None:
        for name, gap in itertools.product(
            ("X-Auth-Key", "X-Api-Key", "X-Vault-Token"), ("\n", "\r\n", "\n  ")
        ):
            value = key()
            shown = codex_answer(f"Sent:\n{name}:{gap}{value}\nThe call passed.") or ""
            with self.subTest(name=name, gap=repr(gap)):
                self.assertFalse(compositions.visible(shown, value))
                self.assertTrue(shown.startswith("Sent:\n"))
                self.assertTrue(shown.endswith("\nThe call passed."))

    def test_a_reader_never_sees_the_body_of_a_private_key(self) -> None:
        body = [made(64) for _ in range(4)]
        kind = "PRIVATE KEY"
        shown = codex_answer(
            "\n".join(["Wrote", f"-----BEGIN {kind}-----", *body, f"-----END {kind}-----"])
        )
        self.assertFalse(any(compositions.visible(shown or "", line) for line in body))
        self.assertTrue((shown or "").startswith("Wrote\n"))

    def test_a_reader_never_sees_the_first_half_of_a_value_the_limit_cut(self) -> None:
        limit = sessions.LAST_OUTPUT_CAP_CHARS
        for form, room in itertools.product(
            ("X-Auth-Key:\n{}", "X-Vault-Token: {}", "password={}"), (12, 20, 30, 40)
        ):
            value = key()
            lead = ("ordinary words\n" * limit)[: limit - room - 1] + "\n"
            shown = codex_answer(lead + form.format(value) + "\nlater words") or ""
            with self.subTest(form=form, room=room):
                self.assertFalse(compositions.visible(shown, value))
                self.assertTrue(shown.startswith(lead[:-1]))
                self.assertLessEqual(len(shown), limit)

    def test_a_reader_never_sees_words_from_past_the_limit_because_a_key_was_hidden(self) -> None:
        limit = sessions.LAST_OUTPUT_CAP_CHARS
        text = f"X-Auth-Key:\n{key()}\n" + "ordinary words\n" * limit
        shown = codex_answer(text[:limit] + "\nPast the limit") or ""
        self.assertTrue("ordinary words" in shown)
        self.assertFalse("Past" in shown)

    def test_a_reader_never_sees_a_word_past_where_the_lines_alone_were_cut(self) -> None:
        # Two masks that touch are written as one, and a new mask is shorter than its value.
        limit, count = sessions.LAST_OUTPUT_CAP_CHARS, 60
        mark = "\u2026REDACTED"
        for form, alone in (
            ("Authorization: {}\u200bX-Api-Key: {}", f"Authorization: {mark} {mark}"),
            ("Cookie: {}=", f"Cookie: {key()}="),
        ):
            lines = [form.format(key(), key()) for _ in range(count)]
            text = "\n".join([*lines, " ".join(f"w{i:05d}" for i in range(900))])
            whole = (limit - count * len(alone + "\n")) // len("w00000 ")
            shown = codex_answer(text) or ""
            with self.subTest(form=form):
                self.assertTrue(f"w{whole - 1:05d}" in shown)
                self.assertFalse(f"w{whole:05d}" in shown)

    def test_a_reader_never_sees_part_of_a_private_key_the_limit_cut(self) -> None:
        limit = sessions.LAST_OUTPUT_CAP_CHARS
        kind = "PRIVATE KEY"
        for room in range(10, 400, 39):
            body = [made(64) for _ in range(5)]
            block = "\n".join([f"-----BEGIN {kind}-----", *body, f"-----END {kind}-----"])
            lead = ("ordinary words\n" * limit)[: limit - room - 1]
            shown = codex_answer(f"{lead}\n{block}\nlater") or ""
            with self.subTest(room=room):
                self.assertFalse(any(compositions.visible(shown, line) for line in body))
                self.assertTrue(shown.startswith(lead))

    def test_a_reader_never_sees_a_value_the_answer_repeats_further_down(self) -> None:
        for form in ("X-Vault-Token: {0}\nthen {0} ok", "Cookie: {0}=\nthen {0} ok"):
            value = key()
            shown = codex_answer(form.format(value)) or ""
            with self.subTest(form=form):
                self.assertFalse(compositions.visible(shown, value))
                self.assertTrue(shown.endswith(" ok"))

    def test_a_reader_never_sees_a_key_under_a_header_that_follows_a_hidden_login(self) -> None:
        # The word under the first header hides only beside the second one's value, and back.
        for form in (
            "Authorization:\nviolet742815Marigold\nX-Api-Key:\n{}",
            "Authorization:\r\n violet742815Marigold\n\nSet-Cookie: id=\n{}; Path=/",
            "'Authorization': 'violet742815Marigold'\nX-Api-Key:\r\n\n{}\nAuthorization:",
        ):
            value = compositions.value(1, "login", "plain")
            shown = codex_answer(form.format(value)) or ""
            with self.subTest(form=form):
                self.assertFalse(compositions.visible(shown, value))

    def test_a_reader_still_sees_an_answer_with_hidden_characters_beside_a_value(self) -> None:
        value = key()
        shown = codex_answer(f"Ready.\n'Authorization'\u200b\t: '{value}'\nall fine") or ""
        self.assertFalse(compositions.visible(shown, value))
        self.assertTrue(shown.startswith("Ready.\n") and shown.endswith("\nall fine"))

    def test_a_reader_still_sees_an_answer_with_a_hidden_character_in_a_name(self) -> None:
        # The filter drops the character with the name it joins, and the page keeps it elsewhere.
        for char, form in itertools.product(
            ("\u2060", "\u00ad", "\u200d", "\u200c", "\ufeff", "\ufe0f"),
            (
                "pass{}word={}",
                "X-Vault-To{}ken: {}",
                '"api{}_key": "{}"',
                "Authorization{}: Bearer {}",
            ),
        ):
            value = key()
            shown = codex_answer(f"Ready.\n{form.format(char, value)}\nall fine") or ""
            with self.subTest(char=ascii(char), form=form):
                self.assertFalse(compositions.visible(shown, value))
                self.assertTrue(shown.startswith("Ready.\n") and shown.endswith("\nall fine"))
                shown = codex_answer(f"Sent {form.format(char, value)}") or ""
                self.assertTrue(shown.startswith("Sent "))

    def test_a_reader_still_sees_the_name_after_a_quoted_cookie(self) -> None:
        # The answer is covered twice, and the first time it is not finished.
        cookie, value = key(), key()
        shown = codex_answer(f'Cookie%3A%20{cookie}%3D"\u2028password={value}"') or ""
        self.assertFalse(compositions.visible(shown, cookie) or compositions.visible(shown, value))
        self.assertTrue("password=" in shown)

    def test_a_reader_loses_only_the_line_that_does_not_line_up(self) -> None:
        value = key()
        shown = codex_answer(f"Ready.\npass<b>word</b>: {value}\nall fine") or ""
        self.assertFalse(compositions.visible(shown, value))
        self.assertTrue(shown.startswith("Ready.\n") and shown.endswith("\nall fine"))

    def test_a_reader_keeps_the_line_breaks_and_what_each_line_alone_hid(self) -> None:
        answer = "Ready.\n\n- one\n\n\n  - two\n\tthree\n"
        self.assertEqual(answer.replace("\t", " "), codex_answer(answer))
        self.assertEqual("one\ntwo", codex_answer("one", "two"))
        first, second = key(), key()
        shown = codex_answer(f"password={first}\nX-Auth-Key:\n{second}\npassword={first}") or ""
        self.assertFalse(first in shown or second in shown)
        self.assertEqual(3, shown.count("\n"))


# Anchored on a short opening: a miss by any other pattern counts as a read to the end.
QUICK_MISSES = (
    header_masks._PHRASE,
    header_masks._COVERED_NAME,
    header_masks._ARGUMENT_FLAG,
    header_masks._KEY_CHARS,
    header_masks._ANY_NAME,
)


class HeaderShapeTimeTest(unittest.TestCase):
    # Steps on every run; process CPU for long runs of these shapes and short values nightly.
    REAL_TIME_TESTS = steps.TIMED

    def test_a_reader_can_open_a_long_run_of_these_headers_promptly(self) -> None:
        value = key()
        for unit in (
            f"Cookie: {value}=\n",
            f"Cookie: theme=dark; {value}=; ",
            f"Authorization: {value} region=west\n",
            f"X-Vault-Token: {value}\n",
            "Authorization: a=1, b=2, c=3, ",
            f"password={value[:9]} ",
        ):
            for clean in (rows.redact_secrets, prose.mask_prose, lambda t: mask_words(t.split())):
                with self.subTest(unit=unit.replace(value, "{}").replace(value[:9], "{}")):
                    steps.linear(
                        self,
                        steps.repeat(unit),
                        clean,
                        small=2_000,
                        big=50_000,
                        watch=(header_masks,),
                        quick=QUICK_MISSES,
                        # Linear measured under 2 s for the slowest; quadratic is minutes.
                        seconds=6.0,
                    )


if __name__ == "__main__":
    unittest.main()
