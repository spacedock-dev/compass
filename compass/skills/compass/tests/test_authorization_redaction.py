"""A person's authorization values never reach published or model-bound text.

Every credential below is made up for this test; no credential store is read.
"""

from __future__ import annotations

import base64
import time
import unittest
from unittest import mock
from urllib.parse import quote as percent_escape

from compass_runtime import (
    check_results,
    shell_calls,
    value_scrub,
)
from compass_runtime.annotation_prompts import direction_review
from compass_runtime.redaction import flags, headers, patterns, recognition, recognizers, rows
from compass_runtime.redaction import prose as redaction_prose
from compass_runtime.redaction import words as redaction_words

from .redaction_surfaces import render


class APersonSharingRepeatedHeaders(unittest.TestCase):
    REAL_TIME_TESTS = True

    def test_a_reader_can_open_output_with_many_encoded_headers_promptly(self) -> None:
        unit = "authorization%3a."
        size = 256 * 1024
        raw = (unit * (size // len(unit) + 1))[:size]
        start = time.process_time()
        rows.redact_secrets(raw)
        self.assertLess(time.process_time() - start, 5.0)


class APersonSharingAuthorization(unittest.TestCase):
    def test_a_reader_opens_a_long_listing_without_scanning_for_absent_headers(self) -> None:
        prefix = "gh" + "p_"
        raw = (prefix + chr(133)) * 200 + " " + prefix + "Q" * 36
        for name in ("_WRAPPED_PARAMS", "_WRAPPED_START", "_WRAPPED_SCHEME"):
            owner = recognizers if name == "_WRAPPED_PARAMS" else headers
            with mock.patch.object(owner, name, wraps=getattr(headers, name)) as pattern:
                for line in (raw, "z " + raw):
                    self.assertTrue(
                        rows.safe_text(line, len(line)).endswith(patterns.SECRET_MARKER)
                    )
                    self.assertFalse(list(headers._wrapped_values(line)))
                self.assertEqual(0, pattern.finditer.call_count)

    def test_a_reader_keeps_wrapped_values_private_in_each_view(self) -> None:
        login = base64.b64encode(b"a:" + b"r" * 3).decode()
        row = rows.safe_text("Authorization: Basic\u2028" + login + " next word", 400)
        self.assertTrue(login not in row and row.endswith(patterns.SECRET_MARKER + " next word"))
        parts = ("Orchid", str(29561), "Birch")
        value = "".join(parts)
        for name in (
            "Proxy-AuThOrIzAtIoN",
            "Author\u0130zation",
            '"Author\u0131zation"',
            "Author\u200bization",
            "-HAuthorization",
        ):
            for gap in (chr(133), "\u2028", "\v"):
                for scheme in ("Basic", "Other", "Digest"):
                    payload = ("response=" if scheme == "Digest" else "") + value
                    raw = name + ": " + scheme + gap + payload
                    for shown in (
                        rows.redact_secrets(raw),
                        rows.safe_text(raw, 400),
                        redaction_prose.mask_prose(raw),
                    ):
                        self.assertTrue(
                            patterns.SECRET_MARKER in shown
                            and not any(part in shown for part in parts)
                        )

    def test_a_reader_keeps_the_exact_sentence_after_a_wrapped_unfinished_scheme(self) -> None:
        for gap in (chr(133), "\u2028", "\n"):
            sentence = "Winter arrives."
            raw = "Authorization: \u0392asic" + gap + sentence
            self.assertTrue(
                rows.safe_text(raw, 400)
                == "Authorization: " + patterns.SECRET_MARKER + " " + sentence
            )

    def assert_shared_text(self, raw: str, expected: str) -> None:
        for surface, shown in (
            ("redact_secrets", rows.redact_secrets(raw)),
            ("mask_prose", redaction_prose.mask_prose(raw)),
            ("safe_text", rows.safe_text(raw, 4_000)),
        ):
            with self.subTest(raw=raw, surface=surface):
                self.assertEqual(expected, shown)

    def assert_private(self, raw: str, value: str) -> None:
        for mask in (rows.redact_secrets, redaction_prose.mask_prose):
            with self.subTest(raw=raw, mask=mask.__name__):
                masked = mask(raw)
                self.assertNotIn(value, masked)
                self.assertIn(patterns.SECRET_MARKER, masked)

    def test_a_reader_can_share_a_header_with_any_non_ascii_scheme_letter(self) -> None:
        for scheme in (
            "\u0392asic",
            "Ba\u0455ic",
            "\uff22asic",
            "\u0392eta",
            "X-雪",
            "Ba\u017fic",
            "Ba%C5%BFic",
        ):
            for spelling in (scheme, percent_escape(scheme, safe="%")):
                for prefix in (
                    f"Authorization: {spelling} ",
                    f'Proxy-Authorization: "{spelling}" ',
                    f"Authorization%3A%20{spelling}%20",
                    f"Authorization%3A+{spelling}+",
                ):
                    raw = prefix + "winter"
                    with self.subTest(raw=raw):
                        for shown in (
                            rows.redact_secrets(raw),
                            rows.safe_text(raw, 4000),
                            redaction_prose.mask_prose(raw),
                        ):
                            self.assertNotIn("winter", shown)
                            self.assertTrue(shown.endswith("…REDACTED"))
                        self.assertNotIn("win", rows.safe_text(raw, len(prefix) + 4))
        self.assert_shared_text(
            "Authorization: %CE%92asic winter", "Authorization: …REDACTED …REDACTED"
        )
        self.assert_shared_text(
            "Authorization: Ba\u017fic Authentication is deprecated here",
            "Authorization: Ba\u017fic …REDACTED is deprecated here",
        )
        self.assert_shared_text(
            "Authorization%3A%20Ba%C5%BFic%20Authentication",
            "Authorization%3A%20Ba%C5%BFic%20…REDACTED",
        )

    def test_a_reader_can_split_a_non_ascii_scheme_from_its_value_in_a_command(self) -> None:
        for scheme in (
            "\u0392asic",
            "Ba\u0455ic",
            "%CE%92eta",
            "\uff22asic",
            '"Basic"',
            "'Negotiate'",
        ):
            words = ["curl", "-H", "Proxy-Authorization:", scheme, "winter", "then"]
            with self.subTest(scheme=scheme):
                self.assertNotIn("winter", redaction_words.mask_words(words))
                self.assertIn("winter", redaction_words.masked_values(words))
        self.assertEqual(
            "Authorization: \u0392asic", redaction_prose.mask_prose("Authorization: \u0392asic")
        )

    def test_a_reader_keeps_a_password_flag_private_after_a_split_header(self) -> None:
        words = ["curl", "-H", "Authorization:", "\u0392asic", "--password", "winter"]
        self.assertEqual(["…REDACTED"] * 3, redaction_words.mask_words(words)[-3:])

    def test_a_reader_can_share_echoes_of_values_inside_a_split_header(self) -> None:
        value = "zq7Wv9Kp"
        for scheme in ("\u0392asic", '"Basic"', "%CE%92asic"):
            for word in (
                f"-p{value}",
                f"-ualice:{value}",
                f"https://alice:{value}@example.test",
                f"X-Api-Key:{value}",
                f"--from-literal=k={value}",
            ):
                words = ["curl", "-H", "Authorization:", scheme, word]
                values = redaction_words.masked_values(words)
                with self.subTest(scheme=scheme, word=word):
                    self.assertIn(value, values)
                    self.assertEqual(
                        "echoed …REDACTED", value_scrub.scrub(f"echoed {value}", values).text
                    )

    def test_a_reader_keeps_the_entire_padded_value_private_after_a_quoted_scheme(self) -> None:
        words = ["curl", "-H", "Authorization:", '"Basic"', "dXM6cA==", "https://example.test"]
        self.assertEqual("…REDACTED", redaction_words.mask_words(words)[4])
        self.assertIn("dXM6cA==", redaction_words.masked_values(words))

    def test_a_reader_sees_no_echo_of_a_split_header_in_a_check_path_or_tail(self) -> None:
        value = "zq7Wv9Kp"
        command = f"curl -H Authorization: \u0392asic -p{value} https://example.test; pytest > out-{value}.log"
        call = shell_calls._ShellCall(0.0, "/work", {"command": command})
        [(_, target, at)] = call.redirect_writes
        self.assertIsNone(call.written_path(target, at, "/work", "/work"))
        tail = check_results._scrubbed_tail(f"connecting with {value}", call.masked_values)
        self.assertEqual("connecting with …REDACTED", tail)

    def test_a_reader_can_discuss_an_unknown_ascii_scheme_or_a_standalone_word(self) -> None:
        for raw in (
            "Authorization: Future winter",
            "\u0392asic winter",
            "Ba\u017fic Authentication",
        ):
            self.assert_shared_text(raw, raw)

    def test_a_reader_can_mention_a_name_after_authorization_in_a_sentence(self) -> None:
        for raw in (
            "Without authorization, José cannot deploy.",
            "After authorization, Zoë merged the branch.",
        ):
            self.assert_shared_text(raw, raw)
            self.assertEqual(raw, rows.redact_clip(raw, 4000))
            self.assertEqual(raw.split(), redaction_words.mask_words(raw.split()))

    def test_a_reader_can_share_quoted_header_arguments_without_the_value(self) -> None:
        for raw in (
            'headers.add("Authorization", "\u0392asic winter")',
            "('Authorization', '\u0392asic winter')",
            'headers.add("Authorization", \u0392asic winter)',
            'headers.add(Authorization, "\u0392asic winter")',
        ):
            expected = raw.replace("winter", "…REDACTED")
            self.assert_shared_text(raw, expected)
            self.assertEqual(expected, rows.redact_clip(raw, 4000))

    def test_a_reader_can_share_a_split_header_ending_at_the_scheme(self) -> None:
        words = ["curl", "-H", "Authorization:", "\u0392asic"]
        self.assertEqual(
            ["curl", "-H", "Authorization:", "…REDACTED"], redaction_words.mask_words(words)
        )

    def test_a_reader_can_discuss_scheme_words_with_non_ascii_digits_or_symbols(self) -> None:
        for raw in ("Authorization: X\uff12 winter", "Authorization%3A%20X-%E2%98%83%20winter"):
            self.assert_shared_text(raw, raw)

    def test_a_reader_keeps_the_first_word_of_an_encoded_value_private(self) -> None:
        self.assert_shared_text(
            "Authorization%3A%20%CE%92asic%20zq7Wv9Kp%20b%20c",
            "Authorization%3A%20%CE%92asic%20…REDACTED",
        )

    def test_a_reader_can_use_mismatched_quotes_in_prose(self) -> None:
        raw = """After authorization, "Basic' mode"""
        self.assert_shared_text(raw, raw)

    def test_a_reader_can_escape_the_space_after_a_quoted_basic_scheme(self) -> None:
        self.assert_shared_text(
            r'Authorization: "Basic"\ winter then', r'Authorization: "Basic"\ …REDACTED then'
        )

    def test_a_reader_can_quote_just_the_scheme_and_keep_the_value_private(self) -> None:
        for scheme in ("Basic", "Ba\u017fic", "Negotiate", "Negot\u0131ate", "%42asic"):
            for quote in ("'", '"'):
                prefix = f"Authorization: {quote}{scheme}{quote} "
                shown = prefix.replace("%42asic", "…REDACTED")
                self.assert_shared_text(prefix + "AbCdEfGh", shown + "…REDACTED")
                self.assertNotIn("AbC", rows.safe_text(prefix + "AbCdEfGh", len(prefix) + 4))
                raw = f"Authorization: {quote}{scheme} AbCdEfGh{quote} then retry"
                expected = raw.replace("AbCdEfGh", "…REDACTED")
                self.assertEqual(expected, rows.redact_secrets(raw))
                self.assertEqual(expected, rows.safe_text(raw, 4000))
                self.assertEqual(
                    expected.replace(quote + " then", " then"), redaction_prose.mask_prose(raw)
                )

    def test_a_person_can_escape_any_letter_of_a_url_encoded_authorization_scheme(self) -> None:
        for scheme, value in (
            ("%42asic", _LOGIN),
            ("Ba%73ic", _LOGIN),
            ("%62%41%C5%BF%c4%b1%43", _LOGIN),
            ("%54o%e2%84%aaen", _LOGIN),
            ("Neg%6ftiate", _LOGIN),
            ("%4eTL%4d", _LOGIN),
            ("%42earer", _LOGIN),
            ("Di%67est", "TestAbCdTestAbCd"),
            ("%53ignature", "Example123"),
            ("%41WS%34%2dHMAC-SHA256", "TestAbCdTestAbCd"),
        ):
            for sep in ("%20", "+"):
                prefix = f"Authorization%3A{sep}{scheme}{sep}"
                self.assert_shared_text(prefix + value, prefix + "…REDACTED")
        for sep in ("%20", "+"):
            raw = f"Authorization%3A{sep}%42asic{sep}Authentication"
            self.assert_shared_text(raw, raw)

    def test_a_person_can_follow_an_escaped_header_with_words_a_url_or_a_line_break(self) -> None:
        value = "TestAbCdTestAbCd"
        for scheme in ("%42asic", "Ba%73ic", "Ba%C5%BFic", "%42a%73%C4%B0c"):
            for before, after in (
                ("", ""),
                ("", " then retry"),
                ("", "\nthen retry"),
                ("curl -H ", " https://example.test"),
            ):
                prefix = f"{before}Authorization: {scheme} "
                raw = prefix + value + after
                expected = prefix + "…REDACTED" + after
                with self.subTest(raw=raw):
                    self.assertEqual(expected, rows.redact_secrets(raw))
                    self.assertEqual(expected.replace("\n", " "), rows.safe_text(raw, 4000))
                    self.assertEqual(expected.replace("\n", " "), redaction_prose.mask_prose(raw))

    def test_a_person_can_read_prose_after_an_escaped_scheme(self) -> None:
        for scheme in ("%42asic", "Ba%73ic"):
            for words in ("Authentication", "JavaScript clients", "TestAbCdTest then retry"):
                raw = f"Authorization: {scheme} {words}"
                self.assert_shared_text(raw, raw)
            raw = f"Authorization: {scheme} TestAbCdTest\nretry"
            self.assertEqual(raw.replace("\n", " "), rows.safe_text(raw, 4000))

    def test_a_person_can_escape_a_scheme_without_losing_its_value_rules(self) -> None:
        for scheme, value in (
            ("%42earer", "tiny"),
            ("%C5%BFignature", "Example123"),
            ("%54oken", _LOGIN),
            ("To%E2%84%AAen", _LOGIN),
            ("%4Eegotiate", _LOGIN),
            ("%4eTLM", _LOGIN),
            ("Di%67est", "tiny"),
            ("Dige%C5%BFt", 'username="Synthetic Reader", response="Synthetic99"'),
            ("%41WS%34%2DHMAC-SHA256", "short"),
        ):
            prefix = f"Authorization: {scheme} "
            self.assert_shared_text(prefix + value + " then retry", prefix + "…REDACTED then retry")
        for scheme in ("Ba%73ic", "%42asic"):
            prefix = f"Authorization: {scheme} "
            raw = prefix + "YWJjZA==;retry now"
            self.assertEqual(prefix + "…REDACTED;retry now", rows.redact_secrets(raw))
            self.assertEqual(prefix + "…REDACTED;retry now", rows.safe_text(raw, 4000))

    def test_a_person_can_put_markup_after_an_escaped_scheme_value(self) -> None:
        for scheme in ("To%6ben", "%42asic", "Ba%C5%BFic"):
            prefix = f"Authorization: {scheme} "
            raw = prefix + "TestAbCd<end>"
            with self.subTest(scheme=scheme):
                self.assertEqual(prefix + "…REDACTED<end>", rows.redact_secrets(raw))
                self.assertEqual(prefix + "…REDACTED<end>", rows.safe_text(raw, 4000))
                self.assertNotIn("TestAbCd", redaction_prose.mask_prose(raw))

    def test_a_person_can_share_an_escaped_basic_login_with_only_one_capital(self) -> None:
        value = base64.b64encode(b"g:ozYb").decode("ascii")
        for scheme in ("%42asic", "Ba%73ic", "Ba%C5%BFic"):
            self.assert_shared_text(f"{scheme} {value}", f"{scheme} …REDACTED")

    def test_a_person_can_split_an_escaped_curl_scheme_and_value_across_arguments(self) -> None:
        for scheme in ("%42asic", "Ba%73ic", "Ba%C5%BFic", "T%6fken", "%42earer"):
            for header in (
                ["curl", "-H", "Authorization:"],
                ["curl", "-H", "Proxy-Authorization:"],
                ["curl", "--header=Authorization:"],
                ["git", "-c", "http.extraheader=Authorization:"],
                ["curl", "-HAuthorization:"],
            ):
                words = [*header, scheme, _LOGIN, "https://example.test"]
                with self.subTest(header=header, scheme=scheme):
                    expected = [*header, scheme, "…REDACTED", words[-1]]
                    self.assertEqual(expected, redaction_words.mask_words(words))
                    self.assertEqual([_LOGIN], redaction_words.masked_values(words))

    def test_a_person_keeps_a_key_that_looks_like_an_escaped_scheme_private(self) -> None:
        for header in ("X-Api-Key:", "Cookie:"):
            words = ["curl", "-H", header, "%42asic", "then"]
            with self.subTest(header=header):
                self.assertEqual(
                    [*words[:3], "…REDACTED", "then"], redaction_words.mask_words(words)
                )
        self.assertEqual(
            "X-Api-Key: …REDACTED then", redaction_prose.mask_prose("X-Api-Key: %42asic then")
        )
        self.assert_shared_text(
            "Authorization: %41Synthetic99 next2", "Authorization: …REDACTED next2"
        )

    def test_a_person_can_wrap_a_basic_value_between_encoded_padding_marks(self) -> None:
        for scheme in ("Basic", "Ba\u017fic", "%42asic", "Ba%C5%BFic"):
            for sep in ("\n", "\r", "\r\n  "):
                for prefix in (f"Authorization: {scheme} ", f"Authorization%3A+{scheme}+"):
                    raw = prefix + "TestAbCdTestAbCdAA%3D" + sep + "%3d then retry"
                    expected = prefix + "…REDACTED then retry"
                    with self.subTest(raw=raw):
                        self.assertEqual(expected, rows.redact_secrets(raw))
                        self.assertEqual(expected, rows.safe_text(raw, 4000))
                        # The prose wrap check masks a whole encoded header split across lines.
                        prose = expected if ":" in prefix else "…REDACTED then retry"
                        self.assertEqual(prose, redaction_prose.mask_prose(raw))
        for raw in (
            "Authorization: Basic TestAbCdTestAbCdAA%3D %3D",
            "Authorization: Basic TestAbCdTestAbCdAA%3D\n%3Details",
            "Authorization: Token TestAbCdTestAbCdAA%3D\n%3D",
            "Authorization: Basic TestAbCdTestAbCdAA\n%3D",
        ):
            expected = raw.replace(raw.split()[2], "…REDACTED")
            with self.subTest(raw=raw):
                self.assertEqual(expected, rows.redact_secrets(raw))
                self.assertEqual(expected.replace("\n", " "), rows.safe_text(raw, 4000))
                self.assertEqual(expected.replace("\n", " "), redaction_prose.mask_prose(raw))

    def test_a_person_can_wrap_encoded_padding_without_a_basic_scheme(self) -> None:
        value = "TestAbCdAA%3D\n%3D"
        password = "password=" + value
        self.assertEqual("password=…REDACTED\n%3D", rows.redact_secrets(password))
        self.assertEqual("password=…REDACTED %3D", rows.safe_text(password, 4000))
        self.assertEqual("…REDACTED …REDACTED", redaction_prose.mask_prose(password))

        header = "Authorization: " + value
        self.assertEqual("Authorization: …REDACTED\n%3D", rows.redact_secrets(header))
        self.assertEqual("Authorization: TestAbCdAA%3D …REDACTED", rows.safe_text(header, 4000))
        self.assertEqual("Authorization: …REDACTED %3D", redaction_prose.mask_prose(header))

    def test_a_person_can_escape_a_curl_header_without_publishing_its_value(self) -> None:
        for scheme in ("Basic", "Token", "Bearer", "Negotiate"):
            value = "dXNlcjpwYXNz"
            self.assert_private(
                f"curl -H Authorization:{scheme}\\ {value} https://example.test", value
            )

    def test_escaped_header_masks_the_token_across_surfaces(self) -> None:
        value = "dXNlcjpzM2NyZXRwYXNzd29yZA=="
        for raw in (
            rf"Authorization:\ Basic\ {value}",
            rf"curl -H Authorization:\ Basic\ {value} https://example.test",
        ):
            expected = raw.replace(value, "…REDACTED")
            self.assertEqual(expected, rows.redact_secrets(raw))
            self.assertEqual(expected, rows.safe_text(raw, 4_000))
            self.assertEqual(
                expected.replace("Authorization:\\", "Authorization:…REDACTED"),
                redaction_prose.mask_prose(raw),
            )

    def test_curl_executable_case_does_not_expose_the_password(self) -> None:
        for command in ("CURL", "CuRl"):
            self.assert_shared_text(
                f"{command} -u user:MadeUpPass99 https://example.test",
                f"{command} -u user:…REDACTED https://example.test",
            )

    def test_curl_masks_the_entire_login_in_direct_user_options(self) -> None:
        for option in ("-u ", "--user ", "--user=", "-u"):
            for quote in ("", "'", '"'):
                raw = f"curl {option}{quote}alice:MadeUpPass99{quote} https://example.test"
                expected = f"curl {option}{quote}…REDACTED{quote} https://example.test"
                self.assertEqual(expected, rows.redact_secrets(raw))
                self.assertEqual(expected, rows.safe_text(raw, 4_000))
                self.assertEqual(
                    f"curl {option}{quote}…REDACTED https://example.test",
                    redaction_prose.mask_prose(raw),
                )

    def test_curl_keeps_literal_example_pairs_and_empty_passwords(self) -> None:
        for option in ("-u ", "--user="):
            for value in ("user:password", "USER:PASS", "admin:", '"user:password"'):
                raw = f"curl {option}{value} https://example.test"
                self.assert_shared_text(raw, raw)
        raw = "curl '--user=user:password' https://example.test"
        self.assert_shared_text(raw, raw)

    def test_curl_masks_a_login_with_an_empty_password_except_the_admin_example(self) -> None:
        for option in ("-u ", "--user=", "-u"):
            for password in ("", "''", '""'):
                self.assert_shared_text(
                    f"curl {option}reader:{password}", f"curl {option}…REDACTED"
                )
            self.assert_shared_text(f"curl {option}admin:", f"curl {option}admin:")
        self.assert_shared_text(
            "curl -u admin:\x00 https://e.test", "curl -u …REDACTED https://e.test"
        )
        self.assert_shared_text(
            "CURL -u admin:\x00 https://e.test", "CURL -u …REDACTED https://e.test"
        )
        self.assert_shared_text("CURL -u reader:''", "CURL -u …REDACTED")

    def test_curl_keeps_base_masking_for_executable_prefixes(self) -> None:
        for program in (r"\curl", r".\curl", r"C:\bin\curl", "!curl", "*curl"):
            self.assert_shared_text(
                f"{program} -u alice:MadeUpPass99 https://e.test",
                f"{program} -u …REDACTED https://e.test",
            )
        for block in ("pre", "p"):
            self.assert_shared_text(
                f"<{block}>curl -u alice:MadeUpPass99</{block}>", f"<{block}>curl -u …REDACTED"
            )
        raw = "CMD=curl -u alice:MadeUpPass99 https://e.test"
        expected = "CMD=curl -u …REDACTED https://e.test"
        self.assertEqual(expected, rows.redact_secrets(raw))
        self.assertEqual(expected, rows.safe_text(raw, 4_000))
        self.assertEqual(
            "CMD=…REDACTED -u …REDACTED https://e.test", redaction_prose.mask_prose(raw)
        )

    def test_curl_url_does_not_start_a_command(self) -> None:
        raw = "The page https://example.test/curl documents --proxy-user format:field"
        self.assert_shared_text(raw, raw)

    def test_curl_keeps_legacy_user_masking_in_dotted_and_url_tokens(self) -> None:
        for program in ("foo.curl", "https://example.test/curl"):
            for flag in ("-u ", "--user="):
                self.assert_shared_text(
                    f"{program} {flag}alice:MadeUpPass99", f"{program} {flag}…REDACTED"
                )

    def test_curl_examples_require_an_unmodified_command_and_word(self) -> None:
        for command in ("cu<!-- note -->rl -u", "curl -\u200bu"):
            raw = f"{command} user:password https://example.test"
            for shown in (
                rows.redact_secrets(raw),
                redaction_prose.mask_prose(raw),
                rows.safe_text(raw, 4_000),
            ):
                self.assertNotIn("user:password", shown)
                self.assertIn("…REDACTED", shown)
        self.assertEqual(
            "curl -u user:…REDACTED", redaction_prose.mask_prose("curl\n-u u\u200bser:password")
        )

    def test_curl_short_option_arguments_do_not_start_user_flags(self) -> None:
        for flag in ("-dmenu", "-omenu", "-sdmenu"):
            raw = f"curl {flag} https://example.test/guide"
            self.assertEqual(raw, rows.redact_secrets(raw))
            self.assertEqual(raw, rows.safe_text(raw, 4_000))
            self.assertEqual(f"curl {flag} https:…REDACTED", redaction_prose.mask_prose(raw))

    def test_curl_prose_keeps_the_base_word_fallback(self) -> None:
        for raw, expected in (
            ("curl -u 'alice:$MadeUpPass99'", "curl -u 'alice:…REDACTED"),
            ("curl -u 'alice:pw(MadeUpPass99)'", "curl -u 'alice:…REDACTED"),
            ("curl -u 'alice:{MadeUpPass99}'", "curl -u 'alice:…REDACTED"),
            (r"curl -u alice:abc\;MadeUpPass99", "curl -u …REDACTED"),
            ('curl -u alice:abc"MadeUpPass99', "curl -u …REDACTED"),
            ("curl\n-u alice:MadeUpPass99", "curl -u alice:…REDACTED"),
            ("curl -u\nalice:MadeUpPass99", "curl -u alice:…REDACTED"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(expected, redaction_prose.mask_prose(raw))
        self.assertEqual(
            ["curl", "--proxy-user", "alice:…REDACTED"],
            redaction_words.mask_words(["curl", "--proxy-user", "alice:MadeUpPass99"], prose=True),
        )

    def test_curl_masks_an_escaped_quote_inside_a_double_quoted_argument(self) -> None:
        for option in ('-u "', '"--user=', '"--proxy-user='):
            raw = rf'curl {option}alice:abc\"MadeUpPass99" https://example.test'
            for mask in (
                rows.redact_secrets,
                redaction_prose.mask_prose,
                lambda s: rows.safe_text(s, 4_000),
            ):
                with self.subTest(raw=raw, mask=mask):
                    self.assertNotIn("MadeUpPass99", mask(raw))
                    self.assertIn("…REDACTED", mask(raw))

    def test_curl_masks_an_unclosed_double_quoted_argument_ending_in_a_backslash(self) -> None:
        self.assert_shared_text('curl -u "alice:MadeUpPass99\\', 'curl -u "…REDACTED')

    def test_curl_cannot_extend_a_previously_masked_value_into_a_template_exception(self) -> None:
        for raw in (
            r'curl -u "alice:<abc\"MadeUpPass99>" https://example.test',
            "curl '--user=alice:<abc MadeUpPass99>' https://example.test",
        ):
            for shown in (
                rows.redact_secrets(raw),
                redaction_prose.mask_prose(raw),
                rows.safe_text(raw, 4_000),
            ):
                self.assertNotIn("alice:", shown)
                self.assertNotIn("MadeUpPass99", shown)
                self.assertIn("…REDACTED", shown)

    def test_curl_masks_base_credentials_with_non_example_markdown_delimiters(self) -> None:
        for raw, expected in (
            ("[curl -u user:password]", "[curl -u …REDACTED"),
            ("(curl -u user:password)", "(curl -u …REDACTED"),
            ("Use ``curl -u user:password`` here", "Use ``curl -u …REDACTED here"),
            ("curl -u user:password`.", "curl -u …REDACTED"),
            ("Run `curl -u alice:MadeUpPass99`.", "Run `curl -u …REDACTED"),
            ("curl -u read<wbr>er:MadeUpPass99", "curl -u …REDACTED"),
        ):
            self.assert_shared_text(raw, expected)

    def test_curl_must_be_the_full_executable_basename(self) -> None:
        for program in ("docs.CURL", "libcurl", "curly", "my-curl"):
            raw = f"{program} -u label:value"
            self.assert_shared_text(raw, raw)
        self.assert_shared_text("/bin/CuRl -u label:value", "/bin/CuRl -u label:…REDACTED")

    def test_curl_masks_a_password_quoted_on_its_own(self) -> None:
        for quote in ("'", '"'):
            self.assert_shared_text(
                f"curl -u alice:{quote}MadeUp Pass99{quote} https://example.test",
                "curl -u …REDACTED https://example.test",
            )

    def test_curl_masks_a_password_with_no_username(self) -> None:
        for option in ("-u ", "--user=", "-u"):
            self.assert_shared_text(
                f"curl {option}:MadeUpPass99 https://example.test",
                f"curl {option}:…REDACTED https://example.test",
            )

    def test_uppercase_curl_masks_clustered_and_lexed_user_options(self) -> None:
        self.assert_shared_text("CURL -sSu alice:MadeUpPass99", "CURL -sSu alice:…REDACTED")
        self.assert_shared_text("curl -nu alice:MadeUpPass99", "curl -nu alice:…REDACTED")
        self.assertEqual(
            ["CURL", "-u", "alice:…REDACTED"],
            redaction_words.mask_words(["CURL", "-u", "alice:MadeUpPass99"], prose=False),
        )

    def test_curl_proxy_user_masks_separate_and_joined_passwords(self) -> None:
        for program in ("curl", "CURL"):
            for option in ("--proxy-user ", "--proxy-user="):
                self.assert_shared_text(
                    f"{program} {option}alice:MadeUpPass99 https://example.test",
                    f"{program} {option}alice:…REDACTED https://example.test",
                )
        self.assert_shared_text(
            "curl --proxy-user user:password https://example.test",
            "curl --proxy-user user:…REDACTED https://example.test",
        )
        self.assert_shared_text(
            "curl --proxy-user user:<token>", "curl --proxy-user user:…REDACTED"
        )

    def test_curl_keeps_the_outer_quote_on_a_joined_option(self) -> None:
        raw = """curl '--user=alice:MadeUpPass99"quote' https://example.test"""
        self.assertEqual("curl '--user=…REDACTED' https://example.test", rows.redact_secrets(raw))
        self.assertEqual("curl '--user=…REDACTED' https://example.test", rows.safe_text(raw, 4_000))
        self.assertEqual(
            "curl '--user=…REDACTED https://example.test", redaction_prose.mask_prose(raw)
        )
        for flag in ("-u", "--proxy-user="):
            raw = f"curl '{flag}alice:MadeUpPass99\"quote' https://example.test"
            for shown in (rows.redact_secrets(raw), rows.safe_text(raw, 4_000)):
                self.assertNotIn('"quote', shown)
                self.assertTrue(shown.endswith("…REDACTED' https://example.test"), shown)

    def test_curl_joined_option_mask_is_stable_after_the_word_fallback_drops_the_quote(
        self,
    ) -> None:
        for flag, masked in (("--user=", "…REDACTED"), ("--proxy-user=", "alice:…REDACTED")):
            raw = f"curl '{flag}alice:MadeUpPass99\"quote' https://example.test"
            expected = f"curl '{flag}{masked} https://example.test"
            self.assertEqual(expected, redaction_prose.mask_prose(raw))
            self.assertEqual(expected, redaction_prose.mask_prose(expected))

    def test_curl_examples_keep_shell_and_markdown_delimiters(self) -> None:
        for raw in (
            "curl -u user:password; echo hi",
            "curl -u admin:; echo hi",
            "`curl -u user:password`",
            "Run `curl -u user:password`, then retry",
        ):
            self.assert_shared_text(raw, raw)
        raw = "curl -u alice:MadeUpPass99; echo hi"
        self.assertEqual("curl -u …REDACTED; echo hi", rows.redact_secrets(raw))
        self.assertEqual("curl -u …REDACTED; echo hi", rows.safe_text(raw, 4_000))
        self.assertEqual("curl -u …REDACTED echo hi", redaction_prose.mask_prose(raw))
        self.assert_shared_text("curl -u alice:MadeUp`Pass99", "curl -u …REDACTED")

    def test_curl_masks_markup_between_the_username_and_password(self) -> None:
        for raw, expected in (
            (
                "curl -u alice:<!-- note -->MadeUpPass99 https://example.test",
                "curl -u …REDACTED https://example.test",
            ),
            (
                "curl -u user:p<!-- note -->assword https://example.test",
                "curl -u …REDACTED https://example.test",
            ),
            (
                "curl -u user:password<!-- note --> https://example.test",
                "curl -u …REDACTED https://example.test",
            ),
            (
                "curl -u admin:<!-- note --> https://example.test",
                "curl -u …REDACTED https://example.test",
            ),
        ):
            self.assert_shared_text(raw, expected)
        raw = 'curl -u alice:<a href="https://example.test">MadeUpPass99</a> https://example.test'
        self.assertEqual("curl -u …REDACTED</a> https://example.test", rows.redact_secrets(raw))
        self.assertEqual("curl -u …REDACTED</a> https://example.test", rows.safe_text(raw, 4_000))
        self.assertEqual("curl -u …REDACTED https://example.test", redaction_prose.mask_prose(raw))

    def test_bearer_placeholders_stay_visible_in_literal_and_encoded_form(self) -> None:
        for placeholder in ("<token>", "%3Ctoken%3E", "%3ctoken%3e"):
            raw = f"Authorization: Bearer {placeholder} then retry"
            self.assert_shared_text(raw, raw)
        raw = "Authorization%3A%20Bearer%20%3Ctoken%3E"
        self.assert_shared_text(raw, raw)

    def test_bearer_placeholder_must_appear_literally_in_the_source(self) -> None:
        for value in (
            "%3Ct<!-- MadeUpPass99 -->oken%3E",
            "<t<!-- MadeUpPass99 -->oken>",
            '%3Ct<a href="https://example.test/MadeUpPass99">o</a>ken%3E',
            "%3Cto\u200bken%3E",
            "\u200b%3Ctoken%3E",
            "<em>%3Ctoken%3E</em>",
        ):
            self.assert_shared_text(
                f"Authorization: Bearer {value}", "Authorization: Bearer …REDACTED"
            )
        value = "%3Ct<!-- MadeUpPass99 -->oken%3E"
        raw = f"Authorization: Bearer\n{value}"
        self.assertEqual("Authorization: Bearer\n…REDACTED", rows.redact_secrets(raw))
        self.assertEqual("Authorization: Bearer …REDACTED", redaction_prose.mask_prose(raw))
        self.assertEqual("Authorization: Bearer …REDACTED", rows.safe_text(raw, 4_000))
        self.assert_shared_text(
            f"Authorization%3A%20Bearer%20{value}", "Authorization%3A%20Bearer%20…REDACTED"
        )

    def test_bearer_example_is_exact_and_local_to_the_scheme(self) -> None:
        for scheme, value in (
            ("Token", "%3Ctoken%3E"),
            ("Bearer", "<TOKEN>"),
            ("Bearer", "%3cTOKEN%3e"),
        ):
            self.assert_shared_text(
                f"Authorization: {scheme} {value}", f"Authorization: {scheme} …REDACTED"
            )
        raw = "Authorization: Bearer\n%3Ctoken%3E9x"
        self.assertEqual("Authorization: Bearer\n…REDACTED", rows.redact_secrets(raw))
        self.assertEqual("Authorization: Bearer …REDACTED", redaction_prose.mask_prose(raw))
        self.assertEqual("Authorization: Bearer …REDACTED", rows.safe_text(raw, 4_000))

    def test_escaped_basic_keeps_unpadded_brackets(self) -> None:
        for value in ("dXNlcjpwYXNz", "dXNlcjpzM2Ny"):
            self.assert_shared_text(
                rf"[Authorization:\ Basic\ {value}]", r"[Authorization:\ Basic\ …REDACTED]"
            )

    def test_basic_keeps_existing_masks_for_an_escaped_scheme_and_bracketed_value(self) -> None:
        self.assert_shared_text(
            r"Authorization: Basic\ dXNlcjpwYXNz https://example.test",
            r"Authorization: Basic\ …REDACTED https://example.test",
        )
        self.assert_shared_text("[Authorization: Basic x9]", "[Authorization: Basic …REDACTED")

    def test_padded_basic_keeps_delimiters_where_the_base_kept_them(self) -> None:
        value = "dXNlcjpzM2NyZXRwYXNzd29yZA=="
        for separator in ("\\ ", "\\ \\ "):
            raw = f"[Authorization:{separator}Basic{separator}{value}]"
            expected = f"[Authorization:{separator}Basic{separator}…REDACTED]"
            self.assertEqual(expected, rows.redact_secrets(raw))
            self.assertEqual(expected, rows.safe_text(raw, 4_000))
            self.assertEqual(expected[:-1], redaction_prose.mask_prose(raw))
        for separator in (" ", "\\ ", "\\ \\ "):
            raw = f'"Authorization:{separator}Basic{separator}{value}"'
            expected = f'"Authorization:{separator}Basic{separator}…REDACTED"'
            self.assertEqual(expected, rows.redact_secrets(raw))
            self.assertEqual(expected, rows.safe_text(raw, 4_000))
            self.assertEqual(
                expected[:-1].replace("Authorization:\\", "Authorization:…REDACTED"),
                redaction_prose.mask_prose(raw),
            )
        self.assert_shared_text(
            f"[Authorization: Basic {value}]", "[Authorization: Basic …REDACTED"
        )

    def test_a_person_can_read_the_command_or_prose_after_a_padded_basic_value(self) -> None:
        for scheme in ("Basic", "Ba\u017fic", "Bas\u0130c", "Bas\u0131c"):
            for login in (b"a:b", b"a:bc", b"a:bcd"):
                value = base64.b64encode(login).decode("ascii")
                for template in (
                    rf"curl -H Authorization:\ {scheme}\ {{}};echo done",
                    f"Authorization: {scheme} {{}};retry now",
                ):
                    with self.subTest(scheme=scheme, template=template, size=len(login)):
                        raw = template.format(value)
                        expected = template.format("…REDACTED")
                        self.assertEqual(expected, rows.redact_secrets(raw))
                        self.assertEqual(expected, rows.safe_text(raw, 4_000))

    def test_a_person_keeps_ambiguous_tails_after_basic_padding_private(self) -> None:
        value = base64.b64encode(b"a:bc").decode("ascii")
        for scheme in ("Basic", "Ba\u017fic"):
            for tail in (";SyntheticSuffix99", ";LongSyntheticSuffix", ";next=keep"):
                with self.subTest(scheme=scheme, tail=tail):
                    raw = f"Authorization: {scheme} {value}{tail}"
                    expected = f"Authorization: {scheme} …REDACTED"
                    self.assertEqual(expected, rows.redact_secrets(raw))
                    self.assertEqual(expected, rows.safe_text(raw, 4_000))

    def test_a_person_keeps_complete_authorization_parameter_lists_private(self) -> None:
        for scheme, parameters in (
            ("Digest", 'username="Synthetic Reader", response="Synthetic99"'),
            ("Dige\u017ft", 'username="Synthetic Reader", response="Synthetic99"'),
            (
                "AWS4-HMAC-SHA256",
                "Credential=Synthetic99, SignedHeaders=host;x-date, Signature=abc123",
            ),
            (
                "AW\u017f4-HMAC-\u017fHA256",
                "Credential=Synthetic99, SignedHeaders=host;x-date, Signature=abc123",
            ),
        ):
            with self.subTest(scheme=scheme):
                raw = f"Authorization: {scheme} {parameters}, then retry"
                expected = f"Authorization: {scheme} …REDACTED, then retry"
                self.assertEqual(expected, rows.redact_secrets(raw))
                self.assertEqual(expected, rows.safe_text(raw, 4_000))

    def test_basic_with_escaped_spaces_keeps_prose(self) -> None:
        raw = r"Authorization:\ Basic\ JavaScript clients"
        self.assertEqual(raw, rows.redact_secrets(raw))
        self.assertEqual(raw, rows.safe_text(raw, 4_000))
        self.assertEqual(
            r"Authorization:…REDACTED Basic\ JavaScript clients", redaction_prose.mask_prose(raw)
        )

    def test_escaped_authorization_masks_bare_joined_and_extra_spaces(self) -> None:
        for raw, expected in (
            (r"Authorization:\ MadeUpToken99", r"Authorization:\ …REDACTED"),
            (
                r"Authorization:\ \ Basic\ \ dXNlcjpzM2NyZXRwYXNzd29yZA==",
                r"Authorization:\ \ Basic\ \ …REDACTED",
            ),
            (
                r"curl -HAuthorization:\ Basic\ dXNlcjpwYXNz https://example.test",
                r"curl -HAuthorization:\ Basic\ …REDACTED https://example.test",
            ),
        ):
            self.assertEqual(expected, rows.redact_secrets(raw))
            self.assertEqual(expected, rows.safe_text(raw, 4_000))
            self.assertEqual(
                expected.replace("Authorization:\\", "Authorization:…REDACTED")
                if raw.startswith("Authorization:")
                else expected,
                redaction_prose.mask_prose(raw),
            )

    def test_escaped_authorization_masks_each_digest_and_aws_parameter(self) -> None:
        for scheme, parameters in (
            ("Digest", r'username="alice",\ response="MadeUp99"'),
            ("AWS4-HMAC-SHA256", r"Credential=MadeUp99,\ Signature=MadeUpPass99"),
        ):
            raw = rf"Authorization:\ {scheme}\ {parameters}"
            expected = rf"Authorization:\ {scheme}\ …REDACTED"
            self.assertEqual(expected, rows.redact_secrets(raw))
            self.assertEqual(expected, rows.safe_text(raw, 4_000))
            self.assertEqual(
                rf"Authorization:…REDACTED {scheme}\ …REDACTED", redaction_prose.mask_prose(raw)
            )

    def test_a_trailing_powershell_reference_after_token_stays_visible(self) -> None:
        raw = "use the Token PowerShell"
        self.assert_shared_text(raw, raw)

    def test_powershell_example_requires_exact_source_spelling_at_line_end(self) -> None:
        for value in ("Power<!--wrap-->Shell", "Power\u200bShell"):
            self.assert_shared_text(f"use the Token {value}", "use the Token …REDACTED")
        self.assert_shared_text(
            "use the Token PowerShell, then retry", "use the Token …REDACTED, then retry"
        )
        self.assert_shared_text("use the Basic PowerShell", "use the Basic …REDACTED")
        raw = "use the Token PowerShell\nthen retry"
        self.assertEqual(raw, rows.redact_secrets(raw))
        self.assertEqual("use the Token PowerShell then retry", redaction_prose.mask_prose(raw))
        self.assertEqual("use the Token PowerShell then retry", rows.safe_text(raw, 4_000))
        for newline in ("\r\n", "\n"):
            raw = f"use the Token PowerShell{newline}"
            self.assertEqual(raw, rows.redact_secrets(raw))
            self.assertEqual("use the Token PowerShell", redaction_prose.mask_prose(raw))
            self.assertEqual("use the Token PowerShell ", rows.safe_text(raw, 4_000))
        for separator in ("\n", "\t"):
            raw = f"use the Token{separator}PowerShell"
            self.assertEqual(f"use the Token{separator}…REDACTED", rows.redact_secrets(raw))
            self.assertEqual("use the Token …REDACTED", redaction_prose.mask_prose(raw))
            self.assertEqual("use the Token …REDACTED", rows.safe_text(raw, 4_000))
        raw = "use the Token\x00PowerShell"
        self.assertEqual(raw, rows.redact_secrets(raw))
        self.assertEqual("use the Token …REDACTED", redaction_prose.mask_prose(raw))
        self.assertEqual("use the Token …REDACTED", rows.safe_text(raw, 4_000))
        raw = "use the Token PowerShell\n\x00\x00"
        self.assertEqual(raw, rows.redact_secrets(raw))
        self.assertEqual("use the Token PowerShell", redaction_prose.mask_prose(raw))
        self.assertEqual("use the Token PowerShell  ", rows.safe_text(raw, 4_000))
        self.assertEqual(
            "  use the Token PowerShell",
            rows.safe_text("\x00\x00 use the Token PowerShell", 4_000),
        )
        self.assertEqual(
            "First line. use the Token …REDACTED, then retry",
            rows.safe_text("First line.\nuse the Token PowerShell, then retry", 4_000),
        )

    def test_explicit_wrapped_token_header_masks_powershell(self) -> None:
        for name in ("Authorization", "Proxy-Authorization"):
            for raw in (f"{name}: Token\nPowerShell", f"{name}:\nToken PowerShell"):
                self.assertEqual(raw.replace("PowerShell", "…REDACTED"), rows.redact_secrets(raw))
                self.assertEqual(f"{name}: Token …REDACTED", redaction_prose.mask_prose(raw))
                self.assertEqual(f"{name}: Token …REDACTED", rows.safe_text(raw, 4_000))

    def test_explicit_wrapped_token_header_accepts_escaped_spaces(self) -> None:
        raw = "Authorization:\\ \nToken PowerShell"
        self.assertEqual("Authorization:\\ \nToken …REDACTED", rows.redact_secrets(raw))
        self.assertEqual("Authorization:…REDACTED Token …REDACTED", redaction_prose.mask_prose(raw))
        self.assertEqual("Authorization:\\  Token …REDACTED", rows.safe_text(raw, 4_000))

    def test_credentials_close_to_placeholder_spellings_still_mask(self) -> None:
        for user, password in (("user", "password9zD8rU5m"), ("admin", "MadeUpPass99")):
            self.assert_shared_text(
                f"curl -u {user}:{password} https://example.test",
                "curl -u …REDACTED https://example.test",
            )
        for raw, expected in (
            ("Authorization: Bearer %3Ctoken%3E9x", "Authorization: Bearer …REDACTED"),
            ("Authorization: Bearer %3Ctoken%3EMadeUp99", "Authorization: Bearer …REDACTED"),
            ("Authorization: Token PowerShell", "Authorization: Token …REDACTED"),
            ("Authorization: Token abcdefghijklmnop", "Authorization: Token …REDACTED"),
            ("('Authorization', 'Token abcdefghijklmnop')", "('Authorization', 'Token …REDACTED')"),
        ):
            self.assert_shared_text(raw, expected)
        self.assert_shared_text(
            "Authorization: Basic JavaScript clients", "Authorization: Basic JavaScript clients"
        )

    def test_a_person_can_share_a_schemeless_header_without_publishing_its_token(self) -> None:
        for header in ("Authorization", "Proxy-Authorization"):
            for template in ("{header}: {value} then retry", '{{"{header}": "{value}"}}'):
                value = "MadeUpToken99"
                raw = template.format(header=header, value=value)
                self.assert_private(raw, value)
                self.assertEqual(
                    raw.replace(value, patterns.SECRET_MARKER), rows.redact_secrets(raw)
                )

    def test_a_person_can_pass_any_authorization_scheme_as_a_call_argument(self) -> None:
        for scheme, value in (
            ("Basic", "dXNlcjpwYXNz"),
            ("Bearer", "MadeUpToken99"),
            ("Token", "dXNlcjpwYXNz"),
            ("Negotiate", "dXNlcjpwYXNz"),
            ("NTLM", "dXNlcjpwYXNz"),
            ("Digest", 'username="MadeUpUser", response="MadeUpResponse"'),
            (
                "AWS4-HMAC-SHA256",
                "Credential=MadeUp/scope, SignedHeaders=host;x-date, Signature=MadeUpSig",
            ),
            ("Future-Scheme", "MadeUpToken99"),
        ):
            for header in ("Authorization", "Proxy-Authorization"):
                for template in (
                    "Header.Set(\"{header}\", '{scheme} {value}')",
                    "headers.append('{header}', '{scheme} {value}')",
                    "('{header}', '{scheme} {value}')",
                ):
                    raw = template.format(header=header, scheme=scheme, value=value)
                    self.assert_private(raw, value)
                    self.assertEqual(
                        raw.replace(value, patterns.SECRET_MARKER), rows.redact_secrets(raw)
                    )

    def test_a_person_can_share_curl_user_credentials_without_publishing_them(self) -> None:
        for flag, space in (("-u", " "), ("--user", " "), ("--user=", ""), ("-u", "")):
            for value in ("madeup:password", "madeup:pass99"):
                for quote in ("", "'", '"'):
                    raw = f"curl {flag}{space}{quote}{value}{quote} https://example.test"
                    self.assert_private(raw, value)
                    self.assert_private(raw, value.split(":", 1)[1])

    def test_a_person_can_share_a_percent_encoded_header_without_its_value(self) -> None:
        for scheme, value in (
            ("Basic", "dXNlcjpwYXNz"),
            ("Token", "MadeUpToken99"),
            ("Basic", "YTpi"),
        ):
            self.assert_private(f"Authorization%3A%20{scheme}%20{value}", value)

    def test_a_person_can_wrap_a_short_letters_only_scheme_value_in_code(self) -> None:
        for value in ("dXNlcjpwYXNz", "VXNlcjpw"):
            for scheme in ("Basic", "Token", "Negotiate", "NTLM"):
                for template in (
                    "Authorization: {scheme}\n{value}",
                    'f"{scheme} {value}"',
                    'Header.Set("Authorization", "{scheme} {value}")',
                    r"{{\"Authorization\": \"{scheme} {value}\"}}",
                    "HTTP_AUTHORIZATION={scheme} {value}",
                ):
                    self.assert_private(template.format(scheme=scheme, value=value), value)

    def test_a_person_can_keep_even_a_tiny_basic_header_credential_private(self) -> None:
        for value in ("YTpi", "eA==", "abcd"):
            raw = f"Authorization: Basic {value}"
            self.assert_private(raw, value)
            self.assertEqual(raw.replace(value, patterns.SECRET_MARKER), rows.redact_secrets(raw))

    def test_a_person_can_assign_either_langfuse_key_with_uppercase_hex_privately(self) -> None:
        value = "ABCDEF01-2345-6789-ABCD-EF0123456789"
        for prefix in ("pk-lf-", "sk-lf-"):
            for name in ("PK", "LANGFUSE_PUBLIC_KEY"):
                raw = f"{name}={prefix}{value}"
                self.assert_private(raw, value)
            self.assertEqual(f"PK={prefix}…REDACTED", rows.redact_secrets(f"PK={prefix}{value}"))

    def test_a_person_can_share_any_authorization_scheme_without_its_value(self) -> None:
        for header in ("Authorization", "Proxy-Authorization", "aUtHoRiZaTiOn"):
            for scheme, value in (
                ("Bearer", "MadeUpBearer99"),
                ("Basic", "ZmFrZTpmYWtlOTk="),
                ("Digest", 'username="MadeUpUser99", realm="MadeUpRealm99", response="MadeUp99"'),
                ("Token", "MadeUpToken99"),
                (
                    "AWS4-HMAC-SHA256",
                    "Credential=MadeUp99/scope, SignedHeaders=host, Signature=MadeUpSig99",
                ),
                ("Negotiate", "MadeUpTicket99=="),
                ("Future-Scheme", "MadeUpValue99"),
            ):
                for template in (
                    "{header}: {scheme} {value}",
                    '{{"{header}": "{scheme} {value}"}}',
                    "{header}: '{scheme} {value}'",
                    "curl -H '{header}: {scheme} {value}' https://example.test",
                    'curl --header "{header}: {scheme} {value}" https://example.test',
                    "curl --header='{header}: {scheme} {value}' https://example.test",
                    "{header}='{scheme} {value}' run",
                    '{header}="{scheme} {value}" run',
                    "{header}={scheme} {value}",
                ):
                    # JSON and a double-quoted shell header escape inner parameter quotes.
                    escaped = (
                        value.replace('"', '\\"')
                        if '"{scheme}' in template or ': "{scheme}' in template
                        else value
                    )
                    raw = template.format(header=header, scheme=scheme, value=escaped)
                    expected = template.format(
                        header=header, scheme=scheme, value=patterns.SECRET_MARKER
                    )
                    with self.subTest(header=header, scheme=scheme, template=template):
                        self.assertEqual(expected, rows.redact_secrets(raw))
                        if template == "{header}: {scheme} {value}":
                            self.assertEqual(expected, redaction_prose.mask_prose(raw))
                        for mask in (rows.redact_secrets, redaction_prose.mask_prose):
                            masked = mask(raw)
                            self.assertNotIn("MadeUp", masked)
                            self.assertNotIn("ZmFrZTpmYWtlOTk=", masked)
                            self.assertNotIn("madeup", masked)
                            self.assertIn(patterns.SECRET_MARKER, masked)

    def test_a_person_can_share_quoted_authorization_values_and_keep_nearby_words(self) -> None:
        for raw, expected in (
            (
                'send Authorization: Basic "MadeUpValue99" then retry',
                'send Authorization: Basic "…REDACTED" then retry',
            ),
            (
                "send Proxy-Authorization: Custom MadeUpValue99 then retry",
                "send Proxy-Authorization: Custom …REDACTED then retry",
            ),
            (
                "Authorization: Basic MadeUpValue99\nnext line stays",
                "Authorization: Basic …REDACTED\nnext line stays",
            ),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(expected, rows.redact_secrets(raw))
                self.assertNotIn("MadeUpValue99", redaction_prose.mask_prose(raw))
                self.assertIn("…REDACTED", redaction_prose.mask_prose(raw))

    def test_a_person_can_share_either_langfuse_key_without_its_body(self) -> None:
        for prefix in ("sk-lf-", "pk-lf-"):
            for body in (
                "00000000-1111-2222-3333-444444444444",
                "abcdef01-2345-6789-abcd-ef0123456789",
            ):
                raw = f"rotate {prefix}{body} then retry"
                for mask in (rows.redact_secrets, redaction_prose.mask_prose):
                    with self.subTest(prefix=prefix, size=len(body), mask=mask.__name__):
                        self.assertEqual(f"rotate {prefix}…REDACTED then retry", mask(raw))

    def test_a_person_can_discuss_authentication_without_supplying_a_value(self) -> None:
        for raw in (
            "Basic Authentication is deprecated",
            "use basic auth for the staging proxy",
            "Authorization: Bearer ${TOKEN}",
            "Authorization: none, the route is public",
            "auth = request.headers.get('Authorization', 'Basic default')",
            'self.authorization = "Basic " + encoded',
            "git push -u origin main",
            "docker run -u 1000:1000 image",
            "curl -u madeup https://example.test",
            "Authorization%3A%20Basic%20<base64>",
            "Authorization%3A%20Custom%20SomeWords",
            "use basic auth",
            "the Authorization header",
            "Bearer tokens expire",
            "grep -n 'Authorization:' server.log",
            "grep -n 'Proxy-Authorization:' server.log",
            "Authorization: Basic",
            "Proxy-Authorization: Negotiate",
            "the prefixes sk-lf- and pk-lf- identify Langfuse keys",
            'headers["Authorization"] = make_header()',
            "X-Authorization: Custom madeup",
            "Authorization: Custom",
            "use sk-lf-identifier and pk-lf-label as example prefixes",
        ):
            for mask in (rows.redact_secrets, redaction_prose.mask_prose):
                with self.subTest(raw=raw, mask=mask.__name__):
                    self.assertEqual(
                        " ".join(raw.split()) if mask is redaction_prose.mask_prose else raw,
                        mask(raw),
                    )

    def test_a_person_can_wrap_a_header_without_publishing_its_credential(self) -> None:
        value = "ZmFrZXVzZXI6ZmFrZXBhc3M+/w=="
        for header in ("Authorization", "Proxy-Authorization"):
            for scheme in ("Basic", "Token", "Negotiate", "NTLM", "Bearer"):
                for raw in (
                    f"{header}: {scheme}\n{value}",
                    f"{header}:\n  {scheme} {value}",
                ):
                    for mask in (rows.redact_secrets, redaction_prose.mask_prose):
                        with self.subTest(raw=raw, mask=mask.__name__):
                            expected = raw.replace(value, patterns.SECRET_MARKER)
                            if mask is redaction_prose.mask_prose:
                                expected = " ".join(expected.split())
                            self.assertEqual(expected, mask(raw))
            with self.subTest(header=header):
                self.assertEqual(
                    f"{header}: …REDACTED",
                    redaction_prose.mask_prose(f"{header}:\n{value}"),
                )
                for raw in (
                    f"{header}: Basic\nnext line stays",
                    f"{header}:\nordinary words",
                    f"{header}: Basic\nshort99",
                    f"{header}:\nauthenticationrequirements",
                ):
                    self.assertEqual(" ".join(raw.split()), redaction_prose.mask_prose(raw))

    def test_a_person_can_share_a_scheme_in_code_without_publishing_its_credential(self) -> None:
        value = "ZmFrZXVzZXI6ZmFrZXBhc3M+/w=="
        for scheme in ("Basic", "Token", "Negotiate", "NTLM", "bAsIc"):
            for raw in (
                f'f"{scheme} {value}"',
                r"{\"Authorization\": \"" + f"{scheme} {value}" + r"\"}",
                f"HTTP_AUTHORIZATION={scheme} {value}",
                f'Header.Set("Authorization", "{scheme} {value}")',
                f"headers.append('Authorization', '{scheme} {value}')",
                f"('Authorization','{scheme} {value}')",
                f"Authorization: {scheme}\n{value}",
                f"{{Authorization: `{scheme} {value}`}}",
            ):
                for mask in (rows.redact_secrets, redaction_prose.mask_prose):
                    with self.subTest(raw=raw, mask=mask.__name__):
                        expected = raw.replace(value, patterns.SECRET_MARKER)
                        if mask is redaction_prose.mask_prose:
                            expected = " ".join(expected.split())
                            if raw.startswith("HTTP_AUTHORIZATION="):
                                expected = "HTTP_AUTHORIZATION=…REDACTED …REDACTED"
                        self.assertEqual(expected, mask(raw))

    def test_a_person_can_publish_authentication_instructions_and_placeholders(self) -> None:
        for raw in (
            "authorization: required for all routes",
            "check Authorization= in the config",
            "set the Authorization: Basic header and retry",
            "Authorization: Basic auth is weak, use OAuth",
            "Proxy-Authorization: Basic and Authorization: Basic both fail",
            "pk-lf-chart-component-renders-the-legend",
            *(
                f"Authorization: {scheme} {value}"
                for scheme in (
                    "Basic",
                    "Token",
                    "Negotiate",
                    "Digest",
                    "AWS4-HMAC-SHA256",
                    "Future-Scheme",
                )
                for value in ("<base64>", "{token}", "...", "$CREDS", "os.environ['X']")
            ),
            *(
                f"{scheme} {value}"
                for scheme in ("Basic", "Token", "Negotiate", "NTLM")
                for value in (
                    "authentication",
                    "abcdefghijklmnop",
                    "short99",
                    "<base64>",
                    "{token}",
                    "...",
                )
            ),
        ):
            for mask in (rows.redact_secrets, redaction_prose.mask_prose):
                with self.subTest(raw=raw, mask=mask.__name__):
                    self.assertEqual(raw, mask(raw))

    def test_a_person_still_keeps_an_api_key_header_value_private(self) -> None:
        self.assertEqual(
            "X-Api-Key: …REDACTED then retry",
            redaction_prose.mask_prose("X-Api-Key: madeup then retry"),
        )

    def test_a_person_can_show_code_that_reads_an_authorization_value(self) -> None:
        for value in ("None", "null", "$MADE_UP_TOKEN", "${MADE_UP_TOKEN}", "make_header()"):
            raw = f"Authorization: Custom {value}"
            with self.subTest(value=value):
                self.assertEqual(raw, rows.redact_secrets(raw))

    def test_a_person_can_share_long_or_unclosed_quoted_values_without_a_tail(self) -> None:
        for header in ("Authorization", "Proxy-Authorization"):
            for ending in ('"}', "", "\r\nnext line stays"):
                raw = f'{{"{header}": "Custom ' + "MadeUp99" * 1000 + ending
                with self.subTest(header=header, ending=ending):
                    for mask in (rows.redact_secrets, redaction_prose.mask_prose):
                        masked = mask(raw)
                        self.assertNotIn("MadeUp", masked)
                        self.assertIn("…REDACTED", masked)
                        if mask is rows.redact_secrets or ending != "\r\nnext line stays":
                            self.assertEqual(masked, mask(masked))

    def test_a_person_can_share_digest_parameters_with_escaped_quotes(self) -> None:
        raw = 'Authorization: Digest username="MadeUp\\"User99", response="MadeUpResponse99"'
        for mask in (rows.redact_secrets, redaction_prose.mask_prose):
            with self.subTest(mask=mask.__name__):
                self.assertEqual("Authorization: Digest …REDACTED", mask(raw))

    def test_a_person_does_not_publish_the_tail_of_a_truncated_authorization_value(self) -> None:
        for header in ("Authorization", "Proxy-Authorization"):
            for raw, expected in (
                ('"{header}": "Basic MadeUp99\\', '"{header}": "Basic …REDACTED'),
                ('{header}: Digest username="MadeUp99', "{header}: Digest …REDACTED"),
                ('{header}: Basic "MadeUp99\\', '{header}: Basic "…REDACTED'),
            ):
                with self.subTest(header=header, raw=raw):
                    for mask in (rows.redact_secrets, redaction_prose.mask_prose):
                        masked = mask(raw.format(header=header))
                        if mask is rows.redact_secrets:
                            self.assertEqual(expected.format(header=header), masked)
                        self.assertNotIn("MadeUp", masked)
                        self.assertIn("…REDACTED", masked)

    def test_a_person_can_share_a_short_letters_only_basic_value_without_it(self) -> None:
        # Base64 of a short user:pass can be letters only with no padding (made up here).
        value = "dXNlcjpwYXNz"
        for raw in (
            f"Authorization: Basic {value}",
            f"curl -H 'authorization: basic {value}' https://example.test",
            f'{{"Authorization": "Basic {value}"}}',
        ):
            for mask in (rows.redact_secrets, redaction_prose.mask_prose):
                with self.subTest(raw=raw, mask=mask.__name__):
                    masked = mask(raw)
                    self.assertNotIn(value, masked)
                    self.assertIn("…REDACTED", masked)

    def test_a_person_can_share_basic_when_only_the_first_letter_is_uppercase(self) -> None:
        value = base64.b64encode(b"g:ozYb").decode("ascii")
        self.assertRegex(value, r"^[A-Z][a-z]{7}$")
        self.assert_shared_text(f"Basic {value}", "Basic …REDACTED")

    def test_a_person_can_share_basic_with_a_case_variant_in_the_scheme(self) -> None:
        value = base64.b64encode(b"user:pass").decode("ascii")
        for scheme in ("Ba\u017fic", "Bas\u0130c", "Bas\u0131c"):
            self.assert_shared_text(f"{scheme} {value}", f"{scheme} …REDACTED")

    def test_a_person_keeps_header_values_private_across_scheme_spellings(self) -> None:
        short = base64.b64encode(b"a:b").decode("ascii")
        mixed = base64.b64encode(b"user:pass").decode("ascii")
        for ascii_scheme, variant, value in (
            ("Basic", "Ba\u017fic", short),
            ("Basic", "Bas\u0130c", short),
            ("Basic", "Bas\u0131c", short),
            ("Basic", "Ba\u017f\u0130c", short),
            ("Basic", "Ba\u017f\u0131c", short),
            ("Token", "To\u212aen", mixed),
            ("Negotiate", "Negot\u0130ate", mixed),
            ("Negotiate", "Negot\u0131ate", mixed),
            ("Signature", "\u017fignature", "Example123"),
        ):
            for scheme in (ascii_scheme, variant):
                for template in (
                    "Authorization: {} {}",
                    'Authorization: {} "{}"',
                    'Authorization: "{} {}"',
                    r"Authorization:\ {}\ {}",
                    "Authorization%3A%20{}%20{}",
                    "Proxy-Authorization%3a+{}+{}",
                ):
                    with self.subTest(scheme=scheme, template=template):
                        raw = template.format(scheme, value)
                        expected = template.format(scheme, "…REDACTED")
                        self.assertEqual(expected, rows.redact_secrets(raw))
                        self.assertEqual(expected, rows.safe_text(raw, 4000))

    def test_a_person_can_name_basic_authentication_in_prose(self) -> None:
        for raw in (
            "Authorization: Basic Authentication is deprecated here",
            "Authorization: Basic Authentication",
            'Use "Authorization: Basic Authentication"',
            "Basic Authentication",
            "Supports Basic Authentication, OAuth, and SAML",
            "Use `Basic Authentication` here",
        ):
            self.assert_shared_text(raw, raw)

    def test_a_person_can_read_capitalized_words_after_a_scheme(self) -> None:
        for raw in (
            "Basic Settings",
            "Basic Tutorials",
            "Learn Basic Concepts, then advanced topics",
            "Authorization: Token Rotation is good practice",
            "Authorization%3A%20Token%20Rotation",
            "Token Validation",
            "Token Overview",
            "Negotiate Kerberos",
            "NTLM Handshake",
        ):
            self.assert_shared_text(raw, raw)

    def test_a_person_can_share_encoded_basic_padding_without_publishing_the_value(self) -> None:
        for value in (
            "YWxpY2U6czNjcmV0%3D",
            "YWxpY2U6czNjcmV0MTI%3d",
            "dXNlcjpwYXNzd29yZA%3D%3D",
            "ZmFrZXVzZXI6ZmFrZXBhc3M%2B%2Fw%3D%3D",
            "ZmFrZXVzZXI6ZmFrZXBhc3M%2b%2fw%3d%3d",
        ):
            for template in (
                "Authorization%3A%20Basic%20{value}",
                "?h=Authorization%3a+Basic+{value}&x=1",
            ):
                raw = template.format(value=value)
                self.assert_private(raw, value)
                for mask in (rows.redact_secrets, redaction_prose.mask_prose):
                    with self.subTest(raw=raw, mask=mask.__name__):
                        self.assertEqual(raw.replace(value, patterns.SECRET_MARKER), mask(raw))

    def test_a_person_can_continue_a_curl_command_without_publishing_the_password(self) -> None:
        value = "alice:MadeUpPass99"
        for newline in ("\n", "\r\n"):
            continuation = "\\" + newline
            for flag in ("-u ", "--user ", "--user=", "-u"):
                for prefix in ("curl -X POST https://example.test", "curl -H 'A: b'"):
                    raw = f"{prefix} {continuation}  {flag}{value}"
                    self.assert_private(raw, "MadeUpPass99")
                    expected = raw.replace(value, "…REDACTED")
                    self.assertEqual(expected, rows.redact_secrets(raw))
                    self.assertEqual(" ".join(expected.split()), redaction_prose.mask_prose(raw))
            raw = f"curl {continuation} -H 'A: b' {continuation} -u '{value}' {continuation} https://example.test"
            self.assert_private(raw, "MadeUpPass99")

    def test_a_person_can_run_another_command_after_curl_without_hiding_its_arguments(self) -> None:
        for boundary in ("\n", "\r\n", ";", "|", "&"):
            raw = f"curl https://example.test{boundary} other -u alice:MadeUpPass99"
            self.assertEqual(raw, rows.redact_secrets(raw))

    def test_a_person_can_discuss_basic_headers_without_losing_prose_words(self) -> None:
        for words in (
            "or Bearer",
            "then Digest",
            "with a password",
            "is fine",
            "test",
            "Credentials needed",
            "Auth",
            "Base",
            "none",
            "YES",
            "user",
            "JavaScript tutorial",
            "McDonald menu",
        ):
            for header in ("Authorization", "Proxy-Authorization"):
                raw = f"{header}: Basic {words}"
                for mask in (rows.redact_secrets, redaction_prose.mask_prose):
                    with self.subTest(raw=raw, mask=mask.__name__):
                        self.assertEqual(raw, mask(raw))

    def test_a_person_can_discuss_camelcase_technologies_after_a_scheme(self) -> None:
        for raw in (
            "Basic JavaScript tutorial",
            "Token PostgreSQL connection",
            "Basic McDonald menu",
            "Basic JavaScript tutorial and Token PostgreSQL connection",
        ):
            for mask in (rows.redact_secrets, redaction_prose.mask_prose):
                with self.subTest(raw=raw, mask=mask.__name__):
                    self.assertEqual(raw, mask(raw))

    def test_a_person_keeps_scheme_values_private_at_header_and_token_boundaries(self) -> None:
        for ending in ("", "\nnext line stays", "'", '"', "`", ", next", "; next", "}"):
            self.assert_private(f"Authorization: Basic YTpi{ending}", "YTpi")
        for scheme in ("Basic", "Token", "Negotiate", "NTLM"):
            for ending in ("", "'", '"', "`", ")", ", next", "; next", "}"):
                self.assert_private(f"{scheme} dXNlcjpwYXNz{ending}", "dXNlcjpwYXNz")
            self.assert_private(f"{scheme} MadeUpToken99 then retry", "MadeUpToken99")
        for scheme in ("Token", "Negotiate", "NTLM"):
            self.assert_private(f"Authorization: {scheme} dXNlcjpwYXNz then retry", "dXNlcjpwYXNz")

    def test_a_person_can_share_a_bare_scheme_value_inside_markup_or_a_query(self) -> None:
        value = "dXNlcjpwYXNz"  # made up: base64 of a short user:pass, letters only
        for raw in (
            f"<Authorization>Basic {value}</Authorization>",
            f"<td>Token {value}</td>",
            f"[Basic {value}]",
            f"x=Basic {value}&y=1",
        ):
            for mask in (rows.redact_secrets, redaction_prose.mask_prose):
                with self.subTest(raw=raw, mask=mask.__name__):
                    self.assertNotIn(value, mask(raw))

    def test_a_person_can_end_a_sentence_on_a_product_name_after_a_scheme(self) -> None:
        for mask in (rows.redact_secrets, redaction_prose.mask_prose):
            with self.subTest(mask=mask.__name__):
                self.assertIn("JavaScript", mask("We teach Basic JavaScript."))


# Each pair is a scheme and one spelling Python's case-insensitive matching treats as the
# same word: a long s, a dotted or dotless I, or the Kelvin sign.
_UNICODE_SCHEMES = (
    ("Basic", "Ba\u017fic"),
    ("Basic", "Bas\u0130c"),
    ("Basic", "Bas\u0131c"),
    ("Negotiate", "Negot\u0131ate"),
    ("Negotiate", "Negot\u0130ate"),
    ("Token", "To\u212aen"),
    ("Bearer", "Bearer"),
)
_SHORT_LOGIN = base64.b64encode(b"a:b").decode("ascii")
_LOGIN = base64.b64encode(b"user:pass").decode("ascii")


class APersonSharingAnAuthorizationWithUnicodeLetters(unittest.TestCase):
    """A header spelled with look-alike letters hides its value like the ASCII spelling."""

    def test_a_person_can_share_a_curl_header_split_across_arguments(self) -> None:
        for ascii_scheme, scheme in _UNICODE_SCHEMES:
            for value in (_SHORT_LOGIN, _LOGIN):
                words = ["curl", "-H", "Authorization:", scheme, value, "https://example.test"]
                expected = ["curl", "-H", "Authorization:", scheme, "…REDACTED", words[-1]]
                with self.subTest(scheme=ascii_scheme, spelling=scheme, value=value):
                    self.assertEqual(expected, redaction_words.mask_words(words))
                    self.assertEqual([value], redaction_words.masked_values(words))

    def test_a_person_can_share_a_quoted_header_name_with_the_value_in_later_arguments(
        self,
    ) -> None:
        for _, scheme in _UNICODE_SCHEMES:
            words = ["curl", "--header", "Authorization:", scheme, _LOGIN, "https://example.test"]
            with self.subTest(spelling=scheme):
                self.assertNotIn(_LOGIN, " ".join(redaction_words.mask_words(words)))

    def test_a_person_can_wrap_a_basic_value_with_encoded_padding_in_model_bound_prose(
        self,
    ) -> None:
        value = base64.b64encode(b"user:password").decode("ascii").replace("=", "%3D")
        for template in (
            "Authorization:\n{} {}",
            "Authorization: {}\n{}",
            "Authorization:\n{}\n{}",
            "Authorization: {} {}\nthen retry",
        ):
            for ascii_scheme, scheme in _UNICODE_SCHEMES[:3]:
                with self.subTest(template=template, spelling=scheme):
                    twin = redaction_prose.mask_prose(template.format(ascii_scheme, value))
                    shown = redaction_prose.mask_prose(template.format(scheme, value))
                    self.assertEqual(twin, shown.replace(scheme, ascii_scheme))
                    self.assertNotIn(value[:6], shown)

    def test_a_person_can_quote_a_header_name_joined_to_a_scheme_before_a_line_break(self) -> None:
        for ascii_scheme, scheme in _UNICODE_SCHEMES[:5]:
            raw = f"'Authorization:{scheme}'\n{_LOGIN}=="
            with self.subTest(scheme=ascii_scheme, spelling=scheme):
                twin = redaction_prose.mask_prose(f"'Authorization:{ascii_scheme}'\n{_LOGIN}==")
                shown = redaction_prose.mask_prose(raw)
                self.assertEqual(twin, shown.replace(scheme, ascii_scheme))
                self.assertNotIn(_LOGIN[:8], shown)

    def test_a_person_can_share_a_header_whose_scheme_letters_are_percent_escaped(self) -> None:
        for _, scheme in _UNICODE_SCHEMES[:6]:
            escaped = percent_escape(scheme, safe="")
            self.assertNotEqual(scheme, escaped)
            for separator in ("%20", "+"):
                raw = f"Authorization%3A{separator}{escaped}{separator}{_LOGIN}"
                expected = f"Authorization%3A{separator}{escaped}{separator}…REDACTED"
                for surface, shown in (
                    ("redact_secrets", rows.redact_secrets(raw)),
                    ("mask_prose", redaction_prose.mask_prose(raw)),
                    ("safe_text", rows.safe_text(raw, 4_000)),
                ):
                    with self.subTest(spelling=scheme, separator=separator, surface=surface):
                        self.assertEqual(expected, shown)

    def test_a_person_can_share_a_plain_header_whose_scheme_letters_are_percent_escaped(
        self,
    ) -> None:
        for ascii_scheme, scheme in _UNICODE_SCHEMES[:6]:
            escaped = percent_escape(scheme, safe="")
            for template in (
                "Authorization: {} {}",
                'Authorization: "{} {}"',
                "curl -H 'Authorization: {} {}' https://example.test",
            ):
                raw = template.format(escaped, _LOGIN)
                expected = template.format(escaped, "…REDACTED")
                twin = redaction_prose.mask_prose(template.format(ascii_scheme, _LOGIN))
                for surface, shown, wanted in (
                    ("redact_secrets", rows.redact_secrets(raw), expected),
                    (
                        "mask_prose",
                        redaction_prose.mask_prose(raw),
                        twin.replace(ascii_scheme, escaped),
                    ),
                    ("safe_text", rows.safe_text(raw, 4_000), expected),
                ):
                    with self.subTest(scheme=ascii_scheme, template=template, surface=surface):
                        self.assertEqual(wanted, shown)

    def test_a_person_can_share_a_header_whose_scheme_starts_with_a_percent_escaped_letter(
        self,
    ) -> None:
        raw = "Authorization%3A%20%C5%BFignature%20Example123"
        self.assertEqual("Authorization%3A%20%C5%BFignature%20…REDACTED", rows.redact_secrets(raw))

    def test_a_person_can_share_a_short_basic_value_in_percent_encoded_quotes(self) -> None:
        for _, scheme in (("Basic", "Basic"), *_UNICODE_SCHEMES[:3]):
            for quote_mark in ("%22", "%27"):
                raw = f"Authorization%3A%20{scheme}%20{quote_mark}{_SHORT_LOGIN}{quote_mark}"
                expected = f"Authorization%3A%20{scheme}%20…REDACTED"
                for surface, shown in (
                    ("redact_secrets", rows.redact_secrets(raw)),
                    ("mask_prose", redaction_prose.mask_prose(raw)),
                    ("safe_text", rows.safe_text(raw, 4_000)),
                ):
                    with self.subTest(spelling=scheme, quote=quote_mark, surface=surface):
                        self.assertEqual(expected, shown)

    def test_a_person_can_still_name_a_scheme_in_percent_encoded_prose(self) -> None:
        for raw in (
            "Authorization%3A%20Basic%20Authentication",
            "Authorization%3A%20%22Basic%22",
        ):
            with self.subTest(raw=raw):
                self.assertEqual(raw, rows.redact_secrets(raw))


class AReaderSharingWrappedHeaders(unittest.TestCase):
    def test_a_reader_can_quote_a_wrapped_value(self) -> None:
        self.assertEqual(
            "Authorization: Custom\n…REDACTED",
            rows.redact_secrets('Authorization: Custom\n"Synthetic12345"'),
        )

    def test_a_reader_keeps_punctuation_after_a_wrapped_value_on_the_page(self) -> None:
        for punctuation in ",;)":
            with self.subTest(punctuation=punctuation):
                prefix = "Authorization: \u017fail\n"
                raw = prefix + "Synthetic12345" + punctuation + " then retry"
                self.assertEqual(
                    prefix + "…REDACTED" + punctuation + " then retry", rows.redact_secrets(raw)
                )
                self.assertEqual(
                    "Authorization: \u017fail …REDACTED then retry", redaction_prose.mask_prose(raw)
                )

    def test_a_reader_sees_where_a_wrapped_parameter_list_starts_and_stops(self) -> None:
        raw = "Authorization: AWS4-HMAC-SHA256\nCredential=SyntheticWord, Signature=SyntheticWord"
        self.assertEqual("Authorization: …REDACTED\n…REDACTED", rows.redact_secrets(raw))
        separate = "Authorization:\nDigest\nstatus=ready"
        self.assertEqual(separate, rows.redact_secrets(separate))

    def test_a_reader_can_wrap_a_value_after_an_unfamiliar_scheme(self) -> None:
        for scheme in ("Sail", "\u017fail", "\u0392eta"):
            for gap in ("\n", "\r", " \r\n  "):
                prefix = f"Authorization: {scheme}{gap}"
                raw = prefix + "Synthetic12345"
                self.assertEqual(prefix + patterns.SECRET_MARKER, rows.redact_secrets(raw))
                for shown in (rows.safe_text(raw, 400), redaction_prose.mask_prose(raw)):
                    self.assertIn(scheme, shown)
                    self.assertNotIn("Synthetic12345", shown)

    def test_a_reader_can_leave_a_blank_line_before_a_value_in_model_prose(self) -> None:
        for scheme in ("\u017fail", "\u0392eta"):
            for suffix in ("", ",", ";", ")"):
                self.assertEqual(
                    f"Authorization: {scheme} …REDACTED",
                    redaction_prose.mask_prose(
                        f"Authorization: {scheme}\n\nSynthetic12345{suffix}"
                    ),
                )

    def test_a_reader_can_wrap_digest_before_the_scheme_or_its_parameters(self) -> None:
        for scheme in ("Digest", "D\u0131gest"):
            for before, after in (("\n", " "), (" ", "\n")):
                prefix = f"Authorization:{before}{scheme}{after}"
                raw = prefix + 'realm="sample, area", response="SyntheticWord"\nNext sentence'
                with self.subTest(prefix=prefix):
                    self.assertEqual(prefix + "…REDACTED\nNext sentence", rows.redact_secrets(raw))
                    for shown in (rows.safe_text(raw, 400), redaction_prose.mask_prose(raw)):
                        self.assertNotIn("SyntheticWord", shown)
                        self.assertIn("Next sentence", shown)

    def test_a_reader_keeps_the_sentence_after_an_unfinished_header(self) -> None:
        for scheme in ("Sail", "\u017fail", "\u0392eta"):
            raw = f"Authorization: {scheme}\nNext sentence"
            self.assertEqual(raw, rows.redact_secrets(raw))
            self.assertEqual(raw.replace("\n", " "), redaction_prose.mask_prose(raw))


class AReaderSharingCopiedCommands(unittest.TestCase):
    def check_private(self, raw: str, value: str, *, echo: str | None = None) -> None:
        for surface, shown in render(raw, echo or value).items():
            with self.subTest(form=raw[:40], surface=surface):
                self.assertNotIn(value.rstrip("=")[-12:], shown)
                self.assertIn(patterns.SECRET_MARKER, shown)

    def test_a_reader_can_split_a_short_password_flag_on_a_control_that_counts_as_space(
        self,
    ) -> None:
        for gap in ("\x1f", "\x85", "\v", "\f", "\u2028", "\u2029", "\t", "\r", "\n"):
            for sep in (gap, "=" + gap, gap + "="):
                if sep in ("\t", "\r", "\n"):
                    continue
                for quote in ("", "'", ","):
                    self.check_private(f"Use -p{sep}{quote}SynthQ1w2e3r4 next", "SynthQ1w2e3r4")
        for sep in ("\t\u200b", "\u200b\n", "\x00\n"):
            raw = f"Use -p{sep}SynthQ1w2e3r4 next"
            for shown in (
                rows.redact_secrets(raw),
                rows.redact_clip(raw, 400),
                check_results._scrubbed_tail(raw, []),
            ):
                with self.subTest(sep=sep):
                    self.assertNotIn("SynthQ1w2e3r4", shown)

    def test_a_reader_keeps_the_word_after_an_ordinary_short_option_in_page_text(self) -> None:
        for text in (
            "pytest -p no:cacheprovider",
            "Use -p for the port",
            "Use -p=example here",
            "For -p , see the port list",
            "git add -p\nWhich hunks?",
            "pytest -p\tno:cacheprovider",
            "Use -p\nfor the port",
            "Use -p\r\nfor the port",
            "docker run -p\t8080:80 nginx",
        ):
            self.check_readable(text)

    def test_a_reader_can_use_a_page_break_after_padding_or_before_a_digest_extension(self) -> None:
        for gap in ("\u2028", "\u2029", "\v", "\f"):
            raw = f"Authorization: Digest{gap}ext=sample, other=next"
            self.assertEqual(f"Authorization: Digest{gap}…REDACTED", rows.redact_secrets(raw))
            raw = f"Authorization: Basic TestAbCdTestAbCdAA%3D{gap}%3d then retry"
            self.assertEqual("Authorization: Basic …REDACTED then retry", rows.redact_secrets(raw))
            self.assertEqual("Authorization: Basic …REDACTED then retry", rows.safe_text(raw, 400))
            raw = f"Authorization: Basic{gap}aBcdEfGh{gap}Next"
            self.check_private(raw, "aBcdEfGh")
            raw = f"Authorization: Bearer{gap}winter. Next"
            self.assertEqual("Authorization: Bearer …REDACTED. Next", rows.safe_text(raw, 400))

    def test_a_reader_keeps_a_long_header_argument_private_when_its_period_counts_toward_length(
        self,
    ) -> None:
        self.check_private("Authorization: Custom\ntoken.12345.", "token.12345")

    def test_a_reader_can_leave_an_incomplete_flag_in_an_unmasked_message(self) -> None:
        for flag in ("--token", "-p"):
            text = redaction_prose.mask_prose(f"Use {flag}\u200b", preserve_layout_if_unmasked=True)
            self.assertEqual(f"Use {flag} ", text)
        tagged = redaction_prose.mask_prose(
            "Use --token\u200b<header> None", preserve_layout_if_unmasked=True
        )
        self.assertEqual("Use --token …REDACTED None", tagged)

    def test_a_reader_can_wrap_a_value_within_one_quoted_command_argument(self) -> None:
        for raw in (
            "see Authorization: Basic\ndTpw",
            "Use --token\u200cSynthQ1w2e3r4",
            "Use -p\x00SynthQ1w2e3r4",
        ):
            words = ["env", "/bin/echo", "--", raw]
            value = "dTpw" if "Basic" in raw else "SynthQ1w2e3r4"
            self.assertNotIn(value, " ".join(redaction_words.mask_words(words)))
            self.assertNotIn(
                value, value_scrub.scrub_values(value, redaction_words.masked_values(words))
            )

    def test_a_reader_can_stop_after_a_header_name_or_short_password_flag(self) -> None:
        for words in (
            ["see", "Authorization:"],
            ["see", "Authorization:", "Basic"],
            ["cmd", "-p"],
            ["see", "Authorization:", "why?", "Read", "this."],
        ):
            self.assertEqual(words, redaction_words.mask_words(words))
            self.assertEqual([], redaction_words.masked_values(words))

    def test_a_reader_can_still_name_a_pytest_plugin_or_pass_an_empty_option(self) -> None:
        words = ["pytest", "-p", "no:cacheprovider"]
        self.assertEqual(words, redaction_words.mask_words(words, pytest=True))
        words = ["cmd", "--token=", ",", "next"]
        self.assertEqual(words, redaction_words.mask_words(words))
        self.assertEqual(
            ["cmd", "…REDACTED", "next"],
            redaction_words.mask_words(["cmd", "--token\x01winter", "next"]),
        )
        self.assertEqual("Use -p…REDACTED next", redaction_prose.mask_prose("Use -p= next"))
        self.assertEqual(["winter"], redaction_words.masked_values(["cmd", "-p", "winter"]))
        self.assertEqual(["winter"], redaction_words.masked_values(["cmd", "--token=winter"]))
        # Check before masked_values discards empty aliases.
        self.assertEqual([], redaction_words._mask_words(["cmd", "--token\x01", "winter"])[1])
        self.assertEqual(
            ["--token\x01", "winter"],
            redaction_words.masked_values(["cmd", "--token\x01", "winter"]),
        )

    def test_a_reader_can_keep_a_quoted_value_private_in_the_model_and_echo(self) -> None:
        for raw in ('Use -p\u200b"first second" next', 'Use -p=\u200b"first second" next'):
            self.assertNotIn("second", redaction_prose.mask_prose(raw))
        words = ["echo", "see Authorization: Custom\n'SynthQ1w2e3r4.'"]
        self.assertIn("SynthQ1w2e3r4", redaction_words.masked_values(words))

    def test_a_reader_keeps_a_value_private_before_a_single_unfinished_word_after_a_page_break(
        self,
    ) -> None:
        for gap in ("\v", "\f", "\u2028", "\u2029"):
            for value in ("winter", "Winter"):
                self.check_private(f"Authorization: \u0392asic{gap}{value} next", value)
                self.check_private(f"see Authorization: \u0392asic{gap}{value} next", value)
            raw = f"Authorization: \u0392asic{gap}winter next{gap}Other text"
            self.assertNotIn("winter", rows.redact_secrets(raw))
            for sentence in ("Winter arrives.", "winter is here"):
                raw = f"see Authorization: \u0392asic{gap}{sentence}"
                self.check_readable(raw)
                self.assertTrue(rows.safe_text(raw, 400).endswith(sentence))
                self.assertTrue(direction_review(raw, 400)[0].endswith(sentence))
                self.assertEqual(raw.split(), redaction_words.mask_words(raw.split()))
        for gap in ("\r", "\n"):
            self.check_readable(f"Authorization: \u0392asic{gap}Next sentence")

    def test_a_reader_keeps_a_tag_shaped_value_private_before_a_delimiter(self) -> None:
        for flag, tail in (
            ("--token\u200b", ";"),
            ("--password\x00", "\nNext"),
            ("--token\u200b", "`"),
        ):
            value = "<SynthQ1w2e3r4>"
            self.check_private(f"Use {flag}{value}{tail}", value, echo=(value + tail).split()[0])

    def test_a_reader_sees_the_flag_name_and_no_value_after_an_intervening_tag(self) -> None:
        for join in ("\u202e", "\u200c", "\u200b"):
            self.assertEqual(
                "Use --token …REDACTED next",
                redaction_prose.mask_prose(f"Use --token{join}winter next"),
            )
            self.check_private(f"Use --token{join}<header> SynthQ1w2e3r4 next", "SynthQ1w2e3r4")
            self.check_private(f"Use --token{join}<header> 'SynthQ1w2e3r4' next", "SynthQ1w2e3r4")
            for tail in ("", " next"):
                raw = f"Use --token{join}<SynthQ1w2e3r4>{tail}"
                self.assertNotIn("SynthQ1w2e3r4", rows.redact_secrets(raw))
        self.assertEqual(
            "Use --password ,…REDACTED next",
            rows.redact_secrets("Use --password ,<header> next"),
        )

    def test_a_reader_can_paste_long_flags_joined_by_invisible_characters(self) -> None:
        for code in (
            0x034F,
            0x061C,
            *range(0x200C, 0x2010),
            *range(0x202A, 0x202F),
            *range(0x2066, 0x206A),
        ):
            for flag in ("--token", "--password", "--api-key"):
                self.check_private(f"Use {flag}{chr(code)}SynthQ1w2e3r4 next", "SynthQ1w2e3r4")

    def test_a_reader_can_paste_a_short_password_flag_with_a_hidden_separator(self) -> None:
        for control in (
            "\x00",
            "\x01",
            "\x7f",
            "\u200b",
            "\u200c",
            "\u200d",
            "\u034f",
            "\u202e",
            "\u2069",
        ):
            for sep in (control, control + "=", "=" + control):
                for quote in ("", "'", ","):
                    self.check_private(f"Use -p{sep}{quote}SynthQ1w2e3r4 next", "SynthQ1w2e3r4")

    def test_a_reader_can_wrap_headers_at_unicode_and_page_breaks(self) -> None:
        for gap in ("\u2028", "\u2029", "\v", "\f", "\x85"):
            for middle in (f"{gap}Custom ", f" Custom{gap}", f"{gap}Custom{gap}"):
                self.check_private(f"Authorization:{middle}ab12 next", "ab12")
            self.check_private(f"Authorization: Basic{gap}dXNlcjpwYXNz next", "dXNlcjpwYXNz")
            raw = f"Authorization: \u0392asic{gap}Read 2 files."
            for shown in (rows.safe_text(raw, 400), direction_review(raw, 400)[0]):
                self.assertTrue(shown.endswith("Read 2 files."), shown)

    def test_a_reader_can_quote_a_wrapped_header_in_a_sentence_without_an_echo(self) -> None:
        for prefix in ("see Authorization:", "> Proxy-Authorization:", "see 'Authorization:"):
            for scheme in ("Basic", "%42asic", "Custom", "\u0392asic"):
                self.check_private(f"{prefix} {scheme}\nSynthQ1w2e3r4", "SynthQ1w2e3r4")

    def test_a_reader_keeps_the_end_of_a_second_password_private_inside_a_long_argument(
        self,
    ) -> None:
        for control in ("\x00", "\u200b", "\x01"):
            for length in (497, 500, 505, 520):
                for prefix in ("--password ,", "--password=,", "--password\x00,"):
                    raw = prefix + "a" * length + "/--token" + control + "SynthSecret123456789"
                    self.check_private(raw, "Secret123456789", echo="SynthSecret123456789")

    def test_a_reader_keeps_tag_shaped_and_dotted_values_out_of_command_echoes(self) -> None:
        value = "SynthQ1w2e3r4"
        for join in ("\u200b", "\x00", "\u2060"):
            for tail in ([], ["next"]):
                words = ["cmd", f"--token{join}<{value}>", *tail]
                with self.subTest(words=words):
                    echo = value_scrub.scrub_values(
                        f"echo <{value}>", redaction_words.masked_values(words)
                    )
                    self.assertEqual("echo …REDACTED", echo)
        for raw in (value, f"'{value}'"):
            words = ["curl", "-H", "Authorization:", "Custom", raw]
            self.assertEqual(1, redaction_words.masked_values(words).count(value))
        for ending in ("'.", ".'"):
            header = f"Authorization: Custom\n'{value}{ending}"
            for args in ([header], header.split()):
                values = redaction_words.masked_values(["curl", "-H", *args])
                for suffix in ("", "."):
                    with self.subTest(args=args, suffix=suffix):
                        echo = value_scrub.scrub_values(f"echo {value}{suffix}", values)
                        self.assertEqual("echo …REDACTED", echo)

    def test_a_reader_can_finish_a_quoted_header_value_with_a_period(self) -> None:
        for quote in ("'", '"'):
            for end in (quote + ".", "." + quote):
                self.check_private(
                    f"Authorization: Custom\n{quote}SynthQ1w2e3r4{end}", "SynthQ1w2e3r4"
                )

    def test_a_reader_can_put_the_value_after_an_empty_control_joined_flag(self) -> None:
        for flag in ("--password", "-p"):
            for sep in ("\x00", "\u2060=", "=\u200c"):
                for value in ("SynthQ1w2e3r4", "'SynthQ1w2e3r4'"):
                    self.check_private(f"cmd {flag}{sep} {value} next", "SynthQ1w2e3r4")

    def test_a_reader_keeps_ordinary_joined_words_and_header_instructions(self) -> None:
        for raw in (
            "Use 👩‍💻 and می‌خواهم here",
            "see Authorization: Basic\nJavaScript tutorial",
            "see Authorization: Custom\nRead the manual",
            "see Authorization: Basic\nRead 2 files.",
        ):
            words = ["cmd", *raw.split()]
            self.assertEqual(words, redaction_words.mask_words(words))
            self.assertEqual([], redaction_words.masked_values(words))
            self.check_readable(raw)

    def test_a_reader_keeps_values_after_a_non_ascii_scheme_private_across_breaks(self) -> None:
        for scheme in ("\u0392asic", "%CE%92asic", "'Töken'", "%22T%C3%B6ken%22"):
            for tail in ("winter", "Winter, next", "aBcd next", "ABCD next", "ab12 next", "aBcd;"):
                value = tail.split()[0].rstrip(",;")
                self.check_private(f"Authorization: {scheme}\r\n\n {tail}", value)

    def test_a_reader_keeps_instructions_after_an_unfinished_header(self) -> None:
        for scheme in ("\u0392asic", "%CE%92asic", "'Töken'"):
            for start in ("Don't", "don't", "Don\u2019t", "Only", "Skip", "winter"):
                sentence = start + " change this."
                raw = f"Authorization: {scheme}\n{sentence}"
                for shown in (
                    rows.redact_secrets(raw),
                    rows.redact_clip(raw, 400),
                    rows.safe_text(raw, 400),
                    redaction_prose.mask_prose(raw),
                    direction_review(raw, 400)[0],
                    check_results._scrubbed_tail(raw, []),
                ):
                    with self.subTest(raw=raw, shown=shown):
                        self.assertTrue(shown.endswith(sentence))

    def test_a_reader_can_start_a_sentence_with_an_article_pronoun_or_counted_task(self) -> None:
        for sentence in ("I am done.", "A new build is ready.", "Read 2 files."):
            raw = f"Authorization: \u0392asic\n{sentence}"
            row = f"Authorization: …REDACTED {sentence}"
            with self.subTest(sentence=sentence):
                self.check_readable(raw)
                self.assertEqual(raw.replace("\n", " "), redaction_prose.mask_prose(raw))
                self.assertEqual(row, rows.safe_text(raw, 400))
                self.assertEqual(row, direction_review(raw, 400)[0])
                self.assertNotIn(
                    sentence.split()[0], redaction_words.mask_words(["curl", "-H", *raw.split()])
                )

    def test_a_reader_keeps_the_subject_of_instructions_and_status_updates(self) -> None:
        for text in (
            "\nRead GitHub documentation",
            "\nUse JavaScript for this tutorial.",
            "\nCheck 2026 release notes",
            " Custom\nPowerShell tutorial",
            " Custom\nJavaScript tutorial: how to set the header.",
            " Apple\niPhone users sign in.",
            " Keychain\nmacOS stores settings.",
            " pending\n2026-12-20 review with the team",
            " complete\n1500 records migrated today.",
            " done\nPhase2 starts Monday",
            " OK\nPostgreSQL 16 upgrade next",
            " fixed\nPR1837 merged into main.",
            " fixed\nabc1234 is the commit.",
            " None\nTrue2 is a keyword.",
        ):
            raw = "Authorization:" + text
            scheme, subject, *rest = text.split()
            with self.subTest(raw=raw):
                self.check_readable(raw)
                flat = raw.replace("\n", " ")
                self.assertEqual(flat, redaction_prose.mask_prose(raw))
                row = flat if subject.isalpha() else flat.replace(subject, "…REDACTED")
                self.assertEqual(row, rows.safe_text(raw, 400))
                self.assertEqual(row, direction_review(raw, 400)[0])
                prefix = ["curl", "-H", "Authorization:"]
                words = [*prefix, scheme, subject, *rest]
                self.assertEqual(
                    [*prefix, "…REDACTED", subject, *rest], redaction_words.mask_words(words)
                )
                self.assertEqual(
                    subject, value_scrub.scrub_values(subject, redaction_words.masked_values(words))
                )

    def test_a_reader_keeps_the_encoding_in_a_status_line(self) -> None:
        raw = "Authorization: UTF-8\nBase64 encoding is required."
        self.assertEqual(
            "Authorization: …REDACTED\nBase64 encoding is required.", rows.redact_secrets(raw)
        )
        self.assertEqual(
            "Authorization: …REDACTED Base64 encoding is required.", redaction_prose.mask_prose(raw)
        )
        words = ["curl", "-H", *raw.split()]
        self.assertEqual("Base64", redaction_words.mask_words(words)[4])

    def test_a_reader_keeps_ambiguous_header_arguments_private(self) -> None:
        for text, value in (
            ("Custom\nPowerShell", "PowerShell"),
            ("Custom\nZzQx tutorial", "ZzQx"),
            ("Custom\naBcd tutorial", "aBcd"),
            ("Custom\nGitHub next", "GitHub"),
            ("Read\nGitHub --help", "GitHub"),
            ("pending\n123456789012 records", "123456789012"),
            ("Custom\nab12 records", "ab12"),
            ("pending\nab12 next", "ab12"),
            ("UTF-8\nBase64 next", "Base64"),
            ("Custom\nBase64 encoding", "Base64"),
            ("UTF-8\nab12 encoding", "ab12"),
            ("Read\naBcdEfGh documentation", "aBcdEfGh"),
            ("pending\nS3cr3tValue review", "S3cr3tValue"),
            ('"Read"\nGitHub documentation', "GitHub"),
            ("Read\n'GitHub' documentation", "GitHub"),
            ("%52ead\nGitHub documentation", "GitHub"),
            ("\u0392asic\nwinter 2 files", "winter"),
            ("\u0392asic\nRead 2", "Read"),
        ):
            self.check_private("Authorization: " + text, value)

    def test_a_reader_can_wrap_either_side_of_an_unknown_scheme(self) -> None:
        for scheme in ("Custom", "Custom2", "%43ustom", '"Custom"'):
            for before, after in (("\n", " "), (" ", "\n"), ("\n", "\r\n")):
                for value in ("SynthQ1w2e3r4", "S3cr3tValue", "aBcdEfGh", "ab12"):
                    self.check_private(f"Authorization:{before}{scheme}{after}{value} next", value)

    def test_a_reader_can_wrap_after_a_quoted_or_escaped_scheme(self) -> None:
        for scheme in ("'Bearer'", "%42earer", "%22Bearer%22", '"Basic"', "%42asic"):
            self.check_private(f"Authorization: {scheme}\nwinter", "winter")
            self.check_private(f"Authorization: {scheme}\n'SynthQ1w2e3r4'", "SynthQ1w2e3r4")

    def test_a_reader_can_follow_a_wrapped_basic_login_with_more_words(self) -> None:
        for scheme in ("Basic", "'Basic'", "%42asic"):
            for before, after in (("\n", " "), (" ", "\n"), ("\n", "\n")):
                self.check_private(
                    f"Authorization:{before}{scheme}{after}dXNlcjpwYXNz more words", "dXNlcjpwYXNz"
                )

    def test_a_reader_keeps_public_digest_words_in_output_and_filenames(self) -> None:
        prefix = ["curl", "-H", "Authorization:", "Digest"]
        for scheme in ('"Digest"', "%44igest"):
            words = [*prefix[:-1], scheme, "realm=staging,", 'x-field="SynthOther"']
            self.assertEqual("realm=…REDACTED", redaction_words.mask_words(words)[4])
        unfinished = [*prefix[:-1], '"Digest"', "realm"]
        self.assertEqual("…REDACTED", redaction_words.mask_words(unfinished)[4])
        for field in (
            "realm=staging",
            "uri=/health",
            "domain=example",
            "stale=false",
            "charset=UTF-8",
            "userhash=true",
            'username="admin"',
        ):
            name, _, value = field.partition("=")
            words = [*prefix, field + ",", 'x-field="SynthOther"']
            with self.subTest(field=field):
                shown = redaction_words.mask_words(words)
                if name != "username":
                    self.assertEqual([*prefix, name + "=…REDACTED", "…REDACTED"], shown)
                public = value.strip('"')
                self.assertEqual(
                    public + " …REDACTED",
                    value_scrub.scrub_values(
                        public + " SynthOther", redaction_words.masked_values(words)
                    ),
                )
        command = "curl -H Authorization: Digest realm=staging, nonce=SynthNonce"
        call = shell_calls._ShellCall(0.0, "/w", {"command": command})
        self.assertEqual("staging-report.txt", call.written_path("staging-report.txt", 0, "/w"))
        self.assertIsNone(call.written_path("SynthNonce-report.txt", 0, "/w"))

    def test_a_reader_keeps_later_digest_values_out_of_commands_and_echoes(self) -> None:
        for field in ("cnonce", "nextnonce", "response"):
            self.check_private(
                f'Authorization:\nDigest\nqop=auth, {field}="SynthNonce", nc=00000001', "SynthNonce"
            )
        self.check_private('Authorization:\nDigest\nnextnonce="SynthNonce"', "SynthNonce")

    def test_a_reader_can_paste_flags_with_controls_on_either_side_of_equals(self) -> None:
        for sep in ("=\x00", "\x00=", "\x01", "\u2060", "\x7f", "\x81", "\u00ad", "\u200b=\x00"):
            for value in ("'winter'", '"winter', "winter", ",'winter'"):
                self.check_private(f"Use --password{sep}{value} next", "winter")

    def test_a_reader_can_stop_typing_a_command_after_the_scheme(self) -> None:
        for scheme in ("Basic", "Bearer"):
            words = ["curl", "-H", "Authorization:", scheme]
            self.assertEqual(words, redaction_words.mask_words(words))
            self.assertEqual([], redaction_words.masked_values(words))

    def test_a_reader_keeps_short_versions_after_an_unfamiliar_scheme(self) -> None:
        for version in ("v2", "ab1"):
            raw = f"Authorization: Custom\n{version} next"
            self.check_readable(raw)
            words = ["curl", "-H", *raw.split()]
            self.assertEqual(version, redaction_words.mask_words(words)[4])
            self.assertEqual(
                version, value_scrub.scrub_values(version, redaction_words.masked_values(words))
            )

    def test_a_reader_can_copy_a_scheme_with_punctuation_or_end_a_value_with_a_comma(self) -> None:
        self.check_private("Authorization:\nX+Custom ab12 next", "ab12")
        self.check_private("Authorization:\nCustom ab12, next", "ab12")
        words = ["curl", "-H", "Authorization:", "Read", "GitHub,", "documentation"]
        self.assertEqual("…REDACTED", redaction_words.mask_words(words)[4])

    def test_a_reader_keeps_long_values_private_after_an_unfamiliar_scheme(self) -> None:
        for value in ("abcdef+ghijkl", "token.12345678"):
            self.check_private(f"Authorization:\nCustom {value} next", value)

    def test_a_reader_can_quote_an_unfamiliar_scheme_before_a_symbol_or_long_word(self) -> None:
        for value in ("ab!1", "abcdefghijklmnop", "S3cr3t!Value#9"):
            for raw in (
                f'Authorization:\n"Custom" {value} next',
                f'Authorization: "Custom"\n{value} next',
            ):
                expected = raw.replace(value, "…REDACTED")
                with self.subTest(raw=raw):
                    self.assertEqual(expected, rows.redact_secrets(raw))
                    self.assertEqual(expected, rows.redact_clip(raw, 400))
                    self.assertEqual(expected, check_results._scrubbed_tail(raw, []))
                    self.assertEqual(expected.replace("\n", " "), redaction_prose.mask_prose(raw))

    def test_a_reader_keeps_a_wrapped_value_private_before_a_period(self) -> None:
        for scheme in ("Custom", "%43ustom", "Basic", "\u0392asic", "Bearer"):
            self.check_private(f"Authorization: {scheme}\ndXNlcjpwYXNz. Next", "dXNlcjpwYXNz")
            self.check_private(f"Authorization: {scheme}\nS3cr3tValue. Next", "S3cr3tValue")

    def test_a_reader_sees_the_period_between_a_wrapped_value_and_the_next_sentence(self) -> None:
        for scheme, value in (
            ("\u0392asic", "winter"),
            ("Custom", "ab12"),
            ("Basic", "dXNlcjpwYXNz"),
            ("Bearer", "winter"),
        ):
            raw = f"Authorization: {scheme}\n{value}. Next"
            expected = raw.replace(value, "…REDACTED")
            for shown in (
                rows.redact_secrets(raw),
                rows.redact_clip(raw, 400),
                check_results._scrubbed_tail(raw, []),
                rows.safe_text(raw, 400),
                redaction_prose.mask_prose(raw),
                direction_review(raw, 400)[0],
            ):
                with self.subTest(scheme=scheme, shown=shown):
                    self.assertEqual(expected.replace("\n", " "), shown.replace("\n", " "))

    def test_a_reader_still_gets_the_full_mask_for_an_inline_header_value(self) -> None:
        raw = "Authorization: Bearer winter. Next"
        self.assertEqual("Authorization: Bearer …REDACTED Next", rows.redact_secrets(raw))

    def test_a_reader_sees_one_mask_when_the_entire_wrapped_value_is_a_period(self) -> None:
        raw = "Authorization: Bearer\n. Next"
        self.assertEqual("Authorization: Bearer\n…REDACTED Next", rows.redact_secrets(raw))
        self.assertEqual("Authorization: Bearer …REDACTED Next", rows.safe_text(raw, 400))

    def test_a_reader_can_quote_digest_without_exposing_a_wrapped_token(self) -> None:
        self.check_private('Authorization:\n"Digest" SynthQ1w2e3r4', "SynthQ1w2e3r4")
        self.assertNotIn("winter", rows.redact_secrets("Authorization: Digest\n\nstatus=winter"))

    def test_a_reader_can_use_a_short_mixed_case_value_after_an_unfamiliar_scheme(self) -> None:
        for value in ("aBcd", "ZzQx", "aB_cd-1234", "value%2B1234"):
            self.check_private(f"Authorization:\nCustom {value} next", value)

    def test_a_reader_keeps_counts_and_files_in_ordinary_instructions(self) -> None:
        for sentence in ("Check 2 files", "Custom file.txt", "Open docs/readme", "Use --help"):
            self.check_readable(f"Authorization:\n{sentence}")

    def test_a_reader_can_keep_a_long_value_private_after_a_flag_separator(self) -> None:
        self.check_private(
            "Use --token\u2060" + "a" * 513 + "SynthTail next",
            "SynthTail",
            echo="a" * 513 + "SynthTail",
        )

    def test_a_reader_can_paste_repeated_flags_without_rescanning_the_same_value(self) -> None:
        raw = "--password\x01" * 64 + "SynthTail"
        with mock.patch.object(flags, "_FLAG_BARE", wraps=flags._FLAG_BARE) as scan:
            self.assertNotIn("SynthTail", rows.redact_secrets(raw))
            self.assertLessEqual(scan.match.call_count, 2)

    def test_a_reader_can_paste_repeated_references_before_a_private_flag(self) -> None:
        raw = "--password\x01$" * 128 + "--password\x01SynthTail"
        pattern = flags._FLAG_BARE
        with mock.patch.object(flags, "_FLAG_BARE", wraps=flags._FLAG_BARE) as scan:
            self.assertNotIn("SynthTail", rows.redact_secrets(raw))
            lengths = [
                match.end() - match.start()
                for call in scan.match.call_args_list
                if (match := pattern.match(*call.args))
            ]
            self.assertLessEqual(max(lengths), 512)

    def test_a_reader_can_follow_a_short_wrapped_basic_login_with_instructions(self) -> None:
        for scheme in ("Basic", "'Basic'", "%42asic"):
            for before, after in (("\n", " "), (" ", "\n")):
                for value in ("dTpw", "Zzpvelli"):
                    self.check_private(f"Authorization:{before}{scheme}{after}{value} next", value)

    def test_a_reader_keeps_a_wrapped_digest_extension_private_in_a_list(self) -> None:
        self.check_private('Authorization:\nDigest\nrealm="test", ext="SynthOther"', "SynthOther")
        self.check_private('Authorization:\n"Digest"\ncnonce="SynthNonce"', "SynthNonce")

    def test_a_reader_can_follow_a_wrapped_header_with_a_second_header(self) -> None:
        raw = "Authorization: Basic\nAuthorization: \u0392asic\nx7Kp"
        for shown in (rows.redact_secrets(raw), redaction_prose.mask_prose(raw)):
            self.assertNotIn("x7Kp", shown)

    def test_a_reader_keeps_an_inline_value_private_when_the_scheme_starts_a_line(self) -> None:
        self.check_private("Authorization:\n\u0392asic winter next", "winter")

    def test_a_reader_keeps_basic_tokens_private_with_blank_lines_before_them(self) -> None:
        for tail in ("aBcdEfGh", "%61BcdEfGh", "abcdEFG9 next"):
            self.check_private(f"Authorization: Basic\r\n\n{tail}", tail.split()[0])
        self.assertEqual(
            "Authorization: Basic …REDACTED next",
            rows.safe_text("Authorization: Basic\r\n\ndTpw next", 400),
        )

    def test_a_reader_can_paste_a_digest_field_with_a_hyphen(self) -> None:
        self.check_private('Authorization:\nDigest\nqop=auth, x-field="SynthOther"', "SynthOther")

    def test_a_reader_keeps_both_words_of_a_quoted_flag_private_after_a_joiner(self) -> None:
        for ending in ("' next", "\nnext"):
            raw = f"Use --password\u2060='Synthetic winter{ending}"
            for shown in (redaction_prose.mask_prose(raw), direction_review(raw, 400)[0]):
                self.assertNotIn("winter", shown)
                self.assertIn("next", shown)

    def test_a_reader_can_wrap_before_an_escaped_bearer(self) -> None:
        self.check_private("Authorization:\n%42earer winter", "winter")
        for mask in (rows.redact_secrets, redaction_prose.mask_prose):
            self.assertIn("<token>", mask("Authorization:\n%42earer <token>"))
            self.assertNotIn("<token>", mask("Authorization:\n%42earer <to\u200bken>"))
            self.assertNotIn("tail", mask('Authorization:\n%42earer "Synthetic tail" next'))

    def test_a_reader_can_quote_the_scheme_in_an_encoded_header(self) -> None:
        for scheme in ("Basic", "Bearer", "%42asic"):
            for mark in ("%22", "%27"):
                for sep in ("%20", "+"):
                    self.check_private(
                        f"Authorization%3A{sep}{mark}{scheme}{mark}{sep}aBcd", "aBcd"
                    )

    def test_a_reader_can_wrap_before_a_quoted_or_non_ascii_scheme(self) -> None:
        for scheme in ('"Basic"', "'Basic'", "\u0392asic", "\u017fail", "%CE%92asic"):
            self.check_private(f"Authorization:\r\n {scheme} QWJjREVGZw==", "QWJjREVGZw==")
        self.check_private("Authorization:\n\u017fail winter", "winter")

    def test_a_reader_can_leave_blank_lines_or_use_a_number_in_the_scheme(self) -> None:
        for suffix in ("Custom\n\n", "Custom2\n", "Custom2\r\n  \r\n "):
            self.check_private(
                "Authorization: " + suffix + "SyntheticQ1w2e3r4", "SyntheticQ1w2e3r4"
            )

    def test_a_reader_can_wrap_on_both_sides_of_digest(self) -> None:
        status = "Authorization:\nDigest\nstatus=200"
        self.assertEqual(status, rows.redact_secrets(status))
        for params in (
            'realm="sample", response="SyntheticWord"',
            'realm="sample",response="SyntheticWord"',
            "response=SyntheticWord",
        ):
            self.check_private("Authorization:\nDigest\n" + params, "SyntheticWord")

    def test_a_reader_keeps_the_sentence_when_a_row_flattens_an_unfinished_header(self) -> None:
        for scheme in ("\u017fail", "\u0392eta"):
            raw = f"Authorization: {scheme}\nNext sentence follows."
            for shown in (rows.safe_text(raw, 400), direction_review(raw, 400)[0]):
                self.assertTrue(shown.endswith("Next sentence follows."), shown)
                self.assertEqual(shown, rows.redact_secrets(shown))

    def test_a_reader_can_name_signature_with_an_escaped_letter(self) -> None:
        raw = "Authorization: %53ignature auth"
        for shown in (
            rows.redact_secrets(raw),
            rows.safe_text(raw, 400),
            redaction_prose.mask_prose(raw),
        ):
            self.assertEqual(raw, shown)

    def test_a_reader_can_open_an_encoded_path_without_a_full_scan(self) -> None:
        raw = "https://example.test/" + "a%20b" * 3195
        with (
            mock.patch.object(
                recognition, "_secret_matches", wraps=recognizers._secret_matches
            ) as scan,
            mock.patch.object(rows, "_secret_matches", scan),
        ):
            self.assertEqual(raw, rows.safe_text(raw, len(raw)))
            scan.assert_not_called()
        self.assertEqual("%42asic …REDACTED", rows.redact_secrets("%42asic SyntheticQ1w2e3r4"))

    def test_a_reader_can_start_a_closed_flag_value_with_the_other_quote(self) -> None:
        for prefix, end in (("--password '\"", "'"), ("--token \"'", '"'), ("--secret='\"", "'")):
            self.check_private(prefix + "SyntheticQ1w2e3r4" + end + " next", "SyntheticQ1w2e3r4")

    def test_a_reader_keeps_the_tail_of_a_long_flag_value_private(self) -> None:
        value = "x" * 512 + "SyntheticQ1w2e3r4"
        for end in ("", "' next"):
            self.check_private("--password '" + value + end, value)

    def test_a_reader_can_paste_a_flag_with_a_control_before_its_quote_or_comma(self) -> None:
        for control in ("\x00", "\u200b"):
            for sep in ("'", ","):
                self.check_private(
                    "--password" + control + sep + "SyntheticQ1w2e3r4", "SyntheticQ1w2e3r4"
                )

    def test_a_reader_keeps_mixed_case_and_capital_values_private_in_rows_and_reviews(self) -> None:
        for gap in ("\n", "\r\n", "\n\n"):
            for value in ("aBcd", "ABCD", "ZzQx", "wInter"):
                raw = f"Authorization: \u0392asic{gap}{value} is here"
                for shown in (rows.safe_text(raw, 400), direction_review(raw, 400)[0]):
                    with self.subTest(raw=raw, shown=shown):
                        self.assertNotIn(value, shown)
                        self.assertIn("is here", shown)

    def test_a_reader_keeps_only_plain_sentence_starts_after_a_wrapped_scheme(self) -> None:
        for scheme, tail, hidden in (
            ("\u017fail", "winter", "winter"),
            ("\u017fail", "winter, next", "winter"),
            ("\u017fail", "foo? next", "foo?"),
            ("\u0392asic", "dXNlcjpwYXNz more text", "dXNlcjpwYXNz"),
            ("\u0392asic", "syntheticlongword more text", "syntheticlongword"),
        ):
            raw = f"Authorization: {scheme}\n{tail}"
            for shown in (rows.safe_text(raw, 400), direction_review(raw, 400)[0]):
                self.assertNotIn(hidden, shown)
        raw = "Authorization: \u017fail\nwinter is here"
        for shown in (rows.safe_text(raw, 400), direction_review(raw, 400)[0]):
            self.assertTrue(shown.endswith("winter is here"), shown)

    def test_a_reader_keeps_basic_when_a_later_word_has_an_accent(self) -> None:
        raw = "Authorization: Basic\nNext check café support."
        for shown in (rows.safe_text(raw, 400), direction_review(raw, 400)[0]):
            self.assertEqual("Authorization: Basic Next check café support.", shown)

    def test_a_reader_can_read_a_wrapped_basic_tutorial_but_keeps_a_login_private(self) -> None:
        for word, tail in (("JavaScript", "tutorial"), ("dXNlcjpwYXNz", "more text")):
            raw = f"Authorization:\nBasic {word} {tail}"
            for shown in (
                rows.redact_secrets(raw),
                rows.redact_clip(raw, 400),
                redaction_prose.mask_prose(raw),
                direction_review(raw, 400)[0],
                check_results._scrubbed_tail(raw, []),
            ):
                with self.subTest(word=word, shown=shown):
                    self.assertIn(tail, shown)
                    self.assertEqual(word == "JavaScript", word in shown)
        self.assertEqual(
            "Authorization: Basic JavaScript tutorial",
            rows.safe_text("Authorization:\nBasic JavaScript tutorial", 400),
        )

    def test_a_reader_keeps_a_short_login_after_a_quoted_wrapped_basic_private(self) -> None:
        self.check_private('Authorization:\n"Basic" Zzpvelli', "Zzpvelli")

    def check_readable(self, raw: str) -> None:
        for shown in (
            rows.redact_secrets(raw),
            rows.redact_clip(raw, 400),
            check_results._scrubbed_tail(raw, []),
        ):
            with self.subTest(raw=raw, shown=shown):
                self.assertEqual(raw, shown)

    def test_a_reader_keeps_code_and_status_reports_after_digest(self) -> None:
        for gap in ("\n", "\n\n"):
            for report in ('status = "ready"\nprint(status)', "status=200, elapsed=14ms\nDone."):
                self.check_readable(f"Authorization:\nDigest{gap}{report}")
        for gap in ("\n\n", "\r\n \r\n"):
            self.check_readable("Authorization: Digest" + gap + "count=3")

    def test_a_reader_keeps_named_digest_parameters_private_across_blank_lines(self) -> None:
        for gap in ("\n", "\n\n"):
            prefix = "Authorization:\nDigest" + gap
            self.check_private(prefix + 'opaque="SynthWordAbc"', "SynthWordAbc")
            self.check_private(prefix + 'qop=auth, nc=00000001, cnonce="SynthNonce"', "SynthNonce")
            self.assertNotIn("qop=auth", rows.redact_secrets(prefix + "qop=auth, nc=00000001"))
            self.assertNotIn("SynthWord", rows.redact_secrets(prefix + "x=1, opaque=SynthWord"))
        self.assertNotIn("count=3", rows.redact_secrets("Authorization: Digest\r\ncount=3"))

    def test_a_reader_sees_digest_status_in_output_without_the_nonce_or_response(self) -> None:
        words = [
            "curl",
            "-H",
            "Authorization:",
            "Digest",
            "qop=auth,",
            "nc=00000001,",
            "algorithm=SHA-256,",
            'cnonce="SynthNonce",',
            'response="SynthResponse"',
        ]
        values = redaction_words.masked_values(words)
        self.assertIn("SynthNonce", values)
        self.assertIn("SynthResponse", values)
        self.assertNotIn("auth", values)
        self.assertNotIn("00000001", values)
        self.assertEqual("SHA-256 available", value_scrub.scrub_values("SHA-256 available", values))
        self.assertEqual(
            "auth ok; nc 00000001", value_scrub.scrub_values("auth ok; nc 00000001", values)
        )

    def test_a_reader_keeps_an_encoded_bearer_placeholder_in_a_command_and_echo(self) -> None:
        for scheme in ("Bearer", "%22Bearer%22"):
            words = ["curl", "-H", f"Authorization%3A%20{scheme}%20%3Ctoken%3E"]
            self.assertEqual(words, redaction_words.mask_words(words))
            echo = "echo %3Ctoken%3E"
            self.assertEqual(
                echo, value_scrub.scrub_values(echo, redaction_words.masked_values(words))
            )

    def test_a_reader_keeps_a_quoted_encoded_basic_value_private_before_more_text(self) -> None:
        for mark, value in (("%27", "S3cr3tValue"), ("%22", "SynthQ1w2e3r4")):
            header = f"Authorization%3A%20{mark}Basic{mark}%20{value}%20next"
            self.check_private("curl -H " + header, value, echo=header)

    def test_a_reader_keeps_a_quoted_none_example_after_a_password_flag(self) -> None:
        raw = """Use --password '"None"' next"""
        self.check_readable(raw)
        self.assertEqual(raw, rows.safe_text(raw, 400))

    def test_a_reader_keeps_a_quoted_password_private_after_a_control(self) -> None:
        self.check_private("Use --password\x00'winter' next", "winter")
        self.check_private('Use --password\u200b"winter" next', "winter")

    def test_a_reader_can_name_a_file_after_an_unfamiliar_wrapped_scheme(self) -> None:
        raw = "Authorization:\nCustom file.txt"
        self.check_readable(raw)
        self.assertIn("file.txt", redaction_prose.mask_prose(raw))

    def test_a_reader_sees_no_wrapped_padding_after_an_encoded_quoted_basic_value(self) -> None:
        prefix = "Authorization%3A%20%22Basic%22%20"
        raw = prefix + "QWJjREVGZ2hpams%3D\n%3D next"
        self.assertEqual(prefix + patterns.SECRET_MARKER + " next", rows.redact_secrets(raw))
