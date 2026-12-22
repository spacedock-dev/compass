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
