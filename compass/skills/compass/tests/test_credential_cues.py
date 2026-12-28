"""Independent spelling and publication examples for credential cues."""

from __future__ import annotations

import base64
import shlex
import sys
import time
import unittest
from collections import Counter

from compass_runtime import (
    check_results,
    shell_lexer,
    value_scrub,
)
from compass_runtime.redaction import flags, patterns, prose, rows
from compass_runtime.redaction import words as redaction_words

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
MARK = patterns.SECRET_MARKER


class CredentialReaders(unittest.TestCase):
    def private(self, raw: str, value: str = VALUE, *, argv: list[str] | None = None) -> None:
        answers = render_text(raw, 4096)
        for i, words in enumerate((raw.split(), argv or raw.split())):
            answers[f"words{i}"] = " ".join(redaction_words.mask_words(words))
            answers[f"line{i}"] = shell_lexer._command_line(words)
            answers[f"echo{i}"] = value_scrub.scrub_values(
                "echo " + value, redaction_words.masked_values(words)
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
            self.assertTrue(MARK in rows.redact_clip(raw, cut))
        self.assertTrue(rows.redact_secrets(answers["page"]) == answers["page"])

    def test_a_reader_has_an_example_for_every_declared_cue(self) -> None:
        def row(
            kind: str,
            names: str,
            value: str,
            joins: str,
            surfaces: str = "all",
            case: str = "fold",
            programs: str = "",
            subcommand: str = "",
        ) -> patterns._Cue:
            return patterns._Cue(
                kind,
                tuple(names.split()),
                value,
                joins,
                surfaces,
                case,
                tuple(programs.split()),
                tuple(subcommand.split()),
            )

        long = "space equals control"
        ldap = (
            "ldapsearch ldapmodify ldapadd ldapdelete ldapwhoami ldapcompare ldapmodrdn ldappasswd"
        )
        expected = [
            row("flag", "--password --passwd --token --secret --api-key --apikey", "primary", long),
            row(
                "flag",
                "--api_key --auth --secret-string --passphrase --pass --pwd --credentials",
                "scalar",
                long,
            ),
            row(
                "flag",
                "--bearer --client-secret --access-token --auth-token --api-token --private-key",
                "extended",
                long,
            ),
            row("flag", "--cookie", "cookie", long),
            row("flag", "--_authToken --_auth --_password", "npm", long, case="exact"),
            row(
                "terminal",
                "password passwd passphrase pass pwd key apikey token secret credentials auth",
                "scalar",
                long,
            ),
            row(
                "npm", "_authToken _auth _password", "assignment", "space equals", "words", "exact"
            ),
            row("flag", "-p -P", "broad", "space glued", "words", "exact"),
            row("flag", "-p", "password", "glued", "all", "exact", "mysql"),
            row("flag", "-p", "password", "space glued", "all", "exact", "sshpass"),
            row("flag", "-p", "password", "space glued", "all", "exact", "docker", "login"),
            row("flag", "-a", "password", "space glued", "all", "exact", "redis-cli"),
            row("flag", "-a", "login", "space glued", "all", "exact", "http https xh"),
            row(
                "flag",
                "-u --user --proxy-user",
                "login",
                "space equals glued",
                "words",
                "exact",
                "curl wget http https xh",
            ),
            row("flag", "-N", "password", "space glued", "words", "exact", "ssh-keygen"),
            row("flag", "-w", "password", "space glued", "words", "exact", ldap),
            row(
                "flag", "--body -b", "body", "space equals glued", "words", "exact", "gh", "secret"
            ),
            row(
                "flag",
                "--value",
                "parameter",
                "space equals",
                "words",
                "exact",
                "aws",
                "ssm put-parameter",
            ),
            row("flag", "-pass -passin -passout", "source", "space", "argv", "exact"),
            row("flag", "--from-literal", "pair", "space equals", "words", "exact"),
            row(
                "flag",
                "-H --header --proxy-header",
                "header",
                "space equals glued",
                "argv",
                "exact",
            ),
            row("scheme", "digest", "parameters", "space"),
            row("scheme", "aws4-hmac-sha256", "parameters", "space", "authorization"),
            row("scheme", "basic", "basic", "space"),
            row("scheme", "token negotiate", "token", "space"),
            row("scheme", "ntlm", "token", "space", "authorization"),
            row("scheme", "bearer", "other", "space"),
            row("scheme", "signature", "other", "space", "authorization"),
            row("header", "authorization", "scheme", "colon equals comma"),
            row("header", "proxy-authorization", "scheme", "colon equals comma", "request"),
            row("header", "x-api-key", "api", "colon"),
            row(
                "header",
                "x-auth-key x-functions-key x-master-key x-secret-key x-n8n-api-key "
                "x-consumer-key x-rapidapi-key x-registry-auth fastly-key x-honeycomb-team",
                "api",
                "colon",
                "request",
            ),
            row(
                "header",
                "api-key x-goog-api-key ocp-apim-subscription-key dd-api-key anthropic-api-key",
                "api",
                "colon",
                "request",
            ),
            row("header", "cookie set-cookie", "pairs", "colon"),
            row(
                "header", "token key secret password passwd credential", "suffix", "colon", "header"
            ),
            row(
                "assignment",
                "password passwd passphrase pwd api_key apikey",
                "scalar",
                "equals colon",
            ),
            row("assignment", "token secret", "strict", "equals colon"),
            row("assignment", "key", "structural", "equals colon"),
            row("assignment", "PASS", "environment", "equals"),
            row("assignment", "AUTH CREDENTIALS SALT", "environment-suffix", "equals"),
            row(
                "assignment",
                "client-key-data ACCOUNTKEY SHAREDACCESSKEY ACCESSKEY "
                "AccountKey SharedAccessKey SecretKey AccessKey privateKey",
                "cloud",
                "equals colon",
                case="exact",
            ),
            row("assignment", "private_key", "file", "equals colon", case="exact"),
            row("assignment", "auth _auth", "login", "equals colon", case="exact"),
            row("assignment", "secretAccessKey SecretAccessKey", "aws", "json", case="exact"),
            row(
                "assignment",
                "extraheader password passwd token secret apikey api-key",
                "dotted",
                "equals",
                "words",
            ),
        ]
        self.assertTrue(Counter(patterns._CUES) == Counter(expected))
        self.assertTrue(
            {
                name
                for cue in expected
                if cue.kind in ("flag", "npm") and cue.value != "header"
                for name in cue.names
            }
            == flags.CREDENTIAL_FLAGS
        )
        self.assertTrue({"-a", "-w", "-N", "-b", "-p", "-P"} == flags.JOINED_CREDENTIAL_FLAGS)
        self.private("cmd --passwd " + VALUE)

    def test_a_reader_keeps_control_joins_and_later_commands_private(self) -> None:
        for flag in ("auth", "credentials", "private-key", "bearer", "service-key"):
            for control in ("\u200b", "\x07"):
                with self.subTest(flag=flag, control=control):
                    self.private("cmd --" + flag + "=" + control + VALUE)
        for control in ("\u200b", "\u00ad", "\u200e"):
            with self.subTest(control=control):
                self.private("cmd --client-secret" + control + " " + VALUE)
        for prefix in ("redis-cli -a\u200b ", "http -a\u200b reader:"):
            self.private(prefix + VALUE)
        for prefix in (
            "pytest -q\nmysql -p",
            "git log -p 123\ndocker login -p ",
            "ls -la\nredis-cli -a ",
            "note\ncmd --client-secret ",
            "a\tb --auth ",
        ):
            with self.subTest(prefix=prefix):
                for shown in render_text(prefix + VALUE, 4096).values():
                    self.assertTrue(MARK in shown and VALUE not in shown)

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

    def test_a_reader_can_use_public_key_options_without_losing_their_output(self) -> None:
        for name, operand in (
            ("sort-key", "created"),
            ("partition-key", "userid"),
            ("primary-key", "orderid"),
            ("cache-key", "main-linux"),
            ("public-key", "keys/release.pub"),
            ("foreign-key", "customer"),
            ("group-by-key", "region"),
            ("two-pass", "movie.mkv"),
        ):
            with self.subTest(name=name):
                prefix = "cmd --" + name + " "
                self.check_policy(prefix, set())
                words = (prefix + operand).split()
                output = "using " + operand
                self.assertTrue(
                    check_results._scrubbed_tail(output, redaction_words.masked_values(words))
                    == output
                )
                self.private(prefix + "--password " + VALUE)
                self.private("cmd --" + name + "-secret " + VALUE)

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
                self.assertTrue(redaction_words.mask_words(raw.split()) == raw.split())
                self.assertTrue(not redaction_words.masked_values(raw.split()))

    def test_a_reader_can_distinguish_wrapper_options_from_the_child_command(self) -> None:
        port = str(2000 + 222)
        for prefix in (
            "sshpass -e ssh -p ",
            "sshpass -f fdfile ssh -p ",
            "sshpass -p other ssh -p ",
            "Use sshpass with ssh -p ",
            "sshpass -e ssh example\ndocker run -p ",
            "docker login ghcr.io\ndocker run -p ",
            "After docker login use docker run -p ",
            "docker run --name sshpass -p ",
        ):
            with self.subTest(prefix=prefix):
                self.check_policy(prefix, {"model", "direction", "words", "echo"})
                answers = render_text(prefix + port + " host", 4096)
                for name in ("page", "clip", "row", "output"):
                    self.assertTrue(port in answers[name])
        # split() makes a listing indistinguishable from two commands.
        self.check_policy("ls redis-cli -a ", {"words", "echo"})
        self.check_policy(
            "ls\r\nredis-cli -a ",
            {"page", "clip", "row", "model", "direction", "output", "words", "echo"},
        )
        for prefix in (
            "docker exec c redis-cli -a ",
            "docker run --rm alpine mysql -p",
            "docker run --rm alpine sshpass -p ",
            "docker exec c http -a reader:",
            "docker --context prod login -p ",
            "Install docker and run docker login -p ",
            "docker --config x login -u me -p ",
            "docker exec -it db mysql -uroot -p",
            "docker login -u redis-cli -p ",
            "docker login -u http -p ",
        ):
            with self.subTest(prefix=prefix):
                self.private(prefix + VALUE)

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
                self.assertTrue(rows.redact_secrets(raw) == raw)
        self.assertTrue("reader:" in rows.redact_secrets("http -a reader:" + VALUE))
        plugin = ["pytest", "-p", "no:" + VALUE]
        self.assertTrue(redaction_words.mask_words(plugin, pytest=True) == plugin)
        self.assertTrue(VALUE not in prose.mask_prose(" ".join(plugin)))
        self.assertTrue(
            VALUE not in " ".join(redaction_words.mask_words(["git", "log", "-p", VALUE]))
        )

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
                self.assertTrue(rows.redact_secrets(header) == header)
            words = ["curl", "-H", header]
            self.assertTrue(VALUE not in " ".join(redaction_words.mask_words(words)))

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
        answers["words"] = " ".join(redaction_words.mask_words(words))
        answers["echo"] = value_scrub.scrub_values(
            "echo " + VALUE, redaction_words.masked_values(words)
        )
        for name, shown in answers.items():
            with self.subTest(surface=name):
                if name in private:
                    self.assertTrue(MARK in shown and VALUE not in shown)
                else:
                    self.assertTrue(VALUE in shown)

    def test_a_reader_keeps_literal_and_decoded_operands_out_of_echoes(self) -> None:
        for prefix, suffix in (
            ("cmd '--client-secret=", "'"),
            ("cmd '--passwd=", "'"),
            ("cmd --password --client-secret='", "'"),
            ("docker login -p='", "'"),
            ("cmd --client-secret ='", "'"),
            ("redis-cli -a\u200b", ""),
        ):
            raw = prefix + VALUE + suffix
            for words in (raw.split(), shlex.split(raw)):
                with self.subTest(prefix=prefix, literal=words == raw.split()):
                    shown = " ".join(redaction_words.mask_words(words))
                    values = redaction_words.masked_values(words)
                    self.assertTrue(VALUE not in shown and MARK in shown)
                    for echo in (VALUE, words[-1]):
                        tail = value_scrub.scrub_values("before " + echo + " after", values)
                        self.assertTrue(tail.startswith("before ") and tail.endswith(" after"))
                        self.assertTrue(VALUE not in tail and MARK in tail)

    def test_a_reader_can_tell_which_flags_take_a_value(self) -> None:
        for prefix in ("cmd --CrEdEnTiAlS ", "cmd --v2-SECRET ", "cmd --BEarer "):
            self.private(prefix + VALUE)
        for prefix in (
            "cmd --_AUTHTOKEN ",
            "word--client-secret ",
            "cmd -- mysql -p",
            "mysql -p ",
            "mysql -P",
            "redis-cli -- -a ",
            "docker login -- -p ",
            "tool -o run redis-cli -a ",
        ):
            with self.subTest(prefix=prefix):
                self.assertTrue(VALUE in rows.redact_secrets(prefix + VALUE))
        self.assertTrue(VALUE not in rows.safe_text("redis-cli\x00-a " + VALUE, 4096))
        self.assertTrue(VALUE in rows.redact_secrets("mysql -p -P" + VALUE))
        for join in ("&&", "||", "|", ";"):
            self.private("git status " + join + " redis-cli -a " + VALUE)
        # Whitespace splitting cannot distinguish an empty assignment from a tab join.
        self.assertNotIn(VALUE, redaction_words.mask_words(["cmd", "--client-secret=", VALUE]))
        reference = "$" + "SETTING"
        self.assertTrue(reference in rows.redact_secrets("cmd --client-secret " + reference))
        for flag in ("--client-secret", "--passwd"):
            self.assertTrue(VALUE in redaction_words.masked_values(["cmd", flag, "-p" + VALUE]))
            self.assertTrue(VALUE in redaction_words.masked_values(["cmd", flag, "-p", VALUE]))
            for nested in ("--password=", "--auth="):
                word = nested + VALUE
                aliases = redaction_words.masked_values(["cmd", flag, word])
                self.assertTrue(VALUE in aliases and word in aliases)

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
            "--client-secret\u200b",
            "--client-secret\u200b$x",
            "mysqlish -p port ; ",
        ):
            elapsed = []
            for count in (2000, 4000):
                raw = unit * count + "cmd --credentials " + VALUE
                start = time.process_time()
                shown = rows.redact_secrets(raw)
                words = redaction_words.mask_words(raw.split())
                elapsed.append(time.process_time() - start)
                self.assertTrue(shown.endswith(MARK) and words[-1] == MARK)
            self.assertLess(elapsed[1], elapsed[0] * 3 + 0.1)
