"""Reader checks for copied requests and files. Report case indices, never the input."""

from __future__ import annotations

import json
import sys
import time
import unittest
from urllib.parse import quote

from compass_runtime import records

from .redaction_surfaces import render_text


def plant(n: int = 28) -> str:
    return (("Linden" + str(42) + "Tulip" + str(73)) * n)[:n]


FIRST = plant()
LAST = plant(23).lower()
EDGE = "-" * 5
BEGIN = EDGE + "BEGIN PGP PRIVATE KEY BLOCK" + EDGE
END = EDGE + "END PGP PRIVATE KEY BLOCK" + EDGE


class RequestFileTest(unittest.TestCase):
    REAL_TIME_TESTS = True

    def check(self, raw: str, values: tuple[str, ...], *public: str) -> None:
        for i, (lead, tail) in enumerate(
            (("", ""), ("Start. ", "\r\nNext sentence."), ("Start. ", ""))
        ):
            source = lead + raw + tail
            shown = render_text(source, 4096)
            for j, words in enumerate(([source], source.split())):
                shown[f"words{j}"] = " ".join(records.mask_words(words))
                known = records.masked_values(words)
                for k, value in enumerate(values):
                    shown[f"echo{j}.{k}"] = records.scrub_values("echo " + value, known)
            for surface, text in shown.items():
                with self.subTest(position=i, surface=surface):
                    self.assertTrue(records.SECRET_MARKER in text)
                    for value in values:
                        self.assertFalse(value[:6] in text or value[-6:] in text)
                    if not surface.startswith("echo"):
                        self.assertTrue(all(word in text for word in public))
                        self.assertTrue(tail.strip() in text)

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
            self.assertTrue(FIRST in records.redact_secrets(raw))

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
            self.assertEqual(records.mask_words(words)[4], "then")
        self.check("https://hooks.slack.com%3A443/services/T/B/" + FIRST, (FIRST,))
        self.check("%2D" + BEGIN[1:] + " " + FIRST, (FIRST,))
        self.check(quote(BEGIN) + "%0A" + FIRST + "%0A" + quote(END), (FIRST,))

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
                    self.check(changed + FIRST + ("'}" if i == 5 else ""), (FIRST,))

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
            self.check(origin + path + FIRST, (FIRST,), origin)

    def test_readers_keep_cookie_attributes_after_folded_or_bracketed_pairs(self) -> None:
        self.check("Cookie: a=;\r\n b=" + FIRST, (FIRST,), "b=")
        value = "[" + FIRST + ", " + LAST + "]"
        self.check("Cookie: id=" + value + "; next=" + LAST, (value, LAST), "id=", "next=")
        attrs = "Path=/; Max-Age=3600; SameSite=Lax; Secure"
        raw = "Set-Cookie: !id=" + FIRST + "; " + attrs
        for key in ("page", "clip", "row", "output"):
            self.assertTrue(attrs in render_text(raw, 4096)[key])
        self.assertFalse(FIRST in records.redact_clip(raw, raw.index(FIRST) + 3))
        self.assertTrue(records.SECRET_MARKER in records.redact_clip(raw, raw.index(FIRST) + 3))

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
            self.assertFalse(LAST in records.mask_words([raw])[0])
        for raw in (
            '{"foreignKey": "' + FIRST + '"}',
            "attributes={'theme': '" + FIRST + "'}",
            "https://hooks.slack.com.example:443/services/T/B/" + FIRST,
        ):
            self.assertTrue(records.redact_secrets(raw) == raw)

    def test_readers_can_open_long_runs_of_incomplete_requests_in_linear_time(self) -> None:
        if sys.gettrace() is not None or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        for unit in (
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
                records.redact_secrets(raw)
                elapsed.append(time.process_time() - start)
            self.assertLess(elapsed[1], 3 * elapsed[0] + 0.1)
