"""Reader checks for pasted files and commands. Never print a candidate on failure."""

from __future__ import annotations

import base64
import json
import sys
import time
import unittest
from unittest import mock

from compass_runtime import (
    records,
    shell_lexer,
    value_scrub,
)
from compass_runtime.redaction import patterns, prose, recognition, rows
from compass_runtime.redaction import words as redaction_words

from .redaction_surfaces import render_text

MARK = patterns.SECRET_MARKER


def plant(n: int = 40) -> str:
    return (("Orchid" + str(29) + "River" + str(71)) * n)[:n]


class PastedTest(unittest.TestCase):
    REAL_TIME_TESTS = True

    def check(
        self,
        raw: str,
        values: list[str],
        public: tuple[str, ...] = (),
        argv: list[str] | None = None,
    ) -> None:
        shown = render_text(raw, 8192)
        for i, words in enumerate((raw.split(), argv or [raw])):
            shown[f"words{i}"] = " ".join(redaction_words.mask_words(words))
            known = redaction_words.masked_values(words)
            for j, value in enumerate(values):
                shown[f"echo{i}.{j}"] = value_scrub.scrub_values("echo " + value, known)
        for surface, text in shown.items():
            with self.subTest(surface=surface):
                self.assertTrue(MARK in text)
                for value in values:
                    for part in (value[:6], value[len(value) // 2 :][:6], value[-6:]):
                        self.assertFalse(part in text)
                if not surface.startswith("echo"):
                    self.assertTrue(all(word in text for word in public))
        at = shown["page"].find(MARK)
        self.assertTrue(at >= 0)
        for limit in (at + 1, at + len(MARK) + 3):
            self.assertTrue(MARK in rows.redact_clip(raw, limit))
        self.assertTrue(rows.redact_secrets(shown["page"]) == shown["page"])

    def test_readers_can_share_service_accounts_and_escaped_keys_under_other_names(self) -> None:
        for name in ("private_key", "other"):
            lines = [str(i).zfill(3) + plant(61) for i in range(26)]
            key = self.block("PRIVATE KEY", "\n".join(lines))
            self.check(json.dumps({name: key, "project_id": "visible"}), lines, ("visible",))
        for n in (511, 512, 513, 1700):
            self.check(json.dumps({"private_key": plant(n)}), [plant(n)])

    @staticmethod
    def block(kind: str, body: str) -> str:
        edge = "-" * 5
        return edge + "BEGIN " + kind + edge + "\n" + body + "\n" + edge + "END " + kind + edge

    def test_readers_see_the_sentence_after_armour_but_no_metadata_or_final_line(self) -> None:
        for kind, headers in (
            ("PGP PRIVATE KEY BLOCK", ["Version", "Comment"]),
            ("RSA PRIVATE KEY", ["Proc-Type", "DEK-Info"]),
        ):
            for names in ([headers[0]], [headers[1]], headers):
                metadata = "".join(name + ": Demo text\n" for name in names)
                last = "Final" + str(35) + "="
                raw = self.block(kind, metadata + "\n" + plant() + "\n" + last) + " Next sentence."
                self.check(raw, [plant(), last], ("Next sentence.",))
                self.assertFalse("Demo" in rows.redact_secrets(raw))

    def test_readers_see_the_aws_names_and_a_hash_but_neither_half_of_the_pair(self) -> None:
        identifier = "AK" + "IA" + plant(16).upper()
        for name in (
            "aws_secret_access_key",
            "AWS_SECRET_ACCESS_KEY",
            "secretAccessKey",
            "SecretAccessKey",
        ):
            self.check(name + ": " + plant(), [plant()], (name,))
            self.check(
                json.dumps({"AccessKeyId": identifier, name: plant(), "SessionToken": plant(32)}),
                [identifier[4:], plant(), plant(32)],
                (name, "AccessKeyId"),
            )
        self.assertTrue(rows.redact_secrets(plant()) == plant())

    def test_readers_keep_the_endpoint_and_foreign_key_but_no_padded_key_scalar(self) -> None:
        for name in (
            "client-key-data",
            "AccountKey",
            "SharedAccessKey",
            "AccessKey",
            "SecretKey",
            "privateKey",
        ):
            value = plant(810) + "=="
            raw = name + (": " if name == "client-key-data" else "=") + value + ";Region=west"
            self.check(raw, [value], (name,))
            self.assertFalse("==" in rows.redact_secrets(raw))
            if name != "client-key-data":
                connection = "Endpoint=demo;" + raw
                self.assertTrue(
                    rows.redact_secrets(connection)
                    == "Endpoint=demo;" + name + "=" + MARK + ";Region=west"
                )
        control = json.dumps({"foreignKey": plant()})
        self.assertTrue(rows.redact_secrets(control) == control)

    def test_readers_see_auth_labels_unless_the_base64_decodes_to_a_login(self) -> None:
        for docker in (False, True):

            def field(value: str, docker: bool = docker) -> str:
                return json.dumps({"auth": value}) if docker else "_auth=" + value

            encoded = base64.b64encode(("reader:" + plant()).encode()).decode()
            self.check(field(encoded), [encoded])
            for other in ("ordinary", base64.b64encode(plant().encode()).decode(), encoded + "!"):
                self.assertTrue(rows.redact_secrets(field(other)) == field(other))

    def test_readers_see_the_adjacent_json_field_after_an_escaped_quote(self) -> None:
        public = json.dumps(json.dumps({"project_key": "visible"}))
        self.assertTrue(rows.redact_secrets(public) == public)
        for value in (plant(), plant() + '"' + plant(29)):
            obj = json.dumps({"password": value, "next": "visible"})
            for raw in (obj, json.dumps(obj)):
                body = json.dumps(value)[1:-1]
                if raw != obj:
                    body = json.dumps(body)[1:-1]
                self.check(raw, [body], ("visible",))
                self.assertFalse(plant(10) in rows.redact_secrets(raw))

    def test_armour_preserves_derived_authorization_masks(self) -> None:
        first, last = plant(16), "Final" + str(8)
        start = self.block("O PRIVATE KEY", "").split("\n")[0]
        for gap in ("\u200b", "<b>"):
            for prefix in (plant(6) + str(9), plant(20)):
                for tail in ("\t-", " -p x"):
                    raw = start + first + "\\nlYK" + gap + "Authorization:" + prefix + last + tail
                    shown = rows.redact_secrets(raw)
                    self.assertFalse(first in shown)
                    self.assertFalse(last in shown)

    def test_flattened_armour_metadata_takes_linear_time(self) -> None:
        if sys.gettrace() is not None or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        for sep, surface in (
            (" ", "page"),
            ("\n", "page"),
            ("\n", "row"),
            ("\n", "words"),
            ("\n", "values"),
        ):
            unit = (
                self.block("PRIVATE KEY", "Comment: x").split("-" * 5 + "END")[0].replace("\n", sep)
            )
            size = 30000 if surface in ("words", "values") else 25000
            elapsed = []
            for factor in (1, 2, 4):
                raw = unit * (size * factor // len(unit))
                words = ["cmd", *raw.split()]
                start = time.process_time()
                if surface == "page":
                    rows.redact_secrets(raw)
                elif surface == "row":
                    rows.safe_text(raw, len(raw))
                elif surface == "words":
                    redaction_words.mask_words(words)
                else:
                    redaction_words.masked_values(words)
                elapsed.append(time.process_time() - start)
            with self.subTest(surface=surface, physical=sep == "\n"):
                self.assertLess(elapsed[-1], elapsed[0] * 7 + 0.04)

    def test_readers_can_open_repeated_unfinished_armour_in_linear_time(self) -> None:
        if sys.gettrace() is not None or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        unit = self.block("PRIVATE KEY", "Comment: Demo\n" + plant()).split("-" * 5 + "END")[0]
        elapsed = []
        for n in (4000, 8000):
            started = time.process_time()
            shown = rows.redact_secrets(unit * n)
            elapsed.append(time.process_time() - started)
            self.assertFalse(plant() in shown)
        self.assertLess(elapsed[1], 4)
        self.assertLess(elapsed[1], elapsed[0] * 3 + 0.1)

    def test_readers_see_each_vendor_opener_even_after_a_cut_or_formatting(self) -> None:
        fixed = {prefix for prefix, _ in vendors() if not prefix.endswith(":")}
        self.assertTrue(fixed == set(patterns._VENDOR_BODIES))
        self.assertTrue(fixed.issubset(patterns._SECRET_OPENERS))
        for index, (prefix, body) in enumerate(vendors()):
            with self.subTest(case=index):
                raw = prefix + body
                self.check(raw, [body], (prefix,))
                self.assertTrue(rows.redact_secrets(raw) == prefix + MARK)
                self.assertTrue(rows.redact_clip(raw, 1) == prefix + MARK)
                for miss in (prefix, prefix + body[:5]):
                    self.assertTrue(rows.redact_secrets(miss) == miss)
                self.assertTrue(rows.redact_secrets(raw[:1] + "<wbr>" + raw[1:]) == prefix + MARK)
                for at in (1, len(prefix) + 5):
                    hidden = raw[:at] + "\u200b" + raw[at:]
                    self.check(hidden, [body])
                self.assertTrue(rows.redact_secrets("word\u200b" + raw).endswith(MARK))

    def test_readers_keep_the_same_question_cut_except_inside_new_prefixes(self) -> None:
        legacy = "gh" + "p_" + plant(36)
        raw = "q" * 227 + "cfg_" + legacy + " tail" * 20
        shown, cut = records.cut_text(raw, 240, 32768)
        self.assertTrue(cut and shown == "q" * 224 + records.CUT_MARK)
        for prefix, body in vendors():
            raw = "Begin " + prefix + body + " tail" * 20
            for cap in (8, 7 + len(prefix), 8 + len(prefix)):
                shown, cut = records.cut_text(raw, cap, 32768)
                self.assertTrue(cut and shown == "Begin" + records.CUT_MARK)
        # A nearby marker from an older family cannot extend the ordinary clip.
        raw = "q" * 30 + legacy
        self.assertTrue(rows.redact_clip(raw, 21) == "q" * 21)

    def test_guard_cookie_pair_order_and_curl_scope(self) -> None:
        value = plant()
        for prefix in (
            "Cookie: sid=1; Path=",
            "Set-Cookie: sid=1, Path=",
            "Set-Cookie: sid=1; Secure; HttpOnly; tag=",
        ):
            self.assertFalse(value in rows.redact_secrets(prefix + value))
        for lead in ("grep", "curl x; git switch", 'Cookie: sid="curl test"'):
            raw = lead + " -b branch=" + value
            self.assertTrue(value in rows.redact_secrets(raw))
        for header in ('sid=""; Path=', "sid=1; Path=/\nX-Session: ", "sid=1;Path=/;!more="):
            self.assertFalse(
                value
                in " ".join(
                    redaction_words.mask_words(["curl", "-H", "Set-Cookie: " + header + value])
                )
            )

    def test_guard_nested_names_and_exact_scalar_length(self) -> None:
        value = plant()
        for name in ("sort_key", "project_key"):
            raw = json.dumps(json.dumps({name: value}))
            self.assertTrue(value in rows.redact_secrets(raw))
            self.assertTrue(value in " ".join(redaction_words.mask_words(raw.split())))
            self.assertTrue(
                value in value_scrub.scrub_values(value, redaction_words.masked_values(raw.split()))
            )
        for name in (
            "SORT_KEY",
            "PROJECT_KEY",
            "x_project_key",
            "SecretAccessKey",
            "secretAccessKey",
        ):
            self.check(json.dumps(json.dumps({name: value})), [value])
        self.check(json.dumps({"project_key": value}), [value])
        for n in (8, 39, 41):
            raw = json.dumps(json.dumps({"SecretAccessKey": plant(n)}))
            self.assertTrue(plant(n) in rows.redact_secrets(raw))
        final = "Dahlia" + str(19)
        raw = self.block("PRIVATE KEY", value + "\n" + final).replace("\n", "\\n")
        self.assertFalse(final in rows.redact_secrets(raw))

    def test_guard_vendor_boundaries_and_markup(self) -> None:
        for prefix in ("key-", "xai-", "pplx-", "1//"):
            raw = prefix + "x" * 32
            self.assertTrue(rows.redact_secrets(raw) == raw)
        long_number = str(12345) * 3 + ":" + plant(35)
        self.assertTrue(rows.redact_secrets(long_number) == long_number)
        raw = "h<wbr>f_" + plant()
        self.assertFalse(plant() in " ".join(redaction_words.mask_words([raw])))
        self.assertFalse(
            plant() in value_scrub.scrub_values(plant(), redaction_words.masked_values([raw]))
        )
        # A cut before each vendor opener must not restart the legacy scan.
        with mock.patch.object(
            recognition, "_PREFIX_SECRET_RE", wraps=patterns._PREFIX_SECRET_RE
        ) as legacy:
            rows.redact_secrets(("\u200bhf_" * 32) + plant())
            self.assertEqual(legacy.match.call_count, 0)

    def test_identifiers_dates_and_url_paths_stay_readable(self) -> None:
        for raw in (
            "cache-key-" + "0f" * 16,
            "https://example.org/key-" + "a2" * 16,
            "foreign-key-relationship" + str(2026) + "demo",
            "hf_dataset_revision" + str(20241217),
            "https://example.org/v1//" + plant(),
            "git branch cache-key-" + "a42" * 10,
            "hf_" + "hub_download_with_retries_and_backoff2",
            "pypi-" + "publish-action-release-workflow-name-here",
            "pypi-" + "attestations-verification-library-name",
            "https://h.example/x1//assets.Main-Bundle.Production.min.js",
            "xai-" + "org-grok-model-Release-notes-v2",
            "r8_" + "optimizer_configuration_Release2",
            "glrt-" + "ordinary" * 4,
            "glft-" + "feature-toggle-names-here",
            "sbp_" + "table_column_identifier_name",
            "hvs." + "settings.module.path.name.here",
            "hvb." + "module.submodule.function_name",
        ):
            for text in (
                *render_text(raw, 8192).values(),
                " ".join(redaction_words.mask_words(raw.split())),
                *redaction_words.mask_words([raw]),
            ):
                self.assertTrue(raw in text)

    def test_code_settings_counts_and_header_descriptions_stay_readable(self) -> None:
        for raw in (
            "SecretKey=None",
            "AccessKey=os.environ['X']",
            "private_key = load_key(path)",
            "privateKey: string",
            "SecretKey: str",
            "private_key: Path",
            'privateKey: "string"',
            '"api_key": "$API_KEY"',
            "AccessKey: see docs",
            "Set the api-key: header in your request.",
            "The X-Api-Key: header is optional.",
            "api-key: required",
            "api-key: string",
            "the api-key: it is",
            "RESULT: PASS=yes",
            "PASS=12 FAIL=0",
            "PASS = 12 tests",
            "TESTS_PASS=120 TESTS_FAIL=0",
            "use_auth=true",
            "require_auth=true",
            "NO_AUTH=1",
            "user_auth=enabled",
            "second_pass=1",
            "second_pass=true",
            "render_pass=2",
            "<password>string</password>",
        ):
            self.assertTrue(raw == rows.redact_secrets(raw))
        for name in ("PASS", "DB_PASS"):
            self.assertFalse(str(12) in rows.redact_secrets(name + "=" + str(12)))

    def test_echoes_keep_route_and_metadata_labels(self) -> None:
        for route, label in (
            ("hooks.slack.com/services/T/B/", "services"),
            ("discord.com/api/webhooks/123/", "webhooks"),
        ):
            link = "https://" + route + plant() + "?format=verbose"
            for word in (label, "format"):
                self.assertTrue(
                    word == value_scrub.scrub_values(word, redaction_words.masked_values([link]))
                )
        raw = self.block("PRIVATE KEY", "Comment: Demo\n" + plant())
        for words in (raw.split(), [raw]):
            self.assertTrue(
                value_scrub.scrub_values("Comment", redaction_words.masked_values(words))
                == "Comment"
            )

    def test_readers_can_read_lowercase_identifiers_beside_mixed_keys(self) -> None:
        for prefix in ("hf_", "key-", "r8_", "gsk_"):
            for lead in ("", "word"):
                for body in ("hub_download", "ordinary_" * 6):
                    word = lead + prefix + body
                    self.assertTrue(rows.redact_secrets(word) == word)
                self.assertTrue(
                    rows.redact_secrets(lead + prefix + plant()) == lead + prefix + MARK
                )

    def test_readers_keep_the_next_header_after_each_api_key(self) -> None:
        for name in (
            "X-Api-Key",
            "api-key",
            "X-Goog-Api-Key",
            "Ocp-Apim-Subscription-Key",
            "DD-API-KEY",
            "anthropic-api-key",
        ):
            header = name + ": " + plant()
            self.check(
                header + "\nAccept: text/plain",
                [plant()],
                ("Accept:",),
                [header, "Accept: text/plain"],
            )
            self.check(
                "curl -H" + header + " -H Accept: text/plain",
                [plant()],
                ("Accept:",),
                ["curl", "-H" + header, "-H", "Accept: text/plain"],
            )
            for flag in ("-H", "--header"):
                self.check(
                    "curl " + flag + " '" + header + "' -H 'Accept: text/plain'",
                    [plant()],
                    ("Accept:",),
                    ["curl", flag, header, "-H", "Accept: text/plain"],
                )

    def test_cookie_attributes_never_cancel_enclosing_masks(self) -> None:
        value = plant()
        head = "Set-Cookie: sid=" + plant().lower() + ";"
        for name in ("Path", "DOMAIN", "Expires", "SameSite"):
            attr = name + "=" + value
            for sep in (" ", "\n", "\r\n"):
                for lead in ("", "curl -H "):
                    shown = render_text(lead + head + sep + attr, 8192)
                    for surface in ("model", "direction"):
                        self.assertFalse(value in shown[surface])
            for tail in ("", "; Secure"):
                header = head + " " + attr + tail
                for words in (["curl", "-H", header], ["curl", "-H", head, attr], header.split()):
                    self.assertFalse(value in " ".join(redaction_words.mask_words(words)))
                    if header in words or attr == words[-1]:
                        self.assertFalse(
                            value
                            in value_scrub.scrub_values(value, redaction_words.masked_values(words))
                        )

    def test_cookie_attributes_never_cancel_assignment_or_header_masks(self) -> None:
        value = plant()
        head = "Set-Cookie: sid=" + plant().lower() + ";"
        for prefix in ("FOO=", "--cookie=FOO=", "a.b.extraheader="):
            raw = prefix + value + ";" + head.replace(" ", "") + "Path=/"
            self.assertFalse(value in " ".join(redaction_words.mask_words([raw])))
            self.assertFalse(value in prose.mask_prose(raw))
            self.assertFalse(value in render_text(raw, 8192)["direction"])
            if prefix.startswith("--"):
                self.assertFalse(
                    value in value_scrub.scrub_values(value, redaction_words.masked_values([raw]))
                )
        for args in (
            ["-H", head + " Path=/\nX-Session: " + value + "\n" + head + " Path=/"],
            ["RESPONSE=X-Session: " + value + " " + head + "Path=/"],
            ["RESPONSE=" + value + " " + head + "Path=/"],
            *[
                ["-H", head + " Path=/" + path + value]
                for path in ("cb?access_token=", "&password=", "reset/")
            ],
        ):
            words = ["pytest", *args]
            self.assertFalse(value in " ".join(redaction_words.mask_words(words)))
            self.assertFalse(value in shell_lexer._check_line(words))

    def test_readers_keep_response_attributes_and_no_cookie_values(self) -> None:
        second = plant().lower()
        pairs = "sid=" + plant() + "; theme=" + second
        attrs = "Path=/; Domain=example.org; Expires=Wed, 21 Oct 2037 07:28:00 GMT; SameSite=Lax"
        for name in ("Cookie", "Set-Cookie"):
            public = (attrs,) if name.startswith("Set") else ()
            header = name + ": " + pairs + ("; " + attrs if public else "")
            self.check(header, [plant(), second])
            if public:
                for surface in ("page", "clip", "row", "output"):
                    self.assertTrue(attrs in render_text(header, 8192)[surface])
            self.check("curl -H" + header, [plant(), second], (), ["curl", "-H" + header])
            self.check("curl -H '" + header + "'", [plant(), second], (), ["curl", "-H", header])
        for flag in ("-b", "--cookie"):
            self.check(
                "curl " + flag + " '" + pairs + "'", [plant(), second], argv=["curl", flag, pairs]
            )
        compact = "Set-Cookie: sid=" + plant() + ";Path=/;Domain=example.org"
        self.check(compact, [plant()])
        self.assertTrue("Path=/;Domain=example.org" in rows.redact_secrets(compact))
        secure = "Set-Cookie: sid=" + plant() + "; " + attrs + "; Secure; HttpOnly"
        self.check("curl -H '" + secure + "'", [plant()], (), ["curl", "-H", secure])
        self.check("Cookie: Path=" + plant(), [plant()])
        self.check("curl --cookie=" + pairs, [plant(), second], argv=["curl", "--cookie=" + pairs])
        control = "curl -b cookies.txt"
        self.assertTrue(rows.redact_secrets(control) == control)

    def test_readers_keep_the_webhook_host_and_ordinary_links(self) -> None:
        for host, path in (
            ("hooks.slack.com", "services/T" + "0" * 8 + "/B" + "1" * 8 + "/"),
            ("discord.com", "api/webhooks/" + "2" * 18 + "/"),
            ("discordapp.com", "api/webhooks/" + "3" * 18 + "/"),
        ):
            origin = "https://" + host
            suffix = path + plant() + "?extra=" + plant().lower()
            raw = origin + "/" + suffix
            self.check(raw, [plant(), plant().lower()], (host,))
            self.assertTrue(rows.redact_secrets(raw) == origin + "/" + MARK)
            for link in (origin + ".example/" + suffix, origin + "/channels/" + plant()):
                self.assertTrue(rows.redact_secrets(link) == link)

    def test_readers_keep_ordinary_words_around_environment_and_xml_values(self) -> None:
        for name in ("PASS", "DB_PASS", "APP_AUTH", "APP_CREDENTIALS", "APP_SALT"):
            self.check(
                name + "=" + plant() + " Done.",
                [plant()],
                ("Done.",),
                [name + "=" + plant(), "Done."],
            )
        self.assertTrue(rows.redact_secrets("PASS=" + str(1)) == "PASS=" + MARK)
        for word in ("compass", "bypass", "first_pass"):
            control = word + "=" + plant()
            self.assertTrue(rows.redact_secrets(control) == control)
        self.check("Before <password>" + plant() + "</password> Done.", [plant()], ("Done.",))

    def test_readers_can_open_a_million_prefix_characters_and_repeated_near_misses(self) -> None:
        if sys.gettrace() is not None or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        for unit, count in (
            ("\u200bhf_", 250000),
            ("Cookie: sid=; <password> https://discord.com/api/no/ ", 12000),
        ):
            elapsed = []
            for n in (count // 2, count):
                raw = unit * n + " hf_" + plant()
                start = time.process_time()
                shown = rows.redact_secrets(raw)
                elapsed.append(time.process_time() - start)
                self.assertTrue(shown.endswith(MARK))
            self.assertLess(elapsed[1], 4)
            self.assertLess(elapsed[1], elapsed[0] * 3 + 0.1)


def vendors() -> list[tuple[str, str]]:
    # Independent of the scanner table so losing a single alias fails the gate.
    groups = {
        34: "hf_",
        96: "pypi-",
        27: "dckr_pat_",
        28: "GOCSPX-",
        80: "1// xai-",
        32: "whsec_ sb_secret_ r8_ shpat_ shpca_ shppa_ shpss_ key-",
        48: "xoxe- xoxe.xoxb- xoxe.xoxp- hvs. hvb. hvr. pplx- tskey-auth- tskey-api- tskey-client-",
        52: "gsk_",
        24: "glrt- glrtr- gldt- glptt- glcbt- glft- glimt- glsoat- glagent- gloas- glwt-",
        40: "sbp_ nfp_",
        64: "dop_v1_ doo_v1_ dor_v1_ ATATT3xFfGF0 sntrys_ sntryu_ FlyV1 fm2_",
    }
    return [(prefix, plant(n)) for n, prefixes in groups.items() for prefix in prefixes.split()] + [
        ("SG.", plant(22) + "." + plant(43)),
        ("AGE-SECRET-KEY-" + str(1), plant(58).upper()),
        (str(12345) * 2 + ":", plant(35)),
    ]
