"""Independent spelling and publication examples for credential cues."""

from __future__ import annotations

import base64
import sys
import time
import unittest

from compass_runtime import project_context, records

from .redaction_surfaces import render_text

FLAGS = [
    "--password",
    "--passwd",
    "--token",
    "--api-key",
    "--apikey",
    "--api_key",
    "--secret",
    "--auth",
    "--secret-string",
    "--passphrase",
    "--pass",
    "--pwd",
    "--credentials",
    "--_authToken",
    "--_auth",
    "--_password",
    "--cookie",
    "--bearer",
]
COMPOUNDS = [
    "--client-secret",
    "--access-token",
    "--auth-token",
    "--api-token",
    "--private-key",
    "--service-login-password",
    "--oauth_client_secret",
    "--remote-passphrase",
]
VALUE = "Orchid" + str(29671) + "Pending" + str(531)
MARK = records.SECRET_MARKER


class CredentialReaders(unittest.TestCase):
    def private(self, raw: str, value: str = VALUE, *, argv: list[str] | None = None) -> None:
        answers = render_text(raw, 4096)
        for i, words in enumerate((raw.split(), argv or raw.split())):
            answers[f"words{i}"] = " ".join(records.mask_words(words))
            answers[f"line{i}"] = project_context._command_line(words)
            answers[f"echo{i}"] = records.scrub_values(
                "echo " + value, records.masked_values(words)
            )
            if argv is None:
                break
        for surface, shown in answers.items():
            with self.subTest(surface=surface):
                marker = "…" if surface == "line1" else MARK
                self.assertTrue(
                    marker in shown
                    and all(part not in shown for part in (value[:6], value[6:12], value[-6:]))
                )
        at = answers["page"].find(MARK)
        self.assertTrue(at >= 0)
        for cut in (at + 1, raw.index(value) + 7):
            self.assertTrue(MARK in records.redact_clip(raw, cut))
        self.assertTrue(records.redact_secrets(answers["page"]) == answers["page"])

    def test_a_reader_has_an_example_for_every_declared_cue(self) -> None:
        # Compare the inventory with the examples below in both directions.
        # Program-specific -p and -a have their own cases beside the broad mask.
        expected = {
            ("flag", "all"): {*FLAGS, *COMPOUNDS[:5], "-p", "-a"},
            ("flag", "words"): {
                "-p",
                "-P",
                "-u",
                "--user",
                "--proxy-user",
                "-N",
                "-w",
                "--body",
                "-b",
                "--value",
                "--from-literal",
            },
            ("flag", "argv"): {"-pass", "-passin", "-passout", "-H", "--header", "--proxy-header"},
            ("npm", "words"): {"_auth", "_authToken", "_password"},
            ("terminal", "all"): {
                "password",
                "passwd",
                "passphrase",
                "pass",
                "pwd",
                "key",
                "apikey",
                "token",
                "secret",
                "credentials",
                "auth",
            },
            ("scheme", "all"): {"bearer", "basic", "digest", "token", "negotiate"},
            ("scheme", "authorization"): {"ntlm", "signature", "aws4-hmac-sha256"},
            ("header", "all"): {"authorization", "x-api-key", "cookie", "set-cookie"},
            ("header", "request"): {
                "proxy-authorization",
                "api-key",
                "x-goog-api-key",
                "ocp-apim-subscription-key",
                "dd-api-key",
                "anthropic-api-key",
            },
            ("header", "header"): {"token", "key", "secret", "password", "passwd", "credential"},
            ("assignment", "all"): {
                "password",
                "passwd",
                "passphrase",
                "pwd",
                "api_key",
                "apikey",
                "key",
                "secret",
                "token",
                "PASS",
                "AUTH",
                "CREDENTIALS",
                "SALT",
                "client-key-data",
                "AccountKey",
                "SharedAccessKey",
                "SecretKey",
                "AccessKey",
                "privateKey",
                "private_key",
                "auth",
                "_auth",
                "secretAccessKey",
                "SecretAccessKey",
            },
            ("assignment", "words"): {
                "extraheader",
                "password",
                "passwd",
                "token",
                "secret",
                "apikey",
                "api-key",
            },
        }
        actual: dict[tuple[str, str], set[str]] = {}
        for cue in records._CUES:
            actual.setdefault((cue.kind, cue.surfaces), set()).update(cue.names)
        self.assertTrue(expected == actual)
        self.assertTrue(
            {
                *FLAGS,
                *COMPOUNDS[:5],
                *expected["flag", "words"],
                *expected["npm", "words"],
                "-a",
                "-pass",
                "-passin",
                "-passout",
            }
            == records.CREDENTIAL_FLAGS
        )
        self.assertTrue({"-a", "-w", "-N", "-b", "-p", "-P"} == records.JOINED_CREDENTIAL_FLAGS)
        self.private("cmd --passwd " + VALUE)

    def test_a_reader_keeps_every_named_flag_private_even_in_a_bare_echo(self) -> None:
        for flag in FLAGS:
            for join in (" ", "=", "\u200b"):
                with self.subTest(flag=flag, join=join):
                    raw = "cmd " + flag + join + VALUE + " finish"
                    self.private(raw)
                    self.assertTrue(
                        all(s.endswith(" finish") for s in render_text(raw, 4096).values())
                    )
        self.private("cmd --passwd --auth " + VALUE)
        self.private("cmd --auth --password " + VALUE)
        self.private("cmd --client-secret --password " + VALUE)
        self.private("cmd --PASSWd " + VALUE)
        self.private(
            "cmd --credentials '" + VALUE + " more'", argv=["cmd", "--credentials", VALUE + " more"]
        )

    def test_a_reader_keeps_compound_values_private_and_switch_operands_readable(self) -> None:
        for name in COMPOUNDS:
            for join in (" ", "=", "\u200b"):
                with self.subTest(name=name, join=join):
                    self.private("cmd " + name + join + VALUE)
        for name in (
            "no-password",
            "ask-pass",
            "prompt-token",
            "password-file",
            "client-secret-file",
            "auth-token-stdin",
            "token-stdin",
            "max-tokens",
            "tokenizer",
            "no-client-secret",
            "ask-api-key",
            "prompt-login-password",
        ):
            raw = "cmd --" + name + " " + VALUE
            with self.subTest(name=name):
                self.assertTrue(all(s == raw for s in render_text(raw, 4096).values()))
                self.assertTrue(records.mask_words(raw.split()) == raw.split())
                self.assertTrue(not records.masked_values(raw.split()))

    def test_a_reader_keeps_login_passwords_private_but_can_read_an_unrelated_port(self) -> None:
        for prefix in (
            "mysql -p",
            "Run mysql -p",
            "docker login -u http -p ",
            "Please run redis-cli -a ",
            "Use http -a reader:",
            "docker login -p=",
            "redis-cli -a=",
            "sshpass -p ",
            "docker login -p ",
            "redis-cli -a ",
            "redis-cli -a",
            "http -a reader:",
            "https -a reader:",
            "xh -a reader:",
            "http --auth reader:",
            "sudo -u guest env MODE=test /bin/mysql -p",
            "rtk proxy docker login -u alice -p ",
            "env redis-cli -a ",
            "git status && sshpass -p ",
        ):
            with self.subTest(prefix=prefix):
                self.private(prefix + VALUE)
        for prefix in (
            "git log -p ",
            "docker run -p ",
            "docker login && git -p ",
            "sshpass ; tool -p ",
            "mysqlish -p",
            "pytest -p no:",
            "redis-cli | ls -a ",
        ):
            raw = prefix + VALUE
            with self.subTest(prefix=prefix):
                self.assertTrue(records.redact_secrets(raw) == raw)
        self.assertTrue("reader:" in records.redact_secrets("http -a reader:" + VALUE))
        plugin = ["pytest", "-p", "no:" + VALUE]
        self.assertTrue(records.mask_words(plugin, pytest=True) == plugin)
        self.assertTrue(VALUE not in records.mask_prose(" ".join(plugin)))
        self.assertTrue(VALUE not in " ".join(records.mask_words(["git", "log", "-p", VALUE])))

    def test_a_reader_keeps_shared_assignments_headers_and_schemes_private(self) -> None:
        for name in [
            "password",
            "passwd",
            "passphrase",
            "pwd",
            "token",
            "secret",
            "api_key",
            "apikey",
            "key",
            "PASS",
            "AUTH",
            "CREDENTIALS",
            "SALT",
        ]:
            with self.subTest(name=name):
                self.private("APP_" + name + "=" + VALUE)
        for name in [
            "AccountKey",
            "SharedAccessKey",
            "SecretKey",
            "AccessKey",
            "privateKey",
            "private_key",
            "client-key-data",
        ]:
            with self.subTest(name=name):
                self.private(name + "=" + VALUE)
        login = base64.b64encode(("reader:" + VALUE).encode()).decode()
        for name in ("auth", "_auth"):
            self.private(name + "=" + login, login)
        for name in [
            "x-api-key",
            "api-key",
            "x-goog-api-key",
            "ocp-apim-subscription-key",
            "dd-api-key",
            "anthropic-api-key",
        ]:
            self.private(name + ": " + VALUE)
        for name in ("Cookie", "Set-Cookie"):
            self.private(name + ": sid=" + VALUE)
        for name in ("Authorization", "Proxy-Authorization"):
            for scheme in [
                "basic",
                "bearer",
                "token",
                "negotiate",
                "ntlm",
                "signature",
                "digest",
                "aws4-hmac-sha256",
            ]:
                with self.subTest(name=name, scheme=scheme):
                    header = name + ": " + scheme + " " + VALUE
                    self.private("curl -H " + header, argv=["curl", "-H", header])
        for suffix in ["token", "key", "secret", "password", "passwd", "credential"]:
            header = "X-Sample-" + suffix + ": " + VALUE
            # Assignment suffixes after a hyphen can independently mask a colon.
            if suffix in ("key", "credential"):
                self.assertTrue(records.redact_secrets(header) == header)
            words = ["curl", "-H", header]
            self.assertTrue(VALUE not in " ".join(records.mask_words(words)))

    def test_a_reader_gets_the_declared_command_only_masks(self) -> None:
        # The command pass in directions and model text also protects these
        # words. A page without that context keeps the ordinary options.
        commands = [
            "cmd -p ",
            "cmd -P ",
            "cmd _authToken ",
            "cmd _auth ",
            "cmd _password ",
            "ssh-keygen -N ",
            "aws ssm put-parameter --value ",
            "gh secret set item --body ",
            "gh secret set item -b ",
            "tool --from-literal name=",
        ]
        commands.extend(
            tool + " -w "
            for tool in (
                "ldapsearch",
                "ldapmodify",
                "ldapadd",
                "ldapdelete",
                "ldapwhoami",
                "ldapcompare",
                "ldapmodrdn",
                "ldappasswd",
            )
        )
        for tool in ("curl", "wget", "http", "https", "xh"):
            for option in ("-u", "--user", "--proxy-user"):
                prefix = tool + " " + option + " reader:"
                if tool == "curl":
                    self.private(prefix + VALUE)
                else:
                    commands.append(prefix)
        for prefix in commands:
            with self.subTest(prefix=prefix):
                self.check_policy(prefix, {"model", "direction", "words", "echo"})
        # An openssl source and a vendor header require an argv context.
        for flag in ("-pass", "-passin", "-passout"):
            self.check_policy("openssl " + flag + " pass:", {"words", "echo"})
        for flag in ("-H", "--header", "--proxy-header"):
            self.check_policy("curl " + flag + " X-Sample-credential: ", {"words", "echo"})

    def test_a_reader_keeps_dotted_config_and_cloud_fields_private(self) -> None:
        for suffix in ("extraheader", "password", "passwd", "token", "secret", "apikey", "api-key"):
            prefix = "tool -Dprop." + suffix + "="
            if suffix in ("extraheader", "api-key"):
                self.check_policy(prefix, {"model", "direction", "words", "echo"})
            else:
                self.private(prefix + VALUE)
        for name in ("SecretAccessKey", "secretAccessKey"):
            value = (VALUE * 3)[:40]
            self.private('{"' + name + '":"' + value + '"}', value)

    def check_policy(self, prefix: str, private: set[str]) -> None:
        raw = prefix + VALUE
        answers = render_text(raw, 4096)
        words = raw.split()
        answers["words"] = " ".join(records.mask_words(words))
        answers["echo"] = records.scrub_values("echo " + VALUE, records.masked_values(words))
        for name, shown in answers.items():
            with self.subTest(surface=name):
                if name in private:
                    self.assertTrue(MARK in shown and VALUE not in shown)
                else:
                    self.assertTrue(VALUE in shown)

    def test_a_reader_keeps_each_terminal_component_private(self) -> None:
        for tail in (
            "password",
            "passwd",
            "passphrase",
            "pass",
            "pwd",
            "key",
            "apikey",
            "token",
            "secret",
            "credentials",
            "auth",
        ):
            with self.subTest(tail=tail):
                self.private("cmd --remote-" + tail + " " + VALUE)


class CueTiming(unittest.TestCase):
    REAL_TIME_TESTS = True

    def test_a_reader_opens_repeated_flags_and_similar_names_promptly(self) -> None:
        if sys.gettrace() is not None or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        for unit in (
            "--client-" + "x-" * 32 + "tokens ",
            "--client-secret ",
            "mysqlish -p port ; ",
        ):
            elapsed = []
            for count in (2000, 4000):
                raw = unit * count + "cmd --credentials " + VALUE
                start = time.process_time()
                shown = records.redact_secrets(raw)
                words = records.mask_words(raw.split())
                elapsed.append(time.process_time() - start)
                self.assertTrue(shown.endswith(MARK) and words[-1] == MARK)
            self.assertLess(elapsed[1], elapsed[0] * 3 + 0.1)
