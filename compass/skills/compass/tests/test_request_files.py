"""Reader checks for copied requests and files. Report case indices, never the input."""

from __future__ import annotations

import json
import sys
import time
import unittest
from urllib.parse import quote

from compass_runtime import value_scrub
from compass_runtime.redaction import patterns, rows
from compass_runtime.redaction import words as redaction_words

from .redaction_surfaces import render_text


def plant(n: int = 28) -> str:
    return (("Linden" + str(42) + "Tulip" + str(73)) * n)[:n]


FIRST = plant()
LAST = plant(23).lower()
EDGE = "-" * 5
BEGIN = EDGE + "BEGIN PGP PRIVATE KEY BLOCK" + EDGE
END = EDGE + "END PGP PRIVATE KEY BLOCK" + EDGE


class RequestFileTest(unittest.TestCase):
    def check(
        self, raw: str, values: tuple[str, ...], *public: str, separate: bool = False
    ) -> None:
        layouts = [("", ""), ("Start. ", "\r\nNext sentence."), ("Start. ", "")]
        if separate:
            layouts.append(("Start. ", " End.\r\nNext sentence."))
        for i, (lead, tail) in enumerate(layouts):
            source = lead + raw + tail
            shown = render_text(source, 4096)
            for j, words in enumerate(([source], source.split())):
                shown[f"words{j}"] = " ".join(redaction_words.mask_words(words))
                known = redaction_words.masked_values(words)
                for k, value in enumerate(values):
                    shown[f"echo{j}.{k}"] = value_scrub.scrub_values("echo " + value, known)
            for surface, text in shown.items():
                with self.subTest(position=i, surface=surface):
                    self.assertTrue(patterns.SECRET_MARKER in text)
                    for value in values:
                        self.assertFalse(
                            any(value[i : i + 6] in text for i in range(len(value) - 5))
                        )
                    if not surface.startswith("echo"):
                        # An unfinished value may continue on the next line.
                        # Check the full sentence again with an explicit boundary.
                        if separate and i == 1 and surface in {"model", "direction"}:
                            self.assertTrue("sentence." in text)
                        else:
                            self.assertTrue(all(word in text for word in public))
                            self.assertTrue(not tail or "Next sentence." in text)

    def test_readers_see_cookie_names_after_empty_pairs_and_punctuation(self) -> None:
        for i, prefix in enumerate(
            ("curl -b !id=", "Cookie: a=; b=", "Cookie: 'id=", 'Cookie: a=""; !id=')
        ):
            with self.subTest(case=i):
                self.check(prefix + FIRST, (FIRST,), prefix.split()[-1])

    def test_readers_can_copy_an_entire_cookie_or_a_cut_quote(self) -> None:
        for i, value in enumerate(
            (
                FIRST + "'" + LAST,
                "[" + FIRST + "," + LAST + "]",
                FIRST + "," + LAST,
                "[tag]" + FIRST,
                "tag," + FIRST + "==",
            )
        ):
            with self.subTest(case=i):
                self.check("Cookie: id=" + value, (value,), "id=")
        for q in ("'", '"'):
            self.check("Cookie: id=" + q + FIRST, (FIRST,), "id=")

    def test_readers_keep_curl_cookie_names_across_shell_syntax(self) -> None:
        for i, prefix in enumerate(
            (
                "curl \\\r\n -b ",
                "curl -b \\\n ",
                "curl 'https://example.org/?a&b' -b ",
                'curl -H "Accept: text/plain; charset=utf8" -b ',
                "curl -sSb ",
                "curl -sSb",
            )
        ):
            with self.subTest(case=i):
                self.check(prefix + "sid=" + FIRST, (FIRST,), "sid=")
        for boundary in (";", "&", "|", "\n"):
            raw = "curl x" + boundary + " git switch -b topic=" + FIRST
            self.assertTrue(FIRST in rows.redact_secrets(raw))

    def test_readers_see_cookie_and_header_dictionary_keys(self) -> None:
        for i, raw in enumerate(
            (
                f"cookies={{'theme': '{FIRST}', 'sid': '{LAST}'}}",
                f"headers={{'Cookie': 'theme={FIRST}; sid={LAST}'}}",
                json.dumps({"cookies": {"theme": FIRST, "sid": LAST}}),
                f'cookies = {{theme: "{FIRST}", sid: "{LAST}"}}',
                f'headers = {{"Cookie": "theme={FIRST}; sid={LAST}"}}',
            )
        ):
            with self.subTest(case=i):
                self.check(raw, (FIRST, LAST), "theme", "sid")
        for name in ("X-Api-Key", "X-Goog-Api-Key", "Authorization", "Proxy-Authorization"):
            for q in ("'", '"'):
                with self.subTest(name=name, quote=q):
                    self.check(
                        f"headers={{{q}{name}{q}: {q}{FIRST}{q}, {q}Accept{q}: {q}text/plain{q}}}",
                        (FIRST,),
                        name,
                        "Accept",
                    )

    def test_readers_keep_an_authorization_scheme_in_a_header_dictionary(self) -> None:
        for name in ("Authorization", "Proxy-Authorization"):
            raw = json.dumps({"headers": {name: "Bearer " + FIRST, "Accept": "text/plain"}})
            self.check(raw, (FIRST,), name, "Bearer", "Accept")

    def test_readers_keep_the_word_after_an_escaped_key_beside_a_webhook(self) -> None:
        for label in ("https://discord.com", "https://hooks.slack.com", "curl"):
            words = ["curl", "-H", "X-Api-Key:", "%42asic", "then", label]
            self.assertEqual(redaction_words.mask_words(words)[4], "then")
        self.check("https://hooks.slack.com%3A443/services/T/B/" + FIRST, (FIRST,), separate=True)
        self.check("%2D" + BEGIN[1:] + " " + FIRST, (FIRST,), separate=True)
        self.check(quote(BEGIN) + "%0A" + FIRST + "%0A" + quote(END), (FIRST,), separate=True)

    def test_readers_can_share_encoded_cues_and_still_read_the_next_sentence(self) -> None:
        for i, cue in enumerate(
            (
                "Cookie: !id=",
                "curl -sSb id=",
                "AccountKey=",
                "X-Api-Key: ",
                "DB_PASS=",
                "cookies={'sid': '",
            )
        ):
            for j, changed in enumerate(
                (
                    quote(cue, safe=""),
                    cue.replace(":", "&#58;").replace("=", "&#61;"),
                    cue[:2] + "\u200b" + cue[2:],
                )
            ):
                with self.subTest(case=i, encoding=j):
                    self.check(changed + FIRST + ("'}" if i == 5 else ""), (FIRST,), separate=True)

    def test_readers_see_the_sentence_after_partial_or_flattened_key_files(self) -> None:
        short = "End" + str(893) + "=="
        for i, gap in enumerate(("\r\n", r"\r\n", " ")):
            for j, lines in enumerate(
                (
                    (BEGIN, "Comment: Example", FIRST, short),
                    (BEGIN, "Hash: Example", FIRST, short, END),
                    (BEGIN, "Other-Header: Example", FIRST, short),
                    (BEGIN, "Comment: " + plant(20), "Charset: Latin", FIRST, short),
                    (FIRST, LAST, short, END),
                    (BEGIN, FIRST, short),
                )
            ):
                with self.subTest(gap=i, case=j):
                    self.check(gap.join(lines), (FIRST, short) + ((LAST,) if LAST in lines else ()))

    def test_readers_see_cloud_names_and_endpoints_around_exact_keys(self) -> None:
        value = plant(20) + "/" + plant(19)
        for name in (
            "SecretAccessKey",
            "secretAccessKey",
            "aws_secret_access_key",
            "AWS_SECRET_ACCESS_KEY",
        ):
            with self.subTest(name=name):
                self.check(name + "       =      " + value, (value,), name)
                raw = json.dumps({name: value}).replace("/", r"\/")
                self.check(raw, (value,), name)
                self.check(json.dumps(raw), (value,), name)
        for name in ("ACCOUNTKEY", "SHAREDACCESSKEY", "ACCESSKEY"):
            self.check(
                "Endpoint=west;" + name + "=" + FIRST + ";Region=east",
                (FIRST,),
                name,
                "west",
                "east",
            )

    def test_readers_keep_partial_aws_assignments_private_in_json_and_echoes(self) -> None:
        # Only the camel-case AWS cue depends on the exact decoded length.
        # The underscore names also match the general JSON key grammar.
        for name in ("aws_secret_access_key", "AWS_SECRET_ACCESS_KEY"):
            for size in (8, 39, 41):
                value = plant(size)
                raw = json.dumps({name: value})
                self.check(raw, (value,), name)
                self.check(json.dumps(raw), (value,), name)

    def test_readers_see_the_next_setting_after_quoted_values(self) -> None:
        for name in ("DB_PASS=", "APP_AUTH=", "DB_PASSWORD=", "X-Api-Key: ", "api-key: "):
            with self.subTest(name=name):
                value = FIRST + (r"\"" if "=" in name else " ") + LAST
                self.check(name + '"' + value + '"', (value,), name.strip())

    def test_readers_see_xml_tags_beside_passwords(self) -> None:
        for i, raw in enumerate(
            (
                f"<password><![CDATA[{FIRST}]]></password>",
                f'<server password="{FIRST}" host="west"/>',
                f"<user password='{FIRST}'/>",
                f'<password type="text">{FIRST}</password>',
            )
        ):
            with self.subTest(case=i):
                self.check(raw, (FIRST,), "password")

    def test_readers_keep_the_next_kubernetes_field_and_webhook_origin(self) -> None:
        for style in (">-", "|", ">"):
            self.check(
                "client-key-data: "
                + style
                + "\r\n  "
                + FIRST
                + "\r\n  "
                + LAST
                + "\r\nserver: west",
                (FIRST, LAST),
                "server",
                "west",
            )
        for origin, path in (
            ("https://hooks.slack.com:443/", "services/T/B/"),
            ("https://discord.com:443/", "api/webhooks/123/"),
        ):
            self.check(origin + path + FIRST, (FIRST,), origin, separate=True)

    def test_readers_keep_cookie_attributes_after_folded_or_bracketed_pairs(self) -> None:
        self.check("Cookie: a=;\r\n b=" + FIRST, (FIRST,), "b=")
        value = "[" + FIRST + ", " + LAST + "]"
        self.check("Cookie: id=" + value + "; next=" + LAST, (value, LAST), "id=", "next=")
        attrs = "Path=/; Max-Age=3600; SameSite=Lax; Secure"
        raw = "Set-Cookie: !id=" + FIRST + "; " + attrs
        for key in ("page", "clip", "row", "output"):
            self.assertTrue(attrs in render_text(raw, 4096)[key])
        self.assertFalse(FIRST in rows.redact_clip(raw, raw.index(FIRST) + 3))
        self.assertTrue(patterns.SECRET_MARKER in rows.redact_clip(raw, raw.index(FIRST) + 3))

    def test_readers_do_not_see_a_decoded_echo_or_a_short_key_line(self) -> None:
        value = FIRST + '"' + LAST
        self.check('APP_AUTH="' + value.replace('"', r"\"") + '"', (value,))
        short = plant(9)
        self.check(
            "client-key-data: |-\r\n  " + FIRST + "\r\n  " + short + "\r\nserver: west",
            (FIRST, short),
            "west",
        )
        self.check(BEGIN + "\r\n" + short, (short,))
        self.check("Cookie: id=" + FIRST + "; !id=" + LAST, (FIRST, LAST))
        self.check("curl -sSb 'id=" + FIRST + "; !id=" + LAST + "'", (FIRST, LAST), "!id=")

    def test_readers_keep_unrelated_fields_and_assignments_private(self) -> None:
        for raw in (
            "headers={'X-Api-Key': '" + FIRST + "', 'X-Other': '" + LAST + "'}",
            "Endpoint=west;ACCOUNTKEY=" + FIRST + ";Other=" + LAST,
        ):
            self.assertFalse(LAST in redaction_words.mask_words([raw])[0])
        for raw in (
            '{"foreignKey": "' + FIRST + '"}',
            "attributes={'theme': '" + FIRST + "'}",
            "https://hooks.slack.com.example:443/services/T/B/" + FIRST,
        ):
            self.assertTrue(rows.redact_secrets(raw) == raw)

    def test_readers_keep_public_context_on_both_sides_of_a_key(self) -> None:
        for style in ("|", ">-"):
            for sentence in ("Last paragraph.", "HTTP is supported.", "2026 results."):
                raw = "client-key-data: " + style + "\n  " + FIRST + "\n" + sentence
                for text in render_text(raw, 4096).values():
                    self.assertTrue(sentence in text and style in text)
            self.check(
                "client-key-data: " + style + " " + "a" * 24 + " " + FIRST + " server: west",
                (FIRST,),
                style,
                "server",
            )
        raw = "client-key-data: | " + FIRST + " Last paragraph."
        self.assertTrue("Last paragraph." in rows.redact_secrets(raw))
        self.assertTrue("Example" in rows.redact_secrets(LAST + " Example " + FIRST + " " + END))
        self.check("Example " + FIRST + "\n" + END, (FIRST,), "Example")
        self.check(BEGIN + "\n" + FIRST + "\n" + "elmwillow", (FIRST, "elmwillow"))
        self.check(
            "Endpoint=west;ACCOUNTKEY=" + FIRST + ";AccountName=demo", (FIRST,), "AccountName=demo"
        )

    def test_readers_keep_documented_names_and_shell_boundaries(self) -> None:
        for q in ("'", '"'):
            for example in ("header", "required"):
                raw = q + "X-Api-Key" + q + ": " + q + example + q
                self.assertTrue(example in rows.redact_secrets(raw))
            for end in (q + ";", q + "&&", "\n"):
                raw = "curl -b " + q + "id=" + FIRST + end + " git switch -b topic=release"
                self.assertTrue("release" in rows.redact_secrets(raw))
        for example in ("false", "it"):
            for ending in ("", r" note \""):
                self.assertTrue(example in rows.redact_secrets("password=" + example + ending))
        for raw in ('X-Api-Key: ""', 'cookies={"sid":"","t":""}', "Cookie: a=; b="):
            self.assertTrue(rows.redact_secrets(raw) == raw)

    def test_readers_keep_only_numeric_cookie_lifetimes_and_real_origins(self) -> None:
        self.check("Set-Cookie: id=" + FIRST + "; Max-Age=" + LAST, (FIRST, LAST), "Max-Age")
        for host, path in (
            ("hooks.slack.com", "services/T/B/"),
            ("discord.com", "api/webhooks/123/"),
            ("discordapp.com", "api/webhooks/123/"),
        ):
            for port in (":80", ":443"):
                origin = "https://" + host + port + "/"
                self.check(origin + path + FIRST, (FIRST,), origin, separate=True)
        raw = "Cookie: id=" + FIRST + ",next=" + LAST
        self.check(raw, (FIRST, LAST))
        self.assertTrue("next=" in rows.redact_secrets(raw))
        middle = "Aspen" + str(35) + "Bamboo" + str(99)
        for sep in (",", "'"):
            combined = sep.join((FIRST, middle, LAST))
            self.check("Cookie: id=" + combined, (combined,), "id=")


class RequestTimeTest(unittest.TestCase):
    REAL_TIME_TESTS = True

    def test_readers_can_open_long_runs_of_incomplete_requests_in_linear_time(self) -> None:
        if sys.gettrace() is not None or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        for unit in (
            "cookies: [{name: x, value: y}, {data: {k: v}}] ",
            "Cookie: id=x, y; a=z; ",
            "curl -b 'jar.txt' -d '{\n}' -b 'id=x' ",
            BEGIN + " Comment: Internationalisation test key " + FIRST + " ",
            'b:"cookies:{k:v,"',
            "curl -sSb a=; !id=x,y; ",
            "cookies={'id':'x', ",
            "<password><![CDATA[",
            BEGIN + " Hash: x ",
            "client-key-data: >\n  x\n",
            "DB_PASS=\\" + '"',
            "headers={'X-Api-Key': 'x'} ",
            "Cookie: sid=[x,y]trailer; b=; ",
            "Endpoint=west;ACCOUNTKEY=x;Region=east ",
            "SecretAccessKey       =     x ",
            "https://hooks.slack.com:443/services/T/B/x ",
            "Example " + END,
            "Cookie%3A%20!id%3Dx ",
        ):
            elapsed = []
            for size in (100000, 200000):
                raw = unit * (size // len(unit))
                start = time.process_time()
                rows.redact_secrets(raw)
                elapsed.append(time.process_time() - start)
            self.assertLess(elapsed[1], 3 * elapsed[0] + 0.1)
