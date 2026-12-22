"""Reader checks for pasted files and commands. Never print a candidate on failure."""

from __future__ import annotations

import base64
import json
import sys
import time
import unittest

from compass_runtime import records

from .redaction_surfaces import render_text

MARK = records.SECRET_MARKER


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
            shown[f"words{i}"] = " ".join(records.mask_words(words))
            known = records.masked_values(words)
            for j, value in enumerate(values):
                shown[f"echo{i}.{j}"] = records.scrub_values("echo " + value, known)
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
            self.assertTrue(MARK in records.redact_clip(raw, limit))
        self.assertTrue(records.redact_secrets(shown["page"]) == shown["page"])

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
                self.assertFalse("Demo" in records.redact_secrets(raw))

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
        self.assertTrue(records.redact_secrets(plant()) == plant())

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
            self.assertFalse("==" in records.redact_secrets(raw))
            if name != "client-key-data":
                connection = "Endpoint=demo;" + raw
                self.assertTrue(
                    records.redact_secrets(connection)
                    == "Endpoint=demo;" + name + "=" + MARK + ";Region=west"
                )
        control = json.dumps({"foreignKey": plant()})
        self.assertTrue(records.redact_secrets(control) == control)

    def test_readers_see_auth_labels_unless_the_base64_decodes_to_a_login(self) -> None:
        for docker in (False, True):

            def field(value: str, docker: bool = docker) -> str:
                return json.dumps({"auth": value}) if docker else "_auth=" + value

            encoded = base64.b64encode(("reader:" + plant()).encode()).decode()
            self.check(field(encoded), [encoded])
            for other in ("ordinary", base64.b64encode(plant().encode()).decode(), encoded + "!"):
                self.assertTrue(records.redact_secrets(field(other)) == field(other))

    def test_readers_see_the_adjacent_json_field_after_an_escaped_quote(self) -> None:
        public = json.dumps(json.dumps({"project_key": "visible"}))
        self.assertTrue(records.redact_secrets(public) == public)
        for value in (plant(), plant() + '"' + plant(29)):
            obj = json.dumps({"password": value, "next": "visible"})
            for raw in (obj, json.dumps(obj)):
                body = json.dumps(value)[1:-1]
                if raw != obj:
                    body = json.dumps(body)[1:-1]
                self.check(raw, [body], ("visible",))
                self.assertFalse(plant(10) in records.redact_secrets(raw))

    def test_readers_can_open_repeated_unfinished_armour_in_linear_time(self) -> None:
        if sys.gettrace() is not None or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        unit = self.block("PRIVATE KEY", "Comment: Demo\n" + plant()).split("-" * 5 + "END")[0]
        elapsed = []
        for n in (4000, 8000):
            started = time.process_time()
            shown = records.redact_secrets(unit * n)
            elapsed.append(time.process_time() - started)
            self.assertFalse(plant() in shown)
        self.assertLess(elapsed[1], 4)
        self.assertLess(elapsed[1], elapsed[0] * 3 + 0.1)

    def test_readers_see_each_vendor_opener_even_after_a_cut_or_formatting(self) -> None:
        fixed = {prefix for prefix, _ in vendors() if not prefix.endswith(":")}
        self.assertTrue(fixed == set(records._VENDOR_BODIES))
        self.assertTrue(fixed.issubset(records._SECRET_OPENERS))
        for index, (prefix, body) in enumerate(vendors()):
            with self.subTest(case=index):
                raw = prefix + body
                self.check(raw, [body], (prefix,))
                self.assertTrue(records.redact_secrets(raw) == prefix + MARK)
                self.assertTrue(records.redact_clip(raw, 1) == prefix + MARK)
                for miss in (prefix, prefix + body[:5]):
                    self.assertTrue(records.redact_secrets(miss) == miss)
                self.assertTrue(
                    records.redact_secrets(raw[:1] + "<wbr>" + raw[1:]) == prefix + MARK
                )
                for at in (1, len(prefix) + 5):
                    hidden = raw[:at] + "\u200b" + raw[at:]
                    self.check(hidden, [body])
                self.assertTrue(records.redact_secrets("word\u200b" + raw).endswith(MARK))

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
        self.assertTrue(records.redact_clip(raw, 21) == "q" * 21)

    def test_readers_can_read_lowercase_identifiers_beside_mixed_keys(self) -> None:
        for prefix in ("hf_", "key-", "r8_", "gsk_"):
            for lead in ("", "word"):
                for body in ("hub_download", "ordinary_" * 6):
                    word = lead + prefix + body
                    self.assertTrue(records.redact_secrets(word) == word)
                self.assertTrue(
                    records.redact_secrets(lead + prefix + plant()) == lead + prefix + MARK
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

    def test_readers_keep_response_attributes_and_no_cookie_values(self) -> None:
        second = plant().lower()
        pairs = "sid=" + plant() + "; theme=" + second
        attrs = "Path=/; Domain=example.org; Expires=Wed, 21 Oct 2037 07:28:00 GMT; SameSite=Lax"
        for name in ("Cookie", "Set-Cookie"):
            public = (attrs,) if name.startswith("Set") else ()
            header = name + ": " + pairs + ("; " + attrs if public else "")
            self.check(header, [plant(), second], public)
            self.check("curl -H" + header, [plant(), second], public, ["curl", "-H" + header])
            self.check(
                "curl -H '" + header + "'", [plant(), second], public, ["curl", "-H", header]
            )
        for flag in ("-b", "--cookie"):
            self.check(
                "curl " + flag + " '" + pairs + "'", [plant(), second], argv=["curl", flag, pairs]
            )
        compact = "Set-Cookie: sid=" + plant() + ";Path=/;Domain=example.org"
        self.check(compact, [plant()], ("Path=/;Domain=example.org",))
        secure = "Set-Cookie: sid=" + plant() + "; " + attrs + "; Secure; HttpOnly"
        self.check("curl -H '" + secure + "'", [plant()], (attrs,), ["curl", "-H", secure])
        self.check("Cookie: Path=" + plant(), [plant()])
        self.check("curl --cookie=" + pairs, [plant(), second], argv=["curl", "--cookie=" + pairs])
        control = "curl -b cookies.txt"
        self.assertTrue(records.redact_secrets(control) == control)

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
            self.assertTrue(records.redact_secrets(raw) == origin + "/" + MARK)
            for link in (origin + ".example/" + suffix, origin + "/channels/" + plant()):
                self.assertTrue(records.redact_secrets(link) == link)

    def test_readers_keep_ordinary_words_around_environment_and_xml_values(self) -> None:
        for name in ("PASS", "DB_PASS", "APP_AUTH", "APP_CREDENTIALS", "APP_SALT"):
            self.check(
                name + "=" + plant() + " Done.",
                [plant()],
                ("Done.",),
                [name + "=" + plant(), "Done."],
            )
        self.assertTrue(records.redact_secrets("PASS=" + str(1)) == "PASS=" + MARK)
        for word in ("compass", "bypass", "first_pass"):
            control = word + "=" + plant()
            self.assertTrue(records.redact_secrets(control) == control)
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
                shown = records.redact_secrets(raw)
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
